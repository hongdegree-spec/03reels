"""Portable synthetic integration: no fcntl, UI, network, real worker/model/media."""
from collections import Counter
import copy,json,tempfile,unittest
from pathlib import Path
from dot_task_hub import Hub,disconnected_snapshot,REVIEW
from video_cloud import fingerprint

COMMIT='1'*40
ROOT=Path(__file__).resolve().parent.parent

def obj(name='input',sha='a'*64):return dict(kind='private_media',access='owner_private',provider_id='fixture-provider',owner_id='fixture-owner',object_id=name,version=1,bytes=7,sha256=sha,name=name+'.mp4')

def config():
 value=json.loads((ROOT/'device-setup/dot-runtime.example.json').read_text(encoding='utf-8'))
 value['devices']={d:dict(identity='approved-'+d,capabilities=['writing','development','scheduling','video_download'],accounts=[],files=[],tools=[]) for d in ('mac','pc')}
 return value


class Worker:
 def __init__(self):self.calls=[];self.responses={};self.lost=False;self.delayed=False;self.lookups=[]
 def capabilities(self):return dict(verification='fixture',evidence='synthetic installed host adapter')
 def result(self,device,operation,job):
  result=dict(state='done',summary='합성 업무 결과',verification='fixture',question='')
  if job['feature']=='video_download':
   s=job['download_source'];result['download_receipt']=dict(schema='video_download_receipt/v1',work_id=job['id'],dispatch_operation=operation,source_revision=job['source_revision'],device=device,file_id=s['file_id'],parent_id=s['parent_id'],scope={k:s[k] for k in ('client_id','video_id','order_id')},input=obj(),completed=True,evidence='fixture exact private input receipt')
  return result
 def submit(self,device,operation,token,job):
  self.calls.append((device,operation,job));r=dict(identity='approved-'+device,operation=operation,acknowledged=True)
  if not self.delayed:r['result']=self.result(device,operation,job)
  self.responses[operation]=r
  if self.lost:raise TimeoutError('fixture lost response')
  return r
 def lookup(self,device,operation):self.lookups.append(operation);return self.responses.get(operation)
 def stop(self,device,operation,target):return dict(identity='approved-'+device,operation=operation,stopped=True)
 def lookup_stop(self,device,operation):return None


class Cloud:
 def __init__(self):self.calls=Counter();self.receipts={};self.task='fixture-cloud-only';self.rev=0;self.input=None;self.lost=False;self.running=False;self.old=False;self.bad_review=False
 def capabilities(self):return dict(verification='fixture',evidence='synthetic Codex Cloud FFmpeg adapter')
 def invoke(self,key,kind,payload):
  self.calls[kind]+=1;r=dict(operation_id=key,confirmed=True,evidence='fixture exact effect')
  if kind in ('submit','followup'):
   self.rev=payload['revision'];self.input=payload['input'];r.update(task_id=self.task,runtime='codexCloud',title=payload.get('title','existing-title'))
  elif kind=='read':r.update(task_id=self.task,turn_state='running' if self.running else 'completed')
  elif kind=='poll':
   output=obj('output-r'+str(self.rev),fingerprint(['synthetic-output-not-a-real-render',self.rev]));proof=dict(task_id=self.task,revision=self.rev,engine='ffmpeg',remote_runtime_verified=True,local_render_count=0,hyperframes_count=0,input_sha256=self.input['sha256'],output_sha256=output['sha256'],subtitles_language='ko',original_audio_verified=True,**{k+'_verified':True for k in REVIEW})
   if self.bad_review:proof['project_verified']=False
   r.update(task_id=self.task,revision=self.rev-1 if self.old else self.rev,state='running' if self.running else 'completed',output=output,worker_receipt=proof)
  self.receipts[key]=copy.deepcopy(r)
  if kind=='submit' and self.lost:raise TimeoutError('fixture create response lost')
  return r
 def lookup(self,key):return self.receipts.get(key)


class Returns:
 def __init__(self):self.calls=[];self.receipts={};self.lookups=[];self.lost=False;self.before=None
 def capabilities(self):return dict(verification='fixture',evidence='synthetic exact original destination')
 def invoke(self,key,kind,payload):
  self.calls.append(copy.deepcopy(payload))
  if self.before:self.before()
  r=dict(operation_id=key,confirmed=True,evidence='fixture immutable delivery',destination=payload['destination'])
  if payload['result'].get('kind')=='video':r['sha256']=payload['result']['output']['sha256']
  self.receipts[key]=r
  if self.lost:raise TimeoutError('fixture delivery response lost')
  return r
 def lookup(self,key):self.lookups.append(key);return self.receipts.get(key)


class HubTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name).resolve();self.now=1000;self.cfg=config();self.seq={'mac':0,'pc':0}
  def verifier(credential,payload):
   return dict(authenticated=credential in (None,'verified'),csrf_valid=True,evidence='fixture authenticated normalized input',verification='fixture',payload_sha256=fingerprint(payload),workspace_id=self.cfg['workspace_id'],principal=self.cfg['author_id'],observed_at=self.now)
  self.verifiers={k:verifier for k in ('slack','pixel','link','video_plan','download_receipt','output','main')}
  self.h=Hub(self.root/'queue',COMMIT,self.cfg,verifiers=self.verifiers,fixture=True,clock=lambda:self.now)
  self.w=Worker();self.c=Cloud();self.r=Returns()
 def tearDown(self):self.h.close();self.tmp.cleanup()
 def event(self,ts='200.000001',text='합성 개발 요청',parent=None,channel='C0C69UN1N31',**changes):
  message=dict(type='message',user=self.cfg['author_id'],channel=channel,ts=ts,text=text)
  if parent:message['thread_ts']=parent
  message.update(changes);return dict(team_id=self.cfg['workspace_id'],event_id='delivery-'+ts,event=message)
 def accept(self,**kw):return self.h.slack(self.event(**kw),'verified')['task_id']
 def ready(self,device,**changes):
  b=self.h.broker;b.connection(device,'approved-'+device,epoch='fixture-connection',configuration='fixture-config',authenticated_at=self.now,evidence='fixture existing authenticated device')
  reason=b.refresh_reason(device)
  if reason:b.catalog(device,'approved-'+device,reason=reason,facts=self.cfg['devices'][device],evidence='fixture cached tools/access')
  self.seq[device]+=1
  runtime=dict(source_revision=COMMIT,sequence=self.seq[device],collected_at=self.now,ready=True,capabilities=[],accounts=[],files=[],screen_state='free',active_jobs=0,active_weight=0,screen_active=0,background_active=0,background_weight=0,active_operations=[],queued_weight=0,load_ratio=.1,ram_ratio=.3,disk_free_gib=100)
  runtime.update(changes);b.runtime(device,'approved-'+device,runtime)
 def plan(self,task,profile='development'):return self.h.plan(task,self.h.task(task)['revision'],profile)
 def tick(self,task):return self.h.tick(task,worker=self.w,cloud=self.c,returns=self.r)
 def video(self,task,safe=True):
  parent=self.h.task(task)['parent'];plan=dict(scope=dict(client_id='noncustomer-fixture',video_id='fixture',order_id=parent),input=obj() if safe else None,local_source=None if safe else dict(file_id='original',parent_id='folder',mime='video/mp4',bytes=7,sha256='a'*64),production={k:'verified fixture '+k for k in REVIEW},output_target=dict(provider_id='fixture-provider',owner_id='fixture-owner'))
  self.h.bind_video(task,plan,'verified')
 def pixel(self,task,letter='a',text='픽셀 피드백',**kw):
  payload=dict(request_id=letter*32,task_id=task,kind='feedback',base_revision=self.h.task(task)['revision'],text=text);payload.update(kw);return self.h.pixel(payload,'verified')
 def test_no_live_migration_or_missing_verifiers_never_creates_operational_queue(self):
  with self.assertRaises(ValueError):Hub(self.root/'not-live',COMMIT,self.cfg)
  self.assertFalse((self.root/'not-live').exists());snap=disconnected_snapshot();self.assertFalse(snap['queue_connected']);self.assertIsNone(snap['counts']);self.assertIsNone(snap['utilization'])
 def test_actor_workspace_channel_bot_edits_and_untrusted_proof_rejected(self):
  for kw in ({'user':'UOTHER'},{'bot_id':'BBOT'},{'subtype':'message_changed'},{'edited':{'ts':'201.1'}},{'channel':'CUNKNOWN'}):
   with self.assertRaises(ValueError):self.h.slack(self.event(**kw),'verified')
  with self.assertRaises(ValueError):self.h.slack(self.event(),'unverified')
  e=self.event();e['team_id']='TOTHER'
  with self.assertRaises(ValueError):self.h.slack(e,'verified')
 def test_duplicate_event_id_or_delivery_alias_does_not_create_second_revision(self):
  e=self.event();first=self.h.slack(e,'verified');e['event_id']='redelivery-alias';self.assertTrue(self.h.slack(e,'verified')['duplicate']);self.assertEqual(self.h.task(first['task_id'])['revision'],1)
  e['event']['text']='conflicting body'
  with self.assertRaises(ValueError):self.h.slack(e,'verified')
 def test_late_reply_without_root_or_older_than_latest_feedback_is_not_replayed(self):
  with self.assertRaises(ValueError):self.h.slack(self.event(ts='201.000001',parent='200.000001'),'verified')
  task=self.accept();self.h.slack(self.event(ts='202.000001',parent='200.000001'),'verified')
  with self.assertRaises(ValueError):self.h.slack(self.event(ts='201.000001',parent='200.000001'),'verified')
  self.assertEqual(self.h.task(task)['revision'],2)
 def test_slack_pixel_share_one_task_feedback_revision_and_original_thread(self):
  task=self.accept();self.ready('pc');self.plan(task);self.assertEqual(self.tick(task)['state'],'done')
  receipt=self.pixel(task);self.assertEqual(receipt['task_id'],task);self.assertEqual(self.h.task(task)['state'],'feedback')
  self.h.slack(self.event(ts='201.000001',parent='200.000001',text='같은 원 스레드 후속'),'verified');self.plan(task);self.tick(task)
  self.assertEqual(self.h.task(task)['revision'],3);self.assertEqual(len(self.h.snapshot()['tasks']),1);self.assertTrue(all(x['destination']==dict(kind='slack',channel_id='C0C69UN1N31',parent='200.000001') for x in self.r.calls))
 def test_pixel_new_links_one_slack_thread_and_preserves_pixel_card_identity(self):
  receipt=self.h.pixel(dict(request_id='a'*32,channel_id='C0C69UN1N31',text='픽셀 신규',kind='instruction'),'verified');task=receipt['task_id']
  self.h.link_slack(task,'C0C69UN1N31','300.000001','verified');reply=self.h.slack(self.event(ts='301.000001',parent='300.000001',text='연결된 Slack 후속'),'verified');self.assertEqual(reply['task_id'],task)
  self.ready('pc');self.plan(task);self.tick(task);self.assertEqual(self.r.calls[0]['destination'],dict(kind='slack',channel_id='C0C69UN1N31',parent='300.000001'))
  self.assertEqual(self.h.db.execute('SELECT receipt FROM dot_pixel_origins WHERE task=?',(task,)).fetchone()[0],'a'*32)
 def test_pixel_duplicate_stale_revision_unknown_command_and_output_echo_blocked(self):
  task=self.accept();p=dict(request_id='a'*32,task_id=task,kind='feedback',base_revision=1,text='피드백');self.h.pixel(p,'verified');self.assertTrue(self.h.pixel(p,'verified')['duplicate'])
  with self.assertRaises(ValueError):self.h.pixel({**p,'request_id':'b'*32},'verified')
  with self.assertRaises(ValueError):self.h.pixel({**p,'request_id':'c'*32,'command':'shell'},'verified')
  with self.assertRaises(ValueError):self.h.slack(self.event(ts='202.000001',parent='200.000001',bot_id='BOUR-OUTPUT'),'verified')
 def test_cross_channel_workload_uses_cached_capabilities_and_current_weight_no_channel_pin(self):
  self.ready('mac',queued_weight=3);self.ready('pc');task=self.accept();result=self.plan(task,'writing');self.assertEqual(result['device'],'pc');self.assertIn('candidate_scores',result['decision'])
  self.assertEqual(self.tick(task)['state'],'done');self.assertEqual(self.w.calls[0][2]['workflow_id'],'existing-writing-guides')
 def test_explicit_offline_pc_waits_no_mac_fallback(self):
  task=self.accept(text='PC로 합성 요청');self.ready('mac');self.assertEqual(self.plan(task)['state'],'waiting');self.tick(task);self.assertFalse(self.w.calls)
 def test_existing_owner_and_conflicting_explicit_device_require_handoff(self):
  task=self.accept();self.ready('pc');self.plan(task);self.tick(task);self.pixel(task,text='맥북으로 후속');self.ready('mac')
  result=self.plan(task);self.assertEqual(result['state'],'waiting');self.assertIn('인계',result['reason']);self.assertEqual(self.h.task(task)['owner'],'pc')
 def test_screen_locked_and_user_occupied_slots_are_not_taken(self):
  task=self.accept(channel='C0CDRTGJU1K');self.video(task,safe=False);self.ready('mac',screen_state='user');self.ready('pc',screen_state='locked')
  self.assertEqual(self.plan(task,'video_download')['state'],'waiting');self.tick(task);self.assertFalse(self.w.calls)
 def test_busy_background_slot_does_not_block_other_eligible_device(self):
  self.ready('mac',background_active=2,background_weight=4);self.ready('pc');task=self.accept();self.assertEqual(self.plan(task)['device'],'pc')
 def test_loss_after_acceptance_uses_same_operation_lookup_and_one_return(self):
  self.ready('pc');task=self.accept();self.plan(task);self.w.lost=True;self.tick(task);self.tick(task);self.tick(task);self.assertEqual(len(self.w.calls),1);self.assertEqual(len(self.r.calls),1)
 def test_stopped_request_does_not_restart_or_send_result(self):
  self.ready('pc');task=self.accept();self.plan(task);self.pixel(task,text='중지',kind='stop');result=self.tick(task);self.assertEqual(result['state'],'stopped');self.assertFalse(self.w.calls);self.assertFalse(self.r.calls)
 def test_sales_paused_and_arbitrary_profile_never_executes(self):
  task=self.accept(channel='C0C73JAMFU2');self.ready('pc');self.assertEqual(self.plan(task,'writing')['state'],'waiting')
  with self.assertRaises(ValueError):self.plan(task,'shell')
  self.assertFalse(self.w.calls)
 def test_cloud_readable_source_skips_local_devices_and_returns_private_exact_once(self):
  task=self.accept(channel='C0CDRTGJU1K');self.video(task);self.assertEqual(self.plan(task,'video_cloud')['state'],'cloud_ready')
  self.assertEqual(self.tick(task)['state'],'done');self.tick(task);self.assertFalse(self.w.calls);self.assertEqual(self.c.calls['submit'],1);self.assertEqual(len(self.r.calls),1);self.assertEqual(self.r.calls[0]['result']['output']['access'],'owner_private')
 def test_only_original_download_local_then_cloud_never_generic_download_return(self):
  task=self.accept(channel='C0CDRTGJU1K');self.video(task,safe=False);self.ready('mac',screen_state='user');self.ready('pc');self.assertEqual(self.plan(task,'video_download')['device'],'pc')
  self.assertEqual(self.tick(task)['state'],'done');self.tick(task);self.assertEqual(len(self.w.calls),1);self.assertEqual(self.c.calls['submit'],1);self.assertEqual(len(self.r.calls),1);self.assertEqual(self.r.calls[0]['result']['kind'],'video')
 def test_existing_cloud_feedback_continues_same_task_with_both_local_offline(self):
  task=self.accept(channel='C0CDRTGJU1K');self.video(task);self.plan(task,'video_cloud');self.tick(task);self.pixel(task);self.assertEqual(self.plan(task,'video_cloud')['task_id'],'fixture-cloud-only')
  self.assertEqual(self.tick(task)['state'],'done');self.assertEqual(self.c.calls['submit'],1);self.assertEqual(self.c.calls['followup'],1);self.assertFalse(self.w.calls)
 def test_one_video_subtitle_reply_changes_sample_hash_same_task_thread_and_single_card(self):
  task=self.accept(channel='C0CDRTGJU1K');self.video(task);self.plan(task,'video_cloud');self.tick(task)
  first=self.r.calls[-1]['result'];reply=self.event(ts='201.000001',parent='200.000001',channel='C0CDRTGJU1K',text='한글 자막 한 줄을 새 문장으로 바꿔 주세요')
  self.h.slack(reply,'verified');self.assertTrue(self.h.slack(reply,'verified')['duplicate']);self.plan(task,'video_cloud');self.assertEqual(self.tick(task)['state'],'done')
  second=self.r.calls[-1]['result'];self.assertNotEqual(first['output']['sha256'],second['output']['sha256']);self.assertEqual(first['task_id'],second['task_id']);self.assertEqual(self.r.calls[0]['destination'],self.r.calls[1]['destination']);self.assertEqual(len(self.h.snapshot()['tasks']),1);self.assertEqual(self.c.calls['submit'],1);self.assertEqual(self.c.calls['followup'],1)
 def test_reusing_previous_sample_after_subtitle_feedback_is_blocked(self):
  task=self.accept(channel='C0CDRTGJU1K');self.video(task);self.plan(task,'video_cloud');self.tick(task);previous=self.r.calls[-1]['result']['output'];self.pixel(task,text='자막 한 줄 수정');self.plan(task,'video_cloud');original=self.c.invoke
  def unchanged(key,kind,payload):
   response=original(key,kind,payload)
   if kind=='poll':response['output']=previous;response['worker_receipt']['output_sha256']=previous['sha256']
   return response
  self.c.invoke=unchanged;self.assertEqual(self.tick(task)['state'],'waiting');self.assertIn('PREVIOUS_SAMPLE_REUSED',self.h.task(task)['reason']);self.assertEqual(len(self.r.calls),1);self.assertEqual(self.c.calls['submit'],1)
 def test_running_cloud_feedback_waits_for_same_task_state(self):
  task=self.accept(channel='C0CDRTGJU1K');self.video(task);self.plan(task,'video_cloud');self.c.running=True;self.assertEqual(self.tick(task)['state'],'running');self.pixel(task);self.plan(task,'video_cloud');self.assertEqual(self.tick(task)['state'],'waiting');self.assertEqual(self.c.calls['submit'],1);self.assertEqual(self.c.calls['followup'],0)
 def test_lost_cloud_creation_late_receipt_keeps_id_new_feedback_no_second_submit(self):
  task=self.accept(channel='C0CDRTGJU1K');self.video(task);self.plan(task,'video_cloud');self.c.lost=True;self.tick(task);self.pixel(task);self.plan(task,'video_cloud');self.assertEqual(self.tick(task)['state'],'done');self.assertEqual(self.c.calls['submit'],1);self.assertEqual(self.c.calls['followup'],1);self.assertEqual(len(self.r.calls),1)
 def test_stale_or_unreviewed_project_output_cannot_be_returned(self):
  task=self.accept(channel='C0CDRTGJU1K');self.video(task);self.plan(task,'video_cloud');self.c.old=True;self.assertEqual(self.tick(task)['state'],'waiting');self.assertFalse(self.r.calls);self.c.old=False;self.c.bad_review=True;self.assertEqual(self.tick(task)['state'],'waiting');self.assertFalse(self.r.calls)
 def test_return_timeout_reconciles_receipt_no_duplicate_file_or_render(self):
  task=self.accept(channel='C0CDRTGJU1K');self.video(task);self.plan(task,'video_cloud');self.r.lost=True;self.tick(task);self.assertEqual(self.tick(task)['state'],'done');self.assertEqual(len(self.r.calls),1);self.assertEqual(self.c.calls['submit'],1)
 def test_new_feedback_during_old_delivery_is_not_marked_done(self):
  self.ready('pc');task=self.accept();self.plan(task);self.r.before=lambda:self.pixel(task);self.assertEqual(self.tick(task)['state'],'superseded');self.assertEqual(self.h.task(task)['state'],'feedback');self.assertEqual(self.h.task(task)['revision'],2)
 def test_two_explicit_device_requests_and_independent_auto_distribution(self):
  self.ready('mac');self.ready('pc');pc=self.accept(text='PC로 합성 요청');mac=self.accept(ts='201.000001',text='맥북으로 합성 요청');auto=self.accept(ts='202.000001',text='적합한 기기로 자동 분배')
  self.assertEqual(self.plan(pc)['device'],'pc');self.assertEqual(self.plan(mac)['device'],'mac');decision=self.plan(auto);self.assertEqual(decision['decision']['reason'],'weighted_load_then_device_id')
  for task in (pc,mac,auto):self.assertEqual(self.tick(task)['state'],'done')
  self.assertEqual(len(self.w.calls),3);self.assertEqual(len(self.r.calls),3)
 def test_offline_source_proof_blocks_new_admission_plan_and_preserves_cloud_id(self):
  task=self.accept(channel='C0CDRTGJU1K');self.video(task);self.plan(task,'video_cloud');self.tick(task)
  self.h.fixture=False
  with self.assertRaises(ValueError):self.h.slack(self.event(ts='300.000001'),'verified')
  with self.assertRaises(ValueError):self.h.pixel(dict(request_id='a'*32,channel_id='C0C69UN1N31',text='오프라인 신규'),'verified')
  with self.assertRaises(ValueError):self.plan(task,'video_cloud')
  before=self.c.calls['submit'];self.assertEqual(self.tick(task)['state'],'done');self.assertEqual(self.h.task(task)['cloud_task'],'fixture-cloud-only');self.assertEqual(self.c.calls['submit'],before)
 def test_snapshot_never_claims_live_queue_or_utilization_from_fixture(self):
  self.accept();snapshot=self.h.snapshot();self.assertFalse(snapshot['queue_connected']);self.assertEqual(snapshot['verification'],'fixture');self.assertIsNone(snapshot['utilization']);self.assertEqual(snapshot['counts']['received'],1)

if __name__=='__main__':unittest.main()
