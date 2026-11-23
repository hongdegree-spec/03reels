"""Portable canonical return fixtures. No Slack/Drive/Cloud connection or render."""
import json,sqlite3,unittest
import test_dot_task_hub as fixture
from dot_return_port import CanonicalReturnPort,ExistingSlackTextReturn
from video_cloud import fingerprint

class SDK:
 def __init__(self,channel):self.channel_id=channel;self.db=sqlite3.connect(':memory:');self.db.execute('CREATE TABLE slack_outbox(event_key TEXT PRIMARY KEY)');self.writes=0;self.lost=False
 def verify_connection(self):return dict(bot_user_id='fixture-approved-bot')
 def post(self,key,text,parent):
  old=self.db.execute('SELECT 1 FROM slack_outbox WHERE event_key=?',(key,)).fetchone()
  if not old:
   self.db.execute('INSERT INTO slack_outbox VALUES(?)',(key,));self.writes+=1
   if self.lost:raise TimeoutError('fixture lost share receipt')
  return dict(channel=self.channel_id,ts='999.000001')

class ReturnTests(unittest.TestCase):
 def setUp(self):
  self.f=fixture.HubTests(methodName='runTest');self.f.setUp();self.addCleanup(self.f.tearDown);self.h=self.f.h
  self.h.verifiers['return_release']=self.h.verifiers['slack'];self.sdk=SDK('C0C69UN1N31');self.addCleanup(self.sdk.db.close)
  self.text=ExistingSlackTextReturn(self.sdk,expected_bot_user_id='fixture-approved-bot',verification='fixture')
  self.port=CanonicalReturnPort(self.h,generic_slack=self.text,fixture=True);self.addCleanup(self.port.close)
 def task(self):
  self.f.ready('pc');task=self.f.accept();self.f.plan(task);return task
 def test_existing_text_outbox_returns_same_original_thread_once(self):
  task=self.task()
  for _ in range(3):self.assertEqual(self.h.tick(task,worker=self.f.w,returns=self.port)['state'],'done')
  self.assertEqual(self.sdk.writes,1)
 def test_lost_text_receipt_reconciles_inner_existing_outbox_only(self):
  task=self.task();self.sdk.lost=True;self.h.tick(task,worker=self.f.w,returns=self.port)
  self.assertEqual(self.h.tick(task,worker=self.f.w,returns=self.port)['state'],'done');self.assertEqual(self.sdk.writes,1)
 def test_outer_unknown_before_sdk_intent_never_turns_lookup_into_new_write(self):
  task=self.task();original=self.text.invoke
  self.text.invoke=lambda *a:(_ for _ in ()).throw(TimeoutError('before inner write'))
  self.h.tick(task,worker=self.f.w,returns=self.port);self.text.invoke=original
  self.assertEqual(self.h.tick(task,worker=self.f.w,returns=self.port)['state'],'waiting');self.assertEqual(self.sdk.writes,0)
 def test_return_release_required_before_any_post(self):
  task=self.task();self.h.verifiers.pop('return_release')
  self.assertEqual(self.h.tick(task,worker=self.f.w,returns=self.port)['state'],'waiting');self.assertEqual(self.sdk.writes,0)
 def test_pixel_result_is_the_same_canonical_task_no_slack_mirror(self):
  self.f.cfg['pixel_slack_required']=False # Output-port unit contract, not the installed Pixel bootstrap.
  task=self.h.pixel(dict(request_id='a'*32,channel_id='C0C69UN1N31',text='픽셀 신규'),'verified')['task_id'];self.f.ready('pc');self.f.plan(task)
  self.assertEqual(self.h.tick(task,worker=self.f.w,returns=self.port)['state'],'done');self.assertEqual(self.sdk.writes,0);self.assertEqual(self.h.snapshot()['tasks'][0]['result']['summary'],'합성 업무 결과')

