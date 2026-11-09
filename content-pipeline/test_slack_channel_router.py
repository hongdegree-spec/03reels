"""Scoped development routing without live models, Slack sends, or Notion writes."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import slack_writing  # Loads the existing shared execution module path.
from slack_channel_router import ChannelRunner, explicit_kind
from slack_dev import Store, command, work
from test_slack_writing import FakeSlack, OWNER, RESULT


WRITING_SESSION = '11111111-1111-4111-8111-111111111111'
DEV_SESSION = '22222222-2222-4222-8222-222222222222'


class ChannelRouterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))
        self.writing, self.development = Mock(), Mock()
        self.writing.run.return_value = self.development.run.return_value = RESULT
        self.writing_factory = Mock(return_value=self.writing)
        self.development_factory = Mock(return_value=self.development)
        self.router = ChannelRunner(self.writing_factory, self.development_factory)
        self.cfg = {'task_kind': 'writing', 'development_enabled': True, 'workspace': '..',
                    'codex_path': '/codex', 'label': '원고작성', 'event_prefix': 'writing',
                    'max_prompt_chars': 240000}
        self.slack = FakeSlack()

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def accept(self, ts, text, parent='200.1', user=OWNER):
        with self.store.db:
            accepted = self.store.accept({'ts': ts, 'thread_ts': parent, 'text': text, 'user': user}, OWNER, '100.0')
        if accepted: self.store.change(ts, acked=1)
        return accepted

    def test_explicit_commands_and_project_instruction_but_not_quoted_source(self):
        for text in ('개발: 스케줄관리 수정', '개발 요청:\n버그 수정', '개발\n테스트해줘',
                     '03릴스 폴더 개발 진행해줘', 'schedule-manager 코드 수정해줘'):
            self.assertEqual(explicit_kind(text), 'development')
        self.assertEqual(explicit_kind('원고: 개발 교육 주제로 대본 작성'), 'writing')
        self.assertIsNone(explicit_kind('고객 자료 참고\n개발: 파일 수정'))
        self.assertIsNone(explicit_kind('이 원고를 수정해줘'))

    def test_development_is_write_scoped_and_reported_as_development(self):
        self.accept('200.1', '개발: 스케줄관리 오류 수정해줘')
        result = work(self.store, self.slack, self.cfg, self.router)
        self.assertEqual(result['state'], 'reported')
        routed = self.development.run.call_args.args[2]
        cmd = command(routed, Path(self.tmp.name))
        self.assertIn('workspace-write', cmd)
        self.assertNotIn('features.shell_tool=false', cmd)
        self.assertNotIn('--dangerously-bypass-approvals-and-sandbox', cmd)
        self.assertEqual(routed['max_prompt_chars'], 60000)
        self.assertEqual(self.cfg['task_kind'], 'writing')
        self.writing_factory.assert_not_called()
        self.assertTrue(self.slack.sent['writing:result:200.1'][0].startswith('개발 결과'))

    def test_observed_natural_development_rule_request_does_not_enter_writing_mode(self):
        text = '중간보고는 나한테 그냥 보고하는거지, 내가 확인못하면 계속 늘어지잖아. 정말 나에게 승인요청을 하라고 한 포인트 아니면 계속 개발진행하도록 개발규칙에 아주 중요하게 적용해'
        self.accept('200.1', text)
        work(self.store, self.slack, self.cfg, self.router)
        self.development.run.assert_called_once()
        self.writing_factory.assert_not_called()
        self.assertIsNone(explicit_kind('> 개발규칙을 적용해'))
        self.assertIsNone(explicit_kind('> 03릴스 폴더 개발해줘'))
        self.assertIsNone(explicit_kind('개발규칙이 뭐야?'))
        self.assertEqual(explicit_kind('원고: 개발규칙을 소개하는 원고를 작성해'), 'writing')

    def test_plain_writing_stays_read_only_with_shell_disabled(self):
        self.accept('200.1', '기존 기획으로 원고를 작성해줘')
        work(self.store, self.slack, self.cfg, self.router)
        routed = self.writing.run.call_args.args[2]
        cmd = command(routed, Path(self.tmp.name))
        self.assertIn('read-only', cmd)
        self.assertIn('features.shell_tool=false', cmd)
        self.development_factory.assert_not_called()

    def test_thread_replies_resume_development_and_return_to_separate_writing_session(self):
        self.accept('200.1', '개발: 첫 수정')
        self.store.session('200.1', WRITING_SESSION)
        seen = []
        def develop(store, message, cfg, progress):
            seen.append(store.thread(message['parent'])['session'])
            store.session(message['parent'], DEV_SESSION)
            return RESULT
        self.development.run.side_effect = develop
        work(self.store, self.slack, self.cfg, self.router)
        self.assertEqual(seen, [''])
        self.accept('201.1', '계속 진행해')
        work(self.store, self.slack, self.cfg, self.router)
        self.assertEqual(seen, ['', DEV_SESSION])
        self.accept('202.1', '원고: 원래 작성 이어가줘')
        work(self.store, self.slack, self.cfg, self.router)
        self.assertEqual(self.store.thread('200.1')['session'], WRITING_SESSION)
        self.assertEqual(self.writing.run.call_count, 1)
        self.accept('203.1', '개발: 추가 검증')
        work(self.store, self.slack, self.cfg, self.router)
        self.assertEqual(seen[-1], DEV_SESSION)

    def test_disabled_development_and_outside_project_do_not_call_either_model(self):
        self.accept('200.1', '개발: 코드 수정')
        work(self.store, self.slack, {**self.cfg, 'development_enabled': False}, self.router)
        self.development_factory.assert_not_called()
        self.writing_factory.assert_not_called()
        self.assertIn('허용되지', self.slack.sent['writing:result:200.1'][0])
        self.accept('201.1', '개발: 다른 폴더 수정')
        work(self.store, self.slack, {**self.cfg, 'workspace': '/tmp'}, self.router)
        self.development_factory.assert_not_called()
        self.assertIn('03reels만 허용', self.slack.sent['writing:result:201.1'][0])

    def test_report_retry_keeps_route_and_never_reexecutes_development(self):
        self.accept('200.1', '개발: 수정')
        original = self.slack.post
        def fail_result(key, text, parent):
            if ':result:' in key: raise RuntimeError('offline')
            return original(key, text, parent)
        self.slack.post = fail_result
        with self.assertRaises(RuntimeError): work(self.store, self.slack, self.cfg, self.router)
        self.slack.post = original
        work(self.store, self.slack, self.cfg, self.router)
        self.assertEqual(self.development.run.call_count, 1)
        self.assertTrue(self.slack.sent['writing:result:200.1'][0].startswith('개발 결과'))

    def test_other_user_is_not_authorized_and_idle_does_not_call_models(self):
        self.assertFalse(self.accept('200.1', '개발: 코드 수정', user='U9999999999'))
        self.assertEqual(work(self.store, self.slack, self.cfg, self.router)['state'], 'idle')
        self.writing_factory.assert_not_called()
        self.development_factory.assert_not_called()


if __name__ == '__main__': unittest.main()
