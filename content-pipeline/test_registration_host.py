import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from types import SimpleNamespace

from jobs import Jobs
from pipeline import poll_once
from registration_host import parse_registration, register
from task_registration import registration_plan

TEXT = '릴스그룹 생성\n클라이언트: 이용혁 약사\n주제: 약 보관\n편수: 1\n방향: 보관 조건 확인\n제외사항: 효능 단정'


class HostNotion:
    def __init__(self): self.pages = {}; self.payloads = {}; self.markers = {}; self.writes = 0
    def prepare_reel_registration(self, request, source):
        return registration_plan(request, [{'properties': {'클라이언트': '이용혁', '작업명': '릴스04_마감'}}], source, True)
    def registration_find(self, source, client, key): return self.markers.get(key, [])
    def registration_create(self, payload):
        self.writes += 1; pid = f'00000000-0000-4000-8000-{self.writes:012d}'
        props = {}
        for name, value in payload['properties'].items():
            kind = next(iter(value))
            if kind in ('title', 'rich_text'): props[name] = ''.join(v['text']['content'] for v in value[kind])
            elif kind == 'select': props[name] = value[kind]['name']
            elif kind == 'relation': props[name] = ['https://app.notion.com/p/' + v['id'].replace('-', '') for v in value[kind]]
            elif kind == 'multi_select': props[name] = [v['name'] for v in value[kind]]
        self.pages[pid] = {'id': pid, 'data_source_id': 'source', 'title': props['작업명'], 'properties': props, 'body': '사용자 제공 정보'}
        self.payloads[pid] = copy.deepcopy(payload)
        key = payload['children'][-1]['paragraph']['rich_text'][0]['text']['content'].split(': ', 1)[1]
        self.markers[key] = [pid]
        if '상위 항목' in props:
            parent = next(k for k in self.pages if k.replace('-', '') == props['상위 항목'][0].rsplit('/', 1)[-1])
            self.pages[parent]['properties'].setdefault('하위 항목', []).append('https://app.notion.com/p/' + pid.replace('-', ''))
        return pid
    def registration_verify(self, pid, payload): return self.payloads[pid] == payload
    def fetch(self, pid): return copy.deepcopy(self.pages[pid])
    def update(self, payload): self.pages[payload['page_id']]['properties'].update(payload['properties'])


