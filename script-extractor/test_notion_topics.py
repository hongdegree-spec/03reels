import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from reference_collector import Store
from notion_export import ROOT
from notion_topics import escape, managed_section, sync_topics, topic_key, topic_payload


class TopicTests(unittest.TestCase):
    def setUp(self):
        self.items = json.loads((ROOT / 'notion_topic_samples.json').read_text())

    def test_many_references_one_page_dedup_and_highlight(self):
        prepared = topic_payload(self.items + self.items[:1], '옷장 정리', 'ds', True)
        self.assertEqual(len(prepared['pages']), 1)
        page = prepared['pages'][0]
        self.assertEqual(page['properties']['레퍼런스 수'], 2)
        self.assertEqual(page['properties']['50만 이상 수'], 1)
        self.assertEqual(page['content'].count('<columns>'), 2)
        self.assertIn('레퍼런스 정보', page['content'])
        self.assertIn('컨텐츠 구조', page['content'])
        self.assertLess(page['content'].index('620,000'), page['content'].index('350,000'))

    def test_original_tables_and_separate_analysis(self):
        page = topic_payload(self.items, '옷장 정리', 'ds', True)['pages'][0]
        self.assertIn('레퍼런스분석(옷장 정리)', page['content'])
        first = page['content'].split('<columns>')[1].split('</columns>')[0]
        left, right = first.split('<column ratio="60">')
        for label in ('좋아요', '댓글', '릴스 본문'):
            self.assertIn(label, left)
            self.assertNotIn('<td>' + label + '</td>', right)
        for label in ('대제목', '후킹', '본문', 'CTA'):
            self.assertIn('<td>' + label + '</td>', right)
        analysis = page['content'].split('### 요약·분석')[1].split('## 레퍼런스분석')[0]
        for label in ('후킹 분석', '대본 구조', 'CTA 분석'):
            self.assertNotIn('<td>' + label + '</td>', left + right)
            self.assertIn('<td>' + label + '</td>', analysis)
        self.assertIn(escape(self.items[1]['caption']), left)
        self.assertIn(escape(self.items[1]['transcript']), right)
        self.assertNotIn(escape(self.items[1]['title']), right)

    def test_empty_and_mixed_samples(self):
        self.assertEqual(topic_payload([], '주제', 'ds')['pages'], [])
        with self.assertRaises(ValueError):
            topic_payload(self.items, '주제', 'ds', False)
        self.assertEqual(topic_key('  옷장   정리 '), topic_key('옷장 정리'))
        self.assertNotEqual(topic_key('옷장 정리', True), topic_key('옷장 정리'))

    def test_untrusted_content_cannot_inject_blocks(self):
        text = escape('<page url="evil">x</page>\n## hi [link](bad)')
        self.assertNotIn('<page', text)
        self.assertNotIn('\n', text)
        self.assertIn('\\[', text)

    def test_remote_update_only_managed_section(self):
        prepared = topic_payload(self.items, '옷장 정리', 'ds', True)
        page = prepared['pages'][0]
        content = page['content']
        current = '사용자 원고\n' + content + '\n## 최종 수정본\n유지할 내용'
        client = Mock()
        client.request.side_effect = [{'results': [{'id': 'existing'}]}, {'markdown': current}, {}, {}]
        self.assertEqual(sync_topics(prepared, client), {'created': 0, 'updated': 1})
        update = client.request.call_args_list[2].args[2]['update_content']['content_updates'][0]
        self.assertEqual(update['old_str'], content)
        self.assertNotIn('최종 수정본', update['old_str'])
        self.assertEqual(managed_section(current, page['properties']['주제 키']), content)
        with self.assertRaises(ValueError):
            managed_section('사용자 원고만 있음', page['properties']['주제 키'])

    def test_new_topic_creates_single_page(self):
        client = Mock()
        client.request.side_effect = [{'results': []}, {'id': 'new'}]
        prepared = topic_payload(self.items, '옷장 정리', 'ds', True)
        self.assertEqual(sync_topics(prepared, client), {'created': 1, 'updated': 0})
        self.assertEqual(client.request.call_args.args[2]['markdown'].count('<columns>'), 2)

    def test_reel_can_belong_to_multiple_topics_without_duplicate(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory))
            store.add('https://instagram.com/reel/A/', topic='옷장 정리')
            store.add('https://instagram.com/reel/A/?share=x', topic='수납 팁')
            self.assertEqual(len(store.rows()), 1)
            self.assertEqual(store.rows()[0]['collection_topics'], ['옷장 정리', '수납 팁'])
            store.db.close()
