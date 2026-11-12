import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from batch_extract import batch


class BatchAccessTests(unittest.TestCase):
    def test_audience_restriction_stops_before_next_url_and_preserves_success(self):
        manifest = {'items': [{'code': c, 'url': f'https://www.instagram.com/reel/{c}/'}
                              for c in ('SAVED', 'BLOCKED', 'NEXT')], 'delay': 30}
        saved = {'url': manifest['items'][0]['url'], 'caption': '원문',
                 'caption_state': 'full_description',
                 'transcript': '전사', 'status': 'speech_extracted'}
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'corpus.json'
            output.write_text(json.dumps({'SAVED': saved}))
            with patch('batch_extract.extract_reel', side_effect=RuntimeError(
                    "This content isn't available to everyone: It can't be seen by certain audiences.")) as extract:
                with self.assertRaisesRegex(RuntimeError, '접근 제한'):
                    batch(manifest, output)
            extract.assert_called_once_with(manifest['items'][1]['url'], 'base',
                                            language=None, allow_partial=True)
            records = json.loads(output.read_text())
            self.assertEqual(records['SAVED'], saved)
            self.assertEqual(records['BLOCKED']['status'], 'access_blocked')
            self.assertNotIn('NEXT', records)
            with patch('batch_extract.extract_reel') as retry:
                with self.assertRaisesRegex(RuntimeError, '접근 제한 체크포인트'):
                    batch(manifest, output)
                retry.assert_not_called()

    def test_new_items_run_asr_and_success_is_reused_without_redownload(self):
        manifest = {'items': [{'code': 'a', 'url': 'https://www.instagram.com/reel/a/'}]}
        value = {'url': manifest['items'][0]['url'], 'caption': '전체 캡션',
                 'caption_state': 'full_description', 'transcript': '음성 원문',
                 'segments': [], 'speech_quality': {'model': 'base', 'state': 'speech_extracted'}}
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'corpus.json'
            with patch('batch_extract.extract_reel', return_value=value) as extract:
                first = batch(manifest, output)
                self.assertEqual(batch(manifest, output), first)
                extract.assert_called_once()
            self.assertEqual(first['a']['transcript'], '음성 원문')

    def test_asr_failure_is_preserved_and_cannot_be_a_successful_batch(self):
        manifest = {'items': [{'code': 'a', 'url': 'https://www.instagram.com/reel/a/'}]}
        value = {'url': manifest['items'][0]['url'], 'caption': '캡션',
                 'caption_state': 'full_description', 'transcript': '',
                 'speech_quality': {'state': 'speech_failed', 'warnings': ['speech_failed']}}
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'corpus.json'
            with patch('batch_extract.extract_reel', return_value=value):
                with self.assertRaisesRegex(RuntimeError, '추출 미완료'):
                    batch(manifest, output)
            self.assertEqual(json.loads(output.read_text())['a']['status'], 'speech_failed')
            with patch('batch_extract.extract_reel') as retry:
                with self.assertRaisesRegex(ValueError, '기존 추출 미완료'):
                    batch(manifest, output)
                retry.assert_not_called()


if __name__ == '__main__':
    unittest.main()
