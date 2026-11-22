"""Portable official-port composition with fake tool/CLI results, not a render."""
import unittest
from pathlib import Path
import test_dot_task_hub as fixture
from dot_cloud_port import OfficialCloudPort
from video_cloud import fingerprint

class FakeCLI:
 def __init__(self,observer):self.calls=[];self.receipts={};self.observer=observer
 def submit(self,request):
  self.calls.append(request);self.observer.rev=request['revision'];self.observer.input=request['input']
  receipt=dict(confirmed=True,task_id=self.observer.task,runtime='codexCloud',title=request['title'],scope=request['scope'],input=request['input'],revision=request['revision'],environment_id='fixture-approved-env',evidence='fake official CLI exact readback')
  self.receipts[fingerprint(request['scope'])]=receipt;return receipt
 def lookup(self,scope):return self.receipts.get(scope)

class Observer(fixture.Cloud):
 def __init__(self):super().__init__();self.followup=True
 def capabilities(self):return dict(verification='fixture',read=True,poll=True,task_binding_verified=True,same_task_followup=self.followup,evidence='fake authenticated CLI/app mapping')

class PortTests(unittest.TestCase):
 def setUp(self):
  self.f=fixture.HubTests(methodName='runTest');self.f.setUp();self.addCleanup(self.f.tearDown)
  self.o=Observer();self.cli=FakeCLI(self.o)
  self.p=OfficialCloudPort(self.f.root/'port.sqlite3',cli=self.cli,observer=self.o,verify_production=lambda p:dict(verified=True,evidence='fixture approved production plan',payload_sha256=fingerprint(p)),fixture=True);self.addCleanup(self.p.close)
 def start(self):
  task=self.f.accept(channel='C0CDRTGJU1K');self.f.video(task);self.f.plan(task,'video_cloud');return task
 def test_hub_official_cli_shape_private_result_and_one_creation(self):
  task=self.start()
  for _ in range(3):self.assertEqual(self.f.h.tick(task,cloud=self.p,returns=self.f.r)['state'],'done')
  self.assertEqual(len(self.cli.calls),1);self.assertEqual(len(self.f.r.calls),1);self.assertIn('영상편집',self.cli.calls[0]['title']);self.assertEqual(self.cli.calls[0]['nonce'],task[:32])
 def test_existing_task_feedback_uses_verified_same_task_observer_not_new_exec(self):
  task=self.start();self.f.h.tick(task,cloud=self.p,returns=self.f.r);self.f.pixel(task);self.f.plan(task,'video_cloud')
  self.assertEqual(self.f.h.tick(task,cloud=self.p,returns=self.f.r)['state'],'done');self.assertEqual(len(self.cli.calls),1);self.assertEqual(self.o.calls['followup'],1)
 def test_unsupported_followup_waits_without_creating_replacement(self):
  task=self.start();self.f.h.tick(task,cloud=self.p,returns=self.f.r);self.o.followup=False;self.f.pixel(task);self.f.plan(task,'video_cloud')
  self.assertEqual(self.f.h.tick(task,cloud=self.p,returns=self.f.r)['state'],'waiting');self.assertEqual(len(self.cli.calls),1);self.assertEqual(self.o.calls['followup'],0)
 def test_unmapped_task_id_and_arbitrary_actions_rejected(self):
  with self.assertRaises(ValueError):self.p.invoke('a'*64,'read',dict(task_id='unmapped-cli-or-app-id'))
  with self.assertRaises(ValueError):self.p.invoke('a'*64,'shell',dict(command='arbitrary'))
 def test_missing_or_wrong_runtime_observer_blocks_before_cli_submission(self):
  task=self.start();self.p.observer=None
  self.assertEqual(self.f.h.tick(task,cloud=self.p,returns=self.f.r)['state'],'waiting');self.assertFalse(self.cli.calls)

if __name__=='__main__':unittest.main()
