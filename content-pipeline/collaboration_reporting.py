"""Reconcile Slack reports from durable jobs, without resuming content work.

The existing outbox owns write reconciliation. Never resend an ambiguous post.
Both timer services and workers use one lock and at most three failed attempts
per report event. Reporting failures do not become content-job failures.
"""
import fcntl
import hashlib
import json
import sqlite3
from datetime import datetime
from pathlib import Path

from slack_api import Slack

HERE = Path(__file__).resolve().parent
CONFIG = HERE / 'slack-writing-config.json'
OUTBOX = HERE / 'state/registration-outbox.sqlite3'
TOPIC_PREFIX = '세부 주제 승인 필요: '
MAX_ATTEMPTS = 3
LABELS = {'queued': '접수·조사 준비', 'keywords': '레퍼런스 수집 중',
          'collection': '원문 분석·주제 후보 선정 중', 'selection': '대표 원문 정리 중',
          'extraction': '조사 저장·세부 주제 확인 중', 'writing': '대본 전달 준비 중',
          'saving': '저장 검증 중'}


def topic_wait(run):
    return (run['state'] == 'waiting' and run['stage'] in ('extraction', 'writing', 'saving')
            and run['error'].startswith(TOPIC_PREFIX))


def _signature(row):
    return (row['stage'], row['state'], row['note'] if row['state'] == 'waiting' else '')


def read_ide_instruction(linked, run):
    """Newer, verified same-thread user instructions supersede old topic questions.

    This is a report overlay, never an approval receipt or a job-state mutation.
    """
    channel = linked['collaboration']['channel_id']
    path = HERE.parent / 'auto-dev-agent/ide-bridge-state' / channel / 'inbox.sqlite3'
    if not path.exists() or run['state'] != 'waiting':
        return None
    try:
        with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True) as db:
            db.row_factory = sqlite3.Row
            parent = linked['collaboration']['thread_id']
            row = db.execute('SELECT * FROM messages WHERE parent=? ORDER BY CAST(ts AS REAL) DESC LIMIT 1', (parent,)).fetchone()
            context = db.execute('SELECT value FROM meta WHERE key=?', ('pipeline_context:' + parent,)).fetchone()
            if not row or not context or float(row['ts']) <= datetime.fromisoformat(run['updated_at']).timestamp():
                return None
            context = json.loads(context['value'])
            if context.get('page_id') != run['page_id'] or context.get('channel_id') != channel or context.get('parent') != parent:
                return None
            if row['state'] not in ('queued', 'ide_dispatching', 'ide_running', 'reported', 'ide_interrupted', 'ide_result_missing', 'ide_stalled'):
                return None
            result = json.loads(row['result']) if row['result'] else {}
            return {**dict(row), 'result_data': result}
    except (sqlite3.Error, ValueError, KeyError):
        return None


