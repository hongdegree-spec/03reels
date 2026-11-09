import csv
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from reference_collector import Store, canonical, eligible, run, srt_time, analyze


class CollectorTests(unittest.TestCase):
    def test_filter_boundaries_and_unknowns(self):
        today = date(2026, 10, 2)
        for published, views, expected in [('2025-10-02', 300000, ('accepted', False)), ('2025-10-01', 500000, ('excluded', True)), ('2026-10-02', 500000, ('accepted', True)), ('2026-10-03', 900000, ('excluded', True)), ('2026-10-01', 299999, ('excluded', False)), ('2026-10-01', None, ('review', False))]:
            self.assertEqual(eligible(dict(published=published, views=views), today), expected)
        self.assertEqual(eligible({'published': '2023-02-28', 'views': 300000}, date(2024, 2, 29))[0], 'accepted')

    def test_canonical_dedup_persistence_and_export(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory))
            store.add('https://instagram.com/reels/ABC/?igsh=secret')
            store.add('https://www.instagram.com/reel/ABC/')
            self.assertEqual(len(store.rows()), 1)
            item = store.rows()[0]
            item.update(caption='=HYPERLINK("bad")', account='계정', views=500000)
            store.save(item, 'accepted')
            store.export()
            with (Path(directory) / 'references.csv').open(encoding='utf-8-sig') as f:
                exported = list(csv.DictReader(f))
            self.assertEqual(exported[0]['account'], '계정')
            self.assertTrue(exported[0]['caption'].startswith("'="))
            store.db.close()
            reopened = Store(Path(directory))
            self.assertEqual(reopened.rows()[0]['status'], 'accepted')
            reopened.db.close()

    def test_rejects_invalid_links(self):
        for url in ['https://evil.com/reel/A/', 'https://instagram.com/p/A/', 'https://instagram.com/reel/A/other', 'ftp://instagram.com/reel/A/']:
            with self.assertRaises(ValueError):
                canonical(url)

    def test_failure_stops_and_retry_resumes(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory))
            store.add('https://instagram.com/reel/A/')
            store.add('https://instagram.com/reel/B/')
            args = SimpleNamespace(data_dir=Path(directory), retry=False, delay=45, limit=10, metadata_only=True, ai_model=None)
            with patch('yt_dlp.YoutubeDL') as downloader, patch('reference_collector.pause'):
                downloader.return_value.__enter__.return_value.extract_info.side_effect = RuntimeError('429')
                run(args, store)
                self.assertEqual([r.get('status', 'pending') for r in store.rows()], ['failed', 'pending'])
                downloader.return_value.__enter__.return_value.extract_info.side_effect = None
                downloader.return_value.__enter__.return_value.extract_info.return_value = {'upload_date': date.today().strftime('%Y%m%d'), 'view_count': 500000}
                args.retry = True
                run(args, store)
                self.assertEqual(len(store.rows(('accepted',))), 2)
                args.retry = False
                # Metadata-only rerun must not download metadata again for accepted rows.
                downloader.reset_mock()
                run(args, store)
                downloader.assert_not_called()
            store.db.close()

    def test_srt_and_ai_validation(self):
        self.assertEqual(srt_time(61.125), '00:01:01,125')
        with patch('reference_collector.urlopen') as request:
            response = request.return_value.__enter__.return_value
            response.read.return_value = json.dumps({'message': {'content': json.dumps(dict(hook='시작', topic='주제', structure='구조', cta='확인 불가'))}}).encode()
            self.assertEqual(analyze({'transcript': '대본'}, 'test')['hook'], '시작')
            response.read.return_value = b'{"message":{"content":"{}"}}'
            with self.assertRaises(ValueError):
                analyze({}, 'test')


if __name__ == '__main__':
    unittest.main()
