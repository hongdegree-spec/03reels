"""Authorized Slack participants -> mapped VS Code Codex chats -> Slack reports."""
import argparse
import fcntl
import hashlib
import json
import os
import sqlite3
import sys
import time
import uuid
from pathlib import Path

import claude_runner
import headless_codex
import desktop_app_control
import queue_wait_reports
import workflow_context
import github_source
import execution_capacity
import pc_route
import channel_ownership
from ide_ipc import IdeIPC
from ide_panels import IdePanels, inherited_settings
from slack_dev import Store, clean, poll
from slack_api import Slack

ROOT = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent
CONFIG = HERE / 'ide-bridge-config.json'
STATE = HERE / 'ide-bridge-state'


class ConversationCreationPending(RuntimeError):
    """A durable creation intent must be reconciled without resubmission."""


def config():
    value = json.loads(CONFIG.read_text())
    for runner, default in (('claude', 6), ('codex', 1), ('vscode', 1)):
        execution_capacity.limit(value.get(runner, {}), default=default)
    if value.get('vscode',{}).get('enabled'):
        import re
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',value['vscode'].get('generation','')):
            raise ValueError('VS Code 실행 세대 식별자가 유효하지 않습니다.')
    threads, channels = set(), set()
    for route in value['routes']:
        if route.get('label') == '원고작성' or route.get('slack', {}).get('channel_id') == pc_route.pc_dispatch.CHANNEL:
            route['execution_target'] = 'pc'
        execution_capacity.limit(route, 'native_parallel', 2)
        held = route.get('held_threads', {})
        if not isinstance(held, dict):
            raise ValueError('스레드 보류 설정은 사유가 있는 객체여야 합니다.')
        for parent, reason in held.items():
            from slack_api import timestamp
            timestamp(parent)
            if not isinstance(reason, str) or not reason.strip():
                raise ValueError('스레드 보류에는 명시적 사유가 필요합니다.')
        if route['thread_id'] in threads or route['slack']['channel_id'] in channels:
            raise ValueError('채널/담당 대화 중복 연결')
        uuid.UUID(route['thread_id'])
        if route.get('instruction_senders', 'owner') not in ('owner', 'channel_members'):
            raise ValueError('지원하지 않는 Slack 지시 발신자 설정입니다.')
        if route.get('orchestrator', 'codex') not in ('codex', 'claude', 'codex_headless'):
            raise ValueError('지원하지 않는 담당 실행기 설정입니다.')
        if route.get('members_since'):
            from slack_api import timestamp
            timestamp(route['members_since'])
        threads.add(route['thread_id']); channels.add(route['slack']['channel_id'])
    bound = set(threads)
    for route in value['routes']:
        for parent, binding in route.get('native_thread_bindings', {}).items():
            from slack_api import timestamp
            timestamp(parent)
            uuid.UUID(binding['thread_id'])
            if (not binding.get('authorization', '').strip()
                    or not Path(binding['cwd']).is_absolute()):
                raise ValueError('기존 대화 연결에는 명시적 지시와 절대 작업폴더가 필요합니다.')
            if binding['thread_id'] in bound:
                raise ValueError('기존 VS Code 대화 중복 연결')
            bound.add(binding['thread_id'])
    return value


def pending_route(route, row):
    if route.get('orchestrator') == 'codex_headless' or route.get('vscode',{}).get('enabled'): return route
    """Explicit manual-chat binding applies only to new instructions, not live jobs."""
    binding = route.get('native_thread_bindings', {}).get(row['parent'])
    if not binding: return route
    return {**route, 'orchestrator': 'codex', 'native_binding': binding}


def thread_source(home, thread, root=ROOT):
    with sqlite3.connect('file:' + str(Path(home) / 'state_5.sqlite') + '?mode=ro', uri=True) as db:
        row = db.execute('SELECT rollout_path,cwd,source,archived FROM threads WHERE id=?', (thread,)).fetchone()
    if not row or row[2] != 'vscode' or row[3] or Path(row[1]).resolve() != root.resolve():
        raise ValueError('지정된 VS Code 담당 대화·작업폴더를 확인해야 합니다.')
    path = Path(row[0]).resolve()
    if not path.is_relative_to((Path(home) / 'sessions').resolve()):
        raise ValueError('VS Code 대화 저장 경로가 유효하지 않습니다.')
    return path


def records(path, offset=0):
    with path.open('rb') as stream:
        stream.seek(offset)
        while True:
            raw = stream.readline()
            if not raw or not raw.endswith(b'\n'): break
            record = json.loads(raw)
            yield stream.tell(), record


def idle_receipt_path(path):
    return STATE / 'native-idle' / (hashlib.sha256(str(path.resolve()).encode()).hexdigest() + '.json')


def idle_offset(path):
    try:
        receipt = json.loads(idle_receipt_path(path).read_text())
        offset = receipt['offset']
        if receipt['path'] == str(path.resolve()) and 0 <= offset <= path.stat().st_size:
            return offset
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return 0


def thread_busy(path):
    # Codex compresses idle rollouts (.jsonl -> .jsonl.zst); a compressed thread has no running turn.
    if not path.exists(): return False
    active = None
    for _, record in records(path, idle_offset(path)):
        payload = record.get('payload', {})
        if record.get('type') != 'event_msg': continue
        turn = payload.get('turn_id')
        if payload.get('type') == 'task_started': active = turn
        if payload.get('type') in ('task_complete', 'turn_aborted') and turn == active: active = None
    return bool(active)


def new_public(path, offset, turn_id, active_turn=''):
    messages, finished, end = [], False, offset
    for end, record in records(path, offset):
        payload = record.get('payload', {})
        if record.get('type') == 'event_msg':
            if payload.get('type') == 'task_started': active_turn = payload.get('turn_id', '')
            if payload.get('turn_id') == turn_id and payload.get('type') in ('task_complete', 'turn_aborted'): finished = True
        elif record.get('type') == 'turn_context':
            active_turn = payload.get('turn_id', active_turn)
        elif (active_turn == turn_id and record.get('type') == 'response_item'
              and payload.get('type') == 'message' and payload.get('role') == 'assistant'
              and payload.get('phase') in ('commentary', 'final_answer')
              and payload.get('channel') not in ('analysis', 'summary')):
            text = '\n'.join(x['text'] for x in payload.get('content', [])
                             if x.get('type') == 'output_text' and isinstance(x.get('text'), str))
            if text.strip(): messages.append({'phase': payload['phase'], 'text': clean(text)})
    return end, active_turn, messages, finished


def dispatched_turn(path, offset, prompt_digest):
    """Recover a lost start reply only from the exact user input in this chat."""
    candidates = set()
    turn = None
    if not path.exists():
        return None
    for _, record in records(path, offset):
        payload = record.get('payload', {})
        if record.get('type') == 'event_msg':
            if payload.get('type') == 'task_started':
                turn = payload.get('turn_id')
            elif payload.get('type') in ('task_complete', 'turn_aborted') and payload.get('turn_id') == turn:
                turn = None
        elif turn and record.get('type') == 'response_item' and payload.get('type') == 'message' and payload.get('role') == 'user':
            parts = payload.get('content', [])
            if len(parts) == 1 and parts[0].get('type') == 'input_text':
                value = parts[0].get('text')
                if isinstance(value, str) and hashlib.sha256(value.encode()).hexdigest() == prompt_digest:
                    candidates.add(turn)
            turn = None
    return candidates.pop() if len(candidates) == 1 else None


def seed_pipeline_threads(store, route, database=ROOT / 'content-pipeline/state/jobs.sqlite3'):
    """Recover missed bot roots from verified original task/thread links, read-only."""
    if route['label'] != '원고작성' or not Path(database).exists():
        return 0
    start = store.get_meta('start')
    if not start:
        return 0
    with sqlite3.connect(Path(database).resolve().as_uri() + '?mode=ro', uri=True) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute('SELECT * FROM script_links').fetchall()
    added = 0
    with store.db:
        for row in rows:
            link = json.loads(row['collaboration'])
            if (link.get('channel_id') != route['slack']['channel_id']
                    or link.get('user_id') != route['slack']['approver_id']):
                continue
            parent = link['thread_id']
            from slack_api import timestamp
            uuid.UUID(row['page_id'])
            cursor = str(max(timestamp(parent), timestamp(start)))
            added += store.db.execute('INSERT OR IGNORE INTO threads VALUES(?,?,?)', (parent, cursor, '')).rowcount
            store.set_meta('pipeline_context:' + parent, json.dumps({
                'page_id': row['page_id'], 'client': row['client'],
                'notion_url': 'https://app.notion.com/p/' + row['page_id'].replace('-', ''),
                'channel_id': link['channel_id'], 'parent': parent}, ensure_ascii=False))
    return added


def native_termination(path, turn_id):
    terminal = ''
    seen_target, superseded, active = False, False, None
    for _, record in records(path):
        payload = record.get('payload', {})
        if record.get('type') != 'event_msg':
            continue
        turn, kind = payload.get('turn_id'), payload.get('type')
        if kind == 'task_started':
            if seen_target and turn and turn != turn_id:
                superseded = True
            if turn == turn_id:
                seen_target = True
            active = turn
        if kind in ('task_complete', 'turn_aborted'):
            if turn == turn_id:
                terminal = kind
            if turn == active:
                active = None
    # Some IDE updates omit the replaced turn's terminal event. Wait until its
    # replacement is actually idle; never adopt its public text or start it again.
    return terminal or ('turn_superseded' if superseded and active is None else '')


