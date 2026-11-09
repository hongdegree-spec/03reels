import unittest
import json
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch
from datetime import datetime, timedelta
from search_two_stage import KST, aggregate, evaluate, collect

class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 10, 2, 21, tzinfo=KST)

    def row(self, code, views, age=10, **extra):
        return dict(code=code, url='https://www.instagram.com/reel/'+code+'/',
                    views=views, published_timestamp=(self.now-timedelta(days=age)).timestamp(),
                    media_type='video', **extra)

    def test_two_stage_threshold_and_twenty_limit(self):
        rows=[self.row(str(i), 500000 if i<3 else 200000) for i in range(25)]
        got=evaluate(rows,self.now)
        self.assertTrue(got['passed'])
        self.assertEqual((got['count_300k'],got['count_500k']),(3,3))
        self.assertEqual(len(got['stage2']),20)

    def test_fail_cannot_collect_stage_two(self):
        rows=[self.row(str(i),300000 if i<2 else 299999) for i in range(10)]
        rows += [self.row('later'+str(i),1000000) for i in range(10)]
        got=evaluate(rows,self.now)
        self.assertFalse(got['passed'])
        self.assertEqual(got['stage2'],[])

    def test_invalid_dates_unknown_views_and_duplicates(self):
        rows=[self.row('old',900000,400),self.row('future',900000,-1),self.row('unknown',None)]
        rows += [self.row('same',500000)]*5
        got=evaluate(rows,self.now)
        self.assertEqual(got['count_300k'],1)
        self.assertEqual(got['sample_count'],4)

    def test_dedup_sources_and_age_floor(self):
        rows=[self.row('recent',200000,0.1),self.row('old',1000000,100)]
        ranked=aggregate([{'query':'a','stage2':rows},{'query':'b','stage2':rows[:1]}],self.now)
        self.assertEqual(len(ranked),2)
        self.assertEqual(ranked[0]['views_per_day'],200000)
        self.assertEqual(ranked[0]['queries'],['a','b'])

    def test_partial_sample_stays_pending(self):
        got=evaluate([self.row(str(i),900000) for i in range(3)],self.now)
        self.assertEqual(got['verdict'],'pending')
        self.assertFalse(got['passed'])
        self.assertFalse(got['strong_pass'])
        self.assertEqual(got['stage2'],[])

    def test_resume_rejects_different_page_without_browser_calls(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'result.json'
            config = {'topic': '소재', 'notion_page': 'original', 'queries': ['검색']}
            saved = dict(config, queries_planned=config['queries'], searches=[], status='stopped')
            output.write_text(json.dumps(saved))
            browser = Mock()
            with self.assertRaises(ValueError):
                collect(dict(config, notion_page='other'), output, resume=True, browser=browser)
            browser.assert_not_called()
            self.assertEqual(json.loads(output.read_text()), saved)

    def test_intermediate_unchanged_viewport_does_not_end_stage_two(self):
        rows = [self.row(str(i), 900000) for i in range(20)]
        url = 'https://www.instagram.com/explore/search/keyword/?q=topic'
        frames = [json.dumps({'url': url, 'text': '', 'items': rows[:15],
                              'viewport': {'top': top, 'height': 600, 'total': 3000}})
                  for top in (0, 500)]
        frames.append(json.dumps({'url': url, 'text': '', 'items': rows,
                                 'viewport': {'top': 1000, 'height': 600, 'total': 3000}}))
        browser = Mock(side_effect=['ok', 'ok', frames[0], 'scrolled', frames[1], 'scrolled', frames[2]])
        with tempfile.TemporaryDirectory() as directory, patch('search_two_stage.time.sleep'):
            result = collect({'topic': '', 'notion_page': 'page', 'queries': ['topic']},
                             Path(directory) / 'result.json', browser=browser)
        self.assertEqual(result['searches'][0]['status'], 'complete')
        self.assertEqual(len(result['searches'][0]['items']), 20)

    def test_unchanged_bottom_stops_with_partial_evidence(self):
        rows = [self.row(str(i), 900000) for i in range(15)]
        frame = json.dumps({'url': 'https://www.instagram.com/explore/search/keyword/?q=topic',
                            'text': '', 'items': rows, 'viewport': {'top': 2400, 'height': 600, 'total': 3000}})
        browser = Mock(side_effect=['ok', 'ok', frame, 'scrolled', frame])
        with tempfile.TemporaryDirectory() as directory, patch('search_two_stage.time.sleep'):
            result = collect({'topic': '', 'notion_page': 'page', 'queries': ['topic']},
                             Path(directory) / 'result.json', browser=browser)
        self.assertEqual(result['searches'][0]['status'], 'insufficient_results')
        self.assertEqual(len(result['searches'][0]['items']), 15)

    def test_resume_skips_completed_and_rechecks_partial_queries(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'result.json'
            config = {'topic': '소재', 'notion_page': 'original', 'queries': ['finished', 'partial']}
            complete = dict(evaluate([], self.now), query='finished', status='no_results')
            partial = dict(evaluate([], self.now), query='partial', status='insufficient_results')
            output.write_text(json.dumps(dict(config, queries_planned=config['queries'], searches=[complete, partial], status='stopped')))
            browser = Mock(side_effect=['navigated', 'reset', json.dumps({'url': 'https://www.instagram.com/explore/search/keyword/?q=partial', 'text': '결과 없음', 'items': []})])
            with patch('search_two_stage.time.sleep'):
                result = collect(config, output, resume=True, browser=browser)
            self.assertEqual(browser.call_count, 3)
            self.assertEqual(result['status'], 'complete')
            self.assertEqual([s['query'] for s in result['searches']], config['queries'])
            self.assertEqual(result['searches'][1]['status'], 'no_results')

if __name__=='__main__':
    unittest.main()

class HookSampleTests(unittest.TestCase):
    def test_hook_sample_collects_twenty_despite_failed_metrics(self):
        from search_two_stage import hook_manifest
        rows = [dict(code=str(i), url='https://www.instagram.com/reel/'+str(i)+'/',
                     media_type='video', views=None, published_timestamp=None) for i in range(20)]
        url = 'https://www.instagram.com/explore/search/keyword/?q=topic'
        browser = Mock(side_effect=['ok', 'ok', json.dumps({'url': url, 'text': '', 'items': rows})])
        with tempfile.TemporaryDirectory() as directory, patch('search_two_stage.time.sleep'):
            result = collect({'topic': 'topic', 'notion_page': 'page', 'queries': ['topic'], 'hook_sample': True},
                             Path(directory)/'result.json', browser=browser)
            self.assertEqual(len(hook_manifest(result)), 20)
            self.assertFalse(result['searches'][0]['passed'])
            self.assertEqual(result['ranked'], [])
            result['searches'][0]['items'].pop()
            with self.assertRaises(ValueError): hook_manifest(result)
