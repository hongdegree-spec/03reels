import copy
import json
from pathlib import Path
import tempfile
import unittest
import sys
from unittest.mock import Mock, patch

import channel_ownership as ownership
import direct_slack as direct
import ide_bridge
import pc_route
import headless_codex
from slack_dev import Store, poll, work
from test_slack_dev import FakeSlack

COMMIT = 'a' * 40
FP = '1' * 16
OWNER = 'U0123456789'


class FixedOwnershipTests(unittest.TestCase):
    def test_mac_owns_writing_and_development_channels(self):
        with patch.object(ownership, 'local_device', return_value='mac'):
            self.assertTrue(ownership.may_receive(direct.CHANNEL))
            self.assertTrue(ownership.may_receive('C0C69UN1N31'))

    def test_pc_and_unknown_device_do_not_receive_mac_channel(self):
        for device in ('pc', None):
            with patch.object(ownership, 'local_device', return_value=device):
                self.assertFalse(ownership.may_receive('C0C69UN1N31'))
        with patch.object(ownership, 'local_device', return_value='pc'):
            self.assertFalse(ownership.may_receive(direct.CHANNEL))

    def test_cloud_is_not_a_pc_and_other_existing_routes_are_preserved(self):
        with patch.object(ownership.platform, 'system', return_value='Linux'), \
             patch.dict(ownership.os.environ, {}, clear=True):
            self.assertIsNone(ownership.local_device())
            self.assertFalse(ownership.may_receive(direct.CHANNEL))
            self.assertTrue(ownership.may_receive('C_UNLISTED'))


