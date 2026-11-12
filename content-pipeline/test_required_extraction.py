import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from research import corpus_coverage, extract_corpus, extract_selected


def original(code='a'):
    return {'url': f'https://www.instagram.com/reel/{code}/',
            'caption': '캡션 전문', 'caption_state': 'full_description',
            'transcript': '실제 자동 전사', 'status': 'speech_extracted',
            'speech_quality': {'state': 'speech_extracted', 'model': 'base',
                               'warnings': ['raw_asr_unverified']}, 'segments': []}


class RequiredExtractionTests(unittest.TestCase):
    def test_caption_only_blank_unknown_and_failed_asr_never_pass_coverage(self):
        items = [{'code': 'a', 'url': original()['url']}]
        for change in ({'status': 'caption_observed'}, {'transcript': ''},
                       {'status': 'unknown'}, {'status': 'speech_failed_caption_unverified'},
                       {'speech_quality': {'state': 'speech_failed'}},
                       {'caption_state': 'description_empty'}):
            with self.subTest(change=change):
                self.assertFalse(corpus_coverage(items, {'a': original() | change})['complete'])

    def test_only_an_actual_asr_no_speech_result_counts_as_a_completed_attempt(self):
        silent = original() | {'transcript': '', 'status': 'no_speech_detected',
                              'speech_quality': {'state': 'no_speech_detected', 'model': 'base'}}
        items = [{'code': 'a', 'url': silent['url']}]
        self.assertTrue(corpus_coverage(items, {'a': silent})['complete'])
        for change in ({'speech_quality': {}}, {'segments': None}, {'transcript': '발화 있음'}):
            self.assertFalse(corpus_coverage(items, {'a': silent | change})['complete'])

    def test_all_candidates_use_existing_batch_and_success_checkpoints_are_reused(self):
        items = [{'code': c, 'url': original(c)['url']} for c in ('a', 'b')]
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / 'corpus.json'
            def run(command, **kwargs):
                self.assertTrue(command[0].endswith('script-extractor/.venv/bin/python'))
                self.assertTrue(command[1].endswith('script-extractor/batch_extract.py'))
                manifest = json.loads(Path(command[2]).read_text())
                self.assertEqual(manifest['items'], items)
                self.assertEqual(manifest['language'], 'ko')
                output.write_text(json.dumps({c: original(c) for c in ('a', 'b')}))
                return Mock(returncode=0)
            with patch('research.subprocess.run', side_effect=run) as execute:
                first = extract_corpus(items, output, settings={'language': 'ko'})
                self.assertEqual(extract_corpus(items, output), first)
                execute.assert_called_once()
            checkpoint = json.loads((output.parent / 'corpus-coverage.json').read_text())
            self.assertTrue(checkpoint['complete'])
            self.assertEqual(checkpoint['speech_full_asr'], 2)

    def test_complete_key_set_with_caption_only_does_not_trigger_retry_or_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / 'corpus.json'
            raw = {'a': original() | {'status': 'caption_observed', 'transcript': ''}}
            output.write_text(json.dumps(raw))
            before = output.read_bytes()
            with patch('research.subprocess.run') as execute:
                with self.assertRaisesRegex(ValueError, '전체 원문 수집 미완료'):
                    extract_corpus([{'code': 'a', 'url': original()['url']}], output)
                execute.assert_not_called()
            self.assertEqual(output.read_bytes(), before)

    def test_selected_extractor_preserves_actual_no_speech_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            silent = original() | {'transcript': '',
                                  'speech_quality': {'state': 'no_speech_detected', 'model': 'base'}}
            (directory / 'speech-a.json').write_text(json.dumps(silent))
            with patch('research.subprocess.run', return_value=Mock(returncode=0)):
                result = extract_selected({'references': [{'code': 'a'}]},
                                          {'a': {'url': silent['url']}}, directory / 'selected.json')
            self.assertEqual(result['a']['status'], 'no_speech_detected')


if __name__ == '__main__':
    unittest.main()