class HostTests(unittest.TestCase):
    def setUp(self):
        reporting = patch('pipeline.sync_reports', return_value={'state': 'reports_reconciled'})
        reporting.start(); self.addCleanup(reporting.stop)
        self.tmp = tempfile.TemporaryDirectory(); self.path = Path(self.tmp.name)
        self.jobs = Jobs(self.path / 'jobs.sqlite3'); self.notion = HostNotion()
        self.config = {'data_source_id': 'source', 'clients': {'이용혁': {'settings': ['settings'], 'fields': ['약사']}}, 'allowed_page_ids': []}
        self.cfg = {'slack': {'channel_id': 'C', 'approver_id': 'U'}}
        self.message = {'ts': '123.1', 'parent': 'B', 'user': 'U', 'text': TEXT}
        self.store = SimpleNamespace(directory=self.path)
    def tearDown(self): self.jobs.db.close(); self.tmp.cleanup()
    def test_owner_registration_four_stages_one_run_and_restart(self):
        result = register(self.store, self.message, self.cfg, self.config, self.notion, self.jobs)
        pid = result['videos'][0]['script_id']
        self.assertEqual(self.notion.writes, 5)
        self.assertEqual(self.notion.pages[pid]['properties']['작업 상태'], '진행 중')
        self.assertEqual(self.jobs.script_link(pid)['collaboration']['thread_id'], 'B')
        self.assertEqual(self.jobs.script_link(pid)['brief']['topic'], '약 보관')
        self.assertEqual(self.jobs.db.execute('SELECT count(*) FROM runs').fetchone()[0], 1)
        register(self.store, self.message, self.cfg, self.config, self.notion, self.jobs)
        self.assertEqual(self.notion.writes, 5)
        with patch('pipeline.Pipeline') as runner:
            runner.return_value.process.return_value = {'state': 'complete'}
            poll_once(self.config, self.jobs, self.notion, None)
            self.assertEqual(runner.return_value.process.call_count, 1)
    def test_pipeline_report_stays_in_original_thread_and_no_report_without_link(self):
        from pipeline import report_collaboration
        result = register(self.store, self.message, self.cfg, self.config, self.notion, self.jobs)
        pid = result['videos'][0]['script_id']
        rid = self.jobs.db.execute('SELECT id FROM runs').fetchone()[0]
        with patch('pipeline.report_current', return_value={'state': 'reported'}) as report:
            report_collaboration(self.jobs, pid, rid, '수집 중')
            report.assert_called_once_with(self.jobs, rid)
            with self.assertRaises(ValueError):
                report_collaboration(self.jobs, 'unlinked', rid, '수집 중')
            self.assertEqual(report.call_count, 1)
    def test_other_user_and_missing_client_block_without_create(self):
        for message, config in [({**self.message, 'user': 'other'}, self.config), (self.message, {**self.config, 'clients': {}})]:
            with self.assertRaises(ValueError): register(self.store, message, self.cfg, config, self.notion, self.jobs)
        self.assertEqual(self.notion.writes, 0)
    def test_status_questions_never_create_or_call_model(self):
        self.assertIsNone(parse_registration('릴스그룹 생성되는거야?', self.config['clients']))
        self.assertIsNone(parse_registration('이용혁 원고 진행 상황 알려줘', self.config['clients']))
    def test_missing_fields_duplicate_and_over_limit(self):
        for text in ['릴스그룹 생성\n주제: 약 보관', TEXT + '\n고객: 이용혁', TEXT.replace('편수: 1', '편수: 7')]:
            with self.assertRaises(ValueError): parse_registration(text, self.config['clients'])
    def test_missing_data_blocks_before_creation(self):
        self.config['archive_naver_graph'] = True
        with self.assertRaises(ValueError): register(self.store, self.message, self.cfg, self.config, self.notion, self.jobs)
        self.assertEqual(self.notion.writes, 0)
    def test_customer_mutation_blocks_common_poll(self):
        result = register(self.store, self.message, self.cfg, self.config, self.notion, self.jobs)
        self.notion.pages[result['videos'][0]['script_id']]['properties']['클라이언트'] = 'other'
        with self.assertRaises(ValueError): poll_once(self.config, self.jobs, self.notion, None)

    def test_pharmacist_draft_grounding_and_other_client_rejected(self):
        import json
        from slack_writing import validate_drafts
        page = {'id': 'script', 'properties': {'클라이언트': '이용혁'}}
        source = {'id': 'evidence', 'properties': {'클라이언트': '이용혁'}}
        context = {'targets': [page], 'sources': [source]}
        draft = {'page_id': 'script', 'script': {'대제목': '시험 제목', '후킹': '시험 후킹', '본문': '확인된 조건을 설명합니다.', 'CTA': '표시 사항을 확인해주세요.'},
                 'grounding': [{'sentence': '확인된 조건을 설명합니다.', 'source_id': 'evidence'}]}
        self.assertEqual(len(validate_drafts(json.dumps([draft]), context)), 1)
        context['sources'][0]['properties']['클라이언트'] = '다른 약사'
        with self.assertRaises(ValueError): validate_drafts(json.dumps([draft]), context)
        context['sources'][0]['properties']['클라이언트'] = '이용혁'
        draft['grounding'][0]['sentence'] = '대본에 없는 효능 단정'
        with self.assertRaises(ValueError): validate_drafts(json.dumps([draft]), context)

    def test_live_client_missing_returns_actionable_question_without_db_open(self):
        from slack_writing import WritingRunner
        with patch('slack_writing.load', return_value={**self.config, 'clients': {}}), patch('jobs.Jobs') as jobs:
            result = WritingRunner(self.notion).run(self.store, self.message, self.cfg, Mock())
            self.assertEqual(result['status'], 'needs_input')
            self.assertIn('이용혁', result['question'])
            jobs.assert_not_called()
