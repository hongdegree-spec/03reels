"""Noncustomer fixtures only: never call real Slack/Drive/Cloud."""
import tempfile,unittest
from pathlib import Path
import test_connection_first as policy
from slack_dev import Store
from isolated_slack_trial import TrialInbox,readiness,trigger
from video_cloud_pipeline import accepted_request

def manifest():
 return dict(mode='fixture',trial_id='a'*32,nonce='a'*32,team_id='TTEST',channel_id='CTESTONLY',bot_id='BTEST',bot_user_id='UTESTBOT',source_folder_id='fixture-folder',cloud_title='비고객 한글 자막 시험',approved_control_ts='1001.000001',parent_release=dict(approved=True,evidence='fixture release',approved_by='fixture-owner'),bot_auth=dict(verified=True,observed_at=1000),consumer_exclusion={d:dict(verified=True,evidence='fixture loaded version',mode='bot_messages_excluded') for d in ('mac','pc')},official_cloud_cli=dict(login_verified=True,observed_at=1000,environment_id='fixture-env',observed_environment_ids=['fixture-env'],evidence_source='official_cli',approved_target=True),interfaces={k:True for k in ('same_task_followup','input_materialization','output_receipts','return_attachment')},prior_sample_exclusion=dict(verified=True,task_ids=['old-spm-task'],sha256=['f'*64],artifact_ids=['old-spm-artifact']),pc_download_profile_verified=True)
class Slack:
 channel_id='CTESTONLY'
 def __init__(self,row):self.row=row;self.calls=[];self.extra={};self.error=False
 def call(self,method,payload):
  self.calls.append((method,payload))
  if self.error:raise TimeoutError('fixture')
  return dict(ok=True,messages=[] if self.row is None else [self.row],**self.extra)
 def pages(self,*a,**k):raise AssertionError('Broad poll forbidden')
 def post(self,*a,**k):raise AssertionError('Ingress write forbidden')
class Adapter:
 verification='fixture'
 def __init__(self):self.calls=[];self.lookups=[];self.receipts={};self.lose=False
 def invoke(self,key,kind,payload):
  self.calls.append((key,kind,payload));r=dict(operation_id=key,confirmed=True,destination=payload);self.receipts[key]=r
  if self.lose:raise TimeoutError('fixture lost receipt')
  return r
 def lookup(self,key):self.lookups.append(key);return self.receipts.get(key)
class TrialTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name).resolve();self.now=1000;self.m=manifest();self.store=Store(self.root/'trial');self.t=TrialInbox(self.store,self.m,allowed_root=self.root,clock=lambda:self.now)
 def tearDown(self):self.store.close();self.tmp.cleanup()
 def row(self,**changes):return {**dict(ts='1001.000001',text=trigger(self.m),user='UTESTBOT',bot_id='BTEST',subtype='bot_message'),**changes}
 def arm(self):self.t.arm();self.now=1002
 def accept(self):self.arm();return self.t.read_once(Slack(self.row()))
 def select(self,mac_load=3):
  e=policy.PolicyTests(methodName='runTest');e.setUp();self.addCleanup(e.tearDown);e.ready('mac',queued_weight=mac_load);e.ready('pc');ts=self.t.state()['control_ts'];j=e.add(channel_id='CTESTONLY',parent=ts,instruction_id=ts,destination=dict(kind='slack',channel_id='CTESTONLY',parent=ts),stage='download');e.b.reserve();return e,j
 def download(self,**kw):return {**dict(verification='fixture',trial_id=self.m['trial_id'],device='pc',download_only=True,source_folder_id='fixture-folder',source_file_id='fixture-file',sha256='b'*64,bytes=17),**kw}
 def cloud(self,**kw):return {**dict(verification='fixture',trial_id=self.m['trial_id'],task_id='new-fixture-cloud',environment_id='fixture-env',title=self.m['cloud_title'],created_at=1001),**kw}
 def render(self,**kw):return {**dict(verification='fixture',trial_id=self.m['trial_id'],task_id='new-fixture-cloud',input_sha256='b'*64,audio_source_sha256='b'*64,engine='ffmpeg',local_render_count=0,hyperframes_count=0,subtitles_language='ko',subtitles_evidence='fixture',original_audio_verified=True,owner_private_verified=True,output_sha256='c'*64,artifact_id='new-fixture-output'),**kw}
 def proofs(self):
  self.t.proof('download',self.download(),source='existing_pc_download_adapter');self.t.proof('cloud',self.cloud(),source='official_cloud_cli_readback');self.t.proof('render',self.render(),source='existing_cloud_task_verifier')
 def test_preparation_release_environment_blocked(self):
  self.m['mode']='preparation';self.m['parent_release']['approved']=False;self.m['official_cloud_cli']['environment_id']=None;r=readiness(self.m,self.now);self.assertFalse(r['ready']);self.assertFalse(r['actual_e2e_verified']);self.assertIn('actual_approved_cli_environment_required',r['blockers'])
  with self.assertRaises(ValueError):self.t.arm()
 def test_fresh_auth_both_consumers_all_interfaces_required(self):
  self.now=1061;r=readiness(self.m,self.now);self.assertIn('fresh_existing_bot_auth_required',r['blockers']);self.assertIn('fresh_cli_auth_required',r['blockers'])
  for d in ('mac','pc'):
   m=manifest();m['consumer_exclusion'][d]['verified']=False;self.assertIn('actual_'+d+'_consumer_exclusion_required',readiness(m,1000)['blockers'])
  for k in self.m['interfaces']:
   m=manifest();m['interfaces'][k]=False;self.assertIn('verified_'+k+'_interface_required',readiness(m,1000)['blockers'])
 def test_exact_one_read_no_pages_ack_or_cursor(self):
  self.arm();s=Slack(self.row());self.assertTrue(self.t.read_once(s)['accepted']);self.assertEqual(s.calls,[('conversations.history',dict(channel='CTESTONLY',oldest='1001.000001',latest='1001.000001',inclusive='true',limit=1))]);self.assertIsNone(self.store.get_meta('cursor'));self.assertEqual(self.store.get_meta('instruction_sender:1001.000001'),'UTESTBOT')
 def test_missing_ts_or_wrong_channel_no_read(self):
  self.arm();s=Slack(self.row());self.m['approved_control_ts']=None
  with self.assertRaises(ValueError):self.t.read_once(s)
  self.assertFalse(s.calls);self.m['approved_control_ts']='1001.000001';s.channel_id='COTHER'
  with self.assertRaises(ValueError):self.t.read_once(s)
  self.assertFalse(s.calls)
 def test_wrong_or_paginated_response_not_scanned(self):
  self.arm()
  for row,extra in ((self.row(ts='1001.2'),{}),(self.row(),{'has_more':True}),(self.row(),{'response_metadata':{'next_cursor':'forbidden'}})):
   s=Slack(row);s.extra=extra
   with self.assertRaises(ValueError):self.t.read_once(s)
   self.assertEqual(len(s.calls),1)
  self.assertEqual(self.store.db.execute('SELECT count(*) FROM messages').fetchone()[0],0)
 def test_missing_error_no_cursor_or_execution(self):
  self.arm();s=Slack(None);self.assertFalse(self.t.read_once(s)['accepted']);s.error=True
  with self.assertRaises(TimeoutError):self.t.read_once(s)
  self.assertEqual(self.t.state()['state'],'armed');self.assertIsNone(self.store.get_meta('cursor'))
 def test_human_other_bot_edit_reply_other_trigger_blocked(self):
  self.arm()
  for change in ({'bot_id':None},{'user':'UHUMAN'},{'bot_id':'BOTHER'},{'edited':{'ts':'1002.1'}},{'thread_ts':'999.1'},{'text':'customer request'},{'hidden':True}):
   with self.assertRaises(ValueError):self.t.read_once(Slack(self.row(**change)))
 def test_old_second_root_blocked_exact_duplicate_once(self):
  self.arm()
  with self.assertRaises(ValueError):self.t.accept_control(team_id='TTEST',channel_id='CTESTONLY',message=self.row(ts='999.1'))
  self.t.read_once(Slack(self.row()));self.assertTrue(self.t.read_once(Slack(self.row()))['duplicate'])
  with self.assertRaises(ValueError):self.t.accept_control(team_id='TTEST',channel_id='CTESTONLY',message=self.row(ts='1001.2'))
  self.assertEqual(self.store.db.execute('SELECT count(*) FROM messages').fetchone()[0],1)
 def test_operating_guard_still_excludes_bot(self):
  with self.store.db:self.assertFalse(self.store.accept(self.row(),'UTESTBOT','999.0',{'UTESTBOT'}))
 def test_path_one_db_one_immutable_scope(self):
  with self.assertRaises(ValueError):TrialInbox(self.store,self.m,allowed_root=self.root/'other')
  with self.assertRaises(ValueError):TrialInbox(self.store,{**self.m,'channel_id':'COTHER'},allowed_root=self.root)
  with self.assertRaises(ValueError):TrialInbox(self.store,{**self.m,'trial_id':'d'*32,'nonce':'d'*32},allowed_root=self.root)
 def test_custom_video_channel_requires_durable_admission(self):
  self.accept();route=dict(label='영상편집',slack=dict(channel_id='CTESTONLY'));scope=dict(order_id='1001.000001',client_id='fixture',video_id='fixture');r=self.t.video_request(route,scope=scope);self.assertEqual(r['destination'],dict(type='slack',channel='CTESTONLY',parent='1001.000001'));self.assertEqual(r['sender_id'],'UTESTBOT')
  row=dict(ts='1001.000001',parent='1001.000001',text=trigger(self.m),sender_id='UTESTBOT',acked=1,accepted_evidence='spoof')
  with self.assertRaises(ValueError):accepted_request(route,row,scope=scope,client='fixture',subject='fixture')
  with self.assertRaises(ValueError):accepted_request(route,row,scope=scope,client='fixture',subject='fixture',isolated_admission=self.t)
  with self.assertRaises(ValueError):self.t.video_request({**route,'slack':dict(channel_id='COTHER')},scope=scope)
 def test_auto_pc_choice_audit_not_forced(self):
  self.accept();e,j=self.select();d=self.t.selection(e.q,j);self.assertEqual(d['device'],'pc');self.assertGreater(d['candidate_scores']['mac']['total'],d['candidate_scores']['pc']['total'])
 def test_mac_win_not_relabelled_or_forced(self):
  self.accept();e,j=self.select(mac_load=0)
  with self.assertRaisesRegex(ValueError,'not PC'):self.t.selection(e.q,j)
  self.assertEqual(e.q.status(j)['device'],'mac')
  with self.assertRaises(ValueError):self.t.effect('download',{},Adapter())
 def test_manual_wrong_source_old_task_and_replacement_blocked(self):
  self.accept()
  for v in (self.download(manual=True),self.download(source_folder_id='other')):
   with self.assertRaises(ValueError):self.t.proof('download',v,source='existing_pc_download_adapter')
  self.t.proof('download',self.download(),source='existing_pc_download_adapter')
  with self.assertRaises(ValueError):self.t.proof('cloud',self.cloud(task_id='old-spm-task'),source='official_cloud_cli_readback')
  with self.assertRaisesRegex(ValueError,'Replacement'):self.t.proof('cloud',self.cloud(),source='official_cloud_cli_readback')
 def test_wrong_title_retains_first_cloud_id(self):
  self.accept()
  with self.assertRaises(ValueError):self.t.proof('cloud',self.cloud(title='wrong'),source='official_cloud_cli_readback')
  self.assertEqual(self.t.state()['cloud_candidate'],'new-fixture-cloud')
  with self.assertRaisesRegex(ValueError,'Replacement'):self.t.proof('cloud',self.cloud(task_id='second'),source='official_cloud_cli_readback')
 def test_render_task_input_korean_audio_private_and_old_sample_guard(self):
  self.accept();self.t.proof('download',self.download(),source='existing_pc_download_adapter');self.t.proof('cloud',self.cloud(),source='official_cloud_cli_readback')
  for change in ({'task_id':'other'},{'input_sha256':'d'*64},{'local_render_count':1},{'hyperframes_count':1},{'subtitles_language':'en'},{'original_audio_verified':False},{'owner_private_verified':False},{'output_sha256':'f'*64},{'artifact_id':'old-spm-artifact'}):
   with self.assertRaises(ValueError):self.t.proof('render',self.render(**change),source='existing_cloud_task_verifier')
  self.t.proof('render',self.render(),source='existing_cloud_task_verifier')
 def test_full_fixture_once_original_thread_return(self):
  self.accept();e,j=self.select();self.t.selection(e.q,j);a=Adapter();self.t.effect('download',{'fixture':'download'},a);self.t.proof('download',self.download(),source='existing_pc_download_adapter');self.t.effect('cloud_create',{'fixture':'cloud'},a);self.t.proof('cloud',self.cloud(),source='official_cloud_cli_readback');self.t.effect('render',{'fixture':'render'},a);self.t.proof('render',self.render(),source='existing_cloud_task_verifier');p=dict(channel_id='CTESTONLY',parent='1001.000001',sha256='c'*64)
  with self.assertRaises(ValueError):self.t.effect('return',{**p,'channel_id':'C0CDRTGJU1K'},a)
  for _ in range(3):self.t.effect('return',p,a)
  self.assertEqual([x[1] for x in a.calls],['download','cloud_create','render','return']);self.assertFalse(readiness(self.m,self.now)['actual_e2e_verified'])
 def test_lost_delayed_receipt_lookup_only(self):
  self.accept();e,j=self.select();self.t.selection(e.q,j);a=Adapter();a.lose=True
  with self.assertRaises(TimeoutError):self.t.effect('download',{'fixture':'download'},a)
  self.t.effect('download',{'fixture':'download'},a);self.t.effect('download',{'fixture':'download'},a);self.assertEqual(len(a.calls),1);self.assertEqual(len(a.lookups),1)
 def test_unknown_cloud_submit_never_resubmits(self):
  self.accept();e,j=self.select();self.t.selection(e.q,j);self.t.proof('download',self.download(),source='existing_pc_download_adapter');a=Adapter();a.lose=True
  with self.assertRaises(TimeoutError):self.t.effect('cloud_create',{'fixture':'cloud'},a)
  a.receipts.clear()
  for _ in range(3):self.assertEqual(self.t.effect('cloud_create',{'fixture':'cloud'},a)['state'],'uncertain')
  self.assertEqual(len(a.calls),1)
 def test_existing_receipts_without_local_intent_never_authorize_second_execution(self):
  self.accept();e,j=self.select();self.t.selection(e.q,j);self.proofs();a=Adapter()
  for kind,payload in (('download',{}),('cloud_create',{}),('render',{}),('control_post',dict(channel_id='CTESTONLY',text=trigger(self.m)))):
   with self.assertRaises(ValueError):self.t.effect(kind,payload,a)
  self.assertFalse(a.calls)
 def test_fixture_live_scope_and_revoke(self):
  self.arm();a=Adapter();a.verification='official'
  with self.assertRaises(ValueError):self.t.effect('control_post',dict(channel_id='CTESTONLY',text=trigger(self.m)),a)
  a.verification='fixture'
  with self.assertRaises(ValueError):self.t.effect('control_post',dict(channel_id='COTHER',text=trigger(self.m)),a)
  self.m['parent_release']['approved']=False
  with self.assertRaises(ValueError):self.t.read_once(Slack(self.row()))
if __name__=='__main__':unittest.main()