class DirectTests(unittest.TestCase):
    def setUp(self):
        # Retest archived mechanics with an explicitly historical policy;
        # this mock never changes the tracked default (both channels Mac).
        actual_owner = ownership.owner
        legacy = patch.object(ownership,'owner',side_effect=lambda channel:
                              'pc' if channel == direct.CHANNEL else actual_owner(channel))
        legacy.start()
        self.addCleanup(legacy.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = Store(self.root / 'state')
        self.addCleanup(self.store.close)
        self.release = self.root / 'mac-release.json'
        self.receipt = dict(device='mac', channel_id=direct.CHANNEL, cutover_at='100.0',
                            common_source_revision=COMMIT,
                            device_fingerprint='2' * 16, new_intake_disabled=True,
                            new_starts_disabled=True, held_threads=[])
        self.release.write_text(json.dumps(self.receipt))
        self.cfg = dict(schema_version=1, device='pc', enabled=True, cutover_at='100.0',
                        source_revision=COMMIT, expected_fingerprint=FP,
                        mac_release_receipt=str(self.release),
                        slack=dict(team_id='T0123456789', channel_id=direct.CHANNEL, approver_id=OWNER))
        self.slack = FakeSlack([dict(ts='200.1', user=OWNER, text='요식업 사업 주제 후보 준비')])
        self.slack.channel_id = direct.CHANNEL
        self.verified = dict(bot_user_id='U0222222222')

    def test_mac_poll_and_queued_worker_are_blocked_before_api_or_model(self):
        self.slack.pages = Mock(side_effect=AssertionError('Mac must not read the PC channel'))
        with self.store.db:
            self.store.db.execute("INSERT INTO messages(ts,parent,text,state,acked) VALUES('200.1','200.1','test','queued',1)")
        runner = Mock()
        with patch.object(ownership, 'local_device', return_value='mac'):
            self.assertEqual(poll(self.store, self.slack)['received'], 0)
            self.assertEqual(work(self.store, self.slack, {}, runner)['state'], 'channel_owned_by_other_device')
        runner.run.assert_not_called()
        self.slack.pages.assert_not_called()

    def test_mac_bridge_does_not_poll_seed_or_launch_pc_jobs(self):
        self.slack.pages = Mock(side_effect=AssertionError('Must not read channel'))
        route = dict(label='원고작성', thread_id='11111111-1111-4111-8111-111111111111',
                     execution_target='pc', slack=self.cfg['slack'])
        cfg = dict(enabled=True, routes=[route], ipc_socket='unused', codex_home=str(self.root),
                   cutover_at='100.0', vscode=dict(enabled=True, generation='test'))
        with patch.object(ownership, 'local_device', return_value='mac'), \
             patch.object(ide_bridge, 'seed_pipeline_threads') as seed, \
             patch.object(ide_bridge, 'advance') as start:
            result = ide_bridge.tick(cfg, self.root / 'mac', ipc_factory=lambda _: None,
                                     slack_factory=lambda *_: self.slack)
        self.assertEqual(result[0]['state'], 'channel_owned_by_pc')
        seed.assert_not_called(); start.assert_not_called(); self.slack.pages.assert_not_called()

    def test_actual_release_not_elapsed_time_is_required(self):
        for change in ({'new_intake_disabled': False}, {'new_starts_disabled': False}, {'cutover_at': '99.0'}):
            self.release.write_text(json.dumps({**self.receipt, **change}))
            with self.subTest(change=change), self.assertRaises(ValueError):
                direct.release_receipt(self.cfg)

    def test_mac_keeps_observing_accepted_job_without_starting_another(self):
        with self.store.db:
            self.store.db.execute("INSERT INTO messages(ts,parent,text,state,acked) VALUES('200.1','200.1','old','ide_running',1)")
        with patch.object(ide_bridge, '_advance') as observe, \
             patch.object(ide_bridge.headless_codex, 'advance') as start:
            result = ide_bridge.observe_external_channel(self.store, self.slack, {}, None, self.root)
        self.assertEqual(result['state'], 'channel_owned_by_pc')
        self.assertFalse(observe.call_args.args[5])
        start.assert_not_called()

    def test_config_refuses_other_channels_and_external_state_directories(self):
        cfg = {**self.cfg, 'state_directory': str(self.root / 'device-setup/local/pc-direct/generation-1')}
        path = self.root / 'config.json'
        with patch.object(direct, 'ROOT', self.root):
            path.write_text(json.dumps(cfg))
            self.assertEqual(direct.load_config(path)['device'], 'pc')
            for change in ({'slack': {**cfg['slack'], 'channel_id': 'C0C69UN1N31'}},
                           {'state_directory': str(self.root / 'outside')}, {'cutover_at': '0.0'}):
                path.write_text(json.dumps({**cfg, **change}))
                with self.subTest(change=change), self.assertRaises(ValueError): direct.load_config(path)

    def test_direct_pc_reuses_intake_and_runner_without_remote_queue(self):
        with patch.object(ownership, 'local_device', return_value='pc'), \
             patch.object(direct.pc_dispatch, 'revision', return_value=COMMIT), \
             patch.object(headless_codex, 'advance', return_value={'state': 'idle'}) as runner, \
             patch.object(pc_route, 'advance') as remote:
            direct.tick(self.cfg, self.store, self.slack, self.verified, now=1000)
            direct.tick(self.cfg, self.store, self.slack, self.verified, now=1001)
        self.assertEqual(self.store.db.execute('SELECT count(*) FROM messages').fetchone()[0], 1)
        route = runner.call_args.args[2]
        self.assertEqual(route['slack']['channel_id'], direct.CHANNEL)
        self.assertEqual(route['codex']['sandbox_mode'], 'workspace-write')
        self.assertTrue(route['codex']['network_access'])
        self.assertIsNone(route['codex']['parallel'])
        self.assertFalse(route['codex']['memory_gate'])
        remote.assert_not_called()

    def test_old_parent_is_held_instead_of_reexecuted(self):
        self.slack.history = [dict(ts='200.1', thread_ts='50.1', user=OWNER, text='이전 원고 후속')]
        with patch.object(ownership, 'local_device', return_value='pc'), \
             patch.object(direct.pc_dispatch, 'revision', return_value=COMMIT), \
             patch.object(headless_codex, 'advance', return_value={'state': 'idle'}):
            direct.tick(self.cfg, self.store, self.slack, self.verified, now=1000)
        self.assertEqual(self.store.message('200.1')['state'], 'pc_legacy_hold')
        self.assertTrue(any('중복 실행하지 않습니다' in text for text, _ in self.slack.sent.values()))

    def test_disabled_receiver_and_source_drift_never_start_model(self):
        with patch.object(headless_codex, 'advance') as runner:
            self.assertEqual(direct.tick({**self.cfg, 'enabled': False}, self.store, self.slack, self.verified)['state'], 'disabled')
            with patch.object(ownership, 'local_device', return_value='pc'), \
                 patch.object(direct.pc_dispatch, 'revision', return_value='b' * 40), self.assertRaises(ValueError):
                direct.tick(self.cfg, self.store, self.slack, self.verified)
            runner.assert_not_called()

    def test_membership_failure_does_not_consume_channel_cursor(self):
        self.slack.members = []
        with patch.object(ownership, 'local_device', return_value='pc'), \
             patch.object(direct.pc_dispatch, 'revision', return_value=COMMIT), self.assertRaises(ValueError):
            direct.tick(self.cfg, self.store, self.slack, self.verified, now=1000)
        self.assertEqual(self.store.get_meta('cursor'), '100.0')
        self.assertEqual(self.store.db.execute('SELECT count(*) FROM messages').fetchone()[0], 0)

    def test_read_token_is_not_used_for_writes_and_is_restored_on_error(self):
        bot, read = 'xoxb-' + 'b' * 24, 'xoxp-' + 'r' * 24
        observed = []
        def call(slack, method, payload=None):
            observed.append((method, slack._token))
            if method == 'conversations.replies': raise RuntimeError('read blocked')
            return {'ok': True}
        with patch.dict(direct.os.environ, {'SLACK_BOT_TOKEN': bot, 'SLACK_READ_TOKEN': read}), \
             patch.object(direct.Slack, 'call', new=call):
            client = direct.DirectSlack(self.cfg['slack'], self.root / 'outbox.sqlite3')
            try:
                client.call('conversations.history')
                with self.assertRaises(RuntimeError): client.call('conversations.replies')
                client.call('chat.postMessage')
            finally: client.close()
        self.assertEqual(observed, [('conversations.history', read), ('conversations.replies', read), ('chat.postMessage', bot)])

    def test_doctor_verifies_thread_permissions_but_not_live_writing(self):
        slack = Mock()
        slack.verify_connection.return_value = dict(channel_id=direct.CHANNEL, bot_user_id='U0222222222')
        slack.call.return_value = {'messages': [{'ts': '201.1', 'subtype': 'channel_join'}, {'ts': '200.1'}]}
        with patch.object(direct.pc_dispatch, 'readiness', return_value=dict(id=FP, revision=COMMIT, device='pc')):
            result = direct.doctor(self.cfg, slack)
        self.assertTrue(result['slack_read_verified'])
        self.assertFalse(result['slack_write_verified'])
        self.assertFalse(result['live_writing_verified'])
        slack.pages.assert_called_once_with('conversations.replies', 'messages', ts='200.1')

    def test_runner_does_not_inherit_slack_secrets_and_keeps_sandbox(self):
        secret_names = ('SLACK_BOT_TOKEN', 'SLACK_READ_TOKEN', 'SLACK_APP_TOKEN', 'REELS_PC_TOKEN')
        route = dict(codex=dict(codex_path=sys.executable, sandbox_mode='workspace-write', network_access=True))
        process = Mock(pid=987654)
        with patch.dict(headless_codex.os.environ, {k: 'mock-value' for k in secret_names}), \
             patch.object(headless_codex.subprocess, 'Popen', return_value=process) as spawn, \
             patch.object(headless_codex.execution_metrics, 'observe'):
            headless_codex.start(self.store, route, dict(ts='200.1', parent='200.1'),
                                 'mock writing instruction', self.root / 'result.json')
        self.assertFalse(set(secret_names) & set(spawn.call_args.kwargs['env']))
        self.assertIn('sandbox_mode="workspace-write"', spawn.call_args.args[0])
        self.assertIn('sandbox_workspace_write.network_access=true', spawn.call_args.args[0])


if __name__ == '__main__':
    unittest.main()
