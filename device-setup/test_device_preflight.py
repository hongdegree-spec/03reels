import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import device_preflight as p
import verify_source
SHA = 'a'*40


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
    def tearDown(self): self.tmp.cleanup()
    def config(self,name,value):
        path=self.root/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(value));return path
    def test_actual_device_classification_requires_wsl2(self):
        self.assertEqual(p.device_kind('Darwin','x',False),'mac')
        self.assertEqual(p.device_kind('Linux','6.6-microsoft-standard-WSL2',True),'pc')
        for system,release,wsl in [('Windows','11',False),('Linux','WSL1',True),('Linux','6.6',False)]:
            self.assertIsNone(p.device_kind(system,release,wsl))
    def test_config_whitelist_never_exports_tokens_endpoints_or_identity_values(self):
        self.config('auto-dev-agent/ide-bridge-config.json',dict(enabled=True,secret='NEVER_EXPOSE_ME',pc_remote={'enabled':True,'url':'NEVER_EXPOSE_ENDPOINT'},device_dispatch={'enabled':True,'migration_verified':False,'devices':{'pc':{'identity':'NEVER_EXPOSE_ID'}},'profiles':{'scope':'private'}}))
        result=p.connection_summary(self.root);encoded=json.dumps(result)
        self.assertNotIn('NEVER_EXPOSE',encoded)
        self.assertEqual(result['files']['bridge']['registry_count'],1)
        self.assertFalse(result['approved_connection_verified']);self.assertFalse(result['network_probe_attempted'])
    def test_missing_connection_and_journal_do_not_create_anything(self):
        before=list(self.root.rglob('*'));connections=p.connection_summary(self.root)
        journal=p.journal_summary(self.root/'missing.sqlite3')
        self.assertFalse(connections['files']['bridge']['present'])
        self.assertFalse(journal['screen_admission']);self.assertFalse(journal['background_admission'])
        self.assertEqual(before,list(self.root.rglob('*')))
    def test_symlink_config_and_snapshot_are_not_followed(self):
        real=self.root/'private';real.write_text('NEVER_EXPOSE_ME')
        link=self.root/'link.sqlite3';link.symlink_to(real)
        self.assertEqual(p.journal_summary(link)['inspection'],'symlink_not_followed')
        target=self.root/'auto-dev-agent/ide-bridge-config.json';target.parent.mkdir();target.symlink_to(real)
        self.assertEqual(p.connection_summary(self.root)['files']['bridge']['inspection'],'symlink_not_followed')
    def test_snapshot_observes_busy_screen_background_slots_without_reading_prompts(self):
        db=self.root/'worker.sqlite3'
        with sqlite3.connect(db) as conn:
            conn.execute('CREATE TABLE operations(id TEXT,job TEXT,state TEXT,result TEXT)')
            for n,(screen,weight,state) in enumerate(((True,1,'starting'),(False,2,'starting'),(False,4,'finished'))):
                conn.execute('INSERT INTO operations VALUES(?,?,?,?)',(str(n),json.dumps({'screen':screen,'weight':weight,'text':'NEVER_EXPOSE_CUSTOMER_PROMPT'}),state,''))
        conn.close();before=db.read_bytes();result=p.journal_summary(db)
        self.assertEqual(result['screen_state'],'busy');self.assertEqual(result['known_background_reserved'],1)
        self.assertEqual(result['known_background_weight'],2);self.assertEqual(result['lock_state'],'unknown')
        self.assertFalse(result['screen_admission']);self.assertFalse(result['background_admission'])
        self.assertNotIn('NEVER_EXPOSE',json.dumps(result));self.assertEqual(before,db.read_bytes())
    def test_live_wal_or_corrupt_snapshot_never_claims_free_slots(self):
        db=self.root/'worker.sqlite3';db.write_bytes(b'corrupt')
        self.assertEqual(p.journal_summary(db)['inspection'],'unreadable_or_invalid_snapshot')
        Path(str(db)+'-wal').write_bytes(b'live')
        result=p.journal_summary(db)
        self.assertEqual(result['inspection'],'live_wal_requires_consistent_approved_snapshot')
        self.assertFalse(result['screen_admission'])
    def test_source_requires_exact_clean_commit_and_manifest(self):
        for dirty,expected,verified in [(False,SHA,True),(True,SHA,False),(False,'b'*40,False)]:
            def git(_root,*args):
                return SHA if args==('rev-parse','HEAD') else 'dirty' if dirty and args==('status','--porcelain') else '' if args==('status','--porcelain') else p.BRANCH
            with patch.object(p,'git_value',side_effect=git),patch.object(verify_source,'verify',return_value={'verified':True}):
                self.assertEqual(p.source_summary(self.root,expected)['pinned_version_verified'],verified)
    def test_missing_manifest_never_becomes_verified(self):
        with patch.object(p,'git_value',side_effect=[SHA,p.BRANCH,'']),patch.object(verify_source,'verify',side_effect=ValueError('invalid')):
            result=p.source_summary(self.root,SHA)
        self.assertFalse(result['manifest_verified'])
    def test_local_probe_is_not_a_worker_heartbeat_or_live_authorization(self):
        self.config('device-setup/assignment-policy.json',{'availability_max_age_seconds':60,'load_max_ratio':.95,'disk_min_gib':20,'default_background_slots':2,'default_background_weight_limit':4})
        with patch.object(p,'source_summary',return_value={'revision':SHA,'clean':True,'pinned_version_verified':True,'manifest_verified':True}),patch.object(p,'device_kind',return_value='mac'),patch.object(p.time,'time',return_value=1000):
            report=p.diagnose(self.root,'mac',SHA)
        self.assertTrue(report['validation']['local_probe_ready'])
        self.assertEqual(report['heartbeat']['local_sample_expires_at'],1060)
        self.assertFalse(report['heartbeat']['worker_heartbeat_verified']);self.assertFalse(report['heartbeat']['published'])
        for key in ('live_dispatch_ready','two_device_e2e_verified','pixel_actual_ui_auth_intake_or_return_verified','customer_authorization_or_account_access_verified'):
            self.assertFalse(report['validation'][key])
    def test_handoff_is_one_line_pinned_wsl_command_without_activation(self):
        line=p.handoff_instruction(SHA)
        self.assertNotIn('\n',line);self.assertIn('--expected-device pc --expected-revision '+SHA,line)
        self.assertIn('Windows 네이티브 Codex',line);self.assertIn('WSL2',line)
        self.assertIsNone(p.handoff_instruction('not-a-commit'))
    def test_smoke_is_fixture_only_and_does_not_inherit_auth_environment(self):
        result=subprocess.CompletedProcess([],0,'','Ran 40 tests in 0.2s\nOK')
        with patch.dict(p.os.environ,{'REELS_PC_TOKEN':'NEVER_EXPOSE_ME','SLACK_TOKEN':'NEVER_EXPOSE_ME'}),patch.object(p.subprocess,'run',return_value=result) as run:
            value=p.fixture_smoke(self.root)
        self.assertEqual(value['tests_run'],40);self.assertEqual(value['state'],'passed')
        self.assertNotIn('REELS_PC_TOKEN',run.call_args.kwargs['env']);self.assertNotIn('SLACK_TOKEN',run.call_args.kwargs['env'])
        self.assertNotIn('NEVER_EXPOSE',json.dumps(value));self.assertIn('test_device_dispatch',run.call_args.args[0])
    def test_smoke_failure_timeout_never_claims_success(self):
        with patch.object(p.subprocess,'run',side_effect=subprocess.TimeoutExpired('fixture',60)):
            self.assertEqual(p.fixture_smoke(self.root)['state'],'failed_or_timed_out')
    def test_unverified_cli_source_blocks_smoke_and_handoff(self):
        report={'validation':{'local_probe_ready':False,'fixture_smoke':'not_requested'},'source':{'revision':SHA}}
        with patch.object(p.sys,'argv',['probe','--expected-device','pc','--expected-revision',SHA,'--smoke','--handoff']),patch.object(p,'diagnose',return_value=report),patch.object(p,'fixture_smoke') as smoke,redirect_stdout(io.StringIO()):
            self.assertEqual(p.main(),2)
        smoke.assert_not_called();self.assertIsNone(report['windows_native_codex_handoff'])

    def test_dispatch_snapshot_observes_uncertainty_errors_without_repair(self):
        db=self.root/'dispatch.sqlite3'
        with sqlite3.connect(db) as conn:
            conn.executescript('CREATE TABLE jobs(state TEXT,reason TEXT);CREATE TABLE deliveries(state TEXT);CREATE TABLE stops(state TEXT);')
            conn.executemany('INSERT INTO jobs VALUES(?,?)',[('uncertain',json.dumps({'reason':'adapter_receipt_rejected_reconcile'})),('running','{}'),('finished','{}'),('queued',''),('NEVER_EXPOSE_STATE','')])
            conn.execute("INSERT INTO deliveries VALUES('uncertain')");conn.execute("INSERT INTO stops VALUES('pending')")
        conn.close();before=db.read_bytes();result=p.dispatch_snapshot_summary(db)
        self.assertEqual(result['unconfirmed_work_rights'],2)
        self.assertNotIn('NEVER_EXPOSE',json.dumps(result))
        self.assertEqual(result['recorded_adapter_or_return_errors'],1)
        self.assertEqual(result['delivery_state_counts'],{'uncertain':1})
        self.assertFalse(result['reconciliation_performed']);self.assertEqual(before,db.read_bytes())
    def test_dispatch_snapshot_missing_or_wal_never_invents_zero_uncertainty(self):
        path=self.root/'missing.sqlite3'
        self.assertNotIn('unconfirmed_work_rights',p.dispatch_snapshot_summary(path))
        path.write_bytes(b'not inspected');Path(str(path)+'-wal').write_bytes(b'live')
        self.assertEqual(p.dispatch_snapshot_summary(path)['inspection'],'live_wal_requires_consistent_approved_snapshot')


if __name__=='__main__': unittest.main()