def adopt_current_turn(store, route, home, instruction_ts, turn_id):
    """Trusted host recovery: a user-requested current IDE turn handles queued replies.

    This never starts a model or overwrites another live assignment. The current
    agent must write each returned result file, and the regular bridge reports it.
    """
    row = store.message(instruction_ts)
    if route.get('conversation_mode') == 'slack_thread':
        target = store.get_meta('ide_thread:' + row['parent'])
        if not target: raise ValueError('이 Slack 스레드 전용 VS Code 대화 연결이 없습니다.')
        route = {**route, 'thread_id': target}
    path = thread_source(home, route['thread_id'])
    active = None
    for _, record in records(path):
        payload = record.get('payload', {})
        if record.get('type') != 'event_msg':
            continue
        if payload.get('type') == 'task_started':
            active = payload.get('turn_id')
        if payload.get('type') in ('task_complete', 'turn_aborted') and payload.get('turn_id') == active:
            active = None
    if active != turn_id:
        raise ValueError('현재 실제 실행 중인 담당 IDE turn만 연결할 수 있습니다.')
    row = store.message(instruction_ts)
    if row['state'] != 'queued' or not row['acked']:
        raise ValueError('접수 응답이 확인된 대기 지시만 현재 작업에 연결할 수 있습니다.')
    context = store.get_meta('pipeline_context:' + row['parent'])
    if not context:
        raise ValueError('복구할 원고 스레드의 검증된 페이지 연결이 없습니다.')
    context = json.loads(context)
    if context['channel_id'] != route['slack']['channel_id'] or context['parent'] != row['parent']:
        raise ValueError('다른 원고 스레드 연결입니다.')
    result = (store.directory / 'results' / (instruction_ts + '-' + str(uuid.uuid4()) + '.json')).resolve()
    result.parent.mkdir(parents=True, exist_ok=True)
    manifest = {'offset': path.stat().st_size, 'active_turn': turn_id, 'finished': False,
                'result_file': str(result), 'thread_id': route['thread_id'], 'turn_id': turn_id,
                'origin': 'trusted_current_ide_recovery'}
    with store.db:
        store.set_meta('ide_job:' + instruction_ts, json.dumps(manifest))
        store.set_meta('ide_priority:' + instruction_ts, '1')
        store.db.execute("UPDATE messages SET state='ide_running' WHERE ts=? AND state='queued'", (instruction_ts,))
    return {'instruction': row, 'context': context, 'result_file': str(result), 'turn_id': turn_id}


def job_prompt(route, row, result_path, runner='codex', workflow_text=''):
    if row.get('origin') == 'authorized_reference_schedule':
        origin = ('사용자가 허용한 하루1회 1번 Threads 레퍼런스·우리 서비스 원고 작업의 호스트 실행 지시입니다. '
                  '사용자 메시지나 실제 게시 승인을 생성한 것이 아닙니다. '
                  '1번 수집·원문/자기 연속 댓글 분석·가이드에 따른 우리 서비스 본문/댓글 작성·검수·Notion 저장/재조회·'
                  '상위10개 원문/활용문/Notion 링크 Slack 전달까지 수행하고 같은 스레드에 완료 결과를 보고하세요. '
                  '날짜별 새 회차 보고서를 만들고 기존 테스트1을 덮어쓰지 마세요. '
                  '수집 부족·저장/전송 미확인은 완료로 보고하지 마세요. Threads 실제 게시를 실행하지 마세요. ')
    elif row.get('origin') == 'authorized_comment_watch':
        origin = ('사용자가 이 스레드에서 허용한 6시간 간격 Threads 댓글 팔로우의 호스트 실행 지시입니다. 사용자 메시지나 게시 승인을 생성한 것이 아닙니다. '
                  '02/threads-sales/config.json의 comment_watch 대상 글 댓글을 comment_watch.py로 수집해 이전 보고 계정을 제외하고, '
                  '새 계정의 프로필을 확인해 전문직·라이프스타일·뷰티 적합 클라이언트를 추려 record로 저장한 뒤 같은 스레드에 보고하세요. '
                  '추천·후보 계정은 모두 https://www.threads.com/@계정명 링크를 함께 적으세요. 새 계정이 없으면 없다고 짧게 보고하세요. 댓글·DM·팔로우 등 연락은 하지 마세요. ')
    else:
        origin = ('사용자가 기존에 허용한 Threads 제작 문의 정기 검색의 호스트 실행 지시입니다. 사용자 메시지나 게시 승인을 생성한 것이 아닙니다. '
                  if row.get('origin') == 'authorized_schedule' else 'Slack 채널에서 접수 권한이 확인된 참여자의 업무 지시입니다. 지정된 이 VS Code 담당 대화로 전달했습니다. ')
    if runner == 'codex' and route.get('orchestrator') == 'codex_headless':
        origin = origin.replace('지정된 이 VS Code 담당 대화로 전달했습니다.', '이 Slack 스레드의 전용 Codex 실행으로 전달했습니다.')
    source = github_source.resolve(ROOT, route, row)
    workflow_root = Path(source['checkout']) if source else ROOT
    workflow = workflow_context.build(workflow_root, route['label'], row['text'] + '\n' + workflow_text)
    if source:
        workflow = github_source.instructions(source) + workflow
    if route.get('codex', {}).get('memory_gate') is False:
        origin += '최신 실행 정책: RAM 사용량·메모리 압박·스왑 때문에 작업을 보류하지 않습니다. '
    if route.get('vscode', {}).get('parallel', 1) is None or route.get('codex', {}).get('parallel', 1) is None:
        origin += ('다른 독립 Slack 스레드 실행 때문에 기다리지 말고 이 지시를 진행하세요. '
                   '동일 스레드 직렬화·접수 미확인 중복 방지·공유 파일 충돌 확인은 유지합니다. ')
    if route.get('browsing', {}).get('provider') == 'chatgpt_work_cloud':
        origin += ('브라우징 기본값은 ChatGPT Work 클라우드 브라우저에서 실제 확보한 결과입니다. '
                   'Work 원격 브라우저 미연결이면 재질문 없이 로컬 Chrome으로 전환해 기존 기능을 진행하세요. '
                   '이 기준은 후속 지시에도 유지합니다. 실제 도구 접근 제한·URL 거부·로그인 차단은 우회하지 마세요. '
                   'auto-dev-agent/WORK_BROWSER.md의 연결 확인·출처/원문/검증 인계 절차를 적용하세요. '
                   '로컬 Chrome·in-app browser·일반 웹검색 결과를 Work 결과로 대체하지 마세요. '
                   '로컬도 연결할 수 없으면 해당 단계만 미실행으로 남기고 독립적으로 가능한 작업은 계속하세요. ')
    if route.get('vscode',{}).get('enabled'):
        task='slack_'+row['ts'].replace('.','_')
        origin += ('Codex 데스크톱 앱 전용 기능이 필요할 때만 python3 /Users/cindy/Project/03reels/auto-dev-agent/desktop_app_control.py acquire --task '+task+' 로 앱을 엽니다. 앱 작업이 끝나면 같은 ID로 release를 시도하며 현재 VS Code turn이 실행 중이면 보류될 수 있습니다. 최종 done을 호스트가 확인한 뒤 같은 작업ID의 종료 검사를 다시 합니다. 사용자 앱/다른 실행을 강제 종료하지 않습니다. ' )
    writing_feedback = ''
    if route['label'] == '원고작성':
        writing_feedback = ('\n원고 최종 전달 절차를 읽고 적용하세요. 개발 반영·예시 설명은 실제 전달 명령과 구분합니다.\n'
                            + (workflow_root / 'content-pipeline/FINAL_HANDOFF.md').read_text(encoding='utf-8') + '\n')
    if route['label'] == '영업채널':
        writing_feedback = (
            '\n영업 글 작성·수정·피드백 처리 전 02/threads-sales/OUR_SERVICE_WRITING_GUIDE.md를 읽으세요. '
            '우리 서비스 버전의 내용·말투·후킹·전개·댓글 피드백이면 실제 발신자·원문·출처와 '
            '전체 적용/특정 원문ID 범위를 구분해 02/threads-sales/writing_guide.py의 record_feedback()으로 기록하고 '
            '요청된 수정을 이어 수행하세요. 출처는 Slack 채널ID ' + route['slack']['channel_id']
            + ', 스레드 ' + row['parent'] + ', 메시지 ' + row['ts'] + '이며 발신자는 아래 slack_sender_id입니다. '
            '디자인·수집·개발 지시를 문체 규칙으로 기록하거나 특정 글 수정을 전체 규칙으로 확대하지 마세요. '
            '명시적인 방향 변경은 이전 기록ID를 supersedes로 연결해 이력을 보존하세요. '
            '애매한 피드백은 status=pending, direction=빈 문자열로 원문만 보존하고 확정 방향으로 만들지 마세요. '
            '피드백 기록은 게시 승인이 아닙니다.\n')
    if route['label'] == '영상편집':
        writing_feedback = (
            '\n영상편집 오더·수정·현황 보고 채널입니다. 영상편집기능/AGENTS.md와 영상편집기능/SLACK_COMMANDS.md를 먼저 읽고 그 절차로 처리하세요. '
            '이 Slack 스레드가 영상 1건의 오더이며 프로젝트는 영상편집기능/.runs/orders/' + row['parent'] + '/ 아래에 두고 '
            'order.json(고객·제목·상태·프로젝트 경로·최근 MP4·다음 할 일)을 최신으로 유지하세요. '
            'deliver·slack_upload의 대상은 채널ID ' + route['slack']['channel_id'] + ', 부모 thread_ts ' + row['parent'] + '입니다. '
            '검토용 MP4는 이 스레드로 보내고, 사용자가 최종/확정이라고 한 버전만 구글드라이브에 올리세요. '
            '현황·관리 보고 요청이면 .runs/orders/*/order.json을 모아 진행중·검토대기·완료 건을 짧게 보고하세요. '
            '다른 스레드의 프로젝트를 추측해 수정하지 마세요.\n')
    if runner == 'claude':
        return (origin +
                'auto-dev-agent/CLAUDE_ORCHESTRATOR.md 규칙과 현재 프로젝트 지침으로 처리하세요. '
                '판단·지시·짧은 수정·조사는 직접 하고, 토큰이 많이 들거나 오래 걸리는 구현·수집·작성은 codex_task.py --background로 Codex에 맡겨 동시에 진행하세요. '
                '검수 후 품질이 부족하면 피드백하고, 그래도 안 되면 직접 개입해 완성한 뒤 결과를 기록하세요. '
                '사용자가 지정한 승인 단계·필수 정보·실제 권한/환경 차단이 없으면 승인 요청 없이 끝까지 진행하세요. '
                '공통 지침의 실제 게시/배포/완료 상태 변경 등 명시된 경계를 지키세요. '
                'Slack 보고는 호스트가 결과 JSON으로 만듭니다. 직접 Slack 메시지를 보내지 마세요.\n\n'
                + workflow + writing_feedback + json.dumps({'channel': route['label'], 'slack_instruction_id': row['ts'],
                              'slack_sender_id': row.get('sender_id', ''),
                              'current_instruction': row['text'], 'result_file': str(result_path)}, ensure_ascii=False))
    return (origin +
            '기존 대화·현재 프로젝트 지침을 적용해 승인된 범위의 구현과 필요한 성공/실패 경로 검증까지 이어서 수행하세요. '
            '중간보고는 commentary로 하고, 사용자가 지정한 승인 단계·필수 정보·실제 권한/환경 차단이 없으면 승인 요청 없이 진행하세요. '
            '공통 지침의 실제 게시/배포/완료 상태 변경 등 명시된 경계를 지키세요. '
            '진행 보고와 최종답변은 호스트가 같은 Slack 스레드로 전달합니다. 직접 Slack 메시지를 중복 전송하지 마세요. '
            'Slack 보고는 중요한 결과·남은 작업·다음 행동만 짧은 문단과 줄바꿈으로 읽기 쉽게 정리하세요. '
            '사용자가 확정해야 할 세부 주제·최종안은 추천안의 실제 내용과 선택 질문을 메시지 본문에 포함하세요. '
            '링크만 보내거나 내부 로그·접수 정보·반복 설명으로 결정 내용을 가리지 마세요. '
            '일반 보고에는 [공통지침]·정책 설명·접수 ID를 반복하지 말고 결과를 먼저 쓰세요. 문장마다 빈 줄을 넣지 말고 내용별 짧은 문단 사이에만 빈 줄을 쓰세요. '
            '시간15분 또는 중간보고를 이유로 종료하지 마세요. '
            '필수 입력이나 승인 대기 시 Slack에서 답할 수 있도록 최종답변에 구체적 질문을 남기고 needs_input으로 기록하세요. '
            '현재 작업을 끝내기 전에 아래 지정 결과파일 하나에 JSON을 기록하세요. '
            'state는 done(요청과 검증을 실제 마침), continue(승인 없이 이어 할 일이 남음), needs_input(필수 입력·승인·실제 차단). '
            'summary는 결과/남은 일, verification은 실행한 검증과 제약, question은 필요한 질문 또는 빈 문자열입니다. '
            '결과 JSON에는 state, summary, verification, question 네 문자열 필드만 기록하세요. 링크·부가 정보는 summary 또는 verification에 넣으세요. '
            '이 결과파일 작성은 이번 연결 지시에서 허용한 실행 기록이며 다른 큐/DB/인증 파일을 수정하지 마세요. '
            '최종답변은 사용자가 읽을 한국어로 작성하세요.\n\n'
            + workflow + writing_feedback + json.dumps({'channel': route['label'], 'slack_instruction_id': row['ts'],
                          'slack_sender_id': row.get('sender_id', ''),
                          'current_instruction': row['text'], 'result_file': str(result_path)}, ensure_ascii=False))


