"""Existing host/SDK fixtures only. No token, server, model or external write."""
import hashlib,json,unittest,sqlite3,tempfile
from contextlib import closing
from unittest.mock import patch
from types import SimpleNamespace
from pathlib import Path
import test_dot_task_hub as f
from test_dot_return_port import SDK
from dot_runtime import DotRuntime,SlackThreadPort,ExistingWritingExecutor,LocalWorkerPort,assemble,audit
from dot_task_hub import Hub
from device_dispatch import WorkerJournal,raw
from video_cloud import fingerprint


class ScopedSDK(SDK):
 def __init__(self,config):
  super().__init__('C0C69UN1N31');self.config=config;self.reads=0;self.auths=0;self.message={};self.team=config['workspace_id']
 def verify_connection(self):
  self.auths+=1
  return dict(bot_user_id='fixture-approved-bot',team_id=self.team,channel_id=self.channel_id,approver_id=self.config['author_id'])
 def call(self,method,payload):
  self.reads+=1
  if method!='conversations.replies':raise AssertionError('Unexpected fixture read')
  return dict(ok=True,messages=[self.message])
 def post(self,key,text,parent):
  result=super().post(key,text,parent);result['ts']='400.000001' if not parent else '401.000001';return result


class RuntimeTests(unittest.TestCase):
 def setUp(self):
  self.f=f.HubTests(methodName='runTest');self.f.setUp();self.addCleanup(self.f.tearDown);self.h=self.f.h
  self.h.verifiers.update(return_release=self.f.verifiers['slack'],pixel_read=self.f.verifiers['pixel'])
  self.sdk=ScopedSDK(self.f.cfg);self.addCleanup(self.sdk.db.close)
  self.f.cfg['isolated_roots']={'C0C69UN1N31':['200.000001']}
  self.r=DotRuntime(self.h,slacks={self.sdk.channel_id:self.sdk},worker=self.f.w,cloud=self.f.c,returns=self.f.r,
       threads=SlackThreadPort(self.h,{self.sdk.channel_id:self.sdk},'fixture-approved-bot'))
 def test_exact_authenticated_sdk_read_reaches_queue_once(self):
  self.sdk.message=self.f.event()['event'];first=self.r.slack(self.sdk.channel_id,'200.000001','200.000001')
  second=self.r.slack(self.sdk.channel_id,'200.000001','200.000001')
  self.assertTrue(second['duplicate']);self.assertEqual(self.sdk.reads,2);self.assertEqual(len(self.h.snapshot()['tasks']),1)
  self.f.ready('mac');self.assertEqual(self.r.tick(first['task_id'],'development')['state'],'done')
  self.assertEqual(len(self.f.w.calls),1)
 def test_unapproved_root_never_reads_slack(self):
  with self.assertRaisesRegex(ValueError,'APPROVED_ISOLATED_ROOT'):self.r.slack(self.sdk.channel_id,'300.000001','300.000001')
  self.assertEqual(self.sdk.auths+self.sdk.reads,0)
 def test_wrong_workspace_blocks_before_message_read(self):
  self.sdk.team='TOTHER'
  with self.assertRaises(ValueError):self.r.slack(self.sdk.channel_id,'200.000001','200.000001')
  self.assertEqual(self.sdk.reads,0)
 def test_copied_message_or_body_boolean_cannot_mint_authentication(self):
  with self.assertRaisesRegex(ValueError,'READBACK'):self.h.slack(self.f.event(),{'authenticated':True})
 def test_pixel_creates_one_root_then_both_origins_share_task_and_return(self):
  body=dict(request_id='a'*32,channel_id=self.sdk.channel_id,text='픽셀 비고객 지시')
  ack=self.r.pixel_submit(body,'verified');self.r.pixel_submit(body,'verified')
  self.assertEqual(self.sdk.writes,1);task=ack['task_id'];self.f.ready('mac')
  self.assertEqual(self.r.tick(task,'writing')['state'],'done')
  self.assertEqual(self.f.r.calls[0]['destination']['parent'],'400.000001')
  reply=dict(request_id='b'*32,task_id=task,base_revision=1,kind='feedback',text='픽셀 수정 지시')
  self.r.pixel_submit(reply,'verified');self.r.pixel_submit(reply,'verified');self.assertEqual(self.sdk.writes,2)
  self.sdk.message=self.f.event(ts='402.000001',parent='400.000001',text='Slack 후속')['event']
  accepted=self.r.slack(self.sdk.channel_id,'400.000001','402.000001');self.assertEqual(accepted['task_id'],task)
  view=self.h.snapshot();self.assertEqual(len(view['tasks']),1);self.assertEqual(len(view['tasks'][0]['events']),3)
 def test_verified_pixel_root_remains_admissible_after_runtime_restart(self):
  ack=self.r.pixel_submit(dict(request_id='a'*32,channel_id=self.sdk.channel_id,text='새 업무'),'verified')
  restarted=DotRuntime(self.h,slacks={self.sdk.channel_id:self.sdk})
  self.sdk.message=self.f.event(ts='401.000001',parent='400.000001')['event']
  self.assertEqual(restarted.slack(self.sdk.channel_id,'400.000001','401.000001')['task_id'],ack['task_id'])
 def test_missing_thread_port_durably_admits_but_never_starts_worker(self):
  self.r.threads=None;body=dict(request_id='a'*32,channel_id=self.sdk.channel_id,text='새 업무')
  with self.assertRaisesRegex(ValueError,'THREAD_PORT_MISSING'):self.r.pixel_submit(body,'verified')
  task=self.h.db.execute('SELECT id FROM dot_tasks').fetchone()[0];self.f.ready('mac')
  self.assertEqual(self.f.plan(task,'writing')['state'],'waiting');self.assertFalse(self.f.w.calls)
 def test_live_assembly_never_overrides_migration_flags(self):
  verifiers={k:self.f.verifiers['slack'] for k in ('main','pixel','pixel_read','link','return_release')}
  with self.assertRaisesRegex(ValueError,'DOT_LIVE_MIGRATION'):assemble(self.f.root/'live',f.COMMIT,self.f.cfg,verifiers=verifiers,slacks={})
  self.assertFalse((self.f.root/'live').exists());self.assertFalse(audit(self.f.cfg)['operational_ready'])
 def test_lost_pixel_root_receipt_recovers_without_second_root(self):
  self.sdk.lost=True;body=dict(request_id='a'*32,channel_id=self.sdk.channel_id,text='픽셀 단일 원글')
  with self.assertRaises(TimeoutError):self.r.pixel_submit(body,'verified')
  task=self.h.db.execute('SELECT id FROM dot_tasks').fetchone()[0];self.f.ready('mac')
  self.assertEqual(self.r.tick(task,'writing')['state'],'done');self.assertEqual(self.sdk.writes,1)
 def test_live_main_proof_requires_both_root_and_reply_exclusion(self):
  cfg={**self.f.cfg,'enabled':True,'migration_verified':True,'legacy_consumers_excluded':True}
  def proof(c,p):return dict(authenticated=True,verification='live',payload_sha256=fingerprint(p),workspace_id=cfg['workspace_id'],
   principal=cfg['author_id'],observed_at=1000,evidence='synthetic proof for negative gate test',canonical_queue_id=cfg['canonical_queue_id'],
   source_revision=f.COMMIT,github_pin_verified=True,github_observed_at=1000,queue_connected=True)
  with self.assertRaisesRegex(ValueError,'ROOT_AND_REPLY_EXCLUSION'):Hub(self.f.root/'not-live',f.COMMIT,cfg,verifiers={'main':proof},clock=lambda:1000)
  self.assertFalse((self.f.root/'not-live').exists())
 def test_existing_writing_pipeline_question_then_verified_script(self):
  directory=self.f.root/'existing-run';directory.mkdir();calls=[];feedback=[]
  def process(rid,root):
   calls.append(rid)
   if len(calls)==1:return dict(state='waiting',waiting_for='topic_approval',reason='주제 하나를 선택하세요')
   (root/'verification.json').write_text(json.dumps(dict(verified=True)))
   (root/'draft.json').write_text(json.dumps(dict(script={'대제목':'비고객 시험','후킹':'숫자 3개','본문':'공개 근거 기반 시험 문장','CTA':'상담 전에 확인하세요'})))
   return dict(state='complete')
  binding=dict(directory=directory,pipeline=SimpleNamespace(process=process),run_id='existing-run')
  executor=ExistingWritingExecutor(lambda job:binding,lambda job,b:dict(verified=True,verification='fixture',evidence='fixture approved existing run',payload_sha256=fingerprint(job)),lambda job,b:feedback.append(job['revision']),fixture=True)
  job=dict(feature='writing',revision=1)
  self.assertEqual(executor(job)['question'],'주제 하나를 선택하세요')
  self.assertIn('공개 근거',executor({**job,'revision':2})['summary']);self.assertEqual(feedback,[1,2]);self.assertEqual(calls,['existing-run']*2)
 def test_local_worker_journal_and_lookup_never_execute_twice(self):
  source='a'*40;operation='b'*32;calls=[]
  with patch('channel_ownership.local_device',return_value='mac'),patch('device_dispatch.checkout_revision',return_value=source),patch('time.time',return_value=1000):
   journal=WorkerJournal(self.f.root/'local-worker','mac',source)
   job=dict(id='work',assigned_device='mac',source_revision=source,dispatch_operation=operation,feature='development',
            stage='task',screen=False,weight=1,capabilities=['development'],accounts=[],files=[],tools=[])
   self.f.ready('mac')
   with self.h.devices.db() as db:runtime=json.loads(db.execute("SELECT info FROM workers WHERE device='mac'").fetchone()[0])
   probe=lambda:{**runtime,'source_revision':source}
   result=dict(state='done',summary='비고객 fixture 결과',verification='fixture',question='')
   port=LocalWorkerPort(journal,'approved-mac',{'development':lambda job:calls.append(job) or result},probe,
     lambda device,op,token,job:dict(verified=token=='fixture-grant',verification='fixture',device=device,identity='approved-mac',evidence='fixture grant',payload_sha256=fingerprint(job),operation=op),fixture=True)
   with self.assertRaisesRegex(ValueError,'WORK_GRANT'):port.submit('mac',operation,'wrong',job)
   self.assertTrue(port.submit('mac',operation,'fixture-grant',job)['acknowledged']);port.lookup('mac',operation);port.submit('mac',operation,'fixture-grant',job)
   self.assertEqual(len(calls),1)
 def test_runtime_continues_finished_checkpoint_then_returns_final_script(self):
  self.sdk.message=self.f.event()['event'];task=self.r.slack(self.sdk.channel_id,'200.000001','200.000001')['task_id'];self.f.ready('mac');count=[]
  def result(*args):
   count.append(1)
   return dict(state='continue' if len(count)==1 else 'done',summary='레퍼런스 확보' if len(count)==1 else '최종 시험 원고',verification='fixture',question='')
  self.f.w.result=result
  self.assertEqual(self.r.tick(task,'writing')['state'],'continue')
  self.assertEqual(self.r.tick(task,'writing')['state'],'done');self.r.tick(task,'writing')
  self.assertEqual(len(self.f.w.calls),2);self.assertEqual(self.h.task(task)['revision'],1)
  self.assertEqual(len({operation for _,operation,_ in self.f.w.calls}),2)
  self.assertEqual([r['result']['summary'] for r in self.f.r.calls],['레퍼런스 확보','최종 시험 원고'])
 def test_repeated_continuation_stops_without_new_operation_or_revision(self):
  self.sdk.message=self.f.event()['event'];task=self.r.slack(self.sdk.channel_id,'200.000001','200.000001')['task_id'];self.f.ready('mac')
  self.f.w.result=lambda *a:dict(state='continue',summary='같은 체크포인트',verification='fixture',question='')
  self.r.tick(task,'writing');self.r.tick(task,'writing');result=self.r.tick(task,'writing');self.r.tick(task,'writing')
  self.assertTrue(result['blocked']);self.assertEqual(len(self.f.w.calls),2);self.assertEqual(self.h.task(task)['revision'],1)


