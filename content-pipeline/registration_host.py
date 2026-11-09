"""Slack registration host, reusing durable registration and status intake."""
import copy
import fcntl
import hashlib
import json
import re
from pathlib import Path

from registration_executor import execute_registration
from pipeline import load, save


def parse_registration(text, clients):
    """Strict explicit form; ambiguous natural-language requests ask for fields.

    Do not turn a mention of creation in a status question into a task.
    """
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    commands = {'릴스그룹 생성', '새 릴스그룹 생성', '신규 원고작성', '새 원고작성'}
    if not any(line in commands for line in lines):
        return None
    values = {}
    names = {'클라이언트': 'client', '고객': 'client', '주제': 'topic', '편수': 'count',
             '방향': 'direction', '필수 소재': 'required_materials', '제외사항': 'exclusions',
             '촬영 조건': 'shooting_conditions', '레퍼런스': 'references', '마감일': 'deadline'}
    for line in lines:
        if line in commands: continue
        if ':' not in line: raise ValueError('등록 조건은 항목: 값으로 입력해주세요. 원문을 임의 해석하지 않습니다.')
        name, value = (x.strip() for x in line.split(':', 1))
        if name not in names or names[name] in values or not value:
            raise ValueError('등록 조건이 중복·누락되거나 지원하지 않는 항목입니다: ' + name)
        values[names[name]] = value
    missing = [k for k in ('client', 'topic', 'count') if k not in values]
    if missing: raise ValueError('클라이언트·주제·편수를 명시해주세요.')
    if not re.fullmatch(r'[1-6](?:\s*편)?', values['count']): raise ValueError('편수는 1~6편으로 명시해주세요.')
    values['count'] = int(values['count'][0])
    # Client aliases are presentation only; exact configured identity remains
    # the authority for context and storage.
    if values['client'].endswith(' 약사'): values['client'] = values['client'][:-3].strip()
    if values['client'] not in clients:
        raise ValueError(values['client'] + ' 고객의 설정·기존 원고·DATA 연결이 없습니다. 해당 고객 연결이 먼저 필요합니다.')
    values.update(intent='create', original=text, fields=clients[values['client']].get('fields', []))
    return values


def register(store, message, cfg, config, notion, jobs):
    if message.get('user') and message['user'] != cfg['slack']['approver_id']:
        raise ValueError('지정 본인 요청만 등록합니다.')
    parsed = parse_registration(message['text'], config['clients'])
    if parsed is None: return None
    directory = store.directory / 'registrations' / message['ts']
    directory.mkdir(parents=True, exist_ok=True)
    request = {**parsed, 'request_id': message['ts'], 'channel_id': cfg['slack']['channel_id'],
               'thread_id': message['parent'], 'user_id': cfg['slack']['approver_id']}
    spec = config['clients'][request['client']]
    if not spec.get('settings') or (config.get('archive_naver_graph') and not spec.get('data_page_id')):
        raise ValueError('고객 자료 또는 DATA 저장 위치 연결을 확인해야 합니다.')
    lock_key = hashlib.sha256(request['client'].encode()).hexdigest()
    with (store.directory / ('registration-' + lock_key + '.lock')).open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        plan_path = directory / 'plan.json'
        if plan_path.exists():
            plan = load(plan_path)
            if load(directory / 'request.json') != request: raise ValueError('등록 요청 정정 충돌')
        else:
            save(directory / 'request.json', request)
            plan = notion.prepare_reel_registration(request, config['data_source_id'])
            save(plan_path, plan)
        checkpoint = directory / 'checkpoint.json'
        result = execute_registration(plan, load(checkpoint) if checkpoint.exists() else {},
            lambda s: save(checkpoint, s),
            lambda key: notion.registration_find(config['data_source_id'], request['client'], key),
            notion.registration_create, notion.registration_verify)
        for video in result['videos']:
            pid = video['script_id']
            parent = notion.fetch(video['parent_id'])
            children = {notion.fetch(cid)['properties']['작업명']: cid for cid in video['children']}
            if set(children) != {'원고작성', '촬영', '편집디렉팅', '업로드'}:
                raise ValueError('제작 단계 연결이 불완전합니다.')
            related = {url.rsplit('/', 1)[-1].replace('-', '') for url in parent['properties'].get('하위 항목', [])}
            if related != {cid.replace('-', '') for cid in video['children']}:
                raise ValueError('부모의 하위 작업 관계를 확인하지 못했습니다.')
            page = notion.fetch(pid)
            jobs.link_script(pid, request['client'], config['data_source_id'], plan['collaboration'], request)
            if page['properties'].get('작업 상태') == '대기':
                jobs.observe(page, [pid])
                notion.update({'page_id': pid, 'command': 'update_properties', 'properties': {'작업 상태': '진행 중'}})
                page = notion.fetch(pid)
            if page['properties'].get('작업 상태') not in ('진행 중', '검토 요청'):
                raise ValueError('등록된 원고 상태가 변경됐습니다.')
            if page['properties']['작업 상태'] == '진행 중':
                jobs.observe(page, [pid], 'slack-registration:' + request['request_id'] + ':' + pid)
        save(directory / 'receipt.json', result)
        return result
