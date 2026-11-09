from copy import deepcopy
from datetime import date
import unittest
from uuid import uuid4

from work_overview import overview, render_overview


TODAY = date(2026, 10, 14)


def row(title, due=None, status='대기', client='고객A', **properties):
    pid = str(uuid4())
    return {'id': pid, 'url': 'https://example.test/' + pid, 'properties': {
        '작업명': title, '마감일': due, '작업 상태': status, '클라이언트': client,
        '상위 항목': [], '하위 항목': [], **properties}}


def reel(states=('대기',)*4):
    parent = row('릴스01_마감', '2026-10-19')
    tasks = [row(s, '2026-10-13' if s == '원고작성' else '2026-10-16' if s == '촬영' else None,
                 status, **{'상위 항목': [parent['id']]})
             for s, status in zip(('원고작성', '촬영', '편집디렉팅', '업로드'), states)]
    parent['properties']['하위 항목'] = [t['id'] for t in tasks]
    return [parent, *tasks]


class OverviewTests(unittest.TestCase):
    def test_adhoc_five_tasks_are_visible_without_inventing_monthly_targets(self):
        rows = [row('소재 선정 및 원고작성', '2026-10-13', client='스피치 임진희'),
                row('촬영 장소 준비', '2026-10-13', client='공간메이트'),
                *[row('원고작성', '2026-10-13', client='공간메이트') for _ in range(3)]]
        value = overview(rows, [], TODAY)
        space = next(c for c in value['clients'] if c['client'] == '공간메이트')
        self.assertEqual(space['extra_tasks'], 4)
        self.assertEqual(len(space['overdue']), 4)
        self.assertEqual(space['priority']['days_overdue'], 1)
        self.assertEqual(space['stage_counts'], {})
        text = render_overview(value)
        self.assertIn('월 목표는 계약 등록 후', text)
        self.assertNotIn('/4편', text)
        self.assertEqual(len(value['clients']), 2)

    def test_one_action_per_reel_and_editing_uses_parent_target(self):
        rows = reel(('완료', '완료', '수정 중', '대기'))
        rows[3]['properties']['마감일'] = '2026-10-01'
        value = overview(rows, [], TODAY)['clients'][0]
        self.assertEqual(value['stage_counts'], {'편집': 1})
        self.assertEqual(len(value['actions']), 1)
        self.assertEqual(value['priority']['due'], '2026-10-19')
        self.assertEqual(value['priority']['due_type'], '게시 목표')
        self.assertEqual(value['overdue'], [])

    def test_seven_days_inclusive_and_completed_extra_tasks_excluded(self):
        rows = [row('장소', '2026-10-14'), row('장소', '2026-10-20'),
                row('장소', '2026-10-21'), row('완료', '2026-10-13', '완료')]
        c = overview(rows, [], TODAY)['clients'][0]
        self.assertEqual(len(c['upcoming']), 2)
        self.assertEqual(c['extra_tasks'], 3)
        self.assertEqual(c['overdue'], [])

    def test_monthly_rows_and_test_clients_are_not_counted_twice(self):
        customer = {'id': str(uuid4()), 'properties': {'클라이언트명': '월 고객'}}
        test = {'id': str(uuid4()), 'properties': {'클라이언트명': '가상', '테스트용': True}}
        rows = [row('월 작업', **{'계약기간 ID': 'period', '클라이언트 연결': [customer['id']]}),
                row('시험1', client='가상'), row('시험2', **{'스케줄 테스트': True}),
                row('시험3', **{'클라이언트 연결': [test['id']]}), row('실제 추가')]
        value = overview(rows, [customer, test], TODAY)
        self.assertEqual(value['covered_rows'], 1)
        self.assertEqual(value['clients'][0]['extra_tasks'], 1)

    def test_missing_stages_and_unknown_status_are_unconfirmed(self):
        rows = reel()
        rows[0]['properties']['하위 항목'].pop()
        c = overview(rows[:-1], [], TODAY)['clients'][0]
        self.assertEqual(c['stage_counts'], {'미확인': 1})
        self.assertIn('네 제작 단계', c['issues'][0]['message'])
        rows = reel()
        rows[1]['properties']['작업 상태'] = None
        c = overview(rows, [], TODAY)['clients'][0]
        self.assertEqual(c['stage_counts'], {'미확인': 1})

    def test_wrong_client_link_does_not_produce_normal_stage_counts(self):
        rows = reel()
        rows[1]['properties']['클라이언트'] = '다른 고객'
        c = overview(rows, [], TODAY)['clients'][0]
        self.assertEqual(c['stage_counts'], {'미확인': 1})
        self.assertIn('고객 연결', c['issues'][0]['message'])

    def test_upload_without_evidence_requests_record_check_not_reupload(self):
        rows = reel(('완료',)*4)
        c = overview(rows, [], TODAY)['clients'][0]
        self.assertEqual(c['priority']['action'], '게시일 기록 확인')
        self.assertEqual(c['recorded_uploads'], 0)
        rows[0]['properties']['실제 게시일'] = '2026-10-15'
        self.assertEqual(overview(rows, [], TODAY)['clients'][0]['recorded_uploads'], 0)
        rows[0]['properties']['실제 게시일'] = '2026-10-14'
        self.assertEqual(overview(rows, [], TODAY)['clients'], [])

    def test_korean_timezone_invalid_dates_and_missing_clients(self):
        rows = [row('당일', '2026-10-13T16:00:00Z', client=None), row('잘못된 기한', 'bad')]
        clients = overview(rows, [], TODAY)['clients']
        missing = next(c for c in clients if c['client'] == '고객 미지정')
        self.assertEqual(missing['priority']['due'], '2026-10-14')
        invalid = next(c for c in clients if c['client'] == '고객A')
        self.assertEqual(invalid['undated'], 1)
        self.assertIn('기한 형식', invalid['issues'][0]['message'])

    def test_orphan_editing_does_not_invent_independent_delay(self):
        r = row('편집디렉팅', '2026-10-01', **{'상위 항목': [str(uuid4())]})
        c = overview([r], [], TODAY)['clients'][0]
        self.assertEqual(c['overdue'], [])
        self.assertIsNone(c['priority']['due'])

    def test_missing_script_deadline_still_uses_explicit_upload_target(self):
        rows = reel()
        rows[0]['properties']['마감일'] = '2026-10-13'
        rows[1]['properties']['마감일'] = None
        c = overview(rows, [], TODAY)['clients'][0]
        self.assertEqual(c['priority']['due'], '2026-10-13')
        self.assertEqual(c['priority']['due_type'], '게시 목표')
        self.assertEqual(c['priority']['days_overdue'], 1)
        self.assertIn('#01', render_overview(overview(rows, [], TODAY)))

    def test_script_later_than_upload_goal_is_reported_as_conflict(self):
        rows = reel()
        rows[1]['properties']['마감일'] = '2026-10-20'
        c = overview(rows, [], TODAY)['clients'][0]
        self.assertEqual(c['priority']['due'], '2026-10-19')
        self.assertEqual(c['priority']['due_type'], '게시 목표')
        self.assertTrue(any('늦음' in i['message'] for i in c['issues']))

    def test_data_container_is_not_a_task_but_explicit_data_work_is(self):
        value = overview([row('DATA', status=None), row('DATA', '2026-10-14')], [], TODAY)
        self.assertEqual(value['reference_rows'], 1)
        self.assertEqual(value['clients'][0]['extra_tasks'], 1)

    def test_duplicate_generation_keys_stop_normal_counts(self):
        rows = [row('장소', **{'일정 생성 키': 'same'}), row('원고', **{'일정 생성 키': 'same'})]
        with self.assertRaises(ValueError):
            overview(rows, [], TODAY)

    def test_zero_or_missing_reel_number_never_looks_like_normal_progress(self):
        for title in ('릴스00_마감', '릴스_마감'):
            rows = reel()
            rows[0]['properties']['작업명'] = title
            value = overview(rows, [], TODAY)
            self.assertEqual(value['clients'][0]['stage_counts'], {'미확인': 1})
            self.assertEqual(value['clients'][0]['priority']['action'], '릴스 번호 확인')
            self.assertNotIn('#00', render_overview(value))

    def test_duplicate_rows_rejected_and_input_preserved(self):
        rows = reel()
        before = deepcopy(rows)
        overview(rows, [], TODAY)
        self.assertEqual(rows, before)
        with self.assertRaises(ValueError):
            overview([rows[0], rows[0]], [], TODAY)
