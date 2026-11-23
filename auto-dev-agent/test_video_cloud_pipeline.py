"""Integration fixtures: real JSON subprocess ports, no service or media execution."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from video_cloud import Ledger
from video_cloud_pipeline import accepted_request, advance_host, Blocked, CommandAdapter, ExistingReturnAdapter, Pipeline, Ports

FIXTURE=r'''
import hashlib,json,sys
from pathlib import Path
root=Path(sys.argv[1]);state_path=root/'adapter-state.json'
state=json.loads(state_path.read_text()) if state_path.exists() else {'receipts':{},'calls':{},'polls':0}
q=json.load(sys.stdin);op=q['operation'];payload=q['payload'];key=payload['operation_id']
def save():state_path.write_text(json.dumps(state))
if op=='lookup':
 print(json.dumps({'receipt':state['receipts'].get(key)}));raise SystemExit
state['calls'][op]=state['calls'].get(op,0)+1
r=payload['request'];rec={'operation_id':key,'confirmed':True,'evidence':'fixture-only exact operation receipt'}
data=b'fixture MP4 bytes - not an actual video'
if state.get('revision',1)>1 and not (root/'reuse-output').exists():data+=(' revision '+str(state['revision'])).encode()
output={'library_file_id':'lib_fixture_out','file_id':'fixture_out','name':'review.mp4','bytes':len(data),'version':0,'sha256':hashlib.sha256(data).hexdigest()}
if op=='download':
 p=Path(r['order_root'])/r['destination'];p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b'original fixture')
 s=p.stat();rec.update(file_id=r['file_id'],destination=r['destination'],local_path=str(p),bytes=s.st_size,completed=True,
  sha256=hashlib.sha256(p.read_bytes()).hexdigest(),file_identity=[s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns])
elif op=='publish_inputs':
 reference={'library_file_id':'lib_fixture_in','file_id':'fixture_in','name':'input.zip','bytes':17,'version':0,'sha256':'a'*64}
 rec.update(input=reference)
elif op in ('submit','followup'):
 state['task']='cloud-fixture-1';state['revision']=r['revision'];state['title']=r.get('title',state.get('title'))
 rec.update(task_id=state['task'],title=state['title'],runtime='codexCloud')
elif op=='read':rec.update(task_id=state['task'],turn_state='running' if (root/'active-turn').exists() and state['calls']['read']==1 else 'completed')
elif op=='request_stop':rec.update(task_id=state['task'],stop_requested=True)
elif op=='poll':
 state['polls']+=1
 review={'task_id':state['task'],'engine':'ffmpeg','remote_runtime_verified':True,'local_render_count':0,'hyperframes_count':0,
  'guide_report':'fixture bound guide','source_binding':'fixture bound source','visual_sync_checked':True,'whole_audio_asr':True,
  'decision':'review_ready_with_limits','audio_tool_unsupported':'fixture capability result','limitations':['fixture: 직접 청취 미실행'],
  'output':output}
 rec.update(task_id=state['task'],revision=state['revision'],state='completed',review=review,
  worker_receipt={'task_id':state['task'],'revision':state['revision'],'engine':'ffmpeg','automatic_checks':'passed',
   'input_sha256':'a'*64,'output_sha256':output['sha256']})
 if (root/'running-once').exists() and state['polls']==1:rec['state']='running'
 if (root/'stale-output').exists():rec['revision']-=1
 if (root/'needs-review').exists():rec['output']=output;rec.pop('review')
elif op=='receive_output':
 p=Path(r['destination']);p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
 if (root/'corrupt-output').exists():p.write_bytes(b'x'*len(data))
 rec.update(local_path=str(p),output=r['output'])
elif op=='return':rec.update(destination=r['destination'],sha256=r['output']['sha256'])
else:raise RuntimeError('unsupported fixture operation')
state['receipts'][key]=rec;save()
# Simulate a lost response after a confirmed side effect. Never actually sleeps.
if (root/('lose-'+op)).exists() and state['calls'][op]==1:raise SystemExit(2)
print(json.dumps(rec))
'''


class PipelineIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name).resolve()
        self.script=self.root/'adapter.py';self.script.write_text(FIXTURE)
        common=dict(verification='fixture',evidence='integration fixture',test_only=True,
                    private_input=True,private_output=True,same_owner=True,owner_id='fixture-owner')
        port=CommandAdapter([sys.executable,str(self.script),str(self.root)],common)
        self.ports=Ports(download=port,media=port,cloud=port,returns=port,fixture=True)
        self.ledger=Ledger(self.root/'ledger.sqlite3')
        self.pipeline=Pipeline(self.ledger,self.ports,self.root/'returned')
        self.route=dict(label='영상편집',slack={'channel_id':'C0CDRTGJU1K'})
        self.row=dict(ts='200.123456',parent='200.123456',text='편집',acked=1,sender_id='verified-user',accepted_evidence='fixture admission')
        self.scope=dict(client_id='fixture-client',video_id='05',order_id=self.row['parent'])
        self.request=accepted_request(self.route,self.row,scope=self.scope,client='고객',subject='시험')
        self.plan=dict(devices=[dict(id='mac',platform='mac',connected=True,download_verified=True,evidence='fixture')],
            environment_id='fixture-environment',project={'existing_remote_assembly':'fixture-pinned-project'},assets=[dict(
            **self.scope,file_id='drive-fixture',parent_id='folder-fixture',order_root=str(self.root/'order'),
            destination='source/original.mp4',device_id='mac',role='original',evidence='fixture intake')])

    def tearDown(self):
        self.ledger.close();self.tmp.cleanup()

    def calls(self):
        return json.loads((self.root/'adapter-state.json').read_text())['calls']

    def test_slack_full_fixture_and_duplicate_after_restart(self):
        first=self.pipeline.tick(self.request,self.plan)
        self.assertEqual(first['state'],'done',first)
        self.assertEqual(first['verification'],'fixture')
        self.assertTrue(Path(first['mp4']).is_file())
        self.ledger.close();self.ledger=Ledger(self.root/'ledger.sqlite3')
        self.pipeline=Pipeline(self.ledger,self.ports,self.root/'returned')
        duplicate=self.pipeline.tick(self.request,self.plan)
        self.assertTrue(duplicate['duplicate'],duplicate)
        for action in ('download','publish_inputs','submit','receive_output','return'):
            self.assertEqual(self.calls()[action],1,action)

    def test_pixel_full_fixture_uses_only_pixel_return(self):
        self.request=accepted_request(self.route,{**self.row,'origin':'pixel_owner'},scope=self.scope,
                client='고객',subject='시험',pixel_receipt='b'*32)
        result=self.pipeline.tick(self.request,self.plan)
        self.assertEqual(result['state'],'done',result)
        self.assertEqual(result['return_receipt']['destination']['type'],'pixel')
        self.assertNotIn('channel',result['return_receipt']['destination'])

    def test_running_tick_never_resubmits(self):
        (self.root/'running-once').touch()
        self.assertEqual(self.pipeline.tick(self.request,self.plan)['state'],'continue')
        second=self.pipeline.tick(self.request,self.plan)
        self.assertEqual(second['state'],'done',second)
        self.assertEqual(self.calls()['submit'],1)
        self.assertEqual(self.calls()['download'],1)
        self.assertEqual(self.calls()['publish_inputs'],1)

    def test_lost_submit_response_reconciles_exact_receipt(self):
        (self.root/'lose-submit').touch()
        first=self.pipeline.tick(self.request,self.plan)
        self.assertIn('RECONCILE',first['blocked'])
        second=self.pipeline.tick(self.request,self.plan)
        self.assertEqual(second['state'],'done',second)
        self.assertEqual(self.calls()['submit'],1)

    def test_lost_return_response_never_duplicates_send(self):
        (self.root/'lose-return').touch()
        self.assertIn('RECONCILE',self.pipeline.tick(self.request,self.plan)['blocked'])
        self.assertEqual(self.pipeline.tick(self.request,self.plan)['state'],'done')
        self.assertEqual(self.calls()['return'],1)

    def test_changed_instruction_reuses_task_after_previous_turn_done(self):
        self.assertEqual(self.pipeline.tick(self.request,self.plan)['state'],'done')
        new={**self.request,'event_id':'later:201.123456','instruction':'자막 수정'}
        result=self.pipeline.tick(new,self.plan)
        self.assertEqual(result['state'],'done',result)
        self.assertEqual(self.calls()['submit'],1)
        self.assertEqual(self.calls()['followup'],1)
        self.assertEqual(self.calls()['download'],1)

    def test_feedback_cannot_reuse_previous_sample(self):
        self.assertEqual(self.pipeline.tick(self.request,self.plan)['state'],'done')
        (self.root/'reuse-output').touch()
        result=self.pipeline.tick({**self.request,'event_id':'new-feedback','instruction':'자막 수정'},self.plan)
        self.assertIn('PREVIOUS_SAMPLE_REUSED',result['blocked']);self.assertEqual(self.calls()['submit'],1)

    def test_verified_cloud_input_skips_local_download_entirely(self):
        plan=copy.deepcopy(self.plan);reference=dict(kind='private_media',access='owner_private',provider_id='google_drive',
          owner_id='fixture-owner',object_id='private-input',version=1,bytes=17,sha256='a'*64,name='input.zip')
        plan['approved_cloud_input']=reference;self.ports.adapters['download']=None
        self.ports.get('media').validate_cloud_input=lambda ref,env,project:dict(verified=True,input=ref,environment_id=env,evidence='fixture actual-read contract')
        result=self.pipeline.tick(self.request,plan)
        self.assertEqual(result['state'],'done',result);self.assertNotIn('download',self.calls());self.assertNotIn('publish_inputs',self.calls())

    def test_corrupt_or_stale_output_never_returns(self):
        for marker in ('corrupt-output','stale-output'):
            with self.subTest(marker=marker):
                (self.root/marker).touch()
                result=self.pipeline.tick(self.request,self.plan)
                self.assertIn('blocked',result)
                self.assertNotIn('return',self.calls())
                (self.root/marker).unlink()
                # Keep the first corrupted recovery bound; no silent overwrite/retry.
                if marker=='corrupt-output':
                    self.assertNotIn('return',self.calls())

    def test_new_followup_requests_normal_stop_and_waits(self):
        self.assertEqual(self.pipeline.tick(self.request,self.plan)['state'],'done')
        (self.root/'active-turn').touch()
        request={**self.request,'event_id':'latest:201.123456','instruction':'최신 수정'}
        first=self.pipeline.tick(request,self.plan)
        self.assertEqual(first['state'],'continue',first)
        self.assertIn('정상 종료',first['summary'])
        self.assertNotIn('followup',self.calls())
        second=self.pipeline.tick(request,self.plan)
        self.assertEqual(second['state'],'done',second)
        self.assertEqual(self.calls()['request_stop'],1)
        self.assertEqual(self.calls()['followup'],1)
        self.assertEqual(self.calls()['submit'],1)

    def test_missing_adapter_blocks_before_download(self):
        result=Pipeline(self.ledger,Ports(),self.root/'return').tick(self.request,self.plan)
        self.assertEqual(result['blocked'],'ADAPTER_UNCONFIGURED_DOWNLOAD')
        self.assertFalse((self.root/'adapter-state.json').exists())

    def test_recovery_without_review_never_sends_to_customer(self):
        (self.root/'needs-review').touch()
        result=self.pipeline.tick(self.request,self.plan)
        self.assertEqual(result['blocked'],'PRODUCTION_REVIEW_REQUIRED',result)
        self.assertTrue(Path(result['mp4']).is_file())
        self.assertNotIn('return',self.calls())

    def test_unverified_media_and_fixture_live_mix_block(self):
        self.ports.fixture=False
        result=self.pipeline.tick(self.request,self.plan)
        self.assertIn('ADAPTER_NOT_VERIFIED',result['blocked'])
        self.assertFalse((self.root/'adapter-state.json').exists())

    def test_mapping_change_conflict_has_no_second_effect(self):
        self.pipeline.tick(self.request,self.plan)
        other=copy.deepcopy(self.plan);other['assets'][0]['file_id']='different'
        result=self.pipeline.tick(self.request,other)
        self.assertIn('계획 충돌',result['blocked'])
        self.assertEqual(self.calls()['download'],1)

    def test_stop_keeps_outputs_and_no_new_side_effect(self):
        self.pipeline.tick(self.request,self.plan)
        before=self.calls()
        result=self.pipeline.tick({**self.request,'event_id':'stop','instruction':'중지'},self.plan)
        self.assertIn('LATEST_INSTRUCTION_CHANGED',result['blocked'])
        self.assertEqual(self.calls(),before)

    def test_new_ingress_during_poll_blocks_recovery_and_send(self):
        arrived=[]
        def guard():
            if arrived:raise Blocked('LATEST_ACCEPTED_FOLLOWUP_MUST_BE_MERGED')
        adapter=self.ports.get('cloud');original=adapter.invoke
        def invoke(key,kind,payload):
            result=original(key,kind,payload)
            if kind=='poll':arrived.append(True)
            return result
        pipeline=Pipeline(self.ledger,self.ports,self.root/'returned',current_guard=guard)
        with patch.object(adapter,'invoke',side_effect=invoke):
            result=pipeline.tick(self.request,self.plan)
        self.assertEqual(result['blocked'],'LATEST_ACCEPTED_FOLLOWUP_MUST_BE_MERGED')
        self.assertNotIn('return',self.calls())
        self.assertNotIn('receive_output',self.calls())

    def test_late_submit_receipt_adopted_after_new_instruction_without_resubmit(self):
        arrived=[]
        def guard():
            if arrived:raise Blocked('LATEST_ACCEPTED_FOLLOWUP_MUST_BE_MERGED')
        adapter=self.ports.get('cloud');original=adapter.invoke
        def invoke(key,kind,payload):
            result=original(key,kind,payload)
            if kind=='submit':arrived.append(True)
            return result
        with patch.object(adapter,'invoke',side_effect=invoke):
            first=Pipeline(self.ledger,self.ports,self.root/'returned',current_guard=guard).tick(self.request,self.plan)
        self.assertIn('blocked',first)
        latest={**self.request,'event_id':'latest','instruction':'최신 자막'}
        result=self.pipeline.tick(latest,self.plan)
        self.assertEqual(result['state'],'done',result)
        self.assertEqual(self.calls()['submit'],1)
        self.assertEqual(self.calls()['followup'],1)

    def test_raw_unaccepted_ingress_denied(self):
        with self.assertRaises(ValueError):
            accepted_request(self.route,{**self.row,'acked':0},scope=self.scope,client='고객',subject='시험')

    def test_existing_slack_return_reuses_uploader_with_expected_hash(self):
        from unittest.mock import Mock
        upload=Mock(return_value={'status':'uploaded','file_id':'fixture'})
        adapter=ExistingReturnAdapter(slack_upload=upload,pixel_return=Mock(),lookup=Mock(),evidence='fixture seam')
        payload={'local_path':'/fixture/review.mp4','destination':self.request['destination'],
                 'limitations':[],'output':{'sha256':'a'*64}}
        result=adapter.invoke('fixture-operation','return',payload)
        self.assertEqual(upload.call_args.kwargs,{'expected_sha256':'a'*64})
        self.assertEqual(result['destination'],self.request['destination'])

    def test_actual_host_entry_requires_real_rollout_evidence(self):
        from slack_dev import Store
        import ide_bridge
        store=Store(self.root/'queue')
        route={**self.route,'video_execution':{'mode':'cloud_ffmpeg'}}
        try:
            with patch('headless_codex.start') as spawn:
                result=ide_bridge.advance(store,None,route,None,self.root)
            self.assertEqual(result['reason'],'REAL_MEDIA_ROUNDTRIP_REQUIRED')
            spawn.assert_not_called()
            self.assertFalse((self.root/'adapter-state.json').exists())
        finally:store.close()

    def test_actual_store_and_host_entry_for_both_ingress_fixtures(self):
        from slack_dev import Store
        import ide_bridge
        for origin in ('slack','pixel_owner'):
            with self.subTest(origin=origin):
                # Isolated host/port state per origin; no production Slack object.
                r=self.root/origin;r.mkdir()
                port=CommandAdapter([sys.executable,str(self.script),str(r)],self.ports.get('cloud').capabilities())
                ports=Ports(download=port,media=port,cloud=port,returns=port,fixture=True)
                store=Store(r/'queue')
                row={**self.row,'origin':origin}
                with store.db:
                    store.accept(dict(ts=row['ts'],user=row['sender_id'],text=row['text']),row['sender_id'],'100.0')
                    store.set_meta('instruction_sender:'+row['ts'],row['sender_id'])
                    if origin=='pixel_owner':
                        store.set_meta('ide_origin:'+row['ts'],'pixel_owner')
                        store.set_meta('pixel_receipt:'+row['ts'],'b'*32)
                store.change(row['ts'],acked=1)
                plan=copy.deepcopy(self.plan);plan['assets'][0]['order_root']=str(r/'order')
                cfg=dict(mode='cloud_ffmpeg',rollout_evidence=dict(actual_source_subtitle_roundtrip=True,
                    reviewed=True,evidence_path='fixture-only-not-production'),orders={row['parent']:dict(
                    scope=self.scope,client='고객',subject='시험',plan=plan)})
                route={**self.route,'video_execution':cfg}
                reports=[]
                try:
                    with patch('video_cloud_pipeline.load_ports',return_value=ports), \
                         patch.object(ide_bridge,'eligible_queue',side_effect=lambda s,r:list(s.db.execute("SELECT * FROM messages WHERE state='queued' AND acked=1"))), \
                         patch.object(ide_bridge,'send_public',side_effect=lambda *a:reports.append(a)), \
                         patch('headless_codex.start') as spawn:
                        result=ide_bridge.advance(store,None,route,None,r)
                    if origin=='pixel_owner':
                        self.assertEqual(result['reason'],'VIDEO_RELEASE_SLACK_ONLY');self.assertFalse(reports);spawn.assert_not_called();continue
                    self.assertEqual(result['state'],'reported',result)
                    self.assertEqual(store.message(row['ts'])['state'],'reported')
                    self.assertEqual(result['result']['return_receipt']['destination']['type'],'pixel' if origin=='pixel_owner' else 'slack')
                    self.assertTrue(reports)
                    spawn.assert_not_called()
                finally:store.close()

    def test_host_observes_existing_runner_without_handoff(self):
        from slack_dev import Store
        import ide_bridge
        store=Store(self.root/'queue')
        with store.db:
            store.accept(dict(ts=self.row['ts'],user='Ufixture',text='existing'),'Ufixture','100.0')
            store.set_meta('ide_job:'+self.row['ts'],json.dumps({'runner':'codex_headless','pid':123}))
        store.change(self.row['ts'],state='ide_running',acked=1)
        try:
            with patch.object(ide_bridge,'_advance',return_value={'state':'observed'}) as observe, \
                 patch('video_cloud_pipeline.advance_host') as handoff:
                r=ide_bridge.advance(store,None,{**self.route,'video_execution':{'mode':'cloud_ffmpeg'}},None,self.root)
            self.assertEqual(r['state'],'existing_owner_observed')
            observe.assert_called_once();handoff.assert_not_called()
            self.assertEqual(json.loads(store.get_meta('ide_job:'+self.row['ts']))['pid'],123)
        finally:store.close()

    def test_host_newly_accepted_followup_blocks_old_result(self):
        from slack_dev import Store
        from types import SimpleNamespace
        store=Store(self.root/'queue')
        with store.db:
            for ts in ('200.123456','201.123456'):
                store.accept(dict(ts=ts,thread_ts='200.123456',user='Ufixture',text='지시'),'Ufixture','100.0')
        for ts in ('200.123456','201.123456'):store.change(ts,acked=1)
        bridge=SimpleNamespace(eligible_queue=lambda s,r:list(s.db.execute("SELECT * FROM messages WHERE state='queued' ORDER BY ts")))
        route={**self.route,'video_execution':dict(rollout_evidence=dict(actual_source_subtitle_roundtrip=True,reviewed=True,evidence_path='fixture'))}
        try:
            result=advance_host(store,None,route,bridge,ports=self.ports)
            self.assertEqual(result['reason'],'LATEST_ACCEPTED_FOLLOWUP_MUST_BE_MERGED')
            self.assertFalse((self.root/'adapter-state.json').exists())
        finally:store.close()


if __name__=='__main__':unittest.main()
