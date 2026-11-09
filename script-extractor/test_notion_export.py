import io
import json
import unittest
from datetime import datetime
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from zoneinfo import ZoneInfo

from notion_export import ROOT, NotionClient, api_properties, payload, properties, rich_text, sync


class NotionExportTests(unittest.TestCase):
    def setUp(self):
        self.samples = json.loads((ROOT / 'notion_samples.json').read_text(encoding='utf-8'))

    def test_samples_marked_and_no_fake_links(self):
        prepared = payload(self.samples, 'test-source')
        self.assertEqual(prepared['parent']['data_source_id'], 'test-source')
        rows = [p['properties'] for p in prepared['pages']]
        self.assertEqual([r['50만 이상'] for r in rows], ['__NO__', '__YES__'])
        for row in rows:
            self.assertEqual(row['샘플'], '__YES__')
            self.assertEqual(row['처리 상태'], '샘플')
            self.assertIsNone(row['릴스 링크'])
            self.assertTrue(row['이름'].startswith('[샘플]'))
            self.assertTrue(row['수집 키'].startswith('sample:'))

    def test_actual_metadata_and_missing_metrics(self):
        item = {'url': 'https://instagram.com/reels/ABC/?igsh=x', 'published': datetime.now(ZoneInfo('Asia/Seoul')).date().isoformat(), 'views': 500000, 'status': 'accepted'}
        flat = properties(item)
        api = api_properties(flat)
        self.assertEqual(flat['수집 키'], 'https://www.instagram.com/reel/ABC/')
        self.assertFalse(api['샘플']['checkbox'])
        self.assertIsNone(api['좋아요']['number'])
        self.assertTrue(api['50만 이상']['checkbox'])
        self.assertEqual(api['게시일']['date']['start'], item['published'])
        for change in [{'views': None}, {'status': 'failed'}, {'published': '2020-01-01'}]:
            with self.assertRaises(ValueError):
                properties({**item, **change})

    def test_long_text_split_without_loss(self):
        text = '한글🙂' * 2000
        chunks = rich_text(text)
        self.assertEqual(''.join(c['text']['content'] for c in chunks), text)
        self.assertTrue(all(len(c['text']['content'].encode('utf-16-le')) // 2 <= 2000 for c in chunks))

    def test_create_then_update_by_remote_key(self):
        prepared = payload(self.samples[:1], 'test-source')
        client = Mock()
        client.request.side_effect = [{'results': [], 'has_more': False}, {'id': 'new'}, {'results': [{'id': 'new'}], 'has_more': False}, {'id': 'new'}]
        self.assertEqual(sync(prepared, client), {'created': 1, 'updated': 0})
        self.assertEqual(sync(prepared, client), {'created': 0, 'updated': 1})
        self.assertEqual(client.request.call_args_list[-1].args[:2], ('PATCH', 'pages/new'))
        self.assertEqual(client.request.call_args_list[0].args[2]['filter']['rich_text']['equals'], self.samples[0]['sample_id'])

    def test_duplicate_remote_key_stops(self):
        client = Mock()
        client.request.return_value = {'results': [{'id': 'a'}, {'id': 'b'}]}
        with self.assertRaises(ValueError):
            sync(payload(self.samples[:1], 'source'), client)
        self.assertEqual(client.request.call_count, 1)

    def test_http_error_no_repeat_and_no_token_leak(self):
        client = NotionClient('secret-test-token')
        error = HTTPError('https://api.notion.com', 429, '', {'Retry-After': '60'}, io.BytesIO(b'private response'))
        with patch('notion_export.time.sleep'), patch('notion_export.urlopen', side_effect=error) as send:
            with self.assertRaises(RuntimeError) as caught:
                client.request('POST', 'pages', {})
            self.assertNotIn('secret-test-token', str(caught.exception))
            self.assertIn('60', str(caught.exception))
            send.assert_called_once()


if __name__ == '__main__':
    unittest.main()
