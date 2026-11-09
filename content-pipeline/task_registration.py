"""Validated registration payloads; no network, model or state writes."""
import hashlib
import json
import re
from datetime import date

STEPS = ('원고작성', '촬영', '편집디렉팅', '업로드')
REEL = re.compile(r'릴스\s*([0-9]+)_마감')


def rich(text):
    return [{'type': 'text', 'text': {'content': text[i:i + 1800]}}
            for i in range(0, len(text), 1800)]


def next_number(pages, client):
    """Caller must provide a complete, client-filtered snapshot, not one page."""
    numbers = []
    for page in pages:
        props = page['properties']
        if props.get('클라이언트') != client:
            raise ValueError('다른 고객의 작업이 번호 조회에 포함됐습니다.')
        title = props.get('작업명', '')
        match = REEL.fullmatch(title)
        if match:
            if props.get('상위 항목'):
                raise ValueError('릴스 마감 작업의 부모 구조를 확인해야 합니다.')
            number = int(match[1])
            # Historical duplicate groups do not change max+1 allocation.
            # Creation retries are guarded separately by registration keys.
            if number < 1:
                raise ValueError('기존 릴스 번호가 유효하지 않습니다.')
            numbers.append(number)
        elif title.startswith('릴스') and title.endswith('_마감'):
            raise ValueError('기존 릴스 번호 형식을 확인해야 합니다.')
    if not numbers:
        raise ValueError('이 고객의 기존 릴스 번호가 없습니다. 첫 번호 확인이 필요합니다.')
    return max(numbers) + 1


def registration_plan(request, pages, source, complete=False, maximum=6):
    """Explicit host-normalized request -> ordered parent/child create payloads.

    Plans do not authorize execution. Host must lock numbering, persist intent and
    resolve ambiguous create responses before attempting another write.
    """
    if request.get('intent') != 'create':
        raise ValueError('명시적 신규 작성 요청만 등록 계획을 만들 수 있습니다.')
    if request.get('existing_page_id'):
        raise ValueError('기존 작업 지정 요청은 새 작업을 생성하지 않습니다.')
    if complete is not True:
        raise ValueError('고객 작업 전체 조회가 끝나야 번호를 배정할 수 있습니다.')
    for key in ('client', 'topic', 'original', 'request_id', 'channel_id', 'thread_id', 'user_id'):
        if not isinstance(request.get(key), str) or not request[key].strip():
            raise ValueError('등록에 필요한 정보가 없습니다: ' + key)
    count = request.get('count')
    if type(count) is not int or not 1 <= count <= maximum:
        raise ValueError('명시적인 편수와 등록 상한 확인이 필요합니다.')
    if not isinstance(source, str) or not source:
        raise ValueError('업무DB 연결이 필요합니다.')
    fields = request.get('fields', [])
    if not isinstance(fields, list) or any(not isinstance(x, str) or not x.strip() for x in fields):
        raise ValueError('분야는 확인된 이름 목록이어야 합니다.')
    deadline = request.get('deadline')
    if deadline is not None:
        if not isinstance(deadline, str) or date.fromisoformat(deadline).isoformat() != deadline:
            raise ValueError('마감일은 명시된 YYYY-MM-DD만 지원합니다.')
    first = next_number(pages, request['client'])
    conditions = {key: request.get(key) for key in (
        'direction', 'references', 'required_materials', 'exclusions', 'shooting_conditions')}
    info = '\n'.join([
        '요청 원문: ' + request['original'],
        '조건: ' + json.dumps(conditions, ensure_ascii=False),
        '출처: Slack 채널 ' + request['channel_id'] + ' / 스레드 ' + request['thread_id']
        + ' / 사용자 ' + request['user_id'] + ' / 요청 ' + request['request_id'],
        '마감일: ' + (deadline or '미지정'),
    ])
    signature = hashlib.sha256(json.dumps(request, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    videos = []
    for index in range(count):
        number = first + index
        key = hashlib.sha256(json.dumps([request['channel_id'], request['request_id'], index]).encode()).hexdigest()

        def payload(title, parent_id=None):
            props = {'작업명': {'title': rich(title)},
                     '클라이언트': {'select': {'name': request['client']}},
                     '콘텐츠': {'rich_text': rich(request['topic'])},
                     '작업 상태': {'select': {'name': '대기'}}}
            if fields:
                props['분야'] = {'multi_select': [{'name': x} for x in fields]}
            if parent_id:
                props['상위 항목'] = {'relation': [{'id': parent_id}]}
            if deadline and not parent_id:
                props['마감일'] = {'date': {'start': deadline}}
            return {'parent': {'type': 'data_source_id', 'data_source_id': source},
                    'properties': props}

        marker = {'object': 'block', 'type': 'paragraph', 'paragraph': {
            'rich_text': rich('03reels 등록 요청: ' + key + ' / 입력: ' + signature)}}
        parent = payload(f'릴스{number:02d}_마감')
        parent['children'] = [marker]
        children = []
        for step in STEPS:
            child = payload(step, '$parent_id')
            child['children'] = [marker]
            if step == '원고작성':
                child['children'] += [
                    {'object': 'block', 'type': 'heading_2', 'heading_2': {'rich_text': rich('사용자 제공 정보')}},
                    {'object': 'block', 'type': 'paragraph', 'paragraph': {'rich_text': rich(info)}}]
            children.append(child)
        videos.append({'number': number, 'registration_key': key, 'parent': parent, 'children': children})
    return {'client': request['client'], 'input_sha256': signature,
            'collaboration': {k: request[k] for k in ('channel_id', 'thread_id', 'user_id', 'request_id')},
            'videos': videos, 'start_after_verified': '원고작성', 'start_status': '진행 중',
            'deadline_status': 'provided' if deadline else 'unspecified'}
