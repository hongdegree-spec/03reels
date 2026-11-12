import hashlib
import json
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from batch_extract import batch
from extract_reel import extract_reel
from reference_text import extraction_complete


class LocalMediaTests(unittest.TestCase):
    def receipt(self, path):
        return {'url': 'https://www.instagram.com/reel/LOCAL/', 'path': str(path),
                'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                'caption': '전체 캡션\n#원문', 'caption_source': 'Chrome caption copy',
                'observed_at': '2026-11-11T12:00:00+09:00'}

    def test_local_file_runs_existing_asr_without_network_and_preserves_caption(self):
        with tempfile.TemporaryDirectory() as directory:
            media = Path(directory) / 'source.mp4'
            media.write_bytes(b'local media fixture')
            receipt = self.receipt(media)
            model = unittest.mock.Mock()
            model.transcribe.return_value = (iter([types.SimpleNamespace(text=' 음성 원문 ')]), None)
            with patch('yt_dlp.YoutubeDL') as downloader, patch('extract_reel._load_model', return_value=model):
                value = extract_reel(receipt['url'], language='ko', local_media=receipt)
                downloader.assert_not_called()
            value['status'] = 'speech_extracted'
            self.assertTrue(extraction_complete(value))
            self.assertEqual(value['caption'], receipt['caption'])
            self.assertEqual(value['transcript'], '음성 원문')
            self.assertEqual(value['caption_state'], 'full_browser_caption')
            self.assertTrue(media.is_file())

    def test_wrong_identity_checksum_or_missing_caption_is_rejected_before_asr(self):
        with tempfile.TemporaryDirectory() as directory:
            media = Path(directory) / 'source.mp4'
            media.write_bytes(b'fixture')
            original = self.receipt(media)
            for change in ({'url': 'https://www.instagram.com/reel/OTHER/'},
                           {'sha256': '0' * 64}, {'caption': ''}, {'caption_source': ''},
                           {'observed_at': '2026-11-11T12:00:00'}):
                with self.subTest(change=change), patch('extract_reel._load_model') as model:
                    with self.assertRaises(ValueError):
                        extract_reel(original['url'], local_media={**original, **change})
                    model.assert_not_called()

    def test_batch_passes_explicit_file_and_reuses_successful_checkpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            media = Path(directory) / 'source.mp4'
            media.write_bytes(b'fixture')
            receipt = self.receipt(media)
            manifest = {'items': [{'code': 'LOCAL', 'url': receipt['url'], 'local_media': receipt}]}
            output = Path(directory) / 'corpus.json'
            value = {'url': receipt['url'], 'caption': receipt['caption'],
                     'caption_state': 'full_browser_caption', 'caption_source': receipt['caption_source'],
                     'observed_at': receipt['observed_at'], 'transcript': '전사',
                     'speech_quality': {'state': 'speech_extracted'}}
            with patch('batch_extract.extract_reel', return_value=value) as extract:
                batch(manifest, output)
                batch(manifest, output)
                extract.assert_called_once_with(receipt['url'], 'base', language=None,
                                                allow_partial=True, local_media=receipt)
            saved = json.loads(output.read_text())['LOCAL']
            self.assertNotIn('yt-dlp', saved['source'])
            self.assertTrue(extraction_complete(saved))
            for field in ('caption_source', 'observed_at'):
                self.assertFalse(extraction_complete({**saved, field: ''}))


if __name__ == '__main__':
    unittest.main()
