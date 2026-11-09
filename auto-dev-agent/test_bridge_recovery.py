import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import ide_bridge as bridge
from bridge_recovery import recover, close_stale_native
from slack_dev import Store

class RecoveryTests(unittest.TestCase):
    def stale_fixture(self, temp):
        import os
        root = Path(temp)
        store = Store(root / 'channel')
        path = root / 'native.jsonl'
        path.write_text(json.dumps({'type':'event_msg','payload':{'type':'task_started','turn_id':'turn'}}) + '\n')
        os.utime(path, (time.time() - 3600, time.time() - 3600))
        manifest = {'thread_id':'thread','turn_id':'turn','result_file':str(root / 'result.json')}
        with store.db:
            store.db.execute("INSERT INTO messages(ts,parent,text,state,acked) VALUES('1','p','original','ide_running',1)")
            store.db.execute("INSERT INTO messages(ts,parent,text,state,acked) VALUES('2','q','unrelated','queued',1)")
            store.set_meta('ide_job:1', json.dumps(manifest))
        panels = Mock()
        panels.native_status.return_value = {'thread_id':'thread','status':{'type':'idle'}}
        return store, path, panels

    def test_stop_only_closes_confirmed_idle_without_requeue_or_losing_manifest(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(bridge, 'STATE', Path(temp) / 'state'):
            store, path, panels = self.stale_fixture(temp)
            try:
                manifest = store.get_meta('ide_job:1')
                with patch.object(bridge, 'thread_source', return_value=path):
                    result = close_stale_native(store, store.message('1'), {'codex_home':temp}, panels, 'explicit stop')
                self.assertEqual(result, 'cancelled_without_restart')
                self.assertEqual(store.message('1')['state'], 'cancelled')
                self.assertEqual(store.message('2')['state'], 'queued')
                self.assertEqual(store.get_meta('ide_job:1'), manifest)
                self.assertFalse(bridge.thread_busy(path))
                panels.interrupt_native.assert_not_called()
                with path.open('a') as f:
                    f.write(json.dumps({'type':'event_msg','payload':{'type':'task_started','turn_id':'new'}})+'\n')
                self.assertTrue(bridge.thread_busy(path))
            finally: store.close()

    def test_stop_only_active_waits_for_real_terminal(self):
        with tempfile.TemporaryDirectory() as temp:
            store, path, panels = self.stale_fixture(temp)
            try:
                panels.native_status.return_value['status'] = {'type':'active','activeFlags':['waitingOnApproval']}
                with patch.object(bridge, 'thread_source', return_value=path):
                    result = close_stale_native(store, store.message('1'), {'codex_home':temp}, panels, 'explicit stop')
                self.assertEqual(result, 'interrupted_wait_for_terminal')
                self.assertEqual(store.message('1')['state'], 'ide_running')
                panels.interrupt_native.assert_called_once_with(bridge.ROOT, 'thread', 'turn', 'explicit stop')
            finally: store.close()

    def test_stop_only_refuses_uncertain_changed_or_completed_execution(self):
        for case in ('missing_authorization','wrong_thread','not_loaded','changed','result','rpc_failure','recent','terminal'):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as temp:
                store, path, panels = self.stale_fixture(temp)
                try:
                    if case == 'wrong_thread': panels.native_status.return_value['thread_id']='other'
                    if case == 'not_loaded': panels.native_status.return_value['status']={'type':'notLoaded'}
                    if case == 'changed':
                        def changed(*args):
                            with path.open('a') as f: f.write('{}\n')
                            return {'thread_id':'thread','status':{'type':'idle'}}
                        panels.native_status.side_effect=changed
                    if case == 'result': (Path(temp)/'result.json').write_text('{}')
                    if case == 'rpc_failure': panels.native_status.side_effect=TimeoutError('unavailable')
                    if case == 'recent':
                        path.touch()
                        panels.native_status.return_value['status']={'type':'active'}
                    if case == 'terminal':
                        with path.open('a') as f:
                            f.write(json.dumps({'type':'event_msg','payload':{'type':'task_complete','turn_id':'turn'}})+'\n')
                    with patch.object(bridge, 'thread_source', return_value=path):
                        if case in ('missing_authorization','wrong_thread','rpc_failure'):
                            with self.assertRaises((ValueError,TimeoutError)):
                                close_stale_native(store,store.message('1'),{'codex_home':temp},panels,'' if case=='missing_authorization' else 'stop')
                        else:
                            outcome=close_stale_native(store,store.message('1'),{'codex_home':temp},panels,'stop')
                            self.assertIn(outcome,('blocked_native_status','changed_retry','result_pending','live_preserved','terminal_pending'))
                    self.assertEqual(store.message('1')['state'],'ide_running')
                    panels.interrupt_native.assert_not_called()
                finally: store.close()

    def test_confirmed_idle_orphan_can_close_after_panel_refresh(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(bridge, 'STATE', Path(temp) / 'state'):
            store, path, panels = self.stale_fixture(temp)
            try:
                path.touch()
                with patch.object(bridge, 'thread_source', return_value=path):
                    self.assertEqual(close_stale_native(store,store.message('1'),{'codex_home':temp},panels,'explicit stop'),
                                     'cancelled_without_restart')
            finally: store.close()

    def test_independent_start_preserves_live_target_and_requires_authorization(self):
        from bridge_recovery import start_independent_latest
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp))
            try:
                with store.db:
                    store.db.execute("INSERT INTO messages(ts,parent,text,state,acked) VALUES('1','p','original','ide_running',1)")
                route = {'start_thread_allowlist':['p']}
                self.assertEqual(start_independent_latest(store, route, {}, Mock(), 'p', 'explicit'), {'state':'live_preserved'})
                with self.assertRaises(ValueError):
                    start_independent_latest(store, route, {}, Mock(), 'p', '')
                self.assertEqual(store.message('1')['state'], 'ide_running')
            finally: store.close()

    def test_compressed_settings_preserve_unicode_line_separators(self):
        from ide_panels import inherited_settings
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'native.jsonl'
            Path(str(path) + '.zst').touch()
            data = json.dumps({'type':'message','text':'before\u2028after'}, ensure_ascii=False) + '\n'
            data += json.dumps({'type':'turn_context','payload':{'model':'example'}}) + '\n'
            with patch('ide_panels.subprocess.run', return_value=Mock(stdout=data)):
                self.assertEqual(inherited_settings(path, temp)['model'], 'example')

    def test_idle_prefix_does_not_hide_new_execution(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(bridge, 'STATE', Path(temp) / 'state'):
            path = Path(temp) / 'native.jsonl'
            event = lambda turn: json.dumps({'type':'event_msg','payload':{'type':'task_started','turn_id':turn}}) + '\n'
            path.write_text(event('stale'))
            self.assertTrue(bridge.thread_busy(path))
            receipt = bridge.idle_receipt_path(path); receipt.parent.mkdir(parents=True)
            receipt.write_text(json.dumps({'path':str(path.resolve()),'offset':path.stat().st_size}))
            self.assertFalse(bridge.thread_busy(path))
            with path.open('a') as f: f.write(event('new'))
            self.assertTrue(bridge.thread_busy(path))

    def test_live_claude_is_preserved_and_failed_job_audited(self):
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp))
            try:
                with store.db:
                    store.db.execute("INSERT INTO messages(ts,parent,text,state,acked) VALUES('1.0','1.0','original','claude_failed',1)")
                    store.set_meta('ide_job:1.0', json.dumps({'runner':'claude','pid':123}))
                row = store.message('1.0')
                with patch('claude_runner.alive', return_value=True):
                    self.assertEqual(recover(store,row,{},Mock(),'explicit'), 'live_preserved')
                self.assertEqual(store.message('1.0')['state'],'claude_failed')
                with patch('claude_runner.alive', return_value=False):
                    self.assertEqual(recover(store,row,{},Mock(),'explicit'), 'requeued')
                self.assertEqual(store.message('1.0')['text'],'original')
                self.assertIn('explicit',store.db.execute("SELECT value FROM meta WHERE key LIKE 'recovery:%'").fetchone()[0])
            finally: store.close()

if __name__ == '__main__': unittest.main()
