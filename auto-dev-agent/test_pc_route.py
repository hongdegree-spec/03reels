import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import ide_bridge
import pc_dispatch
import pc_route
from slack_dev import Store


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = Store(self.root / 'inbox')
        self.addCleanup(self.store.close)
        self.slack = Mock()
        self.bridge = Mock()
        self.bridge.instruction_identity.side_effect = lambda s, r, row: row.update(sender_id='U_TEST')
        self.bridge.eligible_queue.side_effect = lambda s, r: s.db.execute(
            "SELECT * FROM messages WHERE state='queued' AND acked=1 ORDER BY ts").fetchall()
        self.route = dict(label='원고작성', execution_target='pc',
            slack={'channel_id': pc_dispatch.CHANNEL},
            pc_remote=dict(enabled=True, source_checkout=str(self.root), queue_state=str(self.root / 'queue')))
        self.commit = patch.object(pc_dispatch, 'revision', return_value='a' * 40)
        self.commit.start(); self.addCleanup(self.commit.stop)

    def add_job(self, ts='100.1', parent='100.1'):
        with self.store.db:
            self.store.db.execute('INSERT INTO messages(ts,parent,text,state,acked) VALUES(?,?,?,?,1)',
                                  (ts, parent, '요식업 사업 주제 후보 조사', 'queued'))

    def advance(self):
        return pc_route.advance(self.store, self.slack, self.route, None, '/unused', self.bridge)

    def test_missing_pc_configuration_never_invokes_local_model(self):
        self.add_job()
        self.route['pc_remote'] = {}
        self.assertEqual(self.advance()['state'], 'waiting_for_pc_connection')
        self.bridge._advance.assert_not_called()
        self.assertEqual(self.store.db.execute('SELECT state FROM messages').fetchone()[0], 'queued')

    def test_enqueue_without_pc_stays_pending_and_is_not_enqueued_twice(self):
        self.add_job()
        self.advance(); self.advance()
        queue = pc_dispatch.Queue(self.root / 'queue', 'a' * 40)
        with queue.db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM jobs').fetchone()[0], 1)
        self.bridge._advance.assert_not_called()
        self.assertEqual(self.store.db.execute('SELECT state FROM messages').fetchone()[0], 'pc_queued')

    def test_legacy_owner_requires_explicit_release(self):
        self.add_job()
        with self.store.db: self.store.set_meta('ide_thread:100.1', 'old-chat')
        self.assertEqual(self.advance()['state'], 'waiting_for_owner_handoff')
        self.route['pc_remote']['released_threads'] = ['100.1']
        self.assertEqual(self.advance()['state'], 'waiting_for_pc')

    def test_completed_pc_result_returns_to_original_slack_thread(self):
        self.add_job()
        self.advance()
        queue = pc_dispatch.Queue(self.root / 'queue', 'a' * 40)
        queue.register(dict(id='1' * 16, device='pc', system='Linux', wsl=True,
                            revision='a' * 40, ready=True, backend='codex-exec'))
        claim = queue.claim('1' * 16)
        queue.acknowledge('1' * 16, claim['id'], claim['receipt'])
        queue.finish('1' * 16, claim['id'], claim['receipt'],
            dict(state='needs_input', summary='요식업 세부 주제 후보', verification='모의 검사', question='주제를 선택해주세요.'))
        self.advance()
        call = self.bridge.send_public.call_args
        self.assertEqual(call.args[1]['parent'], '100.1')
        self.assertIn('요식업', call.args[3])
        self.assertEqual(self.store.db.execute('SELECT state FROM messages').fetchone()[0], 'reported')

    def test_pc_target_never_reaches_existing_local_dispatchers(self):
        with patch.object(ide_bridge.pc_route, 'advance') as old_rpc, \
             patch.object(ide_bridge.headless_codex, 'advance') as local:
            result = ide_bridge.advance(self.store, self.slack,
                {**self.route, 'orchestrator': 'codex_headless'}, None, '/unused')
            self.assertEqual(result['state'], 'channel_owned_by_pc')
            local.assert_not_called()
            old_rpc.assert_not_called()


if __name__ == '__main__':
    unittest.main()
