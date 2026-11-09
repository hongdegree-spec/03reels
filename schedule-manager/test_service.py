"""Notion-shaped fixtures; no live credentials, messages, or status changes."""
from copy import deepcopy
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4
from zoneinfo import ZoneInfo

from notion_gateway import Gateway, CLIENT_PROPERTIES, WORK_PROPERTIES, relation, flatten, encode
from runtime import doctor, run_once, load_config
from service import Service
from state import State
from summary import summarize, split_report, summary_values
from summary import period_id


HERE = Path(__file__).resolve().parent


class FakeNotion:
    def __init__(self):
        self.work, self.clients = str(uuid4()), str(uuid4())
        base = {'작업명': {'title': {}}, '클라이언트': {'select': {'options': []}},
                '작업 상태': {'select': {'options': [{'name': s} for s in ('대기', '진행 중', '완료', '검토 요청')]}},
                '기존 보호 속성': {'rich_text': {}}, '마감일': {'date': {}},
                '상위 항목': relation(self.work), '하위 항목': relation(self.work)}
        self.schemas = {self.work: self.schema(base), self.clients: self.schema(CLIENT_PROPERTIES)}
        self.pages, self.counter, self.work_creates = {}, 0, 0
        self.lose_on, self.fail_on = None, None
        self.updates = []

    def schema(self, definitions):
        return {name: {'id': str(uuid4()), 'type': next(iter(value)), **deepcopy(value)}
                for name, value in definitions.items()}

    def touch(self, page):
        self.counter += 1
        page['last_edited_time'] = f'version-{self.counter}'

    def request(self, method, path, payload=None):
        pieces = path.split('/')
        if pieces[0] == 'data_sources':
            source = pieces[1]
            if method == 'GET': return {'properties': deepcopy(self.schemas[source])}
            if method == 'PATCH':
                for name, definition in payload['properties'].items():
                    new = self.schema({name: definition})[name]
                    if name in self.schemas[source]: new['id'] = self.schemas[source][name]['id']
                    self.schemas[source][name] = new
                return {'properties': deepcopy(self.schemas[source])}
            rows = [deepcopy(p) for p in self.pages.values() if p['parent']['data_source_id'] == source]
            if payload.get('filter'):
                filt = payload['filter']
                name = filt['property']
                def matches(p):
                    value = flatten(p['properties']).get(name)
                    if 'relation' in filt: return filt['relation']['contains'] in (value or [])
                    return value == next(v for k, v in filt.items() if k != 'property')['equals']
                rows = [p for p in rows if matches(p)]
            return {'results': rows, 'has_more': False}
        if pieces[0] == 'pages' and method == 'POST':
            source = payload['parent']['data_source_id']
            if source == self.work:
                self.work_creates += 1
                if self.work_creates == self.fail_on:
                    self.fail_on = None
                    raise RuntimeError('create failed before response')
                selected = payload['properties'].get('클라이언트', {}).get('select', {})
                if selected:
                    options = self.schemas[source]['클라이언트']['select']['options']
                    if selected['name'] not in {o['name'] for o in options}:
                        options.append({'name': selected['name'], 'color': 'default'})
            pid = str(uuid4())
            props = {name: {'type': next(iter(value)), **deepcopy(value)} for name, value in payload['properties'].items()}
            if source == self.work:
                props.setdefault('상위 항목', {'type': 'relation', 'relation': []})
                props['하위 항목'] = {'type': 'relation', 'relation': []}
                if props['상위 항목']['relation']:
                    parent = self.pages[props['상위 항목']['relation'][0]['id']]
                    parent['properties']['하위 항목']['relation'].append({'id': pid})
                    self.touch(parent)
            page = {'id': pid, 'url': 'https://example.test/' + pid, 'properties': props,
                    'parent': {'data_source_id': source}, 'children': deepcopy(payload.get('children', []))}
            self.touch(page)
            self.pages[pid] = page
            if source == self.work and self.work_creates == self.lose_on:
                self.lose_on = None
                raise RuntimeError('create response lost after commit')
            return deepcopy(page)
        if pieces[0] == 'pages' and method == 'GET': return deepcopy(self.pages[pieces[1]])
        if pieces[0] == 'pages' and method == 'PATCH':
            page = self.pages[pieces[1]]
            page['properties'].update({name: {'type': next(iter(value)), **deepcopy(value)} for name, value in payload['properties'].items()})
            stamp = page['properties'].get('요약 갱신 시각', {}).get('date')
            if stamp:
                stamp['start'] = datetime.fromisoformat(stamp['start']).replace(second=0, microsecond=0).isoformat(timespec='milliseconds')
            self.touch(page)
            self.updates.append(deepcopy(payload))
            return deepcopy(page)
        raise ValueError((method, path))

    def registration_create(self, payload):
        return self.request('POST', 'pages', payload)['id']