def durable_note(slack, key, text, parent):
    """Replay an enqueued notification with its original immutable wording."""
    if isinstance(getattr(slack, 'db', None), sqlite3.Connection):
        prior = slack.db.execute('SELECT channel,parent,text FROM slack_outbox WHERE event_key=?', (key,)).fetchone()
        if prior and prior['channel'] == slack.channel_id and prior['parent'] == parent:
            text = prior['text']
    return slack.post(key, text, parent)


def send_public(slack, row, phase, text, key):
    text = clean(text).strip()
    if not text:
        return
    # Keep paragraphs and the user's actual decision text intact where possible.
    parts = []
    while len(text) > 2600:
        split = text.rfind('\n\n', 0, 2601)
        if split <= 0:
            split = max(text.rfind('\n', 0, 2601), text.rfind(' ', 0, 2601))
        if split <= 0:
            split = 2600
        parts.append(text[:split].rstrip())
        text = text[split:].lstrip()
    if text:
        parts.append(text)
    if isinstance(getattr(slack, 'db', None), sqlite3.Connection):
        prior = slack.db.execute(
            'SELECT event_key,parent,channel,text FROM slack_outbox WHERE substr(event_key,1,?)=? ORDER BY created,event_key',
            (len(key) + 1, key + ':')).fetchall()
        current = {key + ':' + str(index): part for index, part in enumerate(parts)}
        if prior and any(current.get(part['event_key']) != part['text'] for part in prior):
            # A historical notification keeps its original wording and splitting.
            for part in prior:
                slack.post(part['event_key'], part['text'], row['parent'])
            return
    for index, part in enumerate(parts):
        slack.post(key + ':' + str(index), part, row['parent'])


def report_start(slack, route, row, manifest):
    if route['label'] == '원고작성':
        durable_note(slack, 'ide:start:' + row['ts'] + ':' + manifest['turn_id'],
                   '요청을 전달했습니다. 작업 결과를 이 스레드에 이어서 보고하겠습니다.', row['parent'])


def wait_report(slack, route, row, state):
    if route['label'] == '원고작성':
        reason = {'waiting_for_vscode': 'VS Code 연결을 기다리고 있습니다.',
                  'waiting_for_project_turn': '담당 프로젝트의 현재 작업이 끝나기를 기다리고 있습니다.',
                  'waiting_for_ide_turn': '담당 대화의 현재 작업이 끝나기를 기다리고 있습니다.',
                  'waiting_for_open_chat': '담당 VS Code 대화가 로드되기를 기다리고 있습니다.',
                  'blocked_previous_result': '이전 실행의 결과 확인이 필요합니다.'}[state]
        durable_note(slack, 'ide:wait:' + row['ts'] + ':' + state,
                   '아직 새 실행이 시작되지 않았습니다. ' + reason, row['parent'])
    return {'state': state}


def assigned_route(store, route, row, home, panels):
    """Durable Slack-parent -> native conversation binding; never use shared history."""
    binding = route.get('native_binding')
    if binding:
        thread = binding['thread_id']
        thread_source(home, thread, root=Path(binding['cwd']))
        if store.db.execute("SELECT 1 FROM meta WHERE (key LIKE 'ide_thread:%' OR key LIKE 'vscode_thread:%') AND value=? AND key!=?",
                            (thread, 'ide_thread:' + row['parent'])).fetchone():
            raise ValueError('다른 Slack 스레드에 연결된 VS Code 대화입니다.')
        return {**route, 'thread_id': thread, 'cwd': binding['cwd']}
    if route.get('conversation_mode') != 'slack_thread': return route
    generation = route.get('vscode',{}).get('generation') if route.get('vscode',{}).get('enabled') else None
    key = ('vscode_thread:' + generation + ':' if generation else 'ide_thread:') + row['parent']
    create_key = ('vscode_create:' + generation + ':' if generation else 'ide_create:') + row['parent']
    thread = store.get_meta(key)
    if not thread:
        receipt = (store.directory / 'conversations' / (row['parent'] + ('-' + generation if generation else '') + '.json')).resolve()
        receipt.parent.mkdir(parents=True, exist_ok=True)
        if not store.get_meta(create_key):
            # Probe before recording intent. A closed IDE cannot create an uncertain submission.
            panels.probe(ROOT)
            settings = inherited_settings(thread_source(home, route['thread_id']), ROOT)
            if generation:
                settings['model'] = route.get('codex',{}).get('model','gpt-6.1-sol')
                settings['config'] = {**settings.get('config',{}),'model_reasoning_effort':route.get('codex',{}).get('effort','high')}
            with store.db: store.set_meta(create_key, str(receipt))
            try:
                panels.create(ROOT, settings, receipt, route['label'] + ' · ' + row['parent'])
            except (RuntimeError, TimeoutError, OSError) as exc:
                raise ConversationCreationPending('VS Code 대화 생성 응답 미확인: ' + clean(str(exc))) from exc
        if not receipt.exists():
            raise ConversationCreationPending('새 VS Code 대화 생성 접수 미확인: 중복 생성하지 않고 원래 응답 기록을 기다립니다.')
        creation = json.loads(receipt.read_text())
        if creation.get('error'): raise RuntimeError('VS Code 대화 생성이 거부됐습니다: ' + clean(creation['error']))
        thread = creation['thread_id']
        uuid.UUID(thread)
        if thread == route['thread_id'] or store.db.execute(
                "SELECT 1 FROM meta WHERE (key LIKE 'ide_thread:%' OR key LIKE 'vscode_thread:%') AND value=? AND key!=?", (thread, key)).fetchone():
            raise ValueError('다른 Slack 스레드와 같은 VS Code 대화에 연결할 수 없습니다.')
        with store.db: store.set_meta(key, thread)
    return {**route, 'thread_id': thread}


def instruction_identity(store, route, row):
    row['origin'] = store.get_meta('ide_origin:' + row['ts']) or 'slack_participant'
    row['sender_id'] = ('' if row['origin'] in ('authorized_schedule', 'authorized_reference_schedule', 'authorized_comment_watch') else
                        store.get_meta('instruction_sender:' + row['ts']) or route['slack'].get('approver_id', ''))
    return row


