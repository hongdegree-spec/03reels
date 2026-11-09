from copy import deepcopy
from datetime import date
import tempfile
import unittest
from unittest.mock import patch

from adhoc import task_plan, register_tasks
from notion_gateway import Gateway, encode
from service import Service
from state import State
from test_service import FakeNotion


class AdhocTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.state = State(self.directory.name)
        self.api = FakeNotion()
        self.gateway = Gateway({'work_source_id': self.api.work, 'client_source_id': self.api.clients}, self.api)
        self.gateway.connect()
        self.request = {'request_id': 'slack-thread-test', 'tasks': [
            {'key': 'location', 'client': '추가 고객', 'title': '촬영 장소 준비',
             'due': '2026-10-13', 'details': '촬영 장소 확인 및 준비'}]}

    def tearDown(self):
        self.directory.cleanup()

    def test_create_reuse_all_properties_and_no_production_start(self):
        first = register_tasks(self.request, self.gateway, self.state)
        self.assertEqual(first, register_tasks(self.request, self.gateway, self.state))
        self.assertEqual(self.api.work_creates, 1)
        page = self.gateway.page(first['ids'][0], self.gateway.source, None)
        self.assertEqual(page['properties']['콘텐츠'], '촬영 장소 확인 및 준비')
        self.assertEqual(page['properties']['작업 상태'], '대기')
        self.assertNotIn('계약기간 ID', page['properties'])

    def test_known_id_survives_query_index_lag_after_verification_failure(self):
        with patch.object(self.gateway, 'verify', return_value=False):
            with self.assertRaises(ValueError):
                register_tasks(self.request, self.gateway, self.state)
        with patch.object(self.gateway, 'find', side_effect=AssertionError('ID가 있으면 목록 조회 불필요')):
            result = register_tasks(self.request, self.gateway, self.state)
        self.assertEqual(result['count'], 1)
        self.assertEqual(self.api.work_creates, 1)

    def test_lost_response_and_delayed_query_never_recreates(self):
        self.api.lose_on = 1
        with self.assertRaises(RuntimeError):
            register_tasks(self.request, self.gateway, self.state)
        with patch.object(self.gateway, 'find', return_value=[]):
            with self.assertRaises(RuntimeError):
                register_tasks(self.request, self.gateway, self.state)
        self.assertEqual(self.api.work_creates, 1)
        recovered = register_tasks(self.request, self.gateway, self.state)
        self.assertEqual(recovered['count'], 1)
        self.assertEqual(self.api.work_creates, 1)

    def test_changed_request_and_remote_human_edit_are_preserved(self):
        result = register_tasks(self.request, self.gateway, self.state)
        changed = deepcopy(self.request)
        changed['tasks'][0]['due'] = '2026-10-15'
        with self.assertRaises(ValueError):
            register_tasks(changed, self.gateway, self.state)
        page = self.api.pages[result['ids'][0]]
        page['properties']['콘텐츠'] = {'type': 'rich_text', **encode('rich_text', '사용자가 수정한 내용')}
        with self.assertRaises(ValueError):
            register_tasks(self.request, self.gateway, self.state)
        self.assertEqual(self.api.work_creates, 1)

    def test_duplicate_remote_keys_block_creation(self):
        with patch.object(self.gateway, 'find', return_value=['one', 'two']):
            with self.assertRaises(ValueError):
                register_tasks(self.request, self.gateway, self.state)
        self.assertEqual(self.api.work_creates, 0)

    def test_invalid_date_duplicate_keys_limit_and_preview_without_writes(self):
        task_plan(self.request, self.gateway.source)
        self.assertEqual(self.api.work_creates, 0)
        bad = deepcopy(self.request)
        for tasks in ([], bad['tasks'] * 21, bad['tasks'] * 2):
            with self.assertRaises(ValueError):
                task_plan({**bad, 'tasks': tasks}, self.gateway.source)
        bad['tasks'][0]['due'] = '2026-02-30'
        with self.assertRaises(ValueError):
            task_plan(bad, self.gateway.source)

    def test_report_includes_unlinked_extra_tasks_and_is_read_only(self):
        register_tasks(self.request, self.gateway, self.state)
        before = deepcopy(self.api.pages)
        report = Service(self.gateway, self.state).report(date(2026, 10, 14))
        self.assertIn('추가 고객', report['text'])
        self.assertIn('촬영 장소 준비 1건', report['text'])
        self.assertIn('1일 지연', report['text'])
        self.assertEqual(self.api.pages, before)
        with patch.object(self.gateway, 'all_work', side_effect=RuntimeError('조회 미확인')):
            failed = Service(self.gateway, self.state).report(date(2026, 10, 14))
        self.assertIn('기존·추가 업무: 조회·집계 확인 실패', failed['text'])
        self.assertIsNone(failed['overview'])