class FileClient:
 def __init__(self,team,data):self.team,self.data=team,data;self.calls=[];self.lost=False
 def check_permission(self):return self.team
 def api(self,method,payload):
  self.calls.append(method)
  if method=='files.getUploadURLExternal':return dict(file_id='F12345678',upload_url='https://files.slack.com/fixture'),{}
  if self.lost:raise TimeoutError('fixture complete response lost')
  return dict(files=[dict(id='F12345678')]),{}
 def upload_bytes(self,url,stream,size):self.calls.append('bytes');stream.seek(0);assert stream.read()==self.data

class FileReturnTests(unittest.TestCase):
 def setUp(self):
  import test_video_drive_output as drive
  from video_drive_output import PrivateDriveOutputs
  self.f=fixture.HubTests(methodName='runTest');self.f.setUp();self.addCleanup(self.f.tearDown);self.h=self.f.h;self.h.verifiers['return_release']=self.h.verifiers['slack'];self.drive=drive;self.provider=drive.DriveFixture();self.source=self.f.root/'neutral.bin';self.source.write_bytes(drive.DATA)
  self.out=PrivateDriveOutputs(self.f.root/'private-outputs.sqlite3',self.f.root/'output-cache',target=drive.TARGET,provider=self.provider,verify_task=lambda binding:dict(authenticated=True,verification='fixture',runtime='codexCloud',binding=binding,evidence='fixture bound remote output'),fixture=True);self.addCleanup(self.out.close)
  host=self
  class Cloud(fixture.Cloud):
   def invoke(remote,key,kind,payload):
    result=super().invoke(key,kind,payload)
    if kind=='poll' and result['state']=='completed':
     binding=dict(environment_id=drive.TARGET['environment_id'],task_id=remote.task,revision=remote.rev,input_sha256=remote.input['sha256'],sha256=drive.SHA,bytes=len(drive.DATA))
     result['output']=host.out.publish(fingerprint(binding),binding,host.source)['output'];result['worker_receipt']['output_sha256']=drive.SHA
    return result
  self.cloud=Cloud();self.client=FileClient(self.f.cfg['workspace_id'],drive.DATA);self.port=CanonicalReturnPort(self.h,private_outputs=self.out,slack_client=self.client,fixture=True);self.addCleanup(self.port.close)
  self.task=self.f.accept(channel='C0CDRTGJU1K');parent=self.h.task(self.task)['parent'];plan=dict(scope=dict(client_id='noncustomer',video_id='fixture',order_id=parent),input=fixture.obj(),local_source=None,production={k:'fixture '+k for k in fixture.REVIEW},output_target=dict(provider_id='google_drive',owner_id=drive.TARGET['owner_id']))
  self.h.bind_video(self.task,plan,'verified');self.f.plan(self.task,'video_cloud')
 def tick(self):return self.h.tick(self.task,cloud=self.cloud,returns=self.port)
 def test_private_recovery_and_existing_file_uploader_same_thread_once(self):
  for _ in range(3):self.assertEqual(self.tick()['state'],'done')
  self.assertEqual(self.client.calls.count('files.getUploadURLExternal'),1);self.assertEqual(self.client.calls.count('files.completeUploadExternal'),1);self.assertEqual(self.provider.calls['upload'],1);self.assertEqual(self.provider.calls['download'],2)
  self.assertEqual(self.h.snapshot()['tasks'][0]['result']['output']['sha256'],self.drive.SHA)
 def test_lost_file_completion_remains_unknown_without_second_upload(self):
  self.client.lost=True;self.assertEqual(self.tick()['state'],'waiting');self.client.lost=False;self.assertEqual(self.tick()['state'],'waiting')
  self.assertEqual(self.client.calls.count('files.getUploadURLExternal'),1);self.assertEqual(self.client.calls.count('files.completeUploadExternal'),1)
 def test_revoked_private_output_is_not_returned(self):
  self.provider.root['shared']=True;self.assertEqual(self.tick()['state'],'waiting');self.assertFalse(self.client.calls)

if __name__=='__main__':unittest.main()