def report_snapshot(jobs, rid):
    run = jobs.get(rid)
    # Collapse repeated identical waits; distinguish error -> resume -> same error.
    rows = jobs.db.execute('SELECT rowid,stage,state,note FROM history WHERE run_id=? '
                           'ORDER BY rowid DESC LIMIT 1000', (rid,)).fetchall()
    signature = (run['stage'], run['state'], run['error'] if run['state'] == 'waiting' else '')
    anchor = run['updated_at']
    for row in rows:
        if _signature(row) != signature:
            break
        anchor = row['rowid']
    linked = jobs.script_link(run['page_id'])
    if not linked:
        return None
    status = ('세부 주제 선택 대기' if topic_wait(run) else '작업 차단') if run['state'] == 'waiting' else {
        'active': LABELS.get(run['stage'], '진행 중'), 'complete': '작성 완료',
        'cancelled': '실행 취소'}.get(run['state'], run['state'])
    text = linked['client'] + ' 원고 ' + status
    link = '\n\n원고: https://app.notion.com/p/' + run['page_id'].replace('-', '')
    previous_error = next((row['note'] for row in rows if row['state'] == 'waiting'
                           and not row['note'].startswith(TOPIC_PREFIX)
                           and row['note'] != run['error']), '')
    if previous_error:
        text += '\n이전 중단 안내를 현재 실행 상태로 갱신합니다.'
    if topic_wait(run):
        topic = run['error'][len(TOPIC_PREFIX):].split('. 원문·후보 정리는 보존하며')[0]
        text += ('\n\n추천 세부 주제: ' + topic + '\n필요한 답변: 이 추천 주제로 진행할까요?')
    elif run['state'] == 'waiting':
        text += '\n\n실제 차단 원인: ' + run['error']
    elif run['state'] == 'complete':
        text += '\n저장·재조회 검증을 마쳤습니다.'
    elif run['state'] == 'active':
        text += ('\n자료 연결을 확인한 뒤 조사를 시작합니다.' if run['stage'] == 'queued'
                 else '\n현재 단계의 작업을 진행 중입니다.')
    instruction = read_ide_instruction(linked, run)
    if instruction:
        ide_state = instruction['state']; result = instruction['result_data']
        label = {'queued': '답변 접수·담당 IDE 실행 대기', 'ide_dispatching': '담당 IDE 전달 확인 중',
                 'ide_running': '새 답변 반영 중', 'ide_interrupted': '담당 IDE 실행 중단',
                 'ide_result_missing': '담당 IDE 결과 확인 필요', 'ide_stalled': '담당 IDE 실행 차단',
                 'reported': '지시 반영 결과'}.get(ide_state, '지시 확인 중')
        if ide_state == 'reported':
            label = {'done': '지시 반영 완료', 'needs_input': '새 지시의 필수 답변 대기'}.get(result.get('state'), label)
        text = linked['client'] + ' 원고 ' + label
        if ide_state == 'reported':
            text += '\n\n' + str(result.get('summary', '결과 기록 확인 필요'))
            if result.get('question'):
                text += '\n\n필요한 답변: ' + result['question']
    text += link
    digest = hashlib.sha256(json.dumps([signature, anchor, text], ensure_ascii=False).encode()).hexdigest()[:24]
    return {'run': run, 'linked': linked, 'text': text, 'event_key': 'pipeline:v2:' + rid + ':' + digest}


def _scope(linked, cfg):
    collaboration = linked['collaboration']
    if (collaboration['channel_id'] != cfg['channel_id'] or collaboration['user_id'] != cfg['approver_id']):
        raise ValueError('원고 보고 채널/승인자 연결이 변경됐습니다.')


def _attempt(slack, key, callback, *, reuse_callback=False):
    slack.db.execute('CREATE TABLE IF NOT EXISTS pipeline_report_attempts('
                     'event_key TEXT PRIMARY KEY, attempts INTEGER, error_type TEXT)')
    sent = slack.db.execute('SELECT state FROM slack_outbox WHERE event_key=?', (key,)).fetchone()
    if sent and sent['state'] == 'sent' and not reuse_callback:
        return {'state': 'reused'}
    row = slack.db.execute('SELECT attempts FROM pipeline_report_attempts WHERE event_key=?', (key,)).fetchone()
    if row and row['attempts'] >= MAX_ATTEMPTS:
        return {'state': 'report_blocked', 'event_key': key}
    try:
        receipt = callback()
    except Exception as exc:
        with slack.db:
            slack.db.execute('INSERT INTO pipeline_report_attempts VALUES(?,1,?) '
                             'ON CONFLICT(event_key) DO UPDATE SET attempts=attempts+1,error_type=excluded.error_type',
                             (key, type(exc).__name__))
        return {'state': 'report_pending', 'event_key': key, 'error_type': type(exc).__name__}
    with slack.db:
        slack.db.execute('DELETE FROM pipeline_report_attempts WHERE event_key=?', (key,))
    return {'state': 'reported', 'receipt': receipt}


