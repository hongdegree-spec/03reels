import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from pipeline import Pipeline, save
from creative_plan import validate_plan


class CreativeIntegrationTests(unittest.TestCase):
    def test_short_hook_sample_stops_before_extraction_and_generation(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            collection = {'status': 'complete', 'topic': '주제', 'notion_page': 'page',
                          'queries_planned': ['검색'], 'hook_sample': True,
                          'searches': [{'items': []}]}
            save(d / 'hook-collection.json', collection)
            pipe = Pipeline({'content_first': True}, None, None)
            pipe.ask = Mock(return_value={'queries': [{'query': '검색', 'reason': '주제'}]})
            with patch('pipeline.extract_corpus') as extract:
                with self.assertRaisesRegex(ValueError, '20개 미확보'):
                    pipe.plan_creative(d, {'url': 'page'}, {'topic': '주제'}, '고객')
                extract.assert_not_called()
            self.assertEqual(pipe.ask.call_count, 1)

    def test_valid_sample_reuses_existing_extractor_and_validates_generated_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            rows = [{'code': str(i), 'url': 'https://www.instagram.com/reel/'+str(i)+'/', 'search_rank': i+1} for i in range(20)]
            save(d / 'hook-collection.json', {'status': 'complete', 'topic': '주제', 'notion_page': 'page',
                  'queries_planned': ['검색'], 'hook_sample': True, 'searches': [{'items': rows}]})
            save(d / 'corpus.json', {})
            save(d / 'content-analysis.json', {'references': []})
            corpus = {str(i): {'caption': '실제 원문', 'transcript': ''} for i in range(20)}
            sources = [{'code': '0', 'field': 'caption', 'quote': '실제 원문'}]
            plan = {'hooks': [{'id': str(i), 'text': '후킹'+str(i), 'approach': '접근', 'screen': '제안', 'promise': '약속', 'sources': sources} for i in range(10)],
                    'recommended_hooks': ['0','1','2'], 'selected_hook': '0',
                    'structures': [{'id': str(i), 'name': '비교', 'explanatory': False, 'reason': '이유', 'requirements': ['1인'], 'scenes': [{'beat': '비교', 'fact_ids': []}]} for i in range(3)],
                    'selected_structure': '0', 'structure_scan': {'status': 'unverified', 'reason': '첫 화면 미확인', 'notion_status': 'unavailable'},
                    'reference_roles': [{'code': '0', 'role': 'hook', 'application': '후킹'}],
                    'cta': {'kind': 'save', 'text': '저장하세요', 'reason': '실행'}}
            pipe = Pipeline({'content_first': True, 'search_delay': 30}, None, None)
            pipe.ask = Mock(side_effect=[{'queries': [{'query': '검색', 'reason': '이유'}]}, plan])
            with patch('pipeline.extract_corpus', return_value=corpus) as extract:
                self.assertEqual(pipe.plan_creative(d, {'url': 'page'}, {'topic': '주제'}, '고객'), plan)
                self.assertEqual(extract.call_args.args[0], rows)
            self.assertIn('첫 화면/자막 미확인', pipe.ask.call_args.args[2])
