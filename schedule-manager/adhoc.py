"""Register explicit extra deadlines without inventing monthly contracts."""
from notion_gateway import encode, rich
from planner import parse_date
from state import digest


def task_plan(request, source):
    if not isinstance(request, dict) or set(request) != {'request_id', 'tasks'}:
        raise ValueError('request_id와 tasks가 필요합니다.')
    if not isinstance(request['request_id'], str) or not request['request_id'].strip():
        raise ValueError('재실행에도 동일한 request_id를 사용하세요.')
    tasks = request['tasks']
    if not isinstance(tasks, list) or not 1 <= len(tasks) <= 20:
        raise ValueError('추가 업무는 한 요청에 1~20건이어야 합니다.')
    items, keys = [], set()
    for task in tasks:
        if not isinstance(task, dict) or set(task) != {'key', 'client', 'title', 'due', 'details'}:
            raise ValueError('업무마다 key/client/title/due/details가 필요합니다.')
        if any(not isinstance(task[k], str) or not task[k].strip() for k in task):
            raise ValueError('업무 입력은 비어 있지 않은 문자열이어야 합니다.')
        if task['key'] in keys:
            raise ValueError('동일 요청에 업무 key가 중복됐습니다.')
        keys.add(task['key'])
        parse_date(task['due'], '추가 업무 마감일')
        key = 'adhoc:' + digest([request['request_id'], task['key']])
        values = {'작업명': ('title', task['title'].strip()),
                  '클라이언트': ('select', task['client'].strip()),
                  '콘텐츠': ('rich_text', task['details']),
                  '마감일': ('date', task['due']), '작업 상태': ('select', '대기'),
                  '일정 생성 키': ('rich_text', key)}
        items.append({'key': key, 'payload': {
            'parent': {'type': 'data_source_id', 'data_source_id': source},
            'properties': {k: encode(kind, value) for k, (kind, value) in values.items()},
            'children': [{'object': 'block', 'type': 'paragraph', 'paragraph': {
                'rich_text': rich('03reels 추가 업무: ' + key)}}]}})
    return {'request_id': request['request_id'], 'items': items}


def register_tasks(request, gateway, state):
    plan = task_plan(request, gateway.source)
    checkpoint_key = 'adhoc:' + request['request_id']
    with state.lock():
        checkpoint = state.read(checkpoint_key)
        signature = digest(plan)
        if checkpoint and checkpoint['signature'] != signature:
            raise ValueError('같은 요청의 입력이 변경됐습니다. 기존 업무를 덮어쓰지 않습니다.')
        checkpoint = checkpoint or {'signature': signature, 'plan': plan, 'items': {}}
        state.save(checkpoint_key, checkpoint)
        for item in plan['items']:
            key, payload = item['key'], item['payload']
            previous = checkpoint['items'].get(key)
            if previous and previous.get('id'):
                # A confirmed ID is authoritative even while query indexes lag.
                pid = previous['id']
            else:
                matches = gateway.find(key)
                if len(matches) > 1:
                    raise ValueError('추가 업무의 생성 키가 중복됐습니다.')
                if matches:
                    pid = matches[0]
                elif previous:
                    raise RuntimeError('이전 생성 응답 미확인. 조회 반영 지연이어도 재생성하지 않습니다.')
                else:
                    gateway.ensure_client_option(payload['properties']['클라이언트']['select']['name'])
                    checkpoint['items'][key] = {'state': 'pending'}
                    state.save(checkpoint_key, checkpoint)
                    pid = gateway.create(payload)
                    if not isinstance(pid, str) or not pid:
                        raise RuntimeError('생성 응답 ID 미확인. 재생성하지 않습니다.')
                checkpoint['items'][key] = {'state': 'created', 'id': pid}
                state.save(checkpoint_key, checkpoint)
            if not gateway.verify(pid, payload):
                raise ValueError('추가 업무 내용·상태·기한이 변경됐거나 저장 검증에 실패했습니다.')
            checkpoint['items'][key] = {'state': 'verified', 'id': pid}
            state.save(checkpoint_key, checkpoint)
        return {'state': 'registered', 'count': len(plan['items']),
                'ids': [checkpoint['items'][i['key']]['id'] for i in plan['items']]}
