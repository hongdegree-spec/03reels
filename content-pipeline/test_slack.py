import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from slack_api import Slack, token
from keychain_store import store_slack_token

CONFIG = {'team_id': 'T0123456789', 'channel_id': 'C0123456789', 'approver_id': 'U0123456789'}


class SlackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'outbox.sqlite3'
        self.slack = Slack(CONFIG, self.path)

    def tearDown(self):
        self.slack.close()
        self.tmp.cleanup()

    def test_channel_scope_checked_before_credentials(self):
        with patch('slack_api.token') as credentials:
            with self.assertRaises(ValueError):
                self.slack.call('chat.postMessage', {'channel': 'C0987654321'})
            with self.assertRaises(ValueError):
                self.slack.call('users.list')
        credentials.assert_not_called()

    def test_video_feedback_waits_for_script_review_before_reserving_outbox(self):
        self.slack.close()
        self.slack = Slack({**CONFIG, 'channel_id': 'C0CDRTGJU1K'}, self.path)
        bot = {'team_id': 'T0C69EYP7EK', 'user_id': 'U0C6UNG4ZUL', 'bot_id': 'B0C6KNXSD61'}
        for wrong in ({'user_id': CONFIG['approver_id']}, {'user_id': 'U0123456790'},
                      {'team_id': 'T0123456789'}, {'bot_id': None}):
            with self.subTest(wrong=wrong), patch.object(self.slack, 'call', return_value={**bot, **wrong}) as api:
                with self.assertRaisesRegex(ValueError, '03reels Script Review'):
                    self.slack.post('video:result', '검토본', '100.1')
                api.assert_called_once_with('auth.test')
                self.assertEqual(self.slack.db.execute('SELECT count(*) FROM slack_outbox').fetchone()[0], 0)
        with patch.object(self.slack, 'call', side_effect=[bot, {'channel': self.slack.channel_id, 'ts': '101.1'}]) as api:
            self.assertEqual(self.slack.post('video:result', '검토본', '100.1')['ts'], '101.1')
            self.assertEqual([call.args[0] for call in api.call_args_list], ['auth.test', 'chat.postMessage'])

    def test_video_recovery_rejects_matching_text_from_another_sender(self):
        self.slack.close()
        self.slack = Slack({**CONFIG, 'channel_id': 'C0CDRTGJU1K'}, self.path)
        auth = {'team_id': 'T0C69EYP7EK', 'user_id': 'U0C6UNG4ZUL', 'bot_id': 'B0C6KNXSD61'}
        with patch.object(self.slack, 'call', side_effect=[auth, RuntimeError('응답 미확인')]) as api:
            with self.assertRaises(RuntimeError):
                self.slack.post('video:result', '검토본', '100.1')
            remote = {'ts': '101.1', 'user': CONFIG['approver_id'], **api.call_args.args[1]}
        with patch.object(self.slack, 'call', return_value={'messages': [remote]}) as api:
            with self.assertRaisesRegex(RuntimeError, '중복 전송'):
                self.slack.post('video:result', '검토본', '100.1')
            self.assertEqual(api.call_args.args[0], 'conversations.replies')
            remote['user'] = auth['user_id']
            self.assertTrue(self.slack.post('video:result', '검토본', '100.1')['reused'])

    def test_all_pages_read_and_only_approver_replies_returned(self):
        root = '100.000001'
        rows = [
            {'ts': root, 'text': 'root'},
            {'ts': '101.000001', 'thread_ts': root, 'user': CONFIG['approver_id'], 'text': '피드백'},
            {'ts': '101.000002', 'thread_ts': root, 'user': 'U0987654321', 'text': '최종완료'},
            {'ts': '101.000003', 'thread_ts': root, 'user': CONFIG['approver_id'], 'bot_id': 'B123', 'text': '최종완료'},
            {'ts': '101.000004', 'thread_ts': '99.1', 'user': CONFIG['approver_id'], 'text': '최종완료'},
        ]
        with patch.object(self.slack, 'call', side_effect=[
            {'messages': rows[:3], 'has_more': True, 'response_metadata': {'next_cursor': 'next'}},
            {'messages': rows[3:], 'has_more': False},
        ]) as api:
            replies = self.slack.approver_replies(root, root)
        self.assertEqual([x['text'] for x in replies], ['피드백'])
        self.assertEqual(api.call_count, 2)
        self.assertEqual(api.call_args.args[1]['cursor'], 'next')

    def test_incomplete_or_repeating_pages_cannot_indicate_no_feedback(self):
        for result in ({'messages': [], 'has_more': True},
                       {'messages': [], 'response_metadata': {'next_cursor': 'loop'}}):
            with patch.object(self.slack, 'call', return_value=result):
                with self.assertRaises(RuntimeError):
                    self.slack.approver_replies('100.1', '100.1')

    def test_sent_message_reused_after_restart_and_changed_text_refused(self):
        with patch.object(self.slack, 'call', return_value={'channel': CONFIG['channel_id'], 'ts': '100.1'}) as api:
            self.slack.post('job:start', '시작합니다')
        api.assert_called_once()
        self.slack.close()
        self.slack = Slack(CONFIG, self.path)
        with patch.object(self.slack, 'call') as api:
            self.assertTrue(self.slack.post('job:start', '시작합니다')['reused'])
            with self.assertRaises(ValueError): self.slack.post('job:start', '수정된 시작')
        api.assert_not_called()

    def test_lost_response_reconciled_without_second_post(self):
        with patch.object(self.slack, 'call', side_effect=RuntimeError('응답 미확인')) as api:
            with self.assertRaises(RuntimeError): self.slack.post('job:start', '시작합니다')
            payload = api.call_args.args[1]
        remote = {'ts': '100.1', 'text': '시작합니다', 'blocks': payload['blocks']}
        with patch.object(self.slack, 'call', return_value={'messages': [remote]}) as api:
            self.assertTrue(self.slack.post('job:start', '시작합니다')['reused'])
        self.assertEqual(api.call_args.args[0], 'conversations.history')

    def test_ambiguous_write_is_never_automatically_resent(self):
        with patch.object(self.slack, 'call', side_effect=RuntimeError('응답 미확인')):
            with self.assertRaises(RuntimeError): self.slack.post('job:draft', '대본입니다', '100.1')
        with patch.object(self.slack, 'call', return_value={'messages': []}) as api:
            with self.assertRaisesRegex(RuntimeError, '중복 전송하지 않고'):
                self.slack.post('job:draft', '대본입니다', '100.1')
        self.assertEqual(api.call_args.args[0], 'conversations.replies')

    def test_lost_response_uses_native_block_when_slack_flattens_fallback_text(self):
        body = '결과\n\n검증 완료'
        with patch.object(self.slack, 'call', side_effect=RuntimeError('응답 미확인')) as api:
            with self.assertRaises(RuntimeError): self.slack.post('job:result', body, '100.1')
            payload = api.call_args.args[1]
        remote = {'ts': '101.1', 'text': '결과  검증 완료', 'blocks': payload['blocks']}
        with patch.object(self.slack, 'call', return_value={'messages': [remote]}) as api:
            self.assertTrue(self.slack.post('job:result', body, '100.1')['reused'])
        self.assertEqual(api.call_args.args[0], 'conversations.replies')

    def test_wrong_workspace_or_missing_approver_rejected(self):
        with patch.object(self.slack, 'call', return_value={'team_id': 'T0987654321'}):
            with self.assertRaises(ValueError): self.slack.verify_connection()
        responses = [{'team_id': CONFIG['team_id'], 'user_id': 'U0999999999'},
                     {'channel': {'id': CONFIG['channel_id'], 'is_member': True}},
                     {'members': ['U0999999999']}]
        with patch.object(self.slack, 'call', side_effect=responses):
            with self.assertRaisesRegex(ValueError, '승인자'):
                self.slack.verify_connection()

    def test_invalid_secret_rejected_without_os_access(self):
        with patch('keychain_store._store') as store:
            for value in ('', 'not-token', 'xoxb-' + 'a' * 30 + '\n'):
                with self.assertRaises(ValueError): store_slack_token(value)
        store.assert_not_called()
        with patch.dict('os.environ', {'SLACK_BOT_TOKEN': 'invalid'}, clear=True):
            with self.assertRaises(RuntimeError): token()


if __name__ == '__main__':
    unittest.main()
