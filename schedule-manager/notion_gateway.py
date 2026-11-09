"""Schedule-specific properties over the existing authenticated Notion adapter."""
from copy import deepcopy
from datetime import datetime
import re

from planner import parse_date
from shared import shared_module


def same_id(a, b):
    return str(a).replace('-', '').lower() == str(b).replace('-', '').lower()


def rich(value):
    return [{'type': 'text', 'text': {'content': value[i:i+1800]}}
            for i in range(0, len(value), 1800)]


def relation(source):
    return {'relation': {'data_source_id': source, 'type': 'single_property', 'single_property': {}}}


CLIENT_PROPERTIES = {
    '클라이언트명': {'title': {}}, '월 진행 수량': {'number': {}},
    **{key: {'date': {}} for key in ('계약 시작일', '계약 마감일', '원고작성일', '촬영일', '첫 업로드 가능일', '요약 갱신 시각')},
    '담당자': {'people': {}}, '해당 기간 목표': {'number': {}}, '완료 편수': {'number': {}},
    '진행 요약': {'rich_text': {}}, '지연 요약': {'rich_text': {}}, '테스트용': {'checkbox': {}},
    '전체 계약 시작일': {'date': {}}, '전체 계약 마감일': {'date': {}},
    '이번 제작기간': {'rich_text': {}}, '업로드 현황': {'rich_text': {}},
    **{key: {'number': {}} for key in ('원고 단계', '촬영 단계', '편집 단계', '업로드 대기', '편집 완료', '미확인 편수')},
    '우선 할 일': {'rich_text': {}}, '우선 기한': {'date': {}},
    '확인 상태': {'select': {'options': [
        {'name': name, 'color': color} for name, color in (
            ('지연', 'red'), ('확인 필요', 'orange'), ('진행 중', 'blue'),
            ('월 목표 달성', 'green'), ('기간 확인', 'gray'))]}},
}
SUMMARY_FIELDS = {'해당 기간 목표', '완료 편수', '진행 요약', '지연 요약', '요약 갱신 시각', '업무 연결',
                  '이번 제작기간', '업로드 현황', '원고 단계', '촬영 단계', '편집 단계',
                  '업로드 대기', '편집 완료', '미확인 편수', '우선 할 일', '우선 기한', '확인 상태'}
WORK_PROPERTIES = {
    '계약기간 ID': {'rich_text': {}}, '일정 생성 키': {'rich_text': {}},
    '계약 시작일': {'date': {}}, '계약 마감일': {'date': {}},
    '기간 목표 수량': {'number': {}}, '일정 규칙': {'rich_text': {}},
    '실제 게시일': {'date': {}}, '게시 링크': {'url': {}}, '스케줄 테스트': {'checkbox': {}},
}
BASE_PROPERTIES = {'작업명': 'title', '클라이언트': 'select', '작업 상태': 'select',
                   '상위 항목': 'relation', '하위 항목': 'relation', '마감일': 'date'}
CLIENT_FIELDS = set(CLIENT_PROPERTIES) | {'업무 연결'}
WORK_FIELDS = set(WORK_PROPERTIES) | set(BASE_PROPERTIES) | {'클라이언트 연결', '콘텐츠'}


def flatten(properties, fields=None):
    result = {}
    for name, prop in properties.items():
        if fields is not None and name not in fields:
            continue
        kind = prop['type']
        value = prop.get(kind)
        if kind in ('title', 'rich_text'):
            value = ''.join(t.get('plain_text', t.get('text', {}).get('content', '')) for t in value)
        elif kind in ('select', 'status'):
            value = (value or {}).get('name')
        elif kind == 'date':
            value = value.get('start') if value else None
        elif kind in ('relation', 'people'):
            if prop.get('has_more'):
                raise ValueError('불완전한 관계 조회입니다: ' + name)
            value = [item['id'] for item in value]
        elif kind not in ('number', 'checkbox', 'url'):
            continue
        result[name] = value
    return result


def encode(kind, value):
    if kind in ('title', 'rich_text'):
        return {kind: rich(value)}
    if kind == 'date':
        return {kind: {'start': value} if value is not None else None}
    if kind in ('relation', 'people'):
        return {kind: [{'id': x} for x in value]}
    if kind in ('select', 'status'):
        return {kind: {'name': value} if value is not None else None}
    return {kind: value}


