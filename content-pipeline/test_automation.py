import copy
import json
import os
import struct
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

from graph_archive import archive_graph
from graph_capture import capture_graph, png_info
from jobs import Jobs
from model import Codex
from notion_api import Notion
from pipeline import Pipeline, load, save
from topics import topic_assignment, validate_materials
from test_pipeline import PID, page, FakeNotion
import test_pipeline as fixtures


def png(path):
    def chunk(name, value):
        return struct.pack('>I', len(value)) + name + value + struct.pack('>I', zlib.crc32(name + value))
    raw = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 100, 100, 8, 2, 0, 0, 0))
    raw += chunk(b'IDAT', zlib.compress((b'\0' + b'\xff' * 300) * 100)) + chunk(b'IEND', b'')
    Path(path).write_bytes(raw)
    return png_info(path)


class TopicTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.d = Path(self.temp.name)
        self.jobs = Jobs(self.d / 'jobs.sqlite3')
        self.p = page(); self.p['properties']['콘텐츠'] = ''
        self.jobs.observe(self.p, [PID]); self.p['properties']['작업 상태'] = '진행 중'
        self.rid = self.jobs.observe(self.p, [PID])['run_id']
        self.jobs.advance(self.rid, 'keywords'); self.jobs.advance(self.rid, 'collection')
        self.contexts = [dict(page(), id='client-source')]
        self.candidates = {'queries': [{'query': '수납', 'reason': '고객 자료'}],
            'materials': [{'topic': '현관 동선', 'queries': ['수납'], 'client_fit': '공간 컨설팅', 'context_ids': ['client-source']}]}
        self.selection = {'material': '현관 동선', 'topic': '외출 준비가 편해지는 현관 동선', 'reason': '내용·반응 확인', 'references': [{'code': 'ref'}]}
        self.collection = {'searches': [{'query': '수납', 'verdict': 'passed'}], 'ranked': [{'code': 'ref', 'queries': ['수납']}]}
        self.pool = {'ref': {'caption': '실제 원문'}}
    def tearDown(self):
        self.jobs.db.close(); self.temp.cleanup()
    def assignment(self):
        return topic_assignment(self.p, self.candidates, self.selection, self.collection, self.pool, self.contexts, self.jobs.get(self.rid))
    def test_validated_blank_topic_and_crash_recovery(self):
        a = self.assignment(); self.p['properties']['콘텐츠'] = a['topic']
        self.assertEqual(a['topic'], self.selection['topic'])
        self.assertEqual(a['material'], '현관 동선')
        self.jobs.accept_auto_topic(self.rid, self.p, a)
        self.jobs.accept_auto_topic(self.rid, self.p, a)
        self.jobs.check_input(self.rid, self.p)
    def test_no_source_or_passed_query_or_original_content(self):
        for key in ('source', 'query', 'caption'):
            with self.subTest(key=key):
                c = copy.deepcopy(self.candidates); col = copy.deepcopy(self.collection); pool = copy.deepcopy(self.pool)
                if key == 'source': c['materials'][0]['context_ids'] = ['other-client']
                if key == 'query': col['searches'][0]['verdict'] = 'failed'
                if key == 'caption': pool['ref'] = {'caption_excerpt': '요약'}
                with self.assertRaises(ValueError):
                    topic_assignment(self.p, c, self.selection, col, pool, self.contexts, self.jobs.get(self.rid))
    def test_existing_topic_and_user_override_are_protected(self):
        a = self.assignment(); self.p['properties']['콘텐츠'] = '사용자 소재'
        with self.assertRaises(ValueError): self.assignment()
        with self.assertRaises(ValueError): self.jobs.accept_auto_topic(self.rid, self.p, a)
    def test_uncollected_material_is_rejected(self):
        self.selection['material'] = '검증 안 한 소재'
        with self.assertRaises(ValueError): self.assignment()


class GraphTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.d = Path(self.temp.name)
        self.path = self.d / 'graph.png'
        self.graph = png(self.path) | {'path': str(self.path), 'queries': ['수납'], 'start': '2025-10-01',
            'end': '2026-10-01', 'captured_at': '2026-10-04T12:00:00+09:00', 'source_url': 'https://datalab.naver.com/keyword/trendResult.naver',
            'method': 'fixture', 'note': '모의 시험'}
        class DataNotion:
            def __init__(self): self.rows = []; self.uploads = self.appends = 0; self.client = '테스트 고객'
            def fetch(self, pid): return {'properties': {'작업명': 'DATA', '클라이언트': self.client}}
            def children(self, pid): return copy.deepcopy(self.rows)
            def upload_png(self, path): self.uploads += 1; return 'upload-id'
            def request(self, *args): return {'status': 'uploaded'}
            def append_blocks(self, pid, blocks): self.appends += 1; self.rows += copy.deepcopy(blocks)
        self.n = DataNotion()
    def tearDown(self): self.temp.cleanup()
    def archive(self):
        return archive_graph(self.n, 'data-id', '테스트 고객', 'https://www.notion.so/task', 'run-id', self.graph, self.d, load, save)
    def test_data_legend_uses_value_order_and_preserves_color_attribution(self):
        self.graph.update(queries=['낮음', '높음', '동률'], legend=[
            {'query': '낮음', 'color': 'rgb(0, 199, 60)'},
            {'query': '높음', 'color': 'rgb(252, 176, 45)'},
            {'query': '동률', 'color': 'rgb(147, 87, 250)'}], summary=[
            {'query': '낮음', 'mean_relative_index': 0},
            {'query': '높음', 'mean_relative_index': 49.885},
            {'query': '동률', 'mean_relative_index': 0}])
        self.archive()
        text = self.n.rows[2]['paragraph']['rich_text'][0]['text']['content']
        self.assertIn('1. 높음 (주황색) · 평균 49.885\n2. 낮음 (초록색) · 평균 0\n2. 동률 (보라색) · 평균 0', text)
        self.assertNotIn('rgb(', text)
        self.assertEqual(self.graph['legend'][0]['query'], '낮음')
        self.assertEqual(self.archive()['action'], 'already_archived')
    def test_data_ranking_rejects_missing_or_nonfinite_evidence(self):
        self.graph['legend'] = [{'query': '수납', 'color': 'rgb(0, 199, 60)'}]
        for summary in ([], [{'query': '다른 검색어', 'mean_relative_index': 50}],
                        [{'query': '수납', 'mean_relative_index': float('nan')} ]):
            self.graph['summary'] = summary
            with self.assertRaises(ValueError): self.archive()
        self.assertEqual(self.n.uploads, 0)
    def test_archive_once_and_reuse_after_crash(self):
        self.assertTrue(self.archive()['verified'])
        self.assertEqual(self.archive()['action'], 'already_archived')
        self.assertEqual((self.n.uploads, self.n.appends), (1, 1))
    def test_wrong_client_changed_file_and_partial_record_stop(self):
        self.n.client = '다른 고객'
        with self.assertRaises(ValueError): self.archive()
        self.n.client = '테스트 고객'; self.archive(); self.n.rows.pop()
        with self.assertRaises(ValueError): self.archive()
        self.path.write_bytes(self.path.read_bytes() + b'change')
        with self.assertRaises(ValueError): self.archive()
        self.assertEqual(self.n.appends, 1)
    def test_condition_edit_stops_duplicate_append(self):
        self.archive(); self.graph['end'] = '2026-09-01'
        with self.assertRaises(ValueError): self.archive()
        self.assertEqual(self.n.appends, 1)
    def test_append_failure_reuses_uploaded_file(self):
        with patch.object(self.n, 'append_blocks', side_effect=RuntimeError('offline')):
            with self.assertRaises(RuntimeError): self.archive()
        self.assertTrue(self.archive()['verified']); self.assertEqual(self.n.uploads, 1)
    def test_expired_upload_is_replaced_on_explicit_resume(self):
        save(self.d / 'graph-upload.json', {'upload_id': 'expired', 'sha256': self.graph['sha256']})
        with patch.object(self.n, 'request', return_value={'status': 'uploaded', 'expiry_time': '2020-01-01T00:00:00Z'}):
            self.assertTrue(self.archive()['verified'])
        self.assertEqual(self.n.uploads, 1)
        self.assertEqual(load(self.d / 'graph-upload.json')['upload_id'], 'upload-id')
    def test_actual_upload_uses_png_multipart_and_checks_status(self):
        n = Notion()
        with patch.object(n, 'request', side_effect=[{'id': 'upload'}, {'id': 'upload', 'status': 'uploaded'}]) as request:
            self.assertEqual(n.upload_png(self.path), 'upload')
            call = request.call_args_list[1].args
            self.assertEqual(call[:2], ('POST', 'file_uploads/upload/send'))
            self.assertIn(b'name="file"', call[2]); self.assertIn(self.path.read_bytes(), call[2])
            self.assertTrue(call[3].startswith('multipart/form-data; boundary='))
        with patch.object(n, 'request', side_effect=[{'id': 'upload'}, {'status': 'pending'}]):
            with self.assertRaises(RuntimeError): n.upload_png(self.path)
    def test_mismatched_graph_conditions_stop_before_capture(self):
        from unittest.mock import Mock
        b = Mock(); b.read.side_effect = [{}, {'url': 'https://datalab.naver.com', 'data': {
            'groups': 'other', 'visible': True, 'start': '2025-01-01', 'end': '2026-01-01'}}]
        with patch('graph_capture.subprocess.run') as capture:
            with self.assertRaises(ValueError): capture_graph(b, self.path, ['수납'])
            capture.assert_not_called()