def instruction_prompt(store, route, row, result_path, runner='codex', home=None):
    previous = [dict(r) for r in store.db.execute('SELECT ts,text,state FROM messages WHERE parent=? AND ts<? ORDER BY ts DESC LIMIT 6',
                                                 (row['parent'], row['ts']))]
    context = store.get_meta('pipeline_context:' + row['parent'])
    workflow_text = '\n'.join(prior['text'] for prior in previous)
    if context:
        workflow_text += '\n원고 연결\n' + context
    prompt = job_prompt(route, row, result_path, runner, workflow_text=workflow_text)
    recovery = store.get_meta('recovery_context:' + row['ts'])
    if recovery:
        prompt += '\n명시적 복구 지시 및 이전 실행 기록:\n' + recovery
    if context:
        prompt += ('\n호스트가 검증한 이 Slack 스레드의 원고 연결입니다. 지시문에 링크가 없어도 이 페이지에 적용하세요. '
                   '다른 릴스로 확대하거나 기존 제안에 대한 세부 주제 승인을 추정하지 마세요.\n' + context)
    for prior in previous:
        prior['slack_sender_id'] = ('' if store.get_meta('ide_origin:' + prior['ts']) in
                                    ('authorized_schedule', 'authorized_reference_schedule', 'authorized_comment_watch') else
                                    store.get_meta('instruction_sender:' + prior['ts']) or route['slack'].get('approver_id', ''))
    if previous:
        prompt += '\n같은 스레드의 이전 참여자 지시(최신 current_instruction이 우선, 각 발신자를 구분):\n' + json.dumps(list(reversed(previous)), ensure_ascii=False)
    if runner == 'claude' or route.get('conversation_mode') == 'slack_thread':
        prompt += ('\n이 대화는 위 Slack 스레드 전용입니다. 다른 스레드의 대화 이력을 가져오지 마세요. '
                   '작업 시작 시 AGENTS.md와 해당 기능의 지침·계획·현재 파일을 확인하세요. '
                   '원고 작업이면 연결된 원고 페이지의 최신 본문·레퍼런스·확정된 세부 주제를 읽으세요. '
                   '기존 승인을 추정하지 말고 같은 스레드의 명시적 승인만 사용하세요.\n')
        prior_results = [dict(r) for r in store.db.execute(
            "SELECT ts,result FROM messages WHERE parent=? AND ts<? AND result!='' ORDER BY ts DESC LIMIT 3", (row['parent'], row['ts']))]
        if prior_results: prompt += '\n같은 Slack 스레드의 이전 결과:\n' + json.dumps(list(reversed(prior_results)), ensure_ascii=False)
    legacy_chat = store.get_meta('ide_thread:' + row['parent'])
    if runner == 'claude' and legacy_chat and home:
        try:
            prompt += ('\n이 Slack 스레드의 이전 Codex VS Code 대화 기록 파일입니다. 이 대화를 재개하지 말고, '
                       '맥락이 필요하면 Codex 지시서에 이 파일의 마지막 부분을 참고하라고 적으세요: '
                       + str(thread_source(home, legacy_chat)) + '\n')
        except (ValueError, sqlite3.Error):
            pass
    fallback = store.get_meta('claude_fallback:' + row['ts'])
    if runner == 'codex' and fallback:
        prompt += ('\nClaude가 이 지시를 진행하다 사용 한도로 멈췄습니다. 아래 작업 기록 파일의 마지막 부분과 이미 만든 파일·저장 상태를 '
                   '먼저 확인하고, 처음부터 다시 하지 말고 남은 부분만 이어서 완성하세요: ' + fallback + '\n')
    if row['result']:
        prompt += '\n이전 중간 결과에서 승인 없이 남은 작업을 이어서 수행하세요:\n' + row['result']
    handoff = store.get_meta('ide_handoff:' + row['ts'])
    if handoff:
        prompt += ('\n사용자가 기존 대화를 사용하지 말고 새 대화로 이전해 계속 진행하도록 명시적으로 지시했습니다. '
                   '아래는 호스트가 같은 Slack 스레드의 공개 지시·보고와 실행 자료를 연결한 인계 기록입니다. '
                   '이전 대화를 재개하지 말고 연결된 원고의 최신 저장 상태를 먼저 확인한 뒤 남은 작업만 수행하세요. '
                   '기존 세부 주제 승인은 같은 스레드의 실제 본인 메시지로 확인하고 반복 질문하지 마세요.\n' + handoff)
    return prompt


CLAUDE_COOLDOWN = 1800
CLAUDE_MAX_CONTINUATIONS = 5


def claude_retry_at(reason, now=None):
    """Retry Claude at its stated reset ('resets 11:30am') when that comes before the cooldown ends."""
    import datetime, re
    now = time.time() if now is None else now
    until = now + CLAUDE_COOLDOWN
    m = re.search(r'resets (\d{1,2})(?::(\d{2}))?\s*([ap]m)', reason or '', re.I)
    if m:
        hour = int(m[1]) % 12 + (12 if m[3].lower() == 'pm' else 0)
        reset = datetime.datetime.fromtimestamp(now).replace(hour=hour, minute=int(m[2] or 0), second=0, microsecond=0)
        if reset.timestamp() <= now: reset += datetime.timedelta(days=1)
        until = min(until, reset.timestamp() + 60)
    return until


def claude_enabled(store, route):
    """Claude routes fall back to the existing Codex path while Claude is unavailable."""
    if route.get('orchestrator') != 'claude': return False
    try: until = json.loads((store.directory.parent / 'claude-unavailable.json').read_text()).get('until', 0)
    except (OSError, ValueError): until = 0
    return time.time() >= until


def start_claude(store, slack, route, row, home):
    instruction_identity(store, route, row)
    if store.db.execute("SELECT 1 FROM messages WHERE state IN ('ide_result_missing','ide_stalled') AND parent=?",
                        (row['parent'],)).fetchone():
        return wait_report(slack, route, row, 'blocked_previous_result')
    result_path = (store.directory / 'results' / (row['ts'] + '-' + str(uuid.uuid4()) + '.json')).resolve()
    result_path.parent.mkdir(parents=True, exist_ok=True)
    old = store.get_meta('ide_job:' + row['ts'])
    carried = {k: v for k, v in (json.loads(old) if old else {}).items()
               if k in ('continuation_digest', 'no_progress_count', 'continuations') and (json.loads(old).get('runner') == 'claude')}
    prompt = instruction_prompt(store, route, row, result_path, 'claude', home)
    siblings = [r['text'] for r in store.db.execute(
        "SELECT text FROM messages WHERE parent=? AND ts!=? AND state IN ('ide_dispatching','ide_running') ORDER BY ts", (row['parent'], row['ts']))]
    if siblings:
        prompt += ('\n같은 스레드의 아래 지시가 다른 작업으로 지금 동시에 진행 중입니다. 그 작업과 겹치는 일은 하지 말고 이 지시에 집중하세요. '
                   '같은 노션 페이지·파일을 저장해야 하면 저장 직전에 최신 내용을 다시 읽고 다른 작업이 쓴 내용을 덮어쓰지 마세요. '
                   '그 작업 결과가 꼭 필요하면 기다리지 말고 지금 확인 가능한 저장 상태로 진행하고 남은 일에 적으세요. '
                   '그 작업의 중간 산출물·미저장 상태를 끊김이나 실패로 보고하지 말고 "다른 작업에서 진행 중"이라고 쓰세요. '
                   '그 작업이 맡은 일을 다시 하겠다고 승인을 묻지 마세요.\n'
                   + json.dumps(siblings, ensure_ascii=False))
    # Record intent before spawning: a crash in between is reported, never replayed.
    with store.db: store.set_meta('ide_job:' + row['ts'], json.dumps({'runner': 'claude', 'pid': 0, **carried}))
    store.change(row['ts'], state='ide_dispatching')
    # A parallel job of the same thread branches the conversation and gets its own Codex session.
    manifest = claude_runner.start(store, route, row, prompt, route, result_path,
                                   '' if siblings else store.get_meta('codex_session:' + row['parent']) or '', fork=bool(siblings))
    manifest['forked'] = bool(siblings)
    manifest.update(carried)
    with store.db: store.set_meta('ide_job:' + row['ts'], json.dumps(manifest))
    store.change(row['ts'], state='ide_running')
    return {'state': 'started', 'runner': 'claude', 'session_id': manifest['session_id']}