class Gateway:
    def __init__(self, config, api=None):
        self.config = config
        self.source = config['work_source_id']
        self.clients = config.get('client_source_id')
        self.api = api or shared_module('notion_api').Notion()

    def schema(self, source):
        return self.api.request('GET', 'data_sources/' + source)

    def setup_clients(self, parent_id, state):
        """Create exactly one marked database; ambiguous writes are reconciled."""
        title, marker = '클라이언트 DB', '03reels schedule-manager clients v1'
        self.validate_base()
        self.api.request('GET', 'pages/' + parent_id)
        key = 'setup:' + parent_id
        checkpoint = state.read(key)
        found = []
        for block in self.api.children(parent_id):
            if block.get('type') == 'child_database' and block['child_database'].get('title') == title:
                database = self.api.request('GET', 'databases/' + block['id'])
                description = ''.join(t.get('plain_text', t.get('text', {}).get('content', '')) for t in database.get('description', []))
                if description != marker:
                    raise ValueError('같은 이름의 기존 DB가 있습니다. 임의 재사용하지 않습니다.')
                found.append(database)
        if len(found) > 1:
            raise ValueError('중복된 스케줄관리 클라이언트 DB가 있습니다.')
        if found:
            database = found[0]
        elif checkpoint:
            raise RuntimeError('이전 DB 생성 여부가 미확인입니다. 추가 생성하지 않습니다.')
        else:
            state.save(key, {'status': 'pending', 'parent_id': parent_id})
            database = self.api.request('POST', 'databases', {
                'parent': {'type': 'page_id', 'page_id': parent_id},
                'title': rich(title), 'description': rich(marker),
                'initial_data_source': {'properties': {**CLIENT_PROPERTIES, '업무 연결': relation(self.source)}}})
        sources = database.get('data_sources', [])
        if len(sources) != 1:
            raise ValueError('신규 DB의 단일 데이터 소스를 확인하지 못했습니다.')
        self.clients = sources[0]['id']
        self.ensure_properties(self.clients, {**CLIENT_PROPERTIES, '업무 연결': relation(self.source)})
        result = {'status': 'verified', 'database_id': database['id'], 'client_source_id': self.clients}
        state.save(key, result)
        return result

    def page(self, page_id, source, fields):
        page = self.api.request('GET', 'pages/' + page_id)
        if page.get('archived') or page.get('in_trash') or not same_id(page.get('parent', {}).get('data_source_id'), source):
            raise ValueError('페이지가 삭제·이동됐거나 다른 DB에 있습니다.')
        return self.normalize(page, fields)

    def normalize(self, page, fields):
        return {'id': page['id'], 'url': page.get('url', 'https://www.notion.so/' + page['id'].replace('-', '')),
                'edited': page.get('last_edited_time'), 'properties': flatten(page['properties'], fields)}

    def query(self, source, fields, filter_value=None):
        pages, seen, cursors, cursor = [], set(), set(), None
        for _ in range(100):
            payload = {'page_size': 100}
            if filter_value: payload['filter'] = filter_value
            if cursor: payload['start_cursor'] = cursor
            response = self.api.request('POST', 'data_sources/' + source + '/query', payload)
            status = response.get('request_status', {})
            if status.get('type') == 'incomplete' or status.get('incomplete_reason'):
                raise ValueError('Notion 전체 조회가 불완전합니다.')
            for page in response['results']:
                if page['id'] in seen or not same_id(page.get('parent', {}).get('data_source_id'), source):
                    raise ValueError('중복 또는 다른 DB의 조회 결과입니다.')
                if page.get('archived') or page.get('in_trash'):
                    raise ValueError('삭제된 항목이 조회에 포함됐습니다.')
                seen.add(page['id'])
                pages.append(self.normalize(page, fields))
            if not response.get('has_more'): return pages
            cursor = response.get('next_cursor')
            if not cursor or cursor in cursors:
                raise ValueError('Notion 조회 커서 오류입니다.')
            cursors.add(cursor)
        raise ValueError('Notion 조회 상한을 초과했습니다.')

    def validate_base(self):
        schema = self.schema(self.source)
        for name, kind in BASE_PROPERTIES.items():
            prop = schema['properties'].get(name, {})
            if prop.get('type') != kind:
                raise ValueError('업무DB 속성 타입 불일치: ' + name)
        parent = schema['properties']['상위 항목']['relation']
        if not same_id(parent.get('data_source_id'), self.source):
            raise ValueError('상위 항목 관계가 다른 업무DB를 가리킵니다.')
        states = {o['name'] for o in schema['properties']['작업 상태']['select']['options']}
        if not {'대기', '완료'} <= states:
            raise ValueError('업무DB 상태 옵션을 확인해야 합니다.')
        return schema

    def ensure_properties(self, source, expected):
        before = self.schema(source)['properties']
        missing = {}
        for name, definition in expected.items():
            kind = next(iter(definition))
            actual = before.get(name)
            if not actual:
                missing[name] = definition
            elif actual['type'] != kind:
                raise ValueError('기존 속성과 타입 충돌: ' + name)
            elif kind == 'relation' and not same_id(actual['relation'].get('data_source_id'), definition['relation']['data_source_id']):
                raise ValueError('기존 관계 대상 충돌: ' + name)
        if missing:
            self.api.request('PATCH', 'data_sources/' + source, {'properties': missing})
        after = self.schema(source)['properties']
        for name, definition in expected.items():
            if after.get(name, {}).get('type') != next(iter(definition)):
                raise ValueError('추가 속성 재조회 불일치: ' + name)
            if 'relation' in definition and not same_id(after[name]['relation'].get('data_source_id'), definition['relation']['data_source_id']):
                raise ValueError('추가 관계 재조회 불일치: ' + name)
        for name, original in before.items():
            if after.get(name, {}).get('id') != original['id'] or after[name]['type'] != original['type']:
                raise ValueError('기존 속성 보존 검증 실패: ' + name)
        return sorted(missing)

    def connect(self):
        self.validate_base()
        if not self.clients:
            raise ValueError('클라이언트 DB 연결이 필요합니다.')
        client_expected = {**CLIENT_PROPERTIES, '업무 연결': relation(self.source)}
        work_expected = {**WORK_PROPERTIES, '클라이언트 연결': relation(self.clients)}
        return {'client_added': self.ensure_properties(self.clients, client_expected),
                'work_added': self.ensure_properties(self.source, work_expected)}

    def customers(self):
        if not self.clients:
            raise ValueError('클라이언트 DB 연결이 필요합니다.')
        return self.query(self.clients, CLIENT_FIELDS)

    def customer(self, client_id):
        return self.page(client_id, self.clients, CLIENT_FIELDS)

    def work(self, client_id):
        return self.query(self.source, WORK_FIELDS,
                          {'property': '클라이언트 연결', 'relation': {'contains': client_id}})

    def all_work(self):
        return self.query(self.source, WORK_FIELDS)

    def client_payload(self, request, test=False):
        # Validate planning dates without guessing a real Notion reel number.
        from planner import build_plan
        monthly = {k: v for k, v in request.items() if k not in ('contract_start', 'contract_end')}
        build_plan({**monthly, 'first_number': request.get('first_number', 1)})
        values = {'클라이언트명': request['client'].strip(), '월 진행 수량': request['count'],
                  '계약 시작일': request['start'], '계약 마감일': request['end'],
                  '원고작성일': request['writing'], '촬영일': request['filming'],
                  '첫 업로드 가능일': request['first_upload'], '테스트용': test}
        if 'contract_start' in request or 'contract_end' in request:
            values.update({'전체 계약 시작일': request.get('contract_start'),
                           '전체 계약 마감일': request.get('contract_end')})
        from summary import production_period
        production_period(values)
        return {'parent': {'type': 'data_source_id', 'data_source_id': self.clients},
                'properties': {name: encode(next(iter(CLIENT_PROPERTIES[name])), value) for name, value in values.items()}}

    def register_customer(self, request, state, test=False):
        name = request['client'].strip()
        key = 'client:' + name
        payload = self.client_payload(request, test)
        from state import digest
        checkpoint = state.read(key)
        signature = digest(payload)
        if checkpoint and checkpoint['signature'] != signature:
            raise ValueError('동일 고객 등록 입력이 변경됐습니다. 기존 고객을 먼저 확인하세요.')
        matches = [p for p in self.customers() if p['properties'].get('클라이언트명') == name]
        if len(matches) > 1:
            raise ValueError('중복된 클라이언트명이 있습니다.')
        if matches:
            page = matches[0]
        elif checkpoint:
            raise RuntimeError('이전 고객 생성 응답이 미확인입니다. 추가 생성하지 않습니다.')
        else:
            state.save(key, {'signature': signature, 'status': 'pending'})
            response = self.api.request('POST', 'pages', payload)
            page = self.customer(response['id'])
        expected = flatten({k: {'type': next(iter(v)), **v} for k, v in payload['properties'].items()})
        if any(page['properties'].get(k) != v for k, v in expected.items()):
            raise ValueError('고객의 기존 입력과 등록 요청이 다릅니다. 덮어쓰지 않습니다.')
        state.save(key, {'signature': signature, 'status': 'verified', 'id': page['id']})
        return page

    def next_number(self, name):
        options = self.validate_base()['properties']['클라이언트']['select']['options']
        # Notion rejects queries for a select option that does not exist yet.
        if name not in {option['name'] for option in options}:
            return 1
        rows = self.query(self.source, WORK_FIELDS,
                          {'property': '클라이언트', 'select': {'equals': name}})
        maximum = 0
        for page in rows:
            p = page['properties']
            title = p.get('작업명', '')
            match = re.fullmatch(r'릴스\s*([0-9]+)_마감', title)
            if match:
                if p.get('상위 항목') or int(match[1]) < 1:
                    raise ValueError('기존 릴스 번호 또는 부모 구조 오류입니다.')
                maximum = max(maximum, int(match[1]))
            elif title.startswith('릴스') and title.endswith('_마감'):
                raise ValueError('기존 릴스 번호 형식을 확인해야 합니다.')
        return maximum + 1

    def ensure_client_option(self, name):
        before = self.validate_base()['properties']['클라이언트']
        options = before['select']['options']
        if name not in {option['name'] for option in options}:
            self.api.request('PATCH', 'data_sources/' + self.source, {'properties': {
                '클라이언트': {'select': {'options': [*options, {'name': name, 'color': 'default'}]}}}})
        after = self.schema(self.source)['properties']['클라이언트']
        if before['id'] != after['id'] or after['type'] != 'select':
            raise ValueError('기존 클라이언트 속성이 변경됐습니다.')
        actual = {o['name']: o for o in after['select']['options']}
        if name not in actual or any(actual.get(o['name']) != o for o in options):
            raise ValueError('기존 고객 선택지 보존 또는 신규 선택지 추가 검증 실패입니다.')

    def find(self, key):
        return [p['id'] for p in self.query(self.source, WORK_FIELDS,
                    {'property': '일정 생성 키', 'rich_text': {'equals': key}})]

    def create(self, payload):
        return self.api.registration_create(payload)

    def verify(self, page_id, payload):
        # Verify every requested property, including ad hoc task descriptions.
        page = self.page(page_id, self.source, set(payload['properties']))
        expected = flatten({k: {'type': next(iter(v)), **v} for k, v in payload['properties'].items()})
        for name, value in expected.items():
            actual = page['properties'].get(name)
            if isinstance(value, list):
                if sorted(x.replace('-', '') for x in actual or []) != sorted(x.replace('-', '') for x in value): return False
            elif actual != value: return False
        return True

    def update_summary(self, customer, values):
        allowed = SUMMARY_FIELDS
        if set(values) - allowed:
            raise ValueError('요약 전용 속성만 수정할 수 있습니다.')
        current = self.customer(customer['id'])
        if current['edited'] != customer['edited']:
            raise ValueError('요약 저장 전 고객 입력이 변경됐습니다.')
        types = {**CLIENT_PROPERTIES, '업무 연결': relation(self.source)}
        changed = {k: encode(next(iter(types[k])), v) for k, v in values.items()
                   if current['properties'].get(k) != v}
        if changed:
            self.api.request('PATCH', 'pages/' + customer['id'], {'properties': changed})
        after = self.customer(customer['id'])
        for name, value in values.items():
            actual = after['properties'].get(name)
            if name == '요약 갱신 시각':
                if not actual or datetime.fromisoformat(actual.replace('Z', '+00:00')) != datetime.fromisoformat(value):
                    raise ValueError('요약 갱신 시각 재조회 불일치입니다.')
            elif isinstance(value, list):
                if sorted(x.replace('-', '') for x in actual or []) != sorted(x.replace('-', '') for x in value):
                    raise ValueError('요약 관계 저장 불일치입니다.')
            elif actual != value:
                raise ValueError('요약 저장 재조회 불일치입니다: ' + name)
        protected = CLIENT_FIELDS - allowed
        if any(after['properties'].get(k) != current['properties'].get(k) for k in protected):
            raise ValueError('요약 저장 중 고객 입력이 변경됐습니다.')
        return after