class CodexTests(unittest.TestCase):
    def test_generation_has_no_service_credentials_and_requires_object(self):
        def run(command, **kwargs):
            self.assertEqual(kwargs['env'].get('NOTION_TOKEN'), None)
            self.assertEqual(kwargs['env'].get('NAVER_CLIENT_SECRET'), None)
            self.assertIn('features.shell_tool=false', command)
            self.assertIn('read-only', command)
            Path(command[command.index('--output-last-message') + 1]).write_text(json.dumps({'result_json': '{"ok":true}'}))
            return subprocess.CompletedProcess(command, 0)
        with patch.dict(os.environ, {'NOTION_TOKEN': 'test-only', 'NAVER_CLIENT_SECRET': 'test-only'}), patch('model.subprocess.run', side_effect=run):
            self.assertEqual(Codex('/fake/codex').generate('fixture'), {'ok': True})
    def test_failure_does_not_return_raw_stderr_or_retry(self):
        with patch('model.subprocess.run', return_value=subprocess.CompletedProcess([], 1, '', 'private material')) as run:
            with self.assertRaisesRegex(RuntimeError, 'Codex 작성 실패') as error:
                Codex('/fake/codex').generate('fixture')
            self.assertNotIn('private material', str(error.exception)); run.assert_called_once()


class ArchivePipelineTests(unittest.TestCase):
    def test_user_stops_during_ai_generation_before_external_collection(self):
        fixture = fixtures.PipelineTests(); fixture.setUp()
        try:
            fixture.seed(); (fixture.d / 'candidates.json').unlink()
            n = FakeNotion(fixture.current)
            class StopAI:
                def generate(self, prompt):
                    n.page['properties']['작업 상태'] = '대기'
                    return {'queries': [{'query': '테스트', 'reason': 'fixture'}]}
            with patch('pipeline.collect') as collect:
                r = Pipeline(fixture.config, fixture.jobs, n, StopAI()).process(fixture.rid, fixture.d)
                self.assertEqual(r['state'], 'waiting'); collect.assert_not_called()
                self.assertEqual(n.content_writes, 0)
        finally:
            fixture.tearDown()

    def test_blank_topic_runs_through_delivery_and_checkpoints(self):
        fixture = fixtures.PipelineTests(); fixture.setUp()
        try:
            fixture.jobs.cancel(fixture.rid, 'new blank-topic fixture')
            blank = copy.deepcopy(fixture.current); blank['properties']['콘텐츠'] = ''
            idle = copy.deepcopy(blank); idle['properties']['작업 상태'] = '대기'
            fixture.jobs.observe(idle, [PID])
            rid = fixture.jobs.observe(blank, [PID])['run_id']
            fixture.seed()
            context = dict(page(), id='client-source')
            save(fixture.d / 'contexts.json', [context])
            save(fixture.d / 'candidates.json', {'queries': [{'query': '테스트', 'reason': '고객 원고'}],
                'materials': [{'topic': '검증된 소재', 'queries': ['테스트'], 'client_fit': '고객 분야', 'context_ids': ['client-source']}]})
            collection = load(fixture.d / 'collection.json'); collection['topic'] = ''; save(fixture.d / 'collection.json', collection)
            selection = load(fixture.d / 'selection.json'); selection.update(material='검증된 소재', topic='검증된 소재의 최종 관점'); save(fixture.d / 'selection.json', selection)
            expected = copy.deepcopy(blank); expected['properties']['콘텐츠'] = '검증된 소재의 최종 관점'
            save(fixture.d / 'draft.json', fixture.draft(expected))
            class AutoNotion(FakeNotion):
                def assign_topic(self, pid, topic, client):
                    self.page['properties']['콘텐츠'] = topic
                    return self.fetch(pid)
            n = AutoNotion(blank)
            result = Pipeline(dict(fixture.config, auto_topic_if_empty=True), fixture.jobs, n).process(rid, fixture.d)
            self.assertEqual(result['state'], 'complete', result)
            self.assertEqual(n.page['properties']['콘텐츠'], '검증된 소재의 최종 관점')
            self.assertEqual(n.page['properties']['작업 상태'], '검토 요청')
            self.assertTrue(load(fixture.d / 'topic-assignment.json')['validated'])
        finally:
            fixture.tearDown()

    def test_rest_assign_topic_will_not_overwrite_user_input(self):
        n = Notion(); p = page('진행 중')
        with patch.object(n, 'fetch', return_value=p), patch.object(n, 'request') as request:
            with self.assertRaises(ValueError): n.assign_topic(PID, '자동 소재', '테스트 고객')
            request.assert_not_called()

    def test_requires_graph_from_same_queries_before_saving(self):
        with tempfile.TemporaryDirectory() as directory:
            config = {'archive_naver_graph': True, 'clients': {'테스트 고객': {'data_page_id': 'data'}}}
            p = page('진행 중')
            with patch('pipeline.archive_graph') as archive:
                with self.assertRaises(ValueError):
                    Pipeline(config, None, FakeNotion(p)).archive_trends(p, 'run', Path(directory), {'graph': {'queries': ['다른 소재']}}, ['수납'])
                archive.assert_not_called()


if __name__ == '__main__': unittest.main()
