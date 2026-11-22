import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from slack_dev import CodexRunner, Store, command, poll, prompt_for, report_text, validate_result, work

from test_legacy_runner_support import work

OWNER = 'U0123456789'
RESULT = {'status': 'review', 'summary': '개발 검토 요청', 'verification': '모의 시험', 'question': '', 'next': '검토'}


def message(ts='200.000001', text='개발해줘', parent=None, user=OWNER, **extra):
    return {'ts': ts, 'text': text, 'user': user, **({'thread_ts': parent} if parent else {}), **extra}


class FakeSlack:
    approver_id = OWNER
    def __init__(self, history=None, replies=None, members=None):
        self.history = history or []; self.thread_rows = replies or {}; self.sent = {}
        self.members = [OWNER] if members is None else members
    def pages(self, method, key, **params):
        if method == 'conversations.history': return self.history
        if method == 'conversations.members': return self.members
        return self.thread_rows.get(params['ts'], [])
    def post(self, key, text, parent):
        if key in self.sent and self.sent[key] != (text, parent): raise ValueError('payload conflict')
        self.sent[key] = (text, parent)
        return {'ts': '999.000001'}
    def close(self):
        pass


class SlackDevTests(unittest.TestCase):
    def test_result_report_does_not_automatically_request_review(self):
        result = {**RESULT, 'summary': '등록 요청 생성기 반영', 'next': '기존 호스트 연결'}
        for label in ('개발', '원고작성'):
            text = report_text(result, label)
            self.assertEqual(text.splitlines()[0], label + ' 결과')
            self.assertNotIn('검토 요청', text)

    def test_required_question_is_preserved_with_reason_and_next(self):
        result = {**RESULT, 'status': 'needs_input', 'summary': '사용자가 지정한 주제 변경 승인 단계입니다.',
                  'question': '변경 주제 A로 진행할까요? 승인 전 작성은 대기합니다.',
                  'next': '승인한 주제로 작성'}
        text = report_text(result)
        self.assertTrue(text.startswith('확인이 필요합니다'))
        self.assertIn(result['question'], text)
        self.assertIn(result['summary'], text)
        self.assertIn(result['next'], text)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        self.store = Store(self.path)
        with self.store.db:
            self.store.set_meta('start', '100.000001')
            self.store.set_meta('cursor', '100.000001')
        self.cfg = {'codex_path': '/approved/codex', 'max_prompt_chars': 60000}

    def tearDown(self):
        self.store.close(); self.tmp.cleanup()

    def accept(self, row):
        with self.store.db: self.store.accept(row, OWNER, '100.000001')
        self.store.change(row['ts'], acked=1)

    def test_baseline_is_saved_once_and_older_messages_never_execute(self):
        db = Store(self.path / 'baseline')
        with patch('slack_dev.time.time', return_value=200):
            self.assertEqual(db.initialize(), '200.000000')
        with patch('slack_dev.time.time', return_value=300):
            self.assertEqual(db.initialize(), '200.000000')
        with db.db: self.assertFalse(db.accept(message('199.0'), OWNER, db.get_meta('start')))
        db.close()

    def test_only_owner_new_messages_and_dedup_after_restart(self):
        rows = [message(), message('201.1', user='U9999999999'), message('202.1', bot_id='B123'),
                message('203.1', subtype='message_changed'), message('99.1')]
        slack = FakeSlack(rows)
        self.assertEqual(poll(self.store, slack)['received'], 1)
        self.store.close(); self.store = Store(self.path)
        self.assertEqual(poll(self.store, slack)['received'], 0)
        self.assertEqual(self.store.db.execute('SELECT count(*) FROM messages').fetchone()[0], 1)
        self.assertEqual(len(slack.sent), 1)

    def test_channel_members_roots_and_other_participant_replies_keep_sender_and_thread(self):
        member, outsider, bot = 'U0CAD6YR8RJ', 'U0999999999', 'U0222222222'
        root = message(user=member)
        slack = FakeSlack([root, message('201.1', user=outsider),
                           message('202.1', user=bot), message('203.1', user=member, bot_id='B123'),
                           message('204.1', user=member, subtype='message_changed')],
                          {'200.000001': [message('205.1', '이 주제로 조사해줘', '200.000001', OWNER)]},
                          members=[OWNER, member, bot])
        result = poll(self.store, slack, bot, sender_policy='channel_members', members_since='150.0')
        self.assertEqual(result['received'], 2)
        self.assertEqual(self.store.get_meta('instruction_sender:200.000001'), member)
        self.assertEqual(self.store.get_meta('instruction_sender:205.1'), OWNER)
        self.assertEqual(self.store.message('205.1')['parent'], '200.000001')
        self.store.close(); self.store = Store(self.path)
        self.assertEqual(poll(self.store, slack, bot, sender_policy='channel_members', members_since='150.0')['received'], 0)
        self.assertEqual(self.store.db.execute('SELECT count(*) FROM messages').fetchone()[0], 2)

    def test_member_reply_to_owner_thread_is_accepted_after_completed_work(self):
        member = 'U0CAD6YR8RJ'; slack = FakeSlack([message()], members=[OWNER, member])
        poll(self.store, slack, sender_policy='channel_members')
        self.store.change('200.000001', state='reported')
        slack.history = []
        slack.thread_rows['200.000001'] = [message('205.1', '후속 지시', '200.000001', member)]
        self.assertEqual(poll(self.store, slack, sender_policy='channel_members')['received'], 1)
        self.assertEqual(self.store.get_meta('instruction_sender:205.1'), member)

    def test_membership_is_refreshed_for_joined_and_departed_users(self):
        member = 'U0CAD6YR8RJ'; slack = FakeSlack([message(user=member)], members=[OWNER])
        self.assertEqual(poll(self.store, slack, sender_policy='channel_members')['received'], 0)
        slack.members.append(member); slack.history = [message('201.1', user=member)]
        self.assertEqual(poll(self.store, slack, sender_policy='channel_members')['received'], 1)
        slack.members.remove(member); slack.history = [message('202.1', user=member)]
        self.assertEqual(poll(self.store, slack, sender_policy='channel_members')['received'], 0)

    def test_member_cutover_does_not_replay_old_ignored_instructions(self):
        member = 'U0CAD6YR8RJ'
        slack = FakeSlack([message('149.0', user=member), message('150.0', user=member),
                           message('151.0', user=member), message('140.0')], members=[OWNER, member])
        self.assertEqual(poll(self.store, slack, sender_policy='channel_members', members_since='150.0')['received'], 2)
        self.assertEqual({r[0] for r in self.store.db.execute('SELECT ts FROM messages')}, {'140.0', '151.0'})

    def test_membership_failure_or_invalid_policy_preserves_all_watermarks(self):
        slack = FakeSlack([message()]); history = slack.pages
        def fail_members(method, key, **params):
            if method == 'conversations.members': raise RuntimeError('membership denied')
            return history(method, key, **params)
        slack.pages = fail_members
        with self.assertRaises(RuntimeError): poll(self.store, slack, sender_policy='channel_members')
        for policy, members in [('unknown', [OWNER]), ('channel_members', []), ('channel_members', ['invalid'])]:
            with self.subTest(policy=policy, members=members):
                with self.assertRaises(ValueError):
                    poll(self.store, FakeSlack([message()], members=members), sender_policy=policy)
        self.assertEqual(self.store.get_meta('cursor'), '100.000001')
        self.assertIsNone(self.store.get_meta('last_poll'))
        self.assertEqual(self.store.db.execute('SELECT count(*) FROM messages').fetchone()[0], 0)
        self.assertEqual(slack.sent, {})

    def test_reply_in_old_thread_received_without_channel_history_entry(self):
        slack = FakeSlack([message()])
        poll(self.store, slack)
        slack.history = []
        slack.thread_rows['200.000001'] = [message('205.1', '승인합니다', '200.000001')]
        self.assertEqual(poll(self.store, slack)['received'], 1)
        self.assertEqual(self.store.message('205.1')['parent'], '200.000001')

    def test_owner_can_reply_to_bot_onboarding_without_bot_becoming_instruction(self):
        bot = 'U0222222222'
        slack = FakeSlack([message('200.1', '채널 안내', user=bot, bot_id='B123')],
                          {'200.1': [message('201.1', '개발 요청', '200.1')]})
        self.assertEqual(poll(self.store, slack, bot)['received'], 1)
        self.assertEqual(self.store.message('201.1')['parent'], '200.1')
        self.assertIsNone(self.store.db.execute('SELECT * FROM messages WHERE ts=?', ('200.1',)).fetchone())

    def test_bot_parent_with_self_thread_ts_is_tracked_but_reply_is_not_a_parent(self):
        bot = 'U0222222222'
        root = message('200.1', '원고 시작', '200.1', user=bot, bot_id='B123')
        reply = message('201.1', '진행 보고', '200.1', user=bot, bot_id='B123')
        slack = FakeSlack([root, reply], {'200.1': [message('205.1', '이 주제로 가자', '200.1')]})
        self.assertEqual(poll(self.store, slack, bot)['received'], 1)
        self.assertIsNotNone(self.store.db.execute('SELECT * FROM threads WHERE parent=?', ('200.1',)).fetchone())
        self.assertIsNone(self.store.db.execute('SELECT * FROM threads WHERE parent=?', ('201.1',)).fetchone())

    def test_read_failure_does_not_commit_cursor(self):
        slack = Mock(approver_id=OWNER)
        slack.pages.side_effect = RuntimeError('page failure')
        with self.assertRaises(RuntimeError): poll(self.store, slack)
        self.assertEqual(self.store.get_meta('cursor'), '100.000001')
        self.assertIsNone(self.store.get_meta('last_poll'))

    def test_throttled_reply_sweep_resumes_instead_of_starving_later_threads(self):
        slack = FakeSlack([message('200.1'), message('201.1'), message('202.1')])
        original = slack.pages
        visited = []
        def limited(method, key, **params):
            if method == 'conversations.replies':
                visited.append(params['ts'])
                if params['ts'] == '201.1': raise RuntimeError('Slack 호출 제한. Retry-After=10')
            return original(method, key, **params)
        slack.pages = limited
        with self.assertRaises(RuntimeError): poll(self.store, slack)
        self.assertEqual(visited, ['200.1', '201.1'])
        self.assertEqual(self.store.get_meta('reply_poll_after'), '200.1')
        self.assertEqual(self.store.thread('201.1')['cursor'], '201.1')
        self.assertIsNone(self.store.get_meta('last_poll'))
        visited.clear()
        def recovered(method, key, **params):
            if method == 'conversations.replies': visited.append(params['ts'])
            return original(method, key, **params)
        slack.pages = recovered
        poll(self.store, slack)
        self.assertEqual(visited, ['201.1', '202.1'])
        self.assertEqual(self.store.get_meta('reply_poll_after'), '')
        self.assertIsNotNone(self.store.get_meta('last_poll'))
        self.assertTrue(all(self.store.message(ts)['acked'] for ts in ['200.1', '201.1', '202.1']))
        visited.clear(); poll(self.store, slack)
        self.assertEqual(visited, ['200.1', '201.1', '202.1'])

    def test_quick_poll_sweeps_only_recent_threads_and_keeps_full_poll_markers(self):
        slack = FakeSlack([message('200.1'), message('201.1'), message('202.1')])
        poll(self.store, slack)
        full_done = self.store.get_meta('last_poll')
        original = slack.pages
        visited = []
        def tracked(method, key, **params):
            if method == 'conversations.replies': visited.append(params['ts'])
            return original(method, key, **params)
        slack.pages = tracked
        poll(self.store, slack, recent_since=201.5)
        self.assertEqual(visited, ['202.1'])
        self.assertEqual(self.store.get_meta('last_poll'), full_done)
        self.assertIsNotNone(self.store.get_meta('last_quick_poll'))
        self.assertEqual(self.store.get_meta('reply_poll_after'), '')

    def test_ack_failure_keeps_instruction_and_blocks_unacknowledged_execution(self):
        slack = FakeSlack([message()]); slack.post = Mock(side_effect=RuntimeError('send failure'))
        with self.assertRaises(RuntimeError): poll(self.store, slack)
        runner = Mock()
        self.assertEqual(work(self.store, FakeSlack(), self.cfg, runner)['state'], 'idle')
        runner.run.assert_not_called()
        poll(self.store, FakeSlack([message()]))
        self.assertEqual(self.store.message('200.000001')['acked'], 1)

    def test_one_turn_at_a_time_and_same_thread_context(self):
        self.accept(message())
        self.accept(message('201.1', '추가 수정', '200.000001'))
        self.store.session('200.000001', '0199a213-81c0-7800-8aa1-bbab2a035a53')
        runner = Mock(); runner.run.return_value = RESULT
        self.assertEqual(work(self.store, FakeSlack(), self.cfg, runner)['state'], 'reported')
        self.assertEqual(runner.run.call_count, 1)
        self.assertEqual(self.store.message('201.1')['state'], 'queued')
        request = prompt_for(self.store, self.store.message('201.1'), self.cfg)
        self.assertIn('추가 수정', request); self.assertIn('개발 검토 요청', request)
        cmd = command(self.cfg, self.path, self.store.thread('200.000001')['session'])
        self.assertEqual(cmd[1:3], ['exec', 'resume'])
        self.assertIn('0199a213-81c0-7800-8aa1-bbab2a035a53', cmd)
        self.assertNotIn('--last', cmd)

    def test_question_waits_for_next_message_and_empty_poll_never_calls_model(self):
        self.accept(message())
        runner = Mock(); runner.run.return_value = {**RESULT, 'status': 'needs_input', 'question': '어느 파일인가요?'}
        slack = FakeSlack()
        work(self.store, slack, self.cfg, runner)
        self.assertEqual(work(self.store, slack, self.cfg, runner)['state'], 'idle')
        self.assertEqual(runner.run.call_count, 1)
        self.accept(message('201.1', '대상은 reel-writer', '200.000001'))
        work(self.store, slack, self.cfg, runner)
        self.assertEqual(runner.run.call_count, 2)

    def test_result_send_failure_retries_report_without_reexecuting_development(self):
        self.accept(message())
        runner = Mock(); runner.run.return_value = RESULT
        slack = FakeSlack(); original = slack.post
        def fail_result(key, text, parent):
            if ':result:' in key: raise RuntimeError('offline')
            return original(key, text, parent)
        slack.post = fail_result
        with self.assertRaises(RuntimeError): work(self.store, slack, self.cfg, runner)
        self.assertEqual(self.store.message('200.000001')['state'], 'reporting')
        work(self.store, FakeSlack(), self.cfg, runner)
        self.assertEqual(runner.run.call_count, 1)
        self.assertEqual(self.store.message('200.000001')['state'], 'reported')

    def test_crash_never_replays_instruction_and_live_orphan_blocks_new_execution(self):
        self.accept(message()); self.store.change('200.000001', state='running', pid=123)
        runner = Mock()
        with patch('slack_dev.os.kill', side_effect=ProcessLookupError):
            work(self.store, FakeSlack(), self.cfg, runner)
        runner.run.assert_not_called()
        self.assertEqual(self.store.message('200.000001')['state'], 'reported')
        self.accept(message('201.1')); self.store.change('201.1', state='running', pid=124)
        with patch('slack_dev.os.kill'):
            with self.assertRaisesRegex(RuntimeError, '종료가 미확인'): work(self.store, FakeSlack(), self.cfg, runner)
        runner.run.assert_not_called()

    def test_stop_is_thread_scoped_and_does_not_trigger_model(self):
        self.accept(message()); self.store.change('200.000001', state='running')
        self.accept(message('201.1', '추가', '200.000001'))
        self.accept(message('202.1', '다른 작업'))
        with self.store.db: self.store.accept(message('203.1', '중지', '200.000001'), OWNER, '100.000001')
        self.assertEqual(self.store.message('200.000001')['state'], 'cancel_requested')
        self.assertEqual(self.store.message('201.1')['state'], 'cancelled')
        self.assertEqual(self.store.message('202.1')['state'], 'queued')

    def test_bounded_input_no_credentials_in_child_and_no_unrestricted_sandbox(self):
        self.accept(message(text='x' * 60000))
        with self.assertRaisesRegex(ValueError, '입력 상한'): prompt_for(self.store, self.store.message('200.000001'), self.cfg)
        from slack_dev import child_env
        with patch.dict('os.environ', {'SLACK_BOT_TOKEN': 'private', 'NOTION_TOKEN': 'private', 'OPENAI_API_KEY': 'private'}):
            env = child_env()
        self.assertFalse({'SLACK_BOT_TOKEN', 'NOTION_TOKEN', 'OPENAI_API_KEY'} & env.keys())
        cmd = command(self.cfg, self.path)
        self.assertIn('workspace-write', cmd)
        self.assertNotIn('--dangerously-bypass-approvals-and-sandbox', cmd)
        with self.assertRaises(ValueError): validate_result({**RESULT, 'status': 'needs_input'})

    def test_repeated_test_failure_stops_local_child_and_does_not_lose_burst_events(self):
        self.accept(message())
        script = self.path / 'producer.py'
        script.write_text('import json,sys,time\n'
            'sys.stdin.read()\n'
            'event={"type":"item.completed","item":{"type":"command_execution","command":"python3 -m unittest","exit_code":1}}\n'
            'print(json.dumps(event));print(json.dumps(event));sys.stdout.flush();time.sleep(10)\n')
        cfg = {**self.cfg, 'max_turn_seconds': 20}
        with patch('slack_dev.command', return_value=[sys.executable, str(script)]):
            with self.assertRaisesRegex(RuntimeError, '수정1회 이후'):
                CodexRunner().run(self.store, self.store.message('200.000001'), cfg, Mock())
        with self.assertRaises(ProcessLookupError): os.kill(self.store.message('200.000001')['pid'], 0)

    def test_timeout_terminates_child_instead_of_automatically_rerunning(self):
        self.accept(message())
        script = self.path / 'sleep.py'
        script.write_text('import sys,time\nsys.stdin.read()\ntime.sleep(10)\n')
        cfg = {**self.cfg, 'max_turn_seconds': 0.1}
        with patch('slack_dev.command', return_value=[sys.executable, str(script)]):
            with self.assertRaisesRegex(TimeoutError, '시간 상한'):
                CodexRunner().run(self.store, self.store.message('200.000001'), cfg, Mock())
        with self.assertRaises(ProcessLookupError): os.kill(self.store.message('200.000001')['pid'], 0)


if __name__ == '__main__': unittest.main()
