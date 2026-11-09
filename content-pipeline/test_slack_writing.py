import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from slack_writing import WritingRunner, draft_blocks, gather, store_draft, validate_drafts
from slack_dev import Store, command, poll, work

PID = '11111111-1111-4111-8111-111111111111'
PARENT = '22222222-2222-4222-8222-222222222222'
OWNER = 'U0123456789'
RESULT = {'status': 'review', 'summary': '검토할 결과', 'verification': '모의 검증', 'question': '', 'next': '검토'}


def page(pid=PID, title='원고작성', client='고객', body='기존 기획'):
    return {'id': pid, 'url': 'https://app.notion.com/p/' + pid.replace('-', ''), 'title': title,
            'data_source_id': 'source', 'body': body, 'properties': {'작업명': title, '클라이언트': client,
            '작업 상태': '대기', '콘텐츠': '주제', '상위 항목': ['https://app.notion.com/p/' + PARENT.replace('-', '')] if pid == PID else []}}


def draft():
    return {'page_id': PID, 'script': {'대제목': '제목', '후킹': '후킹', '본문': '기획 근거 문장', 'CTA': '저장해주세요'},
            'hook_options': ['후보1 추천'], 'screen_captions': [{'scene': '장면', 'text': '화면 자막'}],
            'warnings': ['조건 확인'], 'grounding': [{'sentence': '기획 근거 문장', 'source_id': PID}]}


class FakeSlack:
    approver_id = OWNER
    def __init__(self): self.sent = {}; self.rows = []
    def pages(self, method, key, **kwargs): return self.rows if method == 'conversations.history' else []
    def post(self, key, text, parent):
        if key in self.sent and self.sent[key] != (text, parent): raise ValueError('conflict')
        self.sent[key] = (text, parent)
        return {'ts': '999.1'}


class FakeNotion:
    def __init__(self):
        self.pages = {PID: page(), PARENT: page(PARENT, '릴스12_마감')}
        self.rows = [{'id': 'old', 'type': 'paragraph', 'paragraph': {'rich_text': []}}]
        self.table_rows = []
        self.writes = 0
    def fetch(self, pid): return copy.deepcopy(self.pages[pid])
    def children(self, pid): return copy.deepcopy(self.table_rows if pid == 'table' else self.rows)
    def append_blocks(self, pid, blocks):
        self.writes += 1
        for i, b in enumerate(copy.deepcopy(blocks)):
            b['id'] = 'table' if b['type'] == 'table' else 'new-' + str(i)
            if b['type'] == 'table': self.table_rows = b['table']['children']
            self.rows.append(b)
        self.pages[pid]['body'] += '\n## Slack 작성본\n새 원고'
    def update(self, payload): self.pages[payload['page_id']]['properties'].update(payload['properties'])


class SlackWritingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.path = Path(self.tmp.name); self.store = Store(self.path)
        with self.store.db:
            self.store.set_meta('start', '100.0'); self.store.set_meta('cursor', '100.0')
        self.context = {'targets': [page()], 'sources': [page()]}
        self.cfg = {'task_kind': 'writing', 'label': '원고작성', 'event_prefix': 'writing', 'codex_path': '/codex', 'max_prompt_chars': 240000}
    def tearDown(self): self.store.close(); self.tmp.cleanup()
    def accept(self, ts='200.1', text='원고 작성', parent=None):
        with self.store.db:
            self.store.accept({'ts': ts, 'text': text, 'user': OWNER, **({'thread_ts': parent} if parent else {})}, OWNER, '100.0')
        self.store.change(ts, acked=1)

    def test_owner_intake_uses_writing_label_and_idle_never_calls_model(self):
        slack = FakeSlack(); slack.rows = [{'ts': '200.1', 'user': OWNER, 'text': '원고 작성'}]
        poll(self.store, slack, label='원고작성', event_prefix='writing')
        self.assertIn('원고작성', slack.sent['writing:ack:200.1'][0])
        runner = Mock(); runner.run.return_value = RESULT
        work(self.store, slack, self.cfg, runner)
        work(self.store, slack, self.cfg, runner)
        self.assertEqual(runner.run.call_count, 1)
        self.assertIn('writing:result:200.1', slack.sent)

    def test_long_report_retry_preserves_tail_and_never_rewrites(self):
        self.accept(); result = {**RESULT, 'summary': '긴 결과' * 1400, 'question': '끝 질문', 'next': 'https://app.notion.com/p/' + PID}
        runner = Mock(); runner.run.return_value = result
        slack = FakeSlack(); original = slack.post
        def fail(key, text, parent):
            if key.endswith(':part:2'): raise RuntimeError('offline')
            return original(key, text, parent)
        slack.post = fail
        with self.assertRaises(RuntimeError): work(self.store, slack, self.cfg, runner)
        self.assertEqual(self.store.message('200.1')['state'], 'reporting')
        slack.post = original
        work(self.store, slack, self.cfg, runner)
        self.assertEqual(runner.run.call_count, 1)
        answer = ''.join(v[0] for k, v in slack.sent.items() if ':result:' in k)
        self.assertIn('끝 질문', answer); self.assertIn(PID, answer)

    def test_failure_and_cancelled_queue_both_receive_final_reply(self):
        self.accept(); runner = Mock(); runner.run.side_effect = ValueError('조건 오류')
        slack = FakeSlack(); work(self.store, slack, self.cfg, runner)
        self.assertIn('조건 오류', slack.sent['writing:result:200.1'][0])
        self.accept('201.1', parent='200.1')
        with self.store.db: self.store.accept({'ts': '202.1', 'thread_ts': '200.1', 'user': OWNER, 'text': '중지'}, OWNER, '100.0')
        work(self.store, slack, self.cfg, runner)
        self.assertIn('writing:result:201.1', slack.sent)
        self.assertEqual(runner.run.call_count, 1)

    def test_read_only_model_has_no_slack_or_notion_environment(self):
        cmd = command(self.cfg, self.path)
        self.assertIn('read-only', cmd); self.assertIn('features.shell_tool=false', cmd)
        self.assertNotIn('workspace-write', ' '.join(cmd))

    def test_connection_status_uses_host_execution_instead_of_empty_notion_run_id(self):
        self.accept(); self.store.change('200.1', state='running')
        runner = WritingRunner(FakeNotion())
        with patch('slack_writing.gather', return_value=copy.deepcopy(self.context)), \
             patch('slack_dev.CodexRunner.run', return_value={**RESULT, 'drafts_json': '[]'}):
            runner.run(self.store, self.store.message('200.1'), self.cfg, Mock())
        self.assertTrue(runner.context['execution']['intake_connected'])
        self.assertEqual(runner.context['execution']['message_id'], '200.1')
        self.assertEqual(runner.context['execution']['state'], 'running')

    def test_parent_and_client_verified_before_writing(self):
        notion = FakeNotion()
        config = {'data_source_id': 'source', 'clients': {'고객': {'settings': []}}}
        msg = {'ts': '200.1', 'parent': '200.1', 'text': notion.pages[PID]['url']}
        context = gather(self.store, msg, notion, config)
        self.assertEqual(context['targets'][0]['id'], PID)
        notion.pages[PARENT]['properties']['클라이언트'] = '다른 고객'
        with self.assertRaisesRegex(ValueError, '부모 연결'): gather(self.store, msg, notion, config)
        self.assertEqual(notion.writes, 0)

    def test_model_cannot_select_unknown_target_or_other_client_source(self):
        d = draft(); d['page_id'] = PARENT
        with self.assertRaises(ValueError): validate_drafts(json.dumps([d]), self.context)
        d = draft(); other = page(PARENT, client='다른 고객'); d['grounding'][0]['source_id'] = PARENT
        with self.assertRaisesRegex(ValueError, '다른 고객'): validate_drafts(json.dumps([d]), {**self.context, 'sources': [other]})

    def test_native_append_preserves_existing_blocks_and_verifies_script_cells(self):
        notion = FakeNotion(); d = draft()
        result = store_draft(notion, page(), d, '시험 작성본', self.path, self.context)
        self.assertEqual(result, page()['url']); self.assertEqual(notion.rows[0]['id'], 'old')
        self.assertEqual(notion.pages[PID]['properties']['작업 상태'], '검토 요청')
        self.assertTrue(json.loads((self.path / 'receipt.json').read_text())['verified'])

    def test_user_edit_blocks_write_and_invalid_grounding_rejected(self):
        notion = FakeNotion(); notion.pages[PID]['body'] += ' 사용자 편집'
        with self.assertRaisesRegex(ValueError, '작성 중'): store_draft(notion, page(), draft(), '시험', self.path, self.context)
        self.assertEqual(notion.writes, 0)
        d = draft(); d['grounding'][0]['sentence'] = '대본에 없는 문장'
        with self.assertRaises(ValueError): validate_drafts(json.dumps([d]), self.context)


if __name__ == '__main__': unittest.main()