def claude_advance(store, slack, route, row, manifest):
    key = row['ts'] + ':' + manifest.get('turn_id', '')
    save = lambda: store.set_meta('ide_job:' + row['ts'], json.dumps(manifest))
    if row['state'] == 'ide_dispatching':
        slack.post('claude:uncertain:' + row['ts'], '⛔ 작업 시작 여부를 확인하지 못했습니다. 중복 실행을 막기 위해 자동으로 다시 시작하지 않았습니다.\n같은 스레드에 다시 지시해 주세요.', row['parent'])
        store.change(row['ts'], state='claude_failed')
        return {'state': 'uncertain_submission', 'instruction': row['ts']}
    control = store.db.execute("SELECT ts FROM messages WHERE parent=? AND state='control' AND acked=1 AND CAST(ts AS REAL)>CAST(? AS REAL) ORDER BY ts LIMIT 1", (row['parent'], row['ts'])).fetchone()
    limit = route.get('claude', {}).get('max_seconds', 10800)
    # A job that already exited is judged by its result, even if the bridge only sees it late.
    overtime = (time.time() - manifest.get('started_at', time.time()) > limit) and claude_runner.alive(manifest['pid'])
    if control or overtime:
        claude_runner.stop(manifest)
        if control: store.change(control['ts'], state='reported')
        slack.post('claude:stop:' + key, ('⏹ 중지했습니다.' if control else '⏹ 실행 시간이 ' + str(limit // 3600) + '시간을 넘어 중지했습니다.')
                   + ' 이미 바뀐 파일은 남아 있을 수 있습니다.', row['parent'])
        store.change(row['ts'], state='cancelled' if control else 'claude_failed')
        return {'state': 'cancelled' if control else 'claude_timeout'}
    for line in claude_runner.progress(manifest):
        slack.post('claude:progress:' + key + ':' + str(line['round']),
                   '🔧 Codex ' + str(line['round']) + '차 · ' + clean(line['title']), row['parent'])
        manifest['posted_progress'] = manifest.get('posted_progress', 0) + 1
        with store.db: save()
    if claude_runner.alive(manifest['pid']): return {'state': 'ide_running', 'runner': 'claude'}
    manifest.update(claude_runner.usage(manifest), finished=True)
    leftover = claude_runner.stop_codex(manifest)
    if leftover:
        manifest['codex_stopped'] = leftover
        slack.post('claude:leftover:' + key, '⚠️ 끝나지 않은 Codex 작업 ' + str(leftover) + '개를 정리했습니다. 그 작업 결과는 보고에 포함되지 않았습니다.', row['parent'])
    session = claude_runner.codex_session(manifest)
    with store.db:
        save()
        if session and not manifest.get('forked'): store.set_meta('codex_session:' + row['parent'], session)
    path, reason, result = Path(manifest['result_file']), '', None
    try: result = claude_runner.validate(json.loads(path.read_text()))
    except FileNotFoundError: reason = claude_runner.failure_reason(manifest)
    except (ValueError, json.JSONDecodeError) as exc: reason = str(exc)
    if result is None:
        early = claude_runner.quick_failure(manifest)
        if not path.exists() and (early or claude_runner.limit_failure(reason)):
            # Claude itself is unavailable: let the existing Codex route take this instruction.
            (store.directory.parent / 'claude-unavailable.json').write_text(json.dumps(
                {'until': claude_retry_at(reason), 'reason': clean(reason)}, ensure_ascii=False) + '\n')
            log = '' if early else claude_runner.transcript(manifest)
            if log:
                with store.db: store.set_meta('claude_fallback:' + row['ts'], log)
            slack.post('claude:unavailable:' + key, '⚠️ Claude를 지금 쓸 수 없어 이 지시는 Codex가 '
                       + ('이어서 처리합니다.' if log else '직접 처리합니다.')
                       + ('\n사유: ' + clean(reason) if reason else ''), row['parent'])
            store.change(row['ts'], state='queued')
            return {'state': 'claude_unavailable'}
        slack.post('claude:failed:' + key, '⛔ 작업이 결과 기록 없이 끝났습니다.' + ('\n사유: ' + clean(reason) if reason else '')
                   + '\n자동으로 다시 실행하지 않았습니다. 같은 스레드에 다시 지시하면 이어서 진행합니다.', row['parent'])
        store.change(row['ts'], state='claude_failed')
        return {'state': 'claude_failed'}
    send_public(slack, row, 'final_answer', claude_runner.render(result), 'claude:final:' + key)
    stored = json.dumps(claude_runner.legacy(result), ensure_ascii=False)
    if result['state'] == 'continue':
        digest = hashlib.sha256(stored.encode()).hexdigest()
        repeat = manifest.get('no_progress_count', 0) + 1 if digest == manifest.get('continuation_digest') else 0
        manifest.update(continuation_digest=digest, no_progress_count=repeat,
                        continuations=manifest.get('continuations', 0) + 1)
        with store.db: save()
        if repeat >= 2 or manifest['continuations'] > CLAUDE_MAX_CONTINUATIONS:
            slack.post('claude:stalled:' + key, '⏸ 이어서 실행해도 진전이 없어 멈췄습니다. 남은 일은 위 보고에 있습니다.', row['parent'])
            store.change(row['ts'], state='claude_stalled', result=stored)
            return {'state': 'stalled'}
        store.change(row['ts'], state='queued', result=stored)
        return {'state': 'continuing', 'runner': 'claude'}
    store.change(row['ts'], state='reported', result=stored)
    return {'state': 'reported', 'outcome': result['state'], 'runner': 'claude'}


QUEUE_ORDER = "CAST(parent AS REAL), CAST(ts AS REAL)"


def eligible_queue(store, route):
    """Restrict new starts without changing queued or running instruction records."""
    rows = store.db.execute("SELECT * FROM messages WHERE state='queued' AND acked=1 ORDER BY " + QUEUE_ORDER).fetchall()
    parents = route.get('start_thread_allowlist')
    held = route.get('held_threads', {})
    return [r for r in rows if r['parent'] not in held and (parents is None or r['parent'] in parents)]


def advance_threads(store, slack, route, ipc, home, allow_start, panels, claude_slots):
    """Claude routes: every instruction starts right away in its own session, up to claude_slots new starts."""
    per_thread, seen_legacy = max(1, int(route.get('claude', {}).get('per_thread', 3))), set()
    running = [r['ts'] for r in store.db.execute("SELECT ts FROM messages WHERE state IN ('ide_dispatching','ide_running') ORDER BY ts")]
    blocked = {r['parent'] for r in store.db.execute("SELECT parent FROM messages WHERE state IN ('ide_result_missing','ide_stalled')")}
    active = {}
    for r in store.db.execute("SELECT s.parent,m.value FROM messages s JOIN meta m ON m.key='ide_job:'||s.ts "
                              "WHERE s.state IN ('ide_dispatching','ide_running')"):
        active.setdefault(r['parent'], []).append(json.loads(r['value']).get('runner'))
    updates = [_advance(store, slack, route, ipc, home, False, panels, ts, False) for ts in running]
    started, waits = 0, []
    for row in eligible_queue(store, route):
        old = store.get_meta('ide_job:' + row['ts'])
        legacy = bool(old) and json.loads(old).get('runner') != 'claude'
        # New instructions start at once, even beside a running job of the same thread (a forked session);
        # only Codex VS Code jobs and blocked threads keep one-at-a-time order.
        here = active.get(row['parent'], [])
        if row['parent'] in blocked or (legacy and here) or any(r != 'claude' for r in here) or len(here) >= per_thread: continue
        if legacy and row['parent'] in seen_legacy: continue
        if legacy: seen_legacy.add(row['parent'])
        # An accepted Codex continuation keeps the one-at-a-time VS Code path.
        result = _advance(store, slack, route, ipc, home, allow_start and not running and not legacy_started(updates),
                          panels, row['ts'], (started < claude_slots) and not legacy)
        if result['state'] == 'started':
            if result.get('runner') == 'claude': started += 1
            else: allow_start = False
            active.setdefault(row['parent'], []).append(result.get('runner') or 'codex')
            updates.append(result)
        else: waits.append(result)
    result = next((u for u in updates if u.get('state') == 'started'), None) or (updates or waits or [{'state': 'idle'}])[-1]
    return {**result, 'claude_started': started, **({'running_updates': updates} if len(updates) > 1 else {})}


def legacy_started(updates):
    return any(u.get('state') == 'started' and u.get('runner') != 'claude' for u in updates)


def advance_fifo_threads(store, slack, route, ipc, home, panels, claude_slots, native_slots=None):
    """Start older Slack threads first; one writer per thread, independent native tabs."""
    running = list(store.db.execute("SELECT ts FROM messages WHERE state IN ('ide_dispatching','ide_running') ORDER BY CAST(parent AS REAL), CAST(ts AS REAL)"))
    updates = [_advance(store, slack, route, ipc, home, False, panels, r['ts'], False) for r in running]
    active = set(r[0] for r in store.db.execute("SELECT parent FROM messages WHERE state IN ('ide_dispatching','ide_running')"))
    blocked = set(r[0] for r in store.db.execute("SELECT parent FROM messages WHERE state IN ('ide_result_missing','ide_stalled')"))
    native_count = sum(json.loads(r[0]).get('runner') != 'claude' for r in store.db.execute(
        "SELECT m.value FROM meta m JOIN messages s ON m.key='ide_job:'||s.ts WHERE s.state IN ('ide_dispatching','ide_running')"))
    native_limit = execution_capacity.limit(route, 'native_parallel', 2)
    started, waits, seen = 0, [], set()
    native_started = headless_started = 0
    for row in eligible_queue(store, route):
        parent = row['parent']
        if parent in active or parent in blocked or parent in seen: continue
        seen.add(parent)
        old = json.loads(store.get_meta('ide_job:' + row['ts']) or '{}')
        candidate = pending_route(route, row) if not old else route
        claude = claude_enabled(store, candidate) and (not old or old.get('runner') == 'claude')
        available = started < claude_slots if claude else (native_count < native_limit and (native_slots is None or native_started < native_slots))
        if not available: continue
        try:
            result = _advance(store, slack, route, ipc, home, True, panels, row['ts'], claude)
        except ConversationCreationPending as exc:
            waits.append({'state': 'waiting_for_conversation_receipt', 'instruction': row['ts'],
                          'parent': parent, 'reason': clean(str(exc))[:500]})
            continue
        if result['state'] == 'started':
            active.add(parent)
            if result.get('runner') == 'claude': started += 1
            else:
                native_count += 1
                native_started += 1
                headless_started += result.get("headless_started", 0)
            updates.append(result)
        else:
            waits.append(result)
            # Visit older threads first, but an unloaded chat must not hold up
            # independent threads when the user has removed execution limits.
            if result['state'].startswith('waiting_') and native_limit != float('inf'): break
    result = next((u for u in updates if u.get('state') == 'started'), None) or (updates or waits or [{'state':'idle'}])[-1]
    return {**result, 'claude_started': started, 'native_started':native_started, 'headless_started':headless_started,
            **({'running_updates':updates} if len(updates)>1 else {}),
            **({'thread_waits': waits} if waits else {})}


def read_native_result(result_path):
    result = json.loads(result_path.read_text())
    required = {'state', 'summary', 'verification', 'question'}
    if (not isinstance(result, dict) or not required.issubset(result)
            or result['state'] not in ('done', 'continue', 'needs_input')
            or any(not isinstance(result[k], str) for k in required)
            or not result['summary'].strip() or not result['verification'].strip()
            or (result['state'] == 'needs_input' and not result['question'].strip())):
        raise ValueError('담당 대화의 결과 기록 형식을 확인해야 합니다.')
    # Preserve the original result artifact, including optional evidence.
    # Only validated control/report fields influence execution or reporting.
    return {key: result[key] for key in required}


def finish_native_result(store, slack, row, manifest, result):
    terminal = manifest.get('native_terminal', '')
    if result['state'] == 'continue':
        if terminal in ('turn_aborted', 'turn_superseded'):
            send_public(slack, row, 'commentary', result['summary'] + '\n담당 실행이 중단됐습니다. 남은 작업은 보존했으며 자동 재실행하지 않습니다.',
                        'ide:interrupted-checkpoint:' + row['ts'] + ':' + manifest['turn_id'])
            store.change(row['ts'], state='ide_interrupted', result=json.dumps(result, ensure_ascii=False))
            return {'state': 'interrupted', 'instruction': row['ts']}
        send_public(slack, row, 'commentary', manifest.get('final_text') or result['summary'],
                    'ide:continue:' + row['ts'] + ':' + manifest['turn_id'])
        previous = manifest.get('continuation_digest')
        digest = hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()
        count = manifest.get('no_progress_count', 0) + 1 if digest == previous else 0
        if count >= 3:
            slack.post('ide:stalled:' + row['ts'], '같은 미완료 결과가 반복돼 실행을 멈췄습니다. 완료로 표시하지 않았습니다.\n' + clean(result['summary']), row['parent'])
            store.change(row['ts'], state='ide_stalled')
            return {'state': 'stalled'}
        manifest.update(continuation_digest=digest, no_progress_count=count)
        with store.db: store.set_meta('ide_job:' + row['ts'], json.dumps(manifest))
        store.change(row['ts'], state='queued', result=json.dumps(result, ensure_ascii=False))
        return {'state': 'continuing'}
    text = manifest.get('final_text') or (result['summary'] + '\n\n검증: ' + result['verification'])
    if result['question'] and result['question'] not in text: text += '\n\n질문: ' + result['question']
    send_public(slack, row, 'final_answer', text, 'ide:final:' + row['ts'] + ':' + manifest['turn_id'])
    store.change(row['ts'], state='reported', result=json.dumps(result, ensure_ascii=False))
    cleanup = desktop_app_control.finish_instruction(row['ts']) if result['state'] == 'done' else {'state':'preserved'}
    return {'state': 'reported', 'outcome': result['state'], 'desktop_cleanup':cleanup}


def recover_late_native_results(store, slack):
    """Publish a terminal turn's late result without launching another turn."""
    rows = store.db.execute("SELECT s.*,m.value AS manifest FROM messages s JOIN meta m "
                            "ON m.key='ide_job:'||s.ts WHERE s.state='ide_result_missing'").fetchall()
    for row in rows:
        manifest = json.loads(row['manifest'])
        if not (manifest.get('finished') and manifest.get('turn_id') and manifest.get('result_file')):
            continue
        path = Path(manifest['result_file'])
        if path.parent != (store.directory / 'results').resolve() or path.is_symlink():
            continue
        try:
            result = read_native_result(path)
        except (OSError, ValueError):
            continue
        if result['state'] == 'continue' and store.db.execute(
                "SELECT 1 FROM messages WHERE parent=? AND ts>? AND text='중지' "
                "AND acked=1 AND state IN ('control','reported') LIMIT 1", (row['parent'], row['ts'])).fetchone():
            send_public(slack, row, 'commentary', result['summary'] + '\n이후 접수한 중지 지시에 따라 종료합니다.',
                        'ide:late-stop:' + row['ts'] + ':' + manifest['turn_id'])
            store.change(row['ts'], state='cancelled', result=json.dumps(result, ensure_ascii=False))
            continue
        finish_native_result(store, slack, row, manifest, result)


def advance(store, slack, route, ipc, home, allow_start=True, panels=None, allow_claude=None, claude_slots=None, headless_slots=1, native_slots=None):
    recover_late_native_results(store, slack)
    if route.get('label')=='영상편집' and route.get('video_execution',{}).get('mode')=='cloud_ffmpeg':
        import video_cloud_pipeline
        legacy=[];legacy_parents=set();updates=[]
        for raw in store.db.execute("SELECT ts,parent FROM messages WHERE state IN ('ide_dispatching','ide_running') ORDER BY ts"):
            manifest=json.loads(store.get_meta('ide_job:'+raw['ts']) or '{}')
            if manifest.get('runner')!='video_cloud':
                legacy.append(raw['ts']);legacy_parents.add(raw['parent'])
        if legacy:
            updates=[_advance(store,slack,route,ipc,home,False,panels,ts,False) for ts in legacy]
            if not allow_start or not any(r['parent'] not in legacy_parents for r in eligible_queue(store,route)):
                return {'state':'existing_owner_observed','updates':updates,'headless_started':0}
        if not allow_start:return {'state':'idle','headless_started':0}
        result=video_cloud_pipeline.advance_host(store,slack,route,sys.modules[__name__])
        if updates:result['legacy_updates']=updates
        return result
    if route.get('execution_target') == 'pc' or route.get('slack', {}).get('channel_id') == pc_route.pc_dispatch.CHANNEL:
        return observe_external_channel(store, slack, route, ipc, home, panels)
    if route.get('orchestrator') == 'codex_headless':
        return headless_codex.advance(store, slack, route, ipc, home, headless_slots, sys.modules[__name__])
    allow_claude = allow_start if allow_claude is None else allow_claude
    if route.get('scheduling') == 'thread_fifo' and route.get('conversation_mode') == 'slack_thread':
        return advance_fifo_threads(store, slack, route, ipc, home, panels or IdePanels(),
                                    (claude_slots if claude_slots is not None else execution_capacity.limit(route.get('claude', {}), default=6)), native_slots)
    if claude_slots is not None and claude_enabled(store, route):
        return advance_threads(store, slack, route, ipc, home, allow_start,
                               panels or (IdePanels() if route.get('conversation_mode') == 'slack_thread' else None), claude_slots)
    if route.get('conversation_mode') != 'slack_thread':
        return _advance(store, slack, route, ipc, home, allow_start, panels, allow_claude=allow_claude)
    panels = panels or IdePanels()
    running = list(store.db.execute("SELECT ts FROM messages WHERE state IN ('ide_dispatching','ide_running') ORDER BY ts"))
    updates = [_advance(store, slack, route, ipc, home, False, panels, row['ts'], False) for row in running]
    pending = eligible_queue(store, route)
    queued = pending[0] if pending else None
    if queued:
        still_running = store.db.execute("SELECT 1 FROM messages WHERE state IN ('ide_dispatching','ide_running')").fetchone()
        # A separate tab is created even while project execution is serialized.
        result = _advance(store, slack, route, ipc, home, allow_start and not still_running, panels, queued['ts'],
                          allow_claude and not still_running)
        if updates: result['running_updates'] = updates
        return result
    if updates: return {**updates[-1], **({'running_updates': updates} if len(updates) > 1 else {})}
    return {'state': 'idle'}


def _advance(store, slack, route, ipc, home, allow_start=True, panels=None, instruction_ts=None, allow_claude=None):
    allow_claude = allow_start if allow_claude is None else allow_claude
    row = (store.db.execute("SELECT * FROM messages WHERE ts=? AND state IN ('ide_dispatching','ide_running')", (instruction_ts,)).fetchone()
           if instruction_ts else store.db.execute("SELECT * FROM messages WHERE state IN ('ide_dispatching','ide_running') ORDER BY ts LIMIT 1").fetchone())
    if row:
        row = dict(row)
        manifest = json.loads(store.get_meta('ide_job:' + row['ts']))
        if manifest.get('runner') == 'claude':
            return claude_advance(store, slack, route, row, manifest)
        if manifest.get('runner') == 'codex_headless':
            return headless_codex.advance(store,slack,{**route,'orchestrator':'codex_headless'},ipc,home,0,sys.modules[__name__],instruction_ts=row['ts'])
        # Existing running jobs keep their accepted native target through migration.
        route = {**route, 'thread_id': manifest['thread_id'],
                 'cwd': manifest.get('cwd', str(ROOT)),
                 'conversation_mode': (manifest.get('conversation_mode') or route.get('conversation_mode'))
                 if manifest['thread_id'] != route['thread_id'] else None}
        path = thread_source(home, route['thread_id'], root=Path(route['cwd']))
        control = store.db.execute("SELECT ts FROM messages WHERE parent=? AND state='control' AND acked=1 AND CAST(ts AS REAL)>CAST(? AS REAL) ORDER BY ts LIMIT 1", (row['parent'], row['ts'])).fetchone()
        if row['state'] == 'ide_dispatching':
            digest = manifest.get('prompt_sha256')
            if not digest:
                # Older attempts have no hash. Rebuild their original prompt with the
                # unique result path. A changed guide or history yields no match.
                instruction_identity(store, route, row)
                prompt = instruction_prompt(store, route, row, Path(manifest['result_file']))
                digest = hashlib.sha256(prompt.encode()).hexdigest()
            turn = dispatched_turn(path, manifest['offset'], digest)
            if not turn:
                slack.post('ide:uncertain:' + row['ts'], 'VS Code로 전달한 지시의 접수 응답이 미확인입니다. 중복 개발을 막기 위해 다시 입력하지 않았습니다. 담당 대화에서 해당 지시의 실행 여부를 확인해야 합니다.', row['parent'])
                return {'state': 'uncertain_submission', 'instruction': row['ts']}
            manifest['turn_id'] = turn
            with store.db:
                store.set_meta('ide_job:' + row['ts'], json.dumps(manifest))
                store.db.execute("UPDATE messages SET state='ide_running' WHERE ts=?", (row['ts'],))
        if control:
            owner = ipc.owner(route['thread_id'])
            if not owner: return {'state': 'waiting_to_stop_ide'}
            ipc.interrupt(route['thread_id'], manifest['turn_id'], owner)
            store.change(row['ts'], state='cancelled')
            store.change(control['ts'], state='reported')
            return {'state': 'cancelled'}
        report_start(slack, route, row, manifest)
        end, active, updates, finished = new_public(path, manifest['offset'], manifest['turn_id'], manifest.get('active_turn', ''))
        # One historical repair pass: old readers advanced their cursor past aborts.
        terminal = manifest.get('native_terminal', '')
        if (finished or manifest.get('termination_check_version') != 2
                or (end != manifest['offset'] and active and active != manifest['turn_id'])):
            terminal = native_termination(path, manifest['turn_id'])
            manifest.update(termination_checked=True, termination_check_version=2, native_terminal=terminal)
        finished = finished or bool(terminal)
        # Advance only after durable outbox delivery. A send failure replays reports, not development.
        for update in updates:
            if update['phase'] == 'final_answer':
                manifest['final_text'] = update['text']
                continue
            digest = hashlib.sha256((update['phase'] + update['text']).encode()).hexdigest()
            key = 'ide:report:' + row['ts'] + ':' + manifest['turn_id'] + ':' + digest
            send_public(slack, row, update['phase'], update['text'], key)
        finished = finished or manifest.get('finished', False)
        manifest.update(offset=end, active_turn=active, finished=finished)
        with store.db: store.set_meta('ide_job:' + row['ts'], json.dumps(manifest))
        if not finished: return {'state': 'ide_running'}
        result_path = Path(manifest['result_file'])
        if not result_path.exists():
            if terminal in ('turn_aborted', 'turn_superseded'):
                reason = ('담당 VS Code 실행이 새 실행으로 대체되고 그 실행도 종료된 것을 확인했습니다. '
                          if terminal == 'turn_superseded' else '담당 VS Code 실행이 중단된 기록을 확인했습니다. ')
                slack.post('ide:interrupted:' + row['ts'],
                    reason + '실행 중 표시를 해제했습니다. '
                    '일부 변경 여부를 확인해야 하므로 이 지시를 자동 재실행하거나 완료로 표시하지 않습니다. 다른 새 지시는 접수·진행합니다.', row['parent'])
                store.change(row['ts'], state='ide_interrupted')
                return {'state': 'interrupted', 'instruction': row['ts']}
            slack.post('ide:missing:' + row['ts'], '담당 VS Code 실행은 종료됐지만 검증 결과 기록이 없습니다. 완료로 표시하지 않았습니다. 담당 대화에서 실행 결과 확인이 필요합니다.', row['parent'])
            store.change(row['ts'], state='ide_result_missing')
            return {'state': 'result_missing'}
        return finish_native_result(store, slack, row, manifest, read_native_result(result_path))
    pending = eligible_queue(store, route)
    queued = next((r for r in pending if r['ts'] == instruction_ts), None) if instruction_ts else (pending[0] if pending else None)
    if not queued: return {'state': 'idle'}
    row = dict(queued)
    old = store.get_meta('ide_job:' + row['ts'])
    if old and json.loads(old).get('runner') == 'codex_headless':
        return headless_codex.advance(store,slack,{**route,'orchestrator':'codex_headless'},ipc,home,1 if allow_start else 0,sys.modules[__name__],instruction_ts=row['ts'])
    if not old:
        route = pending_route(route, row)
    elif json.loads(old).get('runner') != 'claude':
        accepted = json.loads(old)
        route = {**route, 'orchestrator': 'codex', 'native_binding': {
            'thread_id': accepted['thread_id'], 'cwd': accepted.get('cwd', str(ROOT))}}
    # A Codex continuation keeps its accepted Codex chat; everything else goes to Claude.
    if claude_enabled(store, route) and (not old or json.loads(old).get('runner') == 'claude'):
        if not allow_claude: return wait_report(slack, route, row, 'waiting_for_project_turn')
        return start_claude(store, slack, route, row, home)
    if route.get('vscode',{}).get('resource_gate'):
        reason = headless_codex.admission(route.get('codex',{}))
        if reason: return {'state':'waiting_for_resources','reason':reason}
    if ipc is None: return wait_report(slack, route, row, 'waiting_for_vscode')
    route = assigned_route(store, route, row, home, panels)
    if not allow_start: return wait_report(slack, route, row, 'waiting_for_project_turn')
    path = thread_source(home, route['thread_id'], root=Path(route.get('cwd', str(ROOT))))
    instruction_identity(store, route, row)
    if store.db.execute("SELECT 1 FROM messages WHERE state IN ('ide_result_missing','ide_stalled')"
                        + (" AND parent=?" if route.get('conversation_mode') == 'slack_thread' else ''),
                        (row['parent'],) if route.get('conversation_mode') == 'slack_thread' else ()).fetchone():
        return wait_report(slack, route, row, 'blocked_previous_result')
    if thread_busy(path): return wait_report(slack, route, row, 'waiting_for_ide_turn')
    try:
        owner = ipc.owner(route['thread_id'])
    except TimeoutError:
        # An unloaded tab can leave discovery unanswered. Opening that same
        # mapped conversation is safe; never retry a turn submission here.
        owner = None
    if not owner:
        (panels or IdePanels()).open(Path(route.get('cwd', str(ROOT))), route['thread_id'], title=route['label'] + ' · ' + row['parent'])
        owner = ipc.owner(route['thread_id'])
    if not owner: return wait_report(slack, route, row, 'waiting_for_open_chat')
    result_path = (store.directory / 'results' / (row['ts'] + '-' + str(uuid.uuid4()) + '.json')).resolve()
    result_path.parent.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(old) if old else {}
    if manifest.get('runner') == 'claude': manifest = {}
    client_message_id = 'slack-ide-' + route['slack']['channel_id'] + '-' + row['ts'] + '-' + str(uuid.uuid4())
    manifest.pop('final_text', None)
    # A continuation is a new native turn; its predecessor's terminal receipt
    # must not make the newly accepted turn look finished before it runs.
    manifest.pop('native_terminal', None)
    if route.get('vscode',{}).get('enabled'):
        manifest['coordinator_generation'] = route['vscode']['generation']
    manifest.pop('termination_checked', None)
    manifest.update(offset=path.stat().st_size, active_turn='', finished=False, result_file=str(result_path),
                    client_message_id=client_message_id, thread_id=route['thread_id'],
                    conversation_mode=route.get('conversation_mode'), cwd=route.get('cwd', str(ROOT)))
    prompt = instruction_prompt(store, route, row, result_path)
    manifest.pop('turn_id', None)
    manifest['prompt_sha256'] = hashlib.sha256(prompt.encode()).hexdigest()
    with store.db:
        store.set_meta('ide_job:' + row['ts'], json.dumps(manifest))
        store.db.execute("UPDATE messages SET state='ide_dispatching' WHERE ts=?", (row['ts'],))
    turn = ipc.start(route['thread_id'], prompt, client_message_id, owner)
    manifest['turn_id'] = turn
    with store.db:
        store.set_meta('ide_job:' + row['ts'], json.dumps(manifest))
        store.db.execute("UPDATE messages SET state='ide_running' WHERE ts=?", (row['ts'],))
    report_start(slack, route, row, manifest)
    return {'state': 'started', 'thread_id': route['thread_id'], 'turn_id': turn}


def observe_external_channel(store, slack, route, ipc, home, panels=None):
    """Finish observation of accepted legacy jobs; never intake or start new PC work."""
    for raw in store.db.execute("SELECT ts FROM messages WHERE state IN ('ide_dispatching','ide_running') ORDER BY ts").fetchall():
        _advance(store, slack, route, ipc, home, False, panels, raw['ts'], False)
    return {'state': 'channel_owned_by_pc', 'device': 'pc', 'started': False}


def tick(cfg, directory=STATE, ipc_factory=IdeIPC, slack_factory=Slack):
    directory.mkdir(parents=True, exist_ok=True)
    results = []
    wait_routes = []
    ipc = None
    try:
        if cfg.get('enabled'):
            try: ipc = ipc_factory(cfg['ipc_socket'])
            except (FileNotFoundError, ConnectionError, OSError): pass
        targets = {route['thread_id'] for route in cfg['routes']
                   if channel_ownership.may_receive(route['slack']['channel_id'])}
        claude_running = 0
        all_running = 0
        headless_running = 0
        native_running = 0
        if cfg.get('enabled'):
            for route in cfg['routes']:
                database = directory / route['slack']['channel_id'] / 'inbox.sqlite3'
                if database.exists():
                    with sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True) as db:
                        if channel_ownership.may_receive(route['slack']['channel_id']):
                            targets.update(r[0] for r in db.execute("SELECT value FROM meta WHERE key LIKE 'ide_thread:%'"))
                        headless_running += sum(json.loads(r[0]).get('runner') == 'codex_headless' for r in db.execute(
                            "SELECT m.value FROM meta m JOIN messages s ON m.key='ide_job:'||s.ts WHERE s.state IN ('ide_dispatching','ide_running')"))
                        if cfg.get('vscode',{}).get('enabled'):
                            native_running += sum(json.loads(r[0]).get('coordinator_generation') == cfg['vscode']['generation'] and json.loads(r[0]).get('runner') not in ('claude','codex_headless') for r in db.execute(
                                "SELECT m.value FROM meta m JOIN messages s ON m.key='ide_job:'||s.ts WHERE s.state IN ('ide_dispatching','ide_running')"))
                        all_running += db.execute("SELECT count(*) FROM messages WHERE state IN ('ide_dispatching','ide_running')").fetchone()[0]
                        # Claude jobs run per Slack thread, up to claude.parallel at once in total.
                        claude_running += sum(json.loads(r[0]).get('runner') == 'claude' for r in db.execute(
                            "SELECT m.value FROM meta m JOIN messages s ON m.key='ide_job:'||s.ts "
                            "WHERE s.state IN ('ide_dispatching','ide_running')"))
        needs_native = any(channel_ownership.may_receive(r['slack']['channel_id'])
                           and r.get('execution_target') != 'pc' and r.get('orchestrator') != 'codex_headless' for r in cfg['routes'])
        codex_busy = cfg.get('enabled') and needs_native and not cfg.get('vscode',{}).get('enabled') and any(thread_busy(thread_source(cfg['codex_home'], thread)) for thread in targets)
        parallel = execution_capacity.limit(cfg.get('claude', {}), default=6)
        project_busy = codex_busy or claude_running > 0
        for route in sorted(cfg['routes'], key=lambda r: -int(r.get('priority', 0))):
            state = directory / route['slack']['channel_id']
            store = Store(state); slack = slack_factory(route['slack'], state / 'outbox.sqlite3')
            try:
                if not cfg.get('enabled'):
                    results.append({'channel': route['label'], 'state': 'disabled'}); continue
                if not channel_ownership.may_receive(route['slack']['channel_id']):
                    legacy_route = {**route, 'vscode': cfg.get('vscode', {}),
                                    'codex': cfg.get('codex', {}), 'claude': cfg.get('claude', {}),
                                    'browsing': cfg.get('browsing', {})}
                    result = observe_external_channel(store, slack, legacy_route, ipc, cfg['codex_home'])
                    results.append({'channel': route['label'], **result})
                    continue
                if store.get_meta('start') is None:
                    with store.db:
                        store.set_meta('start', cfg['cutover_at']); store.set_meta('cursor', cfg['cutover_at'])
                if route.get('paused'):
                    results.append({'channel': route['label'], **headless_codex.pause(
                        store, route.get('pause_reason', '사용자 요청으로 일시 중단'))})
                    continue
                seed_pipeline_threads(store, route)
                now = time.time()
                last = float(store.get_meta('last_poll') or 0)
                last_quick = max(last, float(store.get_meta('last_quick_poll') or 0))
                poll_error = ''
                retry_at = float(store.get_meta('poll_retry_at') or store.get_meta('reference_poll_retry_at') or 0)
                # Full sweep of every known thread stays at 60s (conversations.replies
                # quota); between sweeps, quick polls read history plus recently active
                # threads. launchd ticks every 10s, so allow 2s of timing slack.
                # A throttled full sweep can take minutes; alternate so new
                # instructions are still picked up by quick polls meanwhile.
                full = now - last >= 58
                interval = float(cfg.get('poll_seconds', 60))
                quick = interval < 58 and now - last_quick >= max(1, interval - 2)
                if full and quick:
                    full = store.get_meta('last_poll_kind') == 'quick'
                    quick = not full
                if now < retry_at:
                    poll_error = store.get_meta('poll_error') or store.get_meta('reference_poll_error') or 'Slack 조회 재시도 대기'
                elif full or quick:
                    with store.db: store.set_meta('last_poll_kind', 'full' if full else 'quick')
                    try:
                        poll(store, slack, route['slack'].get('bot_user_id', ''), label=route['label'], event_prefix='ide',
                             sender_policy=route.get('instruction_senders', 'owner'), members_since=route.get('members_since'),
                             recent_since=now - float(cfg.get('quick_poll_thread_days', 2)) * 86400 if quick else None)
                    except RuntimeError as exc:
                        reason = str(exc)
                        retry = reason.removeprefix('Slack 호출 제한. Retry-After=')
                        if retry == reason or not retry.isdigit():
                            raise
                        # Read throttling must not starve already-authorized daily
                        # work or its reports. Preserve cursors and expose the error.
                        poll_error = reason
                        with store.db:
                            store.set_meta('poll_retry_at', str(time.time() + max(1, int(retry))))
                            store.set_meta('poll_error', reason)
                    else:
                        with store.db:
                            store.set_meta('poll_retry_at', '')
                            store.set_meta('poll_error', '')
                            store.set_meta('reference_poll_retry_at', '')
                            store.set_meta('reference_poll_error', '')
                if route.get('scheduled_demand_source'):
                    # Keep the already-authorized recurring job, using the same IDE route.
                    import importlib.util
                    source = ROOT / route['scheduled_demand_source']
                    spec = importlib.util.spec_from_file_location('_ide_demand_schedule', source.parent / 'demand_schedule.py')
                    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
                    if module.enqueue_due(store, slack, json.loads(source.read_text())):
                        scheduled = store.db.execute("SELECT ts FROM messages WHERE text='문의 수집' ORDER BY ts DESC LIMIT 1").fetchone()
                        with store.db: store.set_meta('ide_origin:' + scheduled['ts'], 'authorized_schedule')
                if route.get('scheduled_reference_source'):
                    import importlib.util
                    source = ROOT / route['scheduled_reference_source']
                    spec = importlib.util.spec_from_file_location('_ide_reference_schedule', source.parent / 'reference_schedule.py')
                    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
                    schedule_cfg = json.loads(source.read_text())
                    if schedule_cfg.get('slack', {}).get('channel_id') != route['slack']['channel_id']:
                        raise ValueError('1번 예약 작업의 영업채널 연결이 다릅니다.')
                    module.enqueue_due(store, slack, schedule_cfg)
                if route.get('scheduled_comment_watch_source'):
                    import importlib.util
                    source = ROOT / route['scheduled_comment_watch_source']
                    spec = importlib.util.spec_from_file_location('_ide_comment_watch_schedule', source.parent / 'comment_watch_schedule.py')
                    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
                    schedule_cfg = json.loads(source.read_text())
                    if schedule_cfg.get('slack', {}).get('channel_id') != route['slack']['channel_id']:
                        raise ValueError('댓글 팔로우 예약 작업의 영업채널 연결이 다릅니다.')
                    module.enqueue_due(store, slack, schedule_cfg)
                route = {**route, 'claude': cfg.get('claude', {}), 'codex': cfg.get('codex', {}),
                         'legacy_running': max(0, all_running - headless_running), 'vscode':cfg.get('vscode',{}),
                         'browsing': cfg.get('browsing', {}), 'pc_remote': cfg.get('pc_remote', {})}
                result = advance(store, slack, route, ipc, cfg['codex_home'], allow_start=not project_busy,
                                 claude_slots=max(0, parallel - claude_running),
                                 headless_slots=execution_capacity.remaining(cfg.get('codex', {}), headless_running),
                                 native_slots=(execution_capacity.remaining(cfg['vscode'], native_running+headless_running) if cfg.get('vscode',{}).get('enabled') else None))
                all_running += result.get('native_started',result.get('headless_started',0))
                native_running += result.get('native_started',0)-result.get('headless_started',0)
                headless_running += result.get('headless_started', 0)
                claude_running += result.get('claude_started', 0)
                if result.get('claude_started') or result['state'] == 'started': project_busy = True
                if route.get('orchestrator') == 'codex_headless' or cfg.get('vscode',{}).get('enabled'):
                    wait_routes.append(route)
                if poll_error: result = {**result, 'poll_error': clean(poll_error)[:500]}
                results.append({'channel': route['label'], **result})
            except Exception as exc:
                results.append({'channel': route['label'], 'state': 'blocked', 'reason': clean(str(exc))[:500]})
            finally: store.close(); slack.close()
        # Report after every route has advanced so completed work is not named as
        # a blocker and newly admitted higher-priority work is visible everywhere.
        if wait_routes:
            try:
                tasks = queue_wait_reports.snapshot(cfg['routes'], directory)
                resource_reason = headless_codex.admission(cfg.get('codex', {})) if any(
                    t['state'] == 'queued' and t['acked'] and t['eligible'] for t in tasks) else ''
            except Exception as exc:
                # Reporting failure must not undo or hide this tick's job updates.
                for result in results:
                    if any(r['label'] == result['channel'] for r in wait_routes):
                        result['wait_report_error'] = clean(str(exc))[:500]
                tasks, wait_routes = [], []
            for route in wait_routes:
                store = Store(directory / route['slack']['channel_id'])
                slack = slack_factory(route['slack'], store.directory / 'outbox.sqlite3')
                try:
                    queue_wait_reports.report(store, slack, route, tasks,
                        execution_capacity.limit(cfg.get('vscode', {}) if cfg.get('vscode', {}).get('enabled') else cfg.get('codex', {})), resource_reason, durable_note)
                except Exception as exc:
                    next(r for r in results if r['channel'] == route['label'])['wait_report_error'] = clean(str(exc))[:500]
                finally:
                    store.close(); slack.close()
    finally:
        if ipc: ipc.close()
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('tick', 'status', 'doctor'))
    args = parser.parse_args(); cfg = config(); STATE.mkdir(parents=True, exist_ok=True)
    if args.mode == 'doctor' and cfg.get('vscode',{}).get('enabled'):
        probe = IdePanels().probe(ROOT)
        result = {'runner':'vscode_codex','extension':probe,'new_execution_parallel':cfg['vscode'].get('parallel',1),
                  'resource_wait':headless_codex.admission(cfg.get('codex',{})),
                  'desktop_app_required':False,'template_chat_loaded_required':False,
                  'paused_channels':[r['label'] for r in cfg['routes'] if r.get('paused')]}
    elif args.mode == 'doctor' and all(r.get('orchestrator') == 'codex_headless' for r in cfg['routes']):
        result = {'runner':'codex_headless','codex_path':headless_codex.binary(cfg.get('codex',{})),
                  'resource_wait':headless_codex.admission(cfg.get('codex',{})),
                  'parallel':cfg.get('codex',{}).get('parallel',1),'vscode_required_for_new_jobs':False}
    elif args.mode == 'doctor':
        ipc = IdeIPC(cfg['ipc_socket'])
        try:
            result = [{'channel': r['label'], 'thread_id': r['thread_id'],
                       'thread_valid': bool(thread_source(cfg['codex_home'], r['thread_id'])),
                       'ide_owner_loaded': bool(ipc.owner(r['thread_id'])),
                       'orchestrator': r.get('orchestrator', 'codex')} for r in cfg['routes']]
            result.append({'claude_path': claude_runner.claude_path(cfg.get('claude', {}))})
        finally: ipc.close()
    elif args.mode == 'status':
        result = []
        for route in cfg['routes']:
            store = Store(STATE / route['slack']['channel_id'])
            try: result.append({'channel': route['label'], 'counts': dict(store.db.execute('SELECT state,count(*) FROM messages GROUP BY state'))})
            finally: store.close()
    else:
        with (STATE / 'tick.lock').open('a') as lock:
            try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError: return 0
            result = tick(cfg)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == '__main__': raise SystemExit(main())