def _send(jobs, rid, slack, cfg):
    snapshot = report_snapshot(jobs, rid)
    if not snapshot:
        return {'state': 'unlinked'}
    latest = jobs.db.execute('SELECT id FROM runs WHERE page_id=? ORDER BY rowid DESC LIMIT 1',
                             (snapshot['run']['page_id'],)).fetchone()
    if latest['id'] != rid:
        return {'state': 'superseded'}
    _scope(snapshot['linked'], cfg)
    # Reread under the cross-process report lock: never publish a captured old error.
    return _attempt(slack, snapshot['event_key'], lambda: slack.post(snapshot['event_key'],
                    snapshot['text'], snapshot['linked']['collaboration']['thread_id']))


def _locked(callback, config_path, outbox):
    outbox = Path(outbox)
    outbox.parent.mkdir(parents=True, exist_ok=True)
    with outbox.with_suffix('.report.lock').open('a+') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {'state': 'report_busy'}
        cfg = json.loads(Path(config_path).read_text())['slack']
        slack = Slack(cfg, outbox)
        try:
            return callback(slack, cfg)
        finally:
            slack.close()


def report_current(jobs, rid, *, config_path=CONFIG, outbox=OUTBOX):
    if not jobs.script_link(jobs.get(rid)['page_id']):
        return {'state': 'unlinked'}
    return _locked(lambda slack, cfg: _send(jobs, rid, slack, cfg), config_path, outbox)


def start_reporting(jobs, run, page, *, config_path=CONFIG, outbox=OUTBOX):
    from work_db_watch import start_thread
    if jobs.script_link(run['page_id']):
        return {'state': 'linked'}
    def start(slack, cfg):
        return _attempt(slack, 'notion-start:' + run['id'], lambda: start_thread(
            jobs, run, page, Path(config_path), Path(outbox)), reuse_callback=True)
    return _locked(start, config_path, outbox)


def reconcile(jobs, source, *, config_path=CONFIG, outbox=OUTBOX, limit=10):
    if not 1 <= limit <= 50:
        raise ValueError('보고 동기화 상한은 1~50입니다.')
    def sync(slack, cfg):
        watch = jobs.db.execute("SELECT 1 FROM sqlite_master WHERE name='watch_targets'").fetchone()
        targets = {r['page_id']: json.loads(r['data']) for r in jobs.db.execute(
            'SELECT page_id,data FROM watch_targets WHERE source=?', (source,))} if watch else {}
        linked = {r['page_id'] for r in jobs.db.execute('SELECT page_id FROM script_links WHERE source=?', (source,))}
        rows = jobs.db.execute('SELECT r.* FROM runs r WHERE r.rowid=(SELECT MAX(n.rowid) '
                               'FROM runs n WHERE n.page_id=r.page_id) ORDER BY r.updated_at DESC LIMIT 1000').fetchall()
        results, attempts = [], 0
        for row in rows:
            if attempts >= limit:
                break
            run = dict(row)
            if run['page_id'] not in linked and run['page_id'] not in targets:
                continue
            # Do not broadcast historical terminal runs on deployment.
            seen = slack.db.execute('SELECT 1 FROM slack_outbox WHERE event_key LIKE ? '
                                    "OR (event_key=? AND state!='sent') LIMIT 1", ('pipeline:v2:' + run['id'] + ':%', 'notion-start:' + run['id'])).fetchone()
            if run['state'] not in ('active', 'waiting') and not seen:
                continue
            try:
                if not jobs.script_link(run['page_id']):
                    from work_db_watch import start_thread
                    page = targets.get(run['page_id'])
                    if not page:
                        continue
                    outcome = _attempt(slack, 'notion-start:' + run['id'], lambda: start_thread(
                        jobs, run, page, Path(config_path), Path(outbox)), reuse_callback=True)
                    if not jobs.script_link(run['page_id']):
                        results.append({'run_id': run['id'], **outcome})
                        attempts += outcome['state'] != 'report_blocked'
                        continue
                outcome = _send(jobs, run['id'], slack, cfg)
            except Exception as exc:
                outcome = {'state': 'report_pending', 'error_type': type(exc).__name__}
            if outcome['state'] not in ('reused', 'superseded'):
                results.append({'run_id': run['id'], **outcome})
                attempts += outcome['state'] != 'report_blocked'
        return {'state': 'reports_reconciled', 'attempted': attempts, 'results': results}
    return _locked(sync, config_path, outbox)
