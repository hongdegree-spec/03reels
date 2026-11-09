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


if __name__ == '__main__':
    unittest.main()
