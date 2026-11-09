"""History isolation, live refresh and worker integration without external calls."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from chat_context import bind, read_public, shared_context
from slack_dev import CodexRunner, Store, command

THREAD = '11111111-1111-4111-8111-111111111111'


class ChatContextTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / '03reels'
        self.root.mkdir()
        self.home = Path(self.tmp.name) / 'codex'
        self.source = self.home / 'sessions' / ('rollout-test-' + THREAD + '.jsonl')
        self.source.parent.mkdir(parents=True)
        self.binding = 'auto-dev-agent/chat-context-binding.json'
        self.cfg = {'chat_context_binding': self.binding, 'max_prompt_chars': 60000, 'codex_path': '/codex'}
        self.append('session_meta', {'id': THREAD, 'cwd': str(self.root), 'source': 'vscode'})
        self.append('turn_context', {'model': 'gpt-6.1-sol', 'effort': 'high'})
        self.message('user', '4개일 때 업로드 간격은 최대 16일이다.')
        self.message('assistant', '확인했습니다.', phase='final_answer')
        bind(THREAD, self.home, self.binding, self.root)

    def tearDown(self): self.tmp.cleanup()

    def append(self, kind, payload):
        with self.source.open('a') as stream:
            stream.write(json.dumps({'type': kind, 'timestamp': '2026-10-07T00:00:00Z', 'payload': payload}) + '\n')

    def message(self, role, text, **fields):
        self.append('response_item', {'type': 'message', 'role': role,
                    'content': [{'type': 'input_text' if role == 'user' else 'output_text', 'text': text}], **fields})

    def context(self, budget=32000): return shared_context(self.cfg, budget, self.root)

    def test_only_public_messages_no_tools_hidden_reasoning_or_internal_instructions(self):
        for role in ('system', 'developer', 'tool'):
            self.message(role, 'PRIVATE_' + role)
        self.message('assistant', 'PRIVATE_analysis', channel='analysis')
        self.message('assistant', 'PRIVATE_summary', channel='summary')
        self.message('assistant', 'PRIVATE_phase', phase='analysis')
        self.append('event_msg', {'type': 'agent_message', 'message': 'duplicate event'})
        self.append('compacted', {'message': 'PRIVATE_compaction'})
        self.message('assistant', '진행 보고', phase='commentary')
        value = self.context()
        archive = json.loads((self.root / value['history_file']).read_text())
        self.assertEqual(len(archive['messages']), 3)
        self.assertNotIn('PRIVATE_', json.dumps(archive))
        self.assertNotIn('duplicate event', json.dumps(archive))

    def test_refresh_reads_new_messages_each_time_and_keeps_original_session_unchanged(self):
        before = self.context()
        self.message('user', '새 결정: 원고작성과 촬영은 각각 한 날에 묶는다.')
        raw = self.source.read_bytes()
        after = self.context()
        self.assertEqual(after['message_count'], before['message_count'] + 1)
        self.assertNotEqual(after['sha256'], before['sha256'])
        self.assertIn('새 결정', after['messages'][-1]['text'])
        self.assertEqual(self.source.read_bytes(), raw)

    def test_partial_tail_is_ignored_until_record_is_complete_and_corruption_blocks(self):
        raw = json.dumps({'type': 'response_item', 'payload': {'type': 'message', 'role': 'user',
                         'content': [{'type': 'input_text', 'text': '추가 지시'}]}}).encode()
        with self.source.open('ab') as stream: stream.write(raw[:20])
        self.assertEqual(self.context()['message_count'], 2)
        with self.source.open('ab') as stream: stream.write(raw[20:] + b'\n')
        self.assertEqual(self.context()['message_count'], 3)
        with self.source.open('ab') as stream: stream.write(b'broken-json\n')
        with self.assertRaisesRegex(ValueError, '기록 형식'): self.context()

    def test_wrong_project_thread_and_non_ide_sources_are_rejected(self):
        for fields in ({'cwd': '/some/other/project'}, {'id': 'wrong'}, {'source': 'cli'}):
            with self.subTest(fields=fields):
                self.append('session_meta', {'id': THREAD, 'cwd': str(self.root), 'source': 'vscode', **fields})
                with self.assertRaisesRegex(ValueError, '일치하지'): self.context()

    def test_no_other_chat_is_auto_selected_when_bound_source_is_missing(self):
        other = self.source.with_name('rollout-other-22222222-2222-4222-8222-222222222222.jsonl')
        other.write_bytes(self.source.read_bytes())
        self.source.unlink()
        with self.assertRaises(FileNotFoundError): self.context()

    def test_binding_and_source_path_escape_are_rejected(self):
        with self.assertRaisesRegex(ValueError, '프로젝트 안'):
            shared_context({**self.cfg, 'chat_context_binding': '../outside.json'}, 32000, self.root)
        target = self.root / self.binding
        value = json.loads(target.read_text()); value['session_file'] = '../config.json'
        target.write_text(json.dumps(value))
        with self.assertRaisesRegex(ValueError, '저장 경로'): self.context()

    def test_prompt_is_bounded_while_archive_keeps_all_messages_with_private_permissions(self):
        self.message('user', 'old decision ' + 'x' * 5000)
        self.message('user', 'latest request')
        value = self.context(1600)
        self.assertLessEqual(len(json.dumps(value, ensure_ascii=False)), 1600)
        self.assertEqual(value['messages'][-1]['text'], 'latest request')
        self.assertGreater(value['omitted_message_count'], 0)
        target = self.root / value['history_file']
        self.assertEqual(len(json.loads(target.read_text())['messages']), 4)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)

    def test_credentials_are_redacted_in_archive_and_prompt(self):
        secrets = ['xoxb-' + 'a' * 30, 'sk-' + 'b' * 30, 'secret_' + 'c' * 30,
                   'd' * 30, 'e' * 30]
        self.message('user', ' '.join(secrets[:3]) + '\nAuthorization: Bearer ' + secrets[3]
                     + '\nAPI_KEY="' + secrets[4] + '"')
        value = self.context()
        text = json.dumps(value) + (self.root / value['history_file']).read_text()
        for secret in secrets: self.assertNotIn(secret, text)
        self.assertIn('인증값 제거', text)

    def test_both_worker_prompts_receive_history_and_resume_keeps_model_and_tool_limits(self):
        from slack_writing import WritingRunner
        store = Store(self.root / 'state')
        try:
            with store.db:
                store.accept({'ts': '200.1', 'user': 'owner', 'text': '현재 작업 확인'}, 'owner', '100.0')
            msg = store.message('200.1')
            loader = lambda cfg, budget: shared_context(cfg, budget, self.root)
            with patch('slack_dev.shared_context', side_effect=loader):
                dev = CodexRunner(); request = dev.request(store, msg, self.cfg)
            self.assertIn('최대 16일', request)
            self.assertIn('현재 작업 확인', request)
            writer = WritingRunner(notion=Mock())
            writer.context = {'current_instruction': '원고 작성', 'targets': [], 'sources': []}
            with patch('chat_context.shared_context', side_effect=loader):
                request = writer.request(store, msg, {**self.cfg, 'max_prompt_chars': 240000})
            self.assertIn('최대 16일', request)
            for kind, context in (('development', dev.chat_context), ('writing', writer.chat_context)):
                cfg = {**self.cfg, 'task_kind': kind, 'model': context['model'],
                       'model_reasoning_effort': context['model_reasoning_effort']}
                cmd = command(cfg, self.root, '22222222-2222-4222-8222-222222222222')
                self.assertIn('model="gpt-6.1-sol"', cmd)
                self.assertIn('model_reasoning_effort="high"', cmd)
                self.assertNotIn(THREAD, cmd)
                self.assertEqual('features.shell_tool=false' in cmd, kind == 'writing')
                self.assertIn('read-only' if kind == 'writing' else 'workspace-write', ' '.join(cmd))
        finally: store.close()

    def test_missing_context_blocks_model_before_spawn_instead_of_silent_fallback(self):
        store = Store(self.root / 'state')
        try:
            with store.db:
                store.accept({'ts': '200.1', 'user': 'owner', 'text': '수정'}, 'owner', '100.0')
            self.source.unlink()
            loader = lambda cfg, budget: shared_context(cfg, budget, self.root)
            with patch('slack_dev.shared_context', side_effect=loader), patch('slack_dev.subprocess.Popen') as spawn:
                with self.assertRaises(FileNotFoundError):
                    CodexRunner().run(store, store.message('200.1'), self.cfg, Mock())
                spawn.assert_not_called()
        finally: store.close()


if __name__ == '__main__': unittest.main()
