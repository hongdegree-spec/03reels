import unittest
from unittest.mock import Mock

from task_registration import registration_plan
from notion_api import Notion


def request(**values):
    return {'intent': 'create', 'client': '고객', 'topic': '주방칼', 'original': '주방칼 릴스 두 편',
            'count': 2, 'request_id': '123.1', 'channel_id': 'C1', 'thread_id': '123.1',
            'user_id': 'U1', **values}


def page(number, client='고객'):
    return {'id': str(number), 'properties': {'작업명': f'릴스{number:02d}_마감', '클라이언트': client}}


class RegistrationTests(unittest.TestCase):
    def test_client_max_and_four_stages_with_original_and_no_invented_deadline(self):
        plan = registration_plan(request(), [page(7), page(12), page(2)], 'source', True)
        self.assertEqual([v['number'] for v in plan['videos']], [13, 14])
        video = plan['videos'][0]
        self.assertEqual(video['parent']['properties']['작업명']['title'][0]['text']['content'], '릴스13_마감')
        self.assertNotIn('마감일', video['parent']['properties'])
        self.assertEqual(len(video['children']), 4)
        for child in video['children']:
            self.assertEqual(child['properties']['작업 상태']['select']['name'], '대기')
            self.assertEqual(child['properties']['상위 항목']['relation'], [{'id': '$parent_id'}])
        self.assertIn('사용자 제공 정보', str(video['children'][0]))
        self.assertIn('주방칼 릴스 두 편', str(video['children'][0]))
        self.assertEqual(plan['collaboration']['thread_id'], '123.1')

    def test_historical_duplicates_use_client_max_without_modifying_existing_groups(self):
        pages = [page(26, '이용혁') for _ in range(4)] + [page(35, '이용혁')]
        plan = registration_plan(request(client='이용혁'), pages, 'source', True)
        self.assertEqual([v['number'] for v in plan['videos']], [36, 37])
        self.assertEqual(len(pages), 5)

    def test_wrong_client_incomplete_and_non_create_blocked(self):
        cases = [(request(), [page(7, '다른 고객')], True),
                 (request(), [page(7)], False), (request(intent='status'), [page(7)], True),
                 (request(existing_page_id='existing'), [page(7)], True),
                 (request(count=True), [page(7)], True), (request(), [], True)]
        for req, pages, complete in cases:
            with self.subTest(req=req, pages=pages), self.assertRaises(ValueError):
                registration_plan(req, pages, 'source', complete)

    def test_retry_key_stable_but_correction_invalidates_input(self):
        original = registration_plan(request(), [page(7)], 'source', True)
        self.assertEqual(original, registration_plan(request(), [page(7)], 'source', True))
        changed = registration_plan(request(topic='칼 관리'), [page(7)], 'source', True)
        self.assertEqual(original['videos'][0]['registration_key'], changed['videos'][0]['registration_key'])
        self.assertNotEqual(original['input_sha256'], changed['input_sha256'])

    def test_explicit_deadline_only_on_parent(self):
        plan = registration_plan(request(deadline='2026-10-24'), [page(7)], 'source', True)
        self.assertEqual(plan['videos'][0]['parent']['properties']['마감일'], {'date': {'start': '2026-10-24'}})
        self.assertTrue(all('마감일' not in x['properties'] for x in plan['videos'][0]['children']))
        with self.assertRaises(ValueError):
            registration_plan(request(deadline='어제'), [page(7)], 'source', True)

    def test_paginated_read_includes_later_max_without_network_or_writes(self):
        notion = Notion()
        def raw(n):
            return {'id': str(n), 'parent': {'data_source_id': 'source'}, 'properties': {
                '작업명': {'type': 'title', 'title': [{'plain_text': f'릴스{n:02d}_마감'}]},
                '클라이언트': {'type': 'select', 'select': {'name': '고객'}}}}
        notion.request = Mock(side_effect=[{'results': [raw(7)], 'has_more': True, 'next_cursor': 'next'},
                                          {'results': [raw(15)], 'has_more': False}])
        plan = notion.prepare_reel_registration(request(), 'source')
        self.assertEqual(plan['videos'][0]['number'], 16)
        self.assertEqual(notion.request.call_count, 2)
        self.assertEqual(notion.request.call_args.args[2]['start_cursor'], 'next')
        self.assertTrue(all(c.args[1] == 'data_sources/source/query' for c in notion.request.call_args_list))

    def test_query_failure_and_bad_cursor_never_allocate(self):
        notion = Notion()
        for response in ({'results': [], 'has_more': True, 'next_cursor': None},
                         {'results': [], 'has_more': False, 'request_status': {'incomplete_reason': 'limit'}}):
            notion.request = Mock(return_value=response)
            with self.assertRaises(ValueError): notion.prepare_reel_registration(request(), 'source')
        notion.request = Mock(side_effect=RuntimeError('접근 실패'))
        with self.assertRaises(RuntimeError): notion.prepare_reel_registration(request(), 'source')


if __name__ == '__main__':
    unittest.main()