class LocalCompletionTests(unittest.TestCase):
 def test_each_device_issues_only_its_owned_completed_local_bytes(self):
  from official_media_adapters import LocalCompletionIssuer
  from video_download_contract import POLICY
  for device in ('mac','pc'):
   with tempfile.TemporaryDirectory() as temp:
    root=Path(temp).resolve();downloads=root/'downloads';downloads.mkdir();media=downloads/'neutral.mp4';media.write_bytes(b'neutral transport fixture bytes')
    operation='a'*32;source='b'*40
    job=dict(id='work',assigned_device=device,dispatch_operation=operation,source_revision=source,result_policy=POLICY,stage='download',
      download_source_mime='video/mp4',download_source_sha256=hashlib.sha256(media.read_bytes()).hexdigest(),download_source_bytes=media.stat().st_size,
      download_source=dict(client_id='noncustomer',video_id='fixture',order_id='fixture',file_id='source',parent_id='folder'))
    worker=root/'worker.sqlite3'
    with closing(sqlite3.connect(worker)) as db,db:
     db.execute('CREATE TABLE operations(id TEXT PRIMARY KEY,job TEXT,state TEXT,result TEXT)');db.execute('INSERT INTO operations VALUES(?,?,?,?)',(operation,raw(job),'starting',''))
    with patch('channel_ownership.local_device',return_value=device),patch('official_media_adapters.checkout_revision',return_value=source):
     issuer=LocalCompletionIssuer(root/'completion.sqlite3',worker_database=worker,download_root=downloads,source_revision=source,source_root=root)
     try:
      receipt=issuer.issue(operation,job,media);self.assertEqual(receipt['device'],device);self.assertNotIn('path',receipt)
      with self.assertRaises(ValueError):issuer.issue(operation,{**job,'assigned_device':'pc' if device=='mac' else 'mac'},media)
     finally:issuer.close()


if __name__=='__main__':unittest.main()
