"""Regression fixtures: durable state only, no real messages/models/media."""
import json,unittest
from unittest.mock import patch
import test_dot_task_hub as f
from dot_task_hub import Hub
from dot_return_port import ExistingSlackTextReturn
from test_dot_return_port import SDK
from release_state_audit import audit


class RecoveryTests(unittest.TestCase):
 def setUp(self):
  self.f=f.HubTests(methodName='runTest');self.f.setUp();self.addCleanup(self.f.tearDown);self.h=self.f.h
 def test_offline_preserves_stopped_and_completed(self):
  task=self.f.accept();self.f.pixel(task,text='중지');self.h.fixture=False
  self.assertEqual(self.f.tick(task)['state'],'stopped');self.assertEqual(self.h.task(task)['state'],'stopped')
  self.h.fixture=True
  task=self.f.accept(ts='300.000001');self.f.ready('mac');self.f.plan(task);self.f.tick(task);self.h.fixture=False
  self.assertEqual(self.f.tick(task)['state'],'done');self.assertEqual(self.h.task(task)['state'],'done')
 def test_durable_cutover_rejects_old_roots_after_restart(self):
  self.h.db.execute("UPDATE dot_metadata SET value='200.000000' WHERE key='intake_not_before'")
  with self.assertRaisesRegex(ValueError,'OLD_SLACK_ROOT'):self.f.accept(ts='190.000001')
  self.h.close();self.f.h=Hub(self.f.root/'queue',f.COMMIT,self.f.cfg,verifiers=self.f.verifiers,fixture=True,clock=lambda:1000);self.h=self.f.h
  with self.assertRaisesRegex(ValueError,'OLD_SLACK_ROOT'):self.f.accept(ts='190.000001')
  self.f.accept(ts='201.000001')
 def test_stopped_reservation_never_runs_from_another_task_tick(self):
  self.f.ready('mac');old=self.f.accept();first=self.f.plan(old)
  self.f.pixel(old,text='중지');other=self.f.accept(ts='300.000001');self.f.plan(other);self.f.tick(other)
  self.assertEqual(self.h.devices.status(first['job_id'])['state'],'cancelled')
  self.assertEqual([j['logical_task_id'] for _,_,j in self.f.w.calls],[other])
 def test_superseded_reservation_is_fenced_and_claim_rechecks_revision(self):
  self.f.ready('mac');task=self.f.accept();planned=self.f.plan(task);row=self.h.devices.status(planned['job_id']);job=json.loads(row['payload'])
  self.h.slack(self.f.event(ts='201.000001',parent='200.000001',text='수정된 지시'),'verified')
  self.assertFalse(self.h._claim(row,job));self.assertEqual(self.h.devices.status(row['id'])['sent'],0)
  self.f.plan(task);self.f.tick(task)
  self.assertEqual(len(self.f.w.calls),1);self.assertEqual(self.f.w.calls[0][2]['revision'],2)
 def test_reconnected_queued_job_is_scheduled_without_new_event(self):
  task=self.f.accept();self.assertEqual(self.f.plan(task)['state'],'waiting');self.f.ready('mac')
  self.assertEqual(self.f.tick(task)['state'],'done');self.assertEqual(self.h.task(task)['owner'],'mac')
  self.assertEqual(self.h.db.execute('SELECT count(*) FROM dot_events').fetchone()[0],1)
 def test_explicit_and_accepted_rights_never_silently_fail_over(self):
  task=self.f.accept(text='맥북으로 처리');self.f.ready('pc');self.f.plan(task);self.f.tick(task);self.assertFalse(self.f.w.calls)
  self.f.ready('mac');self.f.plan(task);self.f.w.delayed=True;self.f.tick(task)
  self.f.now+=61;self.f.ready('pc');self.f.tick(task)
  self.assertEqual(len(self.f.w.calls),1);self.assertEqual(self.h.task(task)['owner'],'mac')
 def test_question_result_waits_and_preserves_question(self):
  self.f.ready('mac');task=self.f.accept();self.f.plan(task,'writing')
  self.f.w.result=lambda *a:dict(state='needs_input',summary='주제 후보 준비',verification='fixture',question='어느 주제로 작성할까요?')
  self.assertEqual(self.f.tick(task)['state'],'needs_input');self.f.tick(task)
  self.assertEqual(len(self.f.w.calls),1);self.assertEqual(self.h.task(task)['reason'],'어느 주제로 작성할까요?')
  self.f.pixel(task,text='첫 번째 주제로 작성');self.f.plan(task,'writing');self.f.tick(task)
  self.assertEqual(len(self.f.w.calls),2)
 def test_continue_keeps_checkpoint_until_new_approved_followup(self):
  self.f.ready('mac');task=self.f.accept();self.f.plan(task,'writing')
  self.f.w.result=lambda *a:dict(state='continue',summary='레퍼런스 원문 보존',verification='fixture',question='')
  self.assertEqual(self.f.tick(task)['state'],'continue');self.f.tick(task);self.assertEqual(len(self.f.w.calls),1)
 def test_text_return_includes_the_actual_question(self):
  sdk=SDK('C0C69UN1N31');self.addCleanup(sdk.db.close);captured=[];original=sdk.post
  sdk.post=lambda key,text,parent:captured.append(text) or original(key,text,parent)
  port=ExistingSlackTextReturn(sdk,expected_bot_user_id='fixture-approved-bot',verification='fixture')
  port.invoke('fixture','return',dict(destination=dict(kind='slack',channel_id=sdk.channel_id,parent='200.000001'),
    result=dict(state='needs_input',summary='후보 준비',verification='fixture',question='어느 주제로 작성할까요?')))
  self.assertIn('어느 주제로 작성할까요?',captured[0])
 def test_first_cloud_submit_contains_original_approved_instruction(self):
  task=self.f.accept(channel='C0CDRTGJU1K',text='원음 유지, 첫 자막은 가맹 상담');self.f.video(task);self.f.plan(task,'video_cloud')
  invoke=self.f.c.invoke;captured=[]
  self.f.c.invoke=lambda key,kind,payload:(captured.append(payload) if kind=='submit' else None) or invoke(key,kind,payload)
  self.f.tick(task);self.assertEqual(captured[0]['instruction'],'원음 유지, 첫 자막은 가맹 상담')
 def test_failed_cancelled_stopped_cloud_states_are_not_running_or_new_exec(self):
  for index,state in enumerate(('failed','cancelled','stopped')):
   task=self.f.accept(ts=str(300+index)+'.000001',channel='C0CDRTGJU1K');self.f.video(task);self.f.plan(task,'video_cloud')
   original=self.f.c.invoke
   def invoke(key,kind,payload,original=original,state=state):
    result=original(key,kind,payload)
    if kind=='poll':result['state']=state
    return result
   self.f.c.invoke=invoke;r=self.f.tick(task);before=self.f.c.calls['submit'];self.f.tick(task)
   self.assertIn(r['state'],('failed','cloud_stopped'));self.assertTrue(r['execution_end_confirmed']);self.assertEqual(before,self.f.c.calls['submit'])
 def test_cloud_stop_observes_same_task_without_claiming_unconfirmed_shutdown(self):
  task=self.f.accept(channel='C0CDRTGJU1K');self.f.video(task);self.f.plan(task,'video_cloud');self.f.c.running=True;self.f.tick(task)
  self.f.pixel(task,text='중지');r=self.f.tick(task)
  self.assertFalse(r['execution_stop_confirmed']);self.assertEqual(self.f.c.calls['read'],1);self.assertEqual(self.f.c.calls['submit'],1)
 def test_delayed_slack_reply_cannot_undo_a_pixel_stop(self):
  task=self.f.accept();self.f.pixel(task,text='중지')
  with self.assertRaisesRegex(ValueError,'STALE_SLACK_REPLY_BEFORE_STOP'):
   self.h.slack(self.f.event(ts='201.000001',parent='200.000001',text='늦게 도착한 과거 답글'),'verified')
  self.assertEqual(self.h.task(task)['state'],'stopped')
 def test_first_submission_after_feedback_preserves_root_instruction(self):
  task=self.f.accept(channel='C0CDRTGJU1K',text='원본 컷과 원음 유지');self.f.video(task)
  self.f.pixel(task,text='자막 한 줄 수정');self.f.plan(task,'video_cloud');captured=[];invoke=self.f.c.invoke
  self.f.c.invoke=lambda key,kind,payload:(captured.append(payload) if kind=='submit' else None) or invoke(key,kind,payload)
  self.f.tick(task);self.assertIn('원본 컷과 원음 유지',captured[0]['instruction']);self.assertIn('자막 한 줄 수정',captured[0]['instruction'])
 def test_explicit_offline_video_device_is_not_bypassed_by_cloud_safe_input(self):
  task=self.f.accept(channel='C0CDRTGJU1K',text='PC로 영상 준비');self.f.video(task);self.f.ready('mac')
  self.assertEqual(self.f.plan(task,'video_cloud')['state'],'waiting');self.f.tick(task);self.assertEqual(self.f.c.calls['submit'],0)
  self.f.ready('pc');self.assertEqual(self.f.plan(task,'video_cloud')['state'],'cloud_ready')
  self.f.now+=61;self.f.ready('mac');self.f.tick(task);self.assertEqual(self.f.c.calls['submit'],0)
  self.f.ready('pc');self.assertEqual(self.f.tick(task)['state'],'done');self.assertEqual(self.f.c.calls['submit'],1)
 def test_unknown_cloud_status_is_not_reported_as_running(self):
  task=self.f.accept(channel='C0CDRTGJU1K');self.f.video(task);self.f.plan(task,'video_cloud');invoke=self.f.c.invoke
  def unknown(key,kind,payload):
   result=invoke(key,kind,payload)
   if kind=='poll':result['state']='unrecognized-provider-error'
   return result
  self.f.c.invoke=unknown;result=self.f.tick(task)
  self.assertEqual(result['state'],'waiting');self.assertIn('UNKNOWN_CLOUD_STATE',result['reason']);self.assertEqual(self.f.c.calls['submit'],1)
 def test_release_audit_preserves_thread_operation_receipt_and_rejects_empty_reset(self):
  self.f.ready('mac');task=self.f.accept();plan=self.f.plan(task);self.f.tick(task)
  root=self.h.root;first=audit(root,'a'*40);second=audit(root,'a'*40)
  self.assertFalse(first['source_matches']);self.assertFalse(first['empty_reset_allowed']);self.assertEqual(first['inventory_sha256'],second['inventory_sha256'])
  self.assertEqual(first['task_count'],1);self.assertEqual(first['job_count'],1)
  self.h.close();self.h.devices.path.unlink()
  with self.assertRaisesRegex(ValueError,'NO_EMPTY_RESET'):Hub(root,f.COMMIT,self.f.cfg,fixture=True)
  # tearDown can close an already closed SQLite connection.


if __name__=='__main__':unittest.main()
