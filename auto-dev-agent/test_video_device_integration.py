"""Pinned PR3/PR4 composition. Nonmedia bytes, memory adapters, temp DBs only."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

import device_dispatch as dd
import device_route
import ide_bridge
import pixel_office
import video_cloud
from video_cloud_pipeline import Ports, Blocked
from video_device_integration import FixtureHandoff
from video_download_contract import POLICY, SCHEMA
from slack_dev import Store, poll
from test_video_cloud_ingress import SlackFixture, OWNER

SOURCE='f'*40  # Deliberately synthetic fixture worker release, not a live attestation.
INPUT=b'noncustomer input boundary fixture; not media or a real zip'
OUTPUT=b'noncustomer remote output fixture; no render and not an MP4'


def object_ref(name,data):
    return dict(kind='private_media',access='owner_private',provider_id='fixture-private-drive',
                owner_id='fixture-owner',object_id=name,version=1,bytes=len(data),
                sha256=hashlib.sha256(data).hexdigest(),name=name+'.fixture')


def registry():
    return {dev:dict(identity='fixture-approved-'+dev,capabilities=['video_download','writing'],
                     accounts=['fixture-account'],files=['fixture-file'],customer_scopes=['fixture-client'])
            for dev in ('mac','pc')}


class Device:
    def __init__(self,catalog):
        self.catalog=catalog;self.starts=[];self.lookups=[];self.responses={};self.jobs={}
        self.delay=False;self.lose=False;self.after_submit=None;self.normal_returns=[]
    def result(self,operation):
        device,token,job=self.jobs[operation]
        if job.get('feature')!='video_download':
            return dict(state='done',summary='fixture writing only',verification='mock',question='',download_receipt={'must':'be stripped'})
        obj=object_ref('input-fixture',INPUT)
        self.catalog[obj['object_id']]=dict(data=INPUT,input=obj,source=job['download_source'])
        receipt=dict(schema=SCHEMA,work_id=job['id'],dispatch_operation=operation,
                     source_revision=job['source_revision'],device=device,completed=True,
                     file_id=job['download_source']['file_id'],parent_id=job['download_source']['parent_id'],
                     scope={k:job['download_source'][k] for k in ('client_id','video_id','order_id')},
                     input=obj,evidence='memory-only fixture device receipt')
        return dict(state='done',summary='fixture internal download ready',verification='mock private object only',question='',download_receipt=receipt)
    def complete(self,operation):
        device,_,_=self.jobs[operation]
        self.responses[operation]=dict(identity='fixture-approved-'+device,operation=operation,acknowledged=True,result=self.result(operation))
    def submit(self,device,operation,token,job):
        self.starts.append((device,operation,copy.deepcopy(job)));self.jobs[operation]=(device,token,copy.deepcopy(job))
        self.responses[operation]=dict(identity='fixture-approved-'+device,operation=operation,acknowledged=True)
        if not self.delay:self.complete(operation)
        if self.after_submit:self.after_submit(self.responses[operation])
        if self.lose:raise TimeoutError('fixture response loss after start')
        return copy.deepcopy(self.responses[operation])
    def lookup(self,device,operation):
        self.lookups.append(operation);return copy.deepcopy(self.responses.get(operation))
    def stop(self,device,operation,target):
        return dict(identity='fixture-approved-'+device,operation=operation,stopped=True)
    def lookup_stop(self,device,operation):return None
    def deliver(self,jid,destination,result):
        self.normal_returns.append((jid,destination,result))
        return dict(id=jid,destination=destination,delivered=True)
    def lookup_delivery(self,jid,destination):return None


class Media:
    def __init__(self,catalog):
        self.catalog=catalog;self.receipts={};self.calls=[];self.lose=set()
    def capabilities(self):
        return dict(verification='fixture',test_only=True,evidence='memory catalog fixture',
                    private_input=True,private_output=True,same_owner=True,owner_id='fixture-owner')
    def verify_private_input(self,mapping,receipt):
        obj=receipt['input'];record=self.catalog.get(obj['object_id'])
        if not record:return dict(verified=False)
        good=(record['input']==obj and hashlib.sha256(record['data']).hexdigest()==obj['sha256']
              and len(record['data'])==obj['bytes'] and all(record['source'][k]==mapping[k]
                  for k in ('client_id','video_id','order_id','file_id','parent_id')))
        return dict(verified=good,input=obj,scope=receipt['scope'],file_id=mapping['file_id'],evidence='fixture catalog lookup')
    def invoke(self,key,kind,payload):
        self.calls.append(kind);r=dict(operation_id=key,confirmed=True,evidence='fixture media only')
        if kind=='publish_inputs':
            for asset in payload['assets']:
                mapping={**asset['scope'],'file_id':asset['file_id'],'parent_id':asset['parent_id']}
                if not self.verify_private_input(mapping,asset)['verified']:raise Blocked('PRIVATE_INPUT_NOT_VERIFIED')
            r['input']=payload['assets'][0]['input']
        elif kind=='receive_output':
            target=Path(payload['destination']);target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(OUTPUT)
            r.update(output=payload['output'],local_path=str(target))
        else:raise AssertionError(kind)
        self.receipts[key]=copy.deepcopy(r)
        if kind in self.lose:self.lose.remove(kind);raise Blocked('FIXTURE_RESPONSE_LOST')
        return r
    def lookup(self,key):return copy.deepcopy(self.receipts.get(key))


class Remote:
    def __init__(self):
        self.calls=[];self.receipts={};self.lose=set();self.task=None;self.revision=None
        self.input=None;self.title=None;self.running=False;self.stale=False;self.on_poll=None
    def capabilities(self):return dict(verification='fixture',test_only=True,evidence='memory Cloud fixture; no task API')
    def invoke(self,key,kind,payload):
        self.calls.append(kind);r=dict(operation_id=key,confirmed=True,evidence='fixture remote only')
        if kind in ('submit','followup'):
            if kind=='submit':self.task='fixture-task-one';self.title=payload['title']
            self.revision=payload['revision'];self.input=payload['input']
            r.update(task_id=self.task,title=self.title,runtime='codexCloud')
        elif kind=='read':r.update(task_id=self.task,turn_state='completed')
        elif kind=='request_stop':r.update(task_id=self.task,stop_requested=True)
        elif kind=='poll':
            output=object_ref('output-fixture',OUTPUT)
            review=dict(task_id=self.task,engine='ffmpeg',remote_runtime_verified=True,local_render_count=0,
                        hyperframes_count=0,guide_report='fixture only',source_binding='fixture only',
                        visual_sync_checked=True,whole_audio_asr=True,decision='review_ready_with_limits',
                        audio_tool_unsupported='fixture has no audio tool',limitations=['fixture; no real review'],output=output)
            r.update(task_id=self.task,revision=self.revision-1 if self.stale else self.revision,
                     state='running' if self.running else 'completed',review=review,
                     worker_receipt=dict(task_id=self.task,revision=self.revision,engine='ffmpeg',automatic_checks='passed',
                                         input_sha256=self.input['sha256'],output_sha256=output['sha256']))
            if self.on_poll:self.on_poll()
        else:raise AssertionError(kind)
        self.receipts[key]=copy.deepcopy(r)
        if kind in self.lose:self.lose.remove(kind);raise Blocked('FIXTURE_RESPONSE_LOST')
        return r
    def lookup(self,key):return copy.deepcopy(self.receipts.get(key))


class Returns:
    def __init__(self):self.calls=[];self.receipts={};self.lose=False
    def capabilities(self):return dict(verification='fixture',test_only=True,evidence='no Slack/Pixel API; memory return')
    def invoke(self,key,kind,payload):
        assert kind=='return';self.calls.append(copy.deepcopy(payload))
        r=dict(operation_id=key,confirmed=True,evidence='fixture return only',destination=payload['destination'],sha256=payload['output']['sha256'])
        self.receipts[key]=r
        if self.lose:self.lose=False;raise Blocked('FIXTURE_RETURN_RESPONSE_LOST')
        return r
    def lookup(self,key):return copy.deepcopy(self.receipts.get(key))


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name).resolve();self.now=1000
        self.store=Store(self.root/'C0CDRTGJU1K');self.slack=SlackFixture()
        self.reg=registry();self.q=dd.Ledger(self.root/'device-dispatch',SOURCE,self.reg,clock=lambda:self.now)
        self.catalog={};self.device=Device(self.catalog);self.media=Media(self.catalog);self.remote=Remote();self.returns=Returns()
        self.ports=Ports(media=self.media,cloud=self.remote,returns=self.returns,fixture=True)
        self.route=dict(label='영상편집',slack={'channel_id':'C0CDRTGJU1K','approver_id':OWNER},video_execution={'mode':'cloud_ffmpeg'})
        self.parent='200.123456';self.order=dict(scope=dict(client_id='fixture-client',video_id='fixture-video',order_id=self.parent),
              file_id='fixture-original',parent_id='fixture-parent',provider_id='fixture-private-drive',owner_id='fixture-owner',
              accounts=['fixture-account'],files=['fixture-file'],customer_scopes=['fixture-client'])
        self.host=None
        self.refresh()
    def tearDown(self):
        if self.host:self.host.close()
        self.store.close();self.tmp.cleanup()
    def refresh(self,**changes):
        for dev in self.reg:
            prior=getattr(self,'seq',{}).get(dev,0)+1
            info=dict(source_revision=SOURCE,sequence=prior,collected_at=self.now,ready=True,
                      capabilities=['video_download','writing'],accounts=['fixture-account'],files=['fixture-file'],
                      customer_scopes=['fixture-client'],screen_state='free',load_ratio=.1,ram_ratio=.5,disk_free_gib=100)
            info.update(changes.get(dev,{}));self.q.heartbeat(dev,'fixture-approved-'+dev,info)
            if not hasattr(self,'seq'):self.seq={}
            self.seq[dev]=prior
    def receive(self):
        with patch('slack_dev.time.time',return_value=100):poll(self.store,self.slack,label='영상편집',sender_policy='channel_members')
    def start(self,text='PC로 원본 확보 후 편집 fixture'):
        self.slack.root(self.parent,text);self.receive()
        self.host=FixtureHandoff(self.store,self.route,self.q,self.device,self.ports,self.root/'integration',self.order)
    def step(self):return self.host.tick()
    def assert_once(self):
        self.assertEqual(len(self.device.starts),1)
        for kind in ('publish_inputs','receive_output'):self.assertEqual(self.media.calls.count(kind),1,kind)
        self.assertEqual(self.remote.calls.count('submit'),1);self.assertEqual(len(self.returns.calls),1)
    def test_slack_device_grant_private_object_cloud_recovery_return_once_and_restart(self):
        self.start();result=self.step();self.assertEqual(result['state'],'done',result)
        self.assertEqual(result['download_device'],'pc');self.assert_once()
        self.assertEqual(self.returns.calls[0]['destination'],{'type':'slack','channel':'C0CDRTGJU1K','parent':self.parent})
        self.assertFalse(self.device.normal_returns)
        self.host.close();self.host=FixtureHandoff(self.store,self.route,self.q,self.device,self.ports,self.root/'integration',self.order)
        self.assertTrue(self.step()['duplicate']);self.assert_once()
    def test_pixel_internal_enqueue_returns_only_original_pixel_receipt(self):
        with patch('pixel_office.time.time_ns',return_value=200123456000):
            parent=pixel_office.enqueue(self.store,'a'*32,'PC로 fixture',sender_id=OWNER)
        self.parent=parent;self.order['scope']['order_id']=parent
        self.host=FixtureHandoff(self.store,self.route,self.q,self.device,self.ports,self.root/'integration',self.order)
        result=self.step();self.assertEqual(result['state'],'done',result)
        self.assertEqual(self.returns.calls[0]['destination'],{'type':'pixel','parent':parent,'receipt':'a'*32})
        self.assertFalse(self.slack.posts);self.assert_once()
    def test_original_generic_result_strips_receipt_but_internal_contract_preserves_it(self):
        self.start();self.step();r=self.q.status(self.host.download_job);stored=json.loads(r['result'])
        self.assertIn('download_receipt',stored);self.assertEqual(set(dd.result_value(stored)),{'state','summary','verification','question'})
        self.q.deliver(self.device);self.assertFalse(self.device.normal_returns)
        with self.q.db() as db:self.assertFalse(db.execute('SELECT 1 FROM deliveries WHERE id=?',(r['id'],)).fetchone())
        adapter=device_route.ReturnAdapter(self.device,self.q,[self.route],self.root,lambda *_:self.slack)
        with self.assertRaises(ValueError):adapter.deliver(r['id'],json.loads(r['payload'])['destination'],stored)
    def test_private_receipt_does_not_resolve_or_stat_windows_source_paths(self):
        self.start()
        # The old PR3 source-file helper MUST NOT run for this branch. Host output
        # identity verification in Pipeline uses its own imported local helper.
        with patch('video_cloud.file_identity',side_effect=AssertionError('source path reached Mac')):
            self.assertEqual(self.step()['state'],'done')
        receipt=json.loads(self.q.status(self.host.download_job)['result'])['download_receipt']
        self.assertNotIn('local_path',receipt);self.assertNotIn('order_root',self.host.mapping('pc'))
    def test_windows_local_path_is_rejected_not_treated_as_shared_storage(self):
        self.start()
        self.device.after_submit=lambda r:r['result']['download_receipt'].update(local_path=r'C:\fixture\original.mp4')
        self.step();status=self.q.status(self.host.download_job)
        self.assertNotEqual(status['state'],'finished');self.assertEqual(self.remote.calls.count('submit'),0)
    def test_legacy_windows_mapping_remains_unsupported_on_mac(self):
        mapping=dict(**self.order['scope'],file_id='fixture-original',parent_id='fixture-parent',device_id='pc',
                 order_root=r'C:\fixture\order',destination='source/original.mp4',role='original',evidence='fixture')
        with self.assertRaises(ValueError):video_cloud.Ledger._mapping(mapping)
    def test_delayed_download_ack_and_disconnect_never_grant_or_start_second_device(self):
        self.start();self.device.delay=True;first=self.step();jid=self.host.download_job
        self.assertEqual(first['state'],'continue');self.assertEqual(len(self.device.starts),1)
        self.now+=1000;self.step();self.assertEqual(len(self.device.starts),1)
        operation=self.q.status(jid)['operation'];self.device.complete(operation)
        self.assertEqual(self.step()['state'],'done');self.assert_once()
    def test_lost_download_response_reconciles_by_same_operation(self):
        self.start();self.device.lose=True;first=self.step();self.assertEqual(first['state'],'continue')
        self.assertEqual(self.step()['state'],'done');self.assert_once();self.assertTrue(self.device.lookups)
    def test_lost_cloud_submission_recovery_and_return_each_lookup_only(self):
        self.start();self.remote.lose.add('submit');self.media.lose.add('receive_output');self.returns.lose=True
        for _ in range(5):result=self.step()
        self.assertEqual(result['state'],'done',result);self.assert_once()
    def test_late_old_download_receipt_serves_latest_revision_without_old_cloud_run(self):
        self.start();self.device.delay=True;self.step();operation=self.q.status(self.host.download_job)['operation']
        self.slack.reply(self.parent,'201.123456','최신 자막 fixture');self.receive();self.step()
        self.device.complete(operation);result=self.step()
        self.assertEqual(result['state'],'done',result);self.assert_once()
        self.assertEqual(self.remote.revision,2);self.assertIn('최신 자막',json.loads(self.host.cloud.db.execute('SELECT body FROM events ORDER BY revision DESC LIMIT 1').fetchone()[0])['instruction'])
    def test_stale_cloud_revision_cannot_recover_or_return_old_output(self):
        self.start();self.remote.stale=True;result=self.step()
        self.assertIn('blocked',result);self.assertFalse(self.returns.calls);self.assertNotIn('receive_output',self.media.calls)
        self.remote.stale=False;self.assertEqual(self.step()['state'],'done');self.assert_once()
    def test_new_real_ingress_during_poll_blocks_old_return_then_same_task_followup(self):
        self.start()
        def arrive():
            self.remote.on_poll=None;self.slack.reply(self.parent,'201.123456','최신 변경 fixture');self.receive()
        self.remote.on_poll=arrive
        first=self.step();self.assertIn('blocked',first);self.assertFalse(self.returns.calls)
        latest=self.step();self.assertEqual(latest['state'],'done',latest)
        self.assertEqual(len(self.device.starts),1);self.assertEqual(self.remote.calls.count('submit'),1)
        self.assertEqual(self.remote.calls.count('followup'),1);self.assertEqual(len(self.returns.calls),1)
    def test_exact_stop_during_poll_never_recovers_returns_or_restarts(self):
        self.start()
        def stop():
            self.remote.on_poll=None;self.slack.reply(self.parent,'201.123456','중지');self.receive()
        self.remote.on_poll=stop
        self.step();self.step();self.assertFalse(self.returns.calls);self.assertNotIn('receive_output',self.media.calls)
        self.assertEqual(len(self.device.starts),1);self.assertEqual(self.remote.calls.count('submit'),1)
    def test_explicit_unsupported_pc_waits_without_mac_fallback(self):
        self.refresh(pc={'capabilities':['writing']});self.start();result=self.step()
        self.assertEqual(result['state'],'waiting_for_download_device',result)
        self.assertEqual(result['reason']['reason'],'required_device_unavailable')
        self.assertFalse(self.device.starts);self.assertFalse(self.remote.calls)
    def test_explicit_busy_pc_waits_and_automatic_request_uses_eligible_mac(self):
        self.refresh(pc={'screen_state':'user'});self.start('원본 확보 fixture')
        self.assertEqual(self.step()['download_device'],'mac');self.assert_once()
    def test_explicit_device_change_does_not_move_accepted_context(self):
        self.start();self.device.delay=True;self.step()
        self.slack.reply(self.parent,'201.123456','맥북으로 변경 fixture');self.receive()
        result=self.step();self.assertEqual(result['reason'],'EXPLICIT_DEVICE_CONTEXT_HANDOFF_REQUIRED')
        self.assertEqual(len(self.device.starts),1);self.assertFalse(self.remote.calls.count('submit'))
    def test_private_object_catalog_hash_owner_scope_and_verifier_required(self):
        self.start()
        self.device.after_submit=lambda r:self.catalog[r['result']['download_receipt']['input']['object_id']].update(data=b'changed fixture')
        result=self.step();self.assertIn('blocked',result);self.assertEqual(self.remote.calls.count('submit'),0)
        self.assertFalse(self.returns.calls)
    def test_conflicting_or_wrong_device_receipt_never_becomes_cloud_input(self):
        self.start();self.device.after_submit=lambda r:r['result']['download_receipt'].update(device='mac')
        self.step();self.assertNotEqual(self.q.status(self.host.download_job)['state'],'finished')
        self.assertEqual(self.remote.calls.count('submit'),0)
    def test_pipeline_without_private_verifier_does_not_accept_private_receipt(self):
        self.start();self.host.cloud.private_input_verifier=None
        result=self.step();self.assertIn('blocked',result)
        self.assertEqual(self.remote.calls.count('submit'),0);self.assertFalse(self.returns.calls)
        self.assertNotIn('publish_inputs',self.media.calls)
    def test_production_advance_does_not_start_two_independent_hosts(self):
        self.start()
        with patch('device_route.stage') as stage,patch('video_cloud_pipeline.advance_host') as cloud:
            result=ide_bridge.advance(self.store,self.slack,self.route,None,self.root)
        self.assertEqual(result['state'],'video_device_integration_fixture_only');stage.assert_not_called();cloud.assert_not_called()
    def test_normal_writing_keeps_existing_generic_return_and_no_video_interference(self):
        self.start();self.step()
        from test_slack_dev import FakeSlack, OWNER as WRITER
        store=Store(self.root/'CWRITE');slack=FakeSlack([dict(ts='300.1',user=WRITER,text='비고객 원고 fixture')]);slack.channel_id='CWRITE'
        route=dict(label='원고작성',slack={'channel_id':'CWRITE','approver_id':WRITER},device_dispatch=dict(enabled=True,migration_verified=True,
                   source_revision=SOURCE,devices=self.reg,profiles={'CWRITE':dict(capabilities=['writing'],screen=False)}))
        try:
            with patch('slack_dev.time.time',return_value=100):poll(store,slack,label='원고작성')
            self.assertEqual(ide_bridge.advance(store,slack,route,None,self.root)['accepted'],1)
            self.q.reserve();self.q.drive(self.device)
            adapter=device_route.ReturnAdapter(self.device,self.q,[route,self.route],self.root,lambda *_:slack)
            self.q.deliver(adapter);device_route.apply_returns(self.q,[route],self.root)
            self.assertEqual(store.message('300.1')['state'],'reported')
            self.assertTrue(any('fixture writing only' in text and parent=='300.1' for text,parent in slack.sent.values()))
            self.assertEqual(len(self.returns.calls),1)
            with self.q.db() as db:self.assertEqual(db.execute('SELECT count(*) FROM deliveries').fetchone()[0],1)
        finally:store.close()

    def test_duplicate_ack_and_receipt_preserved_conflicting_completion_rejected(self):
        self.start();self.step();row=self.q.status(self.host.download_job)
        args=(row['device'],'fixture-approved-'+row['device'],row['id'],row['token'])
        result=json.loads(row['result']);self.q.acknowledge(*args);self.q.finish(*args,result)
        changed=copy.deepcopy(result);changed['download_receipt']['input']['sha256']='a'*64
        with self.assertRaises(ValueError):self.q.finish(*args,changed)
        self.step();self.assert_once()
    def test_wrong_owner_or_source_revision_receipts_are_not_adopted(self):
        self.start()
        self.device.after_submit=lambda r:r['result']['download_receipt']['input'].update(owner_id='unapproved-owner')
        self.step();self.assertNotEqual(self.q.status(self.host.download_job)['state'],'finished')
        op=self.q.status(self.host.download_job)['operation'];self.device.complete(op)
        self.device.responses[op]['result']['download_receipt']['source_revision']='e'*40
        self.step();self.assertNotEqual(self.q.status(self.host.download_job)['state'],'finished')
        self.assertEqual(self.remote.calls.count('submit'),0);self.assertEqual(len(self.device.starts),1)
    def test_windows_path_disguised_as_private_object_id_is_rejected(self):
        self.start()
        self.device.after_submit=lambda r:r['result']['download_receipt']['input'].update(object_id=r'C:\\fixture\\input.zip')
        self.step();self.assertNotEqual(self.q.status(self.host.download_job)['state'],'finished')
        self.assertEqual(self.remote.calls.count('submit'),0)
    def test_live_or_unverified_ports_cannot_be_enabled_in_fixture_constructor(self):
        self.ports.fixture=False
        with self.assertRaises(ValueError):
            FixtureHandoff(self.store,self.route,self.q,self.device,self.ports,self.root/'never-enabled',self.order)
        self.assertFalse(self.device.starts);self.assertFalse(self.remote.calls)

    def test_restart_then_stop_targets_persisted_unconfirmed_download_not_a_new_work_right(self):
        self.start();self.device.delay=True;self.step();jid=self.host.download_job
        # Recreate the documented crash gap after accept but before writing jid.
        # This is integration-owned bookkeeping, not the source Store/ingress.
        with self.q.db() as db:db.execute('UPDATE integration_assets SET jid=NULL')
        self.host.close();self.host=FixtureHandoff(self.store,self.route,self.q,self.device,self.ports,self.root/'integration',self.order)
        self.assertEqual(self.host.download_job,jid)
        self.slack.reply(self.parent,'201.123456','중지');self.receive();self.step();self.step()
        self.assertEqual(self.q.status(jid)['state'],'stopped')
        self.assertEqual(len(self.device.starts),1);self.assertFalse(self.remote.calls)


if __name__=='__main__':unittest.main()