class FakeSlack:
    channel_id = 'C0123456789'
    def __init__(self):
        self.calls, self.sent = [], {}
        self.fail = False
    def post(self, key, text, parent=''):
        self.calls.append((key, text, parent))
        if self.fail: raise RuntimeError('Slack unavailable')
        if key in self.sent: return {**self.sent[key], 'reused': True}
        result = {'ts': str(100+len(self.sent)) + '.1', 'channel': self.channel_id, 'reused': False}
        self.sent[key] = result
        return result
    def verify_connection(self): return {'channel_id': self.channel_id}


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.api = FakeNotion()
        self.gateway = Gateway({'work_source_id': self.api.work, 'client_source_id': self.api.clients}, self.api)
        self.state = State(self.directory.name)
        self.slack = FakeSlack()
        self.service = Service(self.gateway, self.state, self.slack)
        self.gateway.connect()
        self.input = json.loads((HERE/'examples/demo.json').read_text())
        self.customer = self.gateway.register_customer(self.input, self.state)

    def tearDown(self): self.directory.cleanup()

    def apply(self):
        return self.service.apply(self.customer['id'])

    def summary(self, day='2026-10-06'):
        return summarize(self.gateway.customer(self.customer['id']), self.gateway.work(self.customer['id']), date.fromisoformat(day))

    def user_update(self, page_id, **values):
        page = self.api.pages[page_id]
        for name, (kind, value) in values.items(): page['properties'][name] = {'type': kind, **encode(kind, value)}
        self.api.touch(page)

    def test_additive_schema_preserves_existing_properties_and_second_connect(self):
        existing = deepcopy(self.api.schemas[self.api.work]['기존 보호 속성'])
        self.assertEqual(self.gateway.connect(), {'client_added': [], 'work_added': []})
        self.assertEqual(self.api.schemas[self.api.work]['기존 보호 속성'], existing)

    def test_schema_type_or_relation_conflict_is_rejected_before_patch(self):
        self.api.schemas[self.api.work]['일정 생성 키']['type'] = 'number'
        with self.assertRaises(ValueError): self.gateway.connect()
        self.api.schemas[self.api.work]['일정 생성 키']['type'] = 'rich_text'
        self.api.schemas[self.api.work]['클라이언트 연결']['relation']['data_source_id'] = str(uuid4())
        with self.assertRaises(ValueError): self.gateway.connect()

    def test_client_registration_reuses_and_does_not_overwrite_changed_input(self):
        self.assertEqual(self.gateway.register_customer(self.input, self.state)['id'], self.customer['id'])
        with self.assertRaises(ValueError):
            self.gateway.register_customer({**self.input, 'count': 3}, self.state)
        self.assertEqual(self.gateway.customer(self.customer['id'])['properties']['월 진행 수량'], 4)

    def test_report_links_use_slack_canonical_syntax(self):
        self.apply()
        report = self.service.report(date(2026, 10, 6))
        self.assertIn(': <https://example.test/', report['text'])
        self.assertEqual(report['text'].count('<https://example.test/'), 1)
        self.assertNotIn('릴스01_마감:', report['text'])

    def complete_stages(self, video, count):
        for child in video['children'][:count]:
            self.user_update(child, **{'작업 상태': ('select', '완료')})

    def test_monthly_stage_counts_are_exclusive_and_edit_completion_is_separate(self):
        videos = self.apply()['videos']
        for i, video in enumerate(videos): self.complete_stages(video, i)
        s = self.summary('2026-10-12')
        self.assertEqual(s['stage_counts'], {'원고': 1, '촬영': 1, '편집': 1,
                         '업로드 대기': 1, '업로드 완료': 0, '미확인': 0})
        self.assertEqual(s['stage_completed']['편집디렉팅'], 1)
        self.complete_stages(videos[3], 4)
        self.user_update(videos[3]['parent_id'], **{'실제 게시일': ('date', '2026-10-12')})
        s = self.summary('2026-10-12')
        self.assertEqual(sum(s['stage_counts'].values()), s['registered'])
        self.assertEqual(s['stage_counts']['업로드 완료'], 1)
        self.assertEqual(s['stage_counts']['업로드 대기'], 0)
        self.assertEqual(s['completed'], 1)

    def test_priority_moves_from_overdue_batch_to_shooting_to_editing_upload_target(self):
        videos = self.apply()['videos']
        p = self.summary('2026-10-07')['priority']
        self.assertEqual((p['stage'], p['due'], p['days_overdue'], len(p['titles'])),
                         ('원고작성', '2026-10-06', 1, 4))
        for video in videos: self.complete_stages(video, 1)
        p = self.summary('2026-10-07')['priority']
        self.assertEqual((p['stage'], p['due'], len(p['titles'])), ('촬영', '2026-10-08', 4))
        for video in videos: self.complete_stages(video, 2)
        s = self.summary('2026-10-09')
        self.assertEqual((s['priority']['stage'], s['priority']['due'], s['priority']['due_type']),
                         ('편집디렉팅', '2026-10-12', '게시 목표'))
        self.assertIn('게시 목표 기준', s['priority']['text'])
        self.assertFalse(s['delayed'])
        edit = self.gateway.page(videos[0]['children'][2], self.api.work, None)
        self.assertIsNone(edit['properties']['마감일'])

    def test_missing_posted_date_is_unconfirmed_not_upload_complete(self):
        video = self.apply()['videos'][0]
        self.complete_stages(video, 4)
        s = self.summary('2026-10-13')
        self.assertEqual((s['completed'], s['stage_counts']['미확인']), (0, 1))
        self.assertTrue(any(d['stage'] == '업로드' and d['title'] == '릴스01_마감' for d in s['delayed']))
        for other in self.state.read('receipt:' + period_id(self.customer['id'], self.input['start'], self.input['end']))['videos'][1:]:
            self.complete_stages(other, 2)
        s = self.summary('2026-10-13')
        self.assertEqual(s['priority']['action'], '게시일 기록 확인')

    def test_missing_stage_keeps_registered_count_but_excludes_it_from_normal_stage_counts(self):
        video = self.apply()['videos'][0]
        del self.api.pages[video['children'][2]]
        s = self.summary()
        self.assertEqual(s['registered'], 4)
        self.assertEqual(s['stage_counts']['미확인'], 1)
        self.assertEqual(sum(s['stage_counts'].values()), 4)
        self.assertEqual(s['health'], '확인 필요')

    def test_three_month_contract_has_one_month_target_and_bounds_without_replanning(self):
        self.apply()
        self.user_update(self.customer['id'], **{
            '전체 계약 시작일': ('date', '2026-10-06'), '전체 계약 마감일': ('date', '2027-01-05')})
        self.assertTrue(self.apply()['reused'])
        s = self.summary()
        self.assertEqual((s['target'], s['registered'], s['start'], s['end']),
                         (4, 4, '2026-10-06', '2026-11-05'))
        self.service.report(date(2026, 10, 7), send=True)
        self.assertEqual(self.gateway.customer(self.customer['id'])['properties']['전체 계약 마감일'], '2027-01-05')
        self.user_update(self.customer['id'], **{'전체 계약 마감일': ('date', '2026-10-20')})
        with self.assertRaisesRegex(ValueError, '전체 계약기간 밖'): self.summary()
        with self.assertRaisesRegex(ValueError, '전체 계약기간 밖'): self.apply()
        self.assertEqual(self.api.work_creates, 20)

    def test_registration_accepts_full_contract_only_with_valid_complete_bounds(self):
        request = {**self.input, 'client': '3개월 계약 고객',
                   'contract_start': '2026-10-06', 'contract_end': '2027-01-05'}
        customer = self.gateway.register_customer(request, self.state)
        self.assertEqual(customer['properties']['전체 계약 마감일'], '2027-01-05')
        self.assertEqual(customer['properties']['계약 마감일'], '2026-11-05')
        with self.assertRaises(ValueError):
            self.gateway.client_payload({**request, 'contract_end': None})
        with self.assertRaises(ValueError):
            self.gateway.client_payload({**request, 'contract_end': '2026-10-20'})

    def test_compact_summary_is_saved_and_priority_is_cleared_when_all_uploaded(self):
        videos = self.apply()['videos']
        self.service.report(date(2026, 10, 7), send=True)
        props = self.gateway.customer(self.customer['id'])['properties']
        self.assertEqual(props['원고 단계'], 4)
        self.assertEqual(props['우선 기한'], '2026-10-06')
        self.assertIn('#01–04', props['우선 할 일'])
        self.assertEqual(props['확인 상태'], '지연')
        self.assertEqual(props['업로드 현황'], '0/4편 · 남은 4')
        for video in videos:
            self.complete_stages(video, 4)
            self.user_update(video['parent_id'], **{'실제 게시일': ('date', '2026-10-12')})
        report = self.service.report(date(2026, 10, 12), send=True)
        props = self.gateway.customer(self.customer['id'])['properties']
        self.assertIsNone(props['우선 기한'])
        self.assertEqual(props['확인 상태'], '월 목표 달성')
        self.assertEqual(props['편집 완료'], 4)
        self.assertIn('이번 기간 목표 달성', report['text'])

    def test_compact_report_keeps_attention_but_omits_per_reel_status_dump(self):
        self.apply()
        text = self.service.report(date(2026, 10, 7))['text']
        self.assertIn('업로드 *0/4편*', text)
        self.assertIn('원고 4 · 촬영 0 · 편집 0 · 업로드 대기 0', text)
        self.assertIn('원고작성 4편 · #01–04', text)
        self.assertIn('1일 지연', text)
        self.assertIn('지연 릴스 4편', text)
        self.assertIn(':warning:', text)
        self.assertNotIn('⚠', text)
        self.assertNotIn('릴스01_마감', text)
        self.assertNotIn('진행 중 · 촬영 대기', text)
        self.assertLess(len(text), 500)

    def test_apply_registers_twenty_pages_and_does_not_start_writing(self):
        result = self.apply()
        self.assertFalse(result['reused'])
        rows = self.gateway.work(self.customer['id'])
        self.assertEqual(len(rows), 20)
        self.assertTrue(all(r['properties']['작업 상태'] == '대기' for r in rows))
        self.assertEqual(self.summary()['registered'], 4)
        self.assertEqual(self.api.work_creates, 20)

    def test_restart_reuses_registration_and_preserves_user_edits(self):
        receipt = self.apply()
        child = receipt['videos'][0]['script_id']
        self.user_update(child, **{'작업 상태': ('select', '진행 중'), '마감일': ('date', '2026-10-07')})
        restarted = Service(self.gateway, State(self.directory.name), self.slack)
        self.assertTrue(restarted.apply(self.customer['id'])['reused'])
        self.assertEqual(self.api.work_creates, 20)
        self.assertEqual(self.api.pages[child]['properties']['마감일']['date']['start'], '2026-10-07')

    def test_lost_create_response_is_reconciled_without_duplicate(self):
        self.api.lose_on = 3
        with self.assertRaises(RuntimeError): self.apply()
        self.assertEqual(self.api.work_creates, 3)
        restarted = Service(self.gateway, State(self.directory.name), self.slack)
        restarted.apply(self.customer['id'])
        self.assertEqual(self.api.work_creates, 20)
        self.assertEqual(len(self.gateway.work(self.customer['id'])), 20)

    def test_ambiguous_pending_without_remote_match_does_not_retry_create(self):
        self.api.fail_on = 3
        with self.assertRaises(RuntimeError): self.apply()
        with self.assertRaises(RuntimeError): self.apply()
        self.assertEqual(self.api.work_creates, 3)

    def test_changed_input_or_lost_local_plan_stops_duplicate_period(self):
        self.apply()
        self.user_update(self.customer['id'], **{'촬영일': ('date', '2026-10-09')})
        with self.assertRaises(ValueError): self.apply()
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError): Service(self.gateway, State(d)).apply(self.customer['id'])
        self.assertEqual(self.api.work_creates, 20)

    def test_numbering_uses_client_max_including_historical_duplicates(self):
        for _ in range(2):
            self.api.request('POST', 'pages', {'parent': {'data_source_id': self.api.work}, 'properties': {
                '작업명': encode('title', '릴스26_마감'), '클라이언트': encode('select', self.input['client'])}})
        self.assertEqual(self.service.preview(self.customer['id'])['reels'][0]['number'], 27)

    def test_new_client_option_is_added_without_replacing_old_options(self):
        existing = {'name': '기존 고객', 'color': 'blue', 'id': str(uuid4())}
        self.api.schemas[self.api.work]['클라이언트']['select']['options'].append(existing)
        self.assertEqual(self.gateway.next_number(self.input['client']), 1)
        self.apply()
        options = self.api.schemas[self.api.work]['클라이언트']['select']['options']
        self.assertIn(existing, options)
        self.assertIn(self.input['client'], {o['name'] for o in options})

    def test_completed_parent_count_requires_upload_state_and_posted_date(self):
        receipt = self.apply()
        video = receipt['videos'][0]
        for child in video['children']:
            self.user_update(child, **{'작업 상태': ('select', '완료')})
        self.assertEqual(self.summary('2026-10-12')['completed'], 0)
        self.user_update(video['parent_id'], **{'실제 게시일': ('date', '2026-10-12')})
        self.assertEqual(self.summary('2026-10-12')['completed'], 1)
        self.assertEqual(self.summary('2026-10-12')['remaining'], 3)

    def test_seven_day_boundaries_and_batch_grouping(self):
        self.apply()
        summary = self.summary()
        self.assertEqual([(r['date'], r['stage']) for r in summary['upcoming']],
                         [('2026-10-06', '원고작성'), ('2026-10-08', '촬영'), ('2026-10-12', '업로드')])
        self.assertEqual(len(summary['upcoming'][0]['titles']), 4)
        self.assertFalse(summary['delayed'])
        day = self.summary('2026-10-05')
        self.assertNotIn('2026-10-12', {r['date'] for r in day['upcoming']})

    def test_delays_do_not_invent_editing_deadlines(self):
        self.apply()
        delayed = self.summary('2026-10-13')['delayed']
        self.assertEqual(sum(d['stage'] == '원고작성' for d in delayed), 4)
        self.assertEqual(sum(d['stage'] == '촬영' for d in delayed), 4)
        self.assertEqual(sum(d['stage'] == '업로드' for d in delayed), 1)
        self.assertNotIn('편집디렉팅', {d['stage'] for d in delayed})

    def test_previous_period_delays_are_kept_without_counting_in_current_target(self):
        self.apply()
        self.user_update(self.customer['id'], **{
            '계약 시작일': ('date', '2026-11-06'), '계약 마감일': ('date', '2026-12-05'),
            '원고작성일': ('date', '2026-11-06'), '촬영일': ('date', '2026-11-08'),
            '첫 업로드 가능일': ('date', '2026-11-12')})
        self.apply()
        summary = self.summary('2026-11-06')
        self.assertEqual(summary['registered'], 4)
        self.assertEqual(len(summary['details']), 4)
        self.assertTrue(any(d['previous_period'] for d in summary['delayed']))

    def test_duplicate_keys_and_wrong_client_are_rejected(self):
        receipt = self.apply()
        a, b = receipt['videos'][:2]
        key = self.api.pages[a['parent_id']]['properties']['일정 생성 키']['rich_text']
        self.api.pages[b['parent_id']]['properties']['일정 생성 키']['rich_text'] = deepcopy(key)
        with self.assertRaises(ValueError): self.summary()
        rows = self.gateway.work(self.customer['id'])
        rows[0]['properties']['클라이언트 연결'] = [str(uuid4())]
        with self.assertRaises(ValueError): summarize(self.customer, rows, date(2026, 10, 6))

    def test_report_preview_is_read_only_and_daily_send_reuses_saved_text(self):
        self.apply()
        before = len(self.api.updates)
        preview = self.service.report(date(2026, 10, 6))
        self.assertIn('7일 일정: 2026-10-06~2026-10-12', preview['text'])
        self.assertEqual(len(self.api.updates), before)
        first = self.service.report(date(2026, 10, 6), send=True)
        calls = len(self.slack.calls)
        restarted = Service(self.gateway, State(self.directory.name), self.slack)
        second = restarted.report(date(2026, 10, 6), send=True)
        self.assertEqual(first['text'], second['text'])
        self.assertEqual(len(self.slack.calls), calls)
        self.assertEqual(self.gateway.customer(self.customer['id'])['properties']['월 진행 수량'], 4)

    def test_explicit_report_revision_is_distinct_and_idempotent(self):
        self.apply()
        self.service.report(date(2026, 10, 6), send=True)
        first_count = len(self.slack.calls)
        corrected = self.service.report(date(2026, 10, 6), send=True, revision=1)
        self.assertIn('[정정 보고 1]', corrected['text'])
        self.assertGreater(len(self.slack.calls), first_count)
        count = len(self.slack.calls)
        self.service.report(date(2026, 10, 6), send=True, revision=1)
        self.assertEqual(len(self.slack.calls), count)
        with self.assertRaises(ValueError): self.service.report(date(2026, 10, 6), revision=-1)

    def test_report_part_failure_resumes_without_resending_earlier_parts(self):
        self.apply()
        original = self.slack.post
        calls = []
        def fail_second(key, text, parent=''):
            calls.append(key)
            if len(calls) == 2: raise RuntimeError('second part failed')
            return original(key, text, parent)
        self.slack.post = fail_second
        from unittest.mock import patch
        with patch('service.split_report', side_effect=lambda text: split_report(text, 150)):
            with self.assertRaises(RuntimeError): self.service.report(date(2026, 10, 6), send=True)
        first_key = calls[0]
        self.slack.post = original
        self.service.report(date(2026, 10, 6), send=True)
        self.assertEqual(sum(key == first_key for key, _, _ in self.slack.calls), 1)

    def test_query_failure_reports_failure_and_preserves_previous_summary(self):
        self.apply()
        self.service.report(date(2026, 10, 6), send=True)
        before = self.gateway.customer(self.customer['id'])['properties']['진행 요약']
        original = self.gateway.work
        self.gateway.work = lambda _: (_ for _ in ()).throw(RuntimeError('incomplete query'))
        result = self.service.report(date(2026, 10, 7), send=True)
        self.assertIn('확인 실패', result['text'])
        self.assertNotIn('목표 4 / 등록 0', result['text'])
        self.assertEqual(self.gateway.customer(self.customer['id'])['properties']['진행 요약'], before)
        self.gateway.work = original

    def test_test_clients_are_excluded_from_production_report(self):
        self.user_update(self.customer['id'], **{'테스트용': ('checkbox', True)})
        self.apply()
        self.assertNotIn(self.input['client'], self.service.report(date(2026, 10, 6))['text'])
        self.assertIn('[테스트 스케줄관리]', self.service.report(date(2026, 10, 6), include_tests=True)['text'])

    def test_clock_before_due_once_per_day_and_restart_no_backlog(self):
        self.apply()
        enabled = {'enabled': True, 'hour': 9, 'minute': 0}
        kst = ZoneInfo('Asia/Seoul')
        self.assertEqual(run_once(self.service, enabled, datetime(2026, 10, 6, 8, 59, tzinfo=kst))['status'], 'before_report_time')
        self.assertEqual(run_once(self.service, enabled, datetime(2026, 10, 6, 9, 0, tzinfo=kst))['status'], 'sent')
        self.assertEqual(run_once(self.service, enabled, datetime(2026, 10, 6, 10, 0, tzinfo=kst))['status'], 'already_sent')
        count = len(self.slack.sent)
        run_once(self.service, enabled, datetime(2026, 10, 9, 12, 0, tzinfo=kst))
        self.assertGreater(len(self.slack.sent), count)
        self.assertFalse(any(':2026-10-07:' in k or ':2026-10-08:' in k for k in self.slack.sent))

    def test_clock_disabled_backoff_and_three_attempt_limit(self):
        self.assertEqual(run_once(self.service, {'enabled': False})['status'], 'disabled')
        self.apply()
        self.slack.fail = True
        settings = {'enabled': True, 'hour': 9}
        now = datetime(2026, 10, 6, 9, 0, tzinfo=ZoneInfo('Asia/Seoul'))
        self.assertEqual(run_once(self.service, settings, now)['status'], 'failed')
        self.assertEqual(run_once(self.service, settings, now+timedelta(minutes=1))['status'], 'retry_delay')
        run_once(self.service, settings, now+timedelta(minutes=10))
        run_once(self.service, settings, now+timedelta(minutes=20))
        self.assertEqual(run_once(self.service, settings, now+timedelta(minutes=30))['status'], 'retry_limit')
        self.assertEqual(len(self.slack.calls), 3)

    def test_doctor_checks_real_shape_without_writes(self):
        before = len(self.api.updates)
        self.assertTrue(doctor(self.service, check_slack=True)['ok'])
        self.assertEqual(len(self.api.updates), before)

    def test_sync_generates_new_client_then_skips_unchanged_and_supports_next_period(self):
        self.assertEqual(self.service.sync()[0]['status'], 'synced')
        self.assertEqual(self.service.sync()[0]['status'], 'unchanged')
        self.assertEqual(self.api.work_creates, 20)
        self.user_update(self.customer['id'], **{
            '계약 시작일': ('date', '2026-11-06'), '계약 마감일': ('date', '2026-12-05'),
            '원고작성일': ('date', '2026-11-06'), '촬영일': ('date', '2026-11-08'),
            '첫 업로드 가능일': ('date', '2026-11-12')})
        self.assertEqual(self.service.sync()[0]['status'], 'synced')
        self.assertEqual(self.api.work_creates, 40)

    def test_sync_incomplete_input_has_bounded_retries_and_recovers_after_edit(self):
        self.user_update(self.customer['id'], **{'촬영일': ('date', None)})
        now = datetime(2026, 10, 6, 9, 0, tzinfo=ZoneInfo('Asia/Seoul'))
        self.assertEqual(self.service.sync(now=now)[0]['status'], 'failed')
        self.assertEqual(self.service.sync(now=now+timedelta(minutes=1))[0]['status'], 'retry_delay')
        self.service.sync(now=now+timedelta(minutes=10))
        self.service.sync(now=now+timedelta(minutes=20))
        self.assertEqual(self.service.sync(now=now+timedelta(minutes=30))[0]['status'], 'retry_limit')
        self.assertEqual(self.api.work_creates, 0)
        self.user_update(self.customer['id'], **{'촬영일': ('date', '2026-10-08')})
        self.assertEqual(self.service.sync(now=now+timedelta(minutes=31))[0]['status'], 'synced')

    def test_doctor_rejects_relation_target_changes(self):
        self.api.schemas[self.api.work]['클라이언트 연결']['relation']['data_source_id'] = str(uuid4())
        self.assertFalse(doctor(self.service)['ok'])


class BoundaryTests(unittest.TestCase):
    def test_period_id_normalizes_uuid_case_and_hyphens(self):
        client = str(uuid4())
        self.assertEqual(period_id(client, '2026-10-06', '2026-11-05'),
                         period_id(client.upper().replace('-', ''), '2026-10-06', '2026-11-05'))
    def test_incomplete_cursor_and_partial_relations_stop_query(self):
        api = FakeNotion()
        gateway = Gateway({'work_source_id': api.work, 'client_source_id': api.clients}, api)
        for response in ({'request_status': {'type': 'incomplete'}, 'results': [], 'has_more': False},
                         {'results': [], 'has_more': True, 'next_cursor': None}):
            api.request = lambda *args, response=response: response
            with self.assertRaises(ValueError): gateway.customers()
        with self.assertRaises(ValueError):
            flatten({'r': {'type': 'relation', 'relation': [], 'has_more': True}})

    def test_state_lock_and_durable_reload(self):
        with tempfile.TemporaryDirectory() as d:
            state, other = State(d), State(d)
            state.save('test', {'a': 1})
            self.assertEqual(other.read('test'), {'a': 1})
            with state.lock():
                with self.assertRaises(RuntimeError):
                    with other.lock(): pass

    def test_split_preserves_all_text_and_limits_size(self):
        text = ('테스트\n'*1000)+'a'*10000
        chunks = split_report(text)
        self.assertEqual(''.join(chunks), text)
        self.assertTrue(all(0 < len(c) <= 2600 for c in chunks))

    def test_config_rejects_wrong_ids_and_report_times(self):
        config = json.loads((HERE/'config.example.json').read_text())
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'config.json'
            for changes in ({'work_source_id': 'invalid'}, {'report': {'hour': 24}}, {'report': {'enabled': 'yes'}}):
                path.write_text(json.dumps({**config, **changes}))
                with self.assertRaises(ValueError): load_config(path)


if __name__ == '__main__': unittest.main()
