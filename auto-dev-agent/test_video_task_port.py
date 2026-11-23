"""Official boundary composition fixtures; no Cloud calls or media."""
import tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from video_task_port import VideoTaskPort
from video_cloud import fingerprint

class CLI:
 def __init__(self):self.release={'trial_id':'a'*32};self.calls=0;self.receipt=None
 def submit(self,request):
  self.calls+=1;self.receipt=dict(confirmed=True,task_id='fixture-task',environment_id='fixture-env',runtime='codexCloud',title=request['title'],scope=request['scope'])
  return self.receipt
 def lookup(self,scope):return self.receipt
class Observer:
 def __init__(self):self.calls=[];self.receipts={};self.wrong=False
 def capabilities(self):return dict(verification='fixture',evidence='independent synthetic observer mapping',read=True,poll=True,same_task_followup=True,task_binding_verified=True)
 def bind(self,receipt):return dict(verified=not self.wrong,task_id=receipt['task_id'],environment_id=receipt['environment_id'],evidence='fixture exact mapping')
 def invoke(self,key,kind,payload):
  self.calls.append((kind,payload));self.receipts[key]=dict(operation_id=key,confirmed=True,evidence='fixture observer',task_id=payload['task_id']);return self.receipts[key]
 def lookup(self,key):return self.receipts.get(key)

class PortTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.cli=CLI();self.observer=Observer();self.valid=True
  self.payload=dict(scope={'order_id':'fixture'},revision=1,title='격리 영상 '+ 'a'*32,environment_id='fixture-env',input={'object_id':'fixture'},project={},template_binding={'approved':'fixture'},instruction='자막 한 줄')
  self.port=VideoTaskPort(Path(self.tmp.name).resolve()/'port.sqlite3',cli=self.cli,observer=self.observer,
    verify_bundle=lambda p:dict(verified=self.valid,input=p['input'],template_binding=p['template_binding'],evidence='fixture exact bundle'),fixture=True)
  self.addCleanup(self.port.close)
 def test_submit_once_and_feedback_only_to_acknowledged_same_task(self):
  receipt=self.port.invoke('submit','submit',self.payload);self.port.invoke('submit','submit',self.payload)
  self.port.invoke('followup','followup',dict(task_id=receipt['task_id'],revision=2,instruction='수정 자막'))
  self.assertEqual(self.cli.calls,1);self.assertEqual(self.observer.calls[0][1]['task_id'],'fixture-task')
 def test_unmapped_task_or_unsupported_stop_never_creates_another_task(self):
  with self.assertRaises(ValueError):self.port.invoke('read','read',dict(task_id='guessed'))
  self.port.invoke('submit','submit',self.payload)
  with self.assertRaisesRegex(ValueError,'STOP_UNAVAILABLE'):self.port.invoke('stop','request_stop',dict(task_id='fixture-task'))
  self.assertEqual(self.cli.calls,1)
 def test_bundle_failure_can_recover_without_reset_or_submission(self):
  self.valid=False
  with self.assertRaises(ValueError):self.port.invoke('submit','submit',self.payload)
  self.assertEqual(self.cli.calls,0);self.assertEqual(self.port.db.execute('SELECT count(*) FROM video_cli_calls').fetchone()[0],0)
  self.valid=True;self.port.invoke('submit','submit',self.payload);self.assertEqual(self.cli.calls,1)
 def test_unknown_mapping_is_reconciled_without_second_exec(self):
  self.observer.wrong=True
  with self.assertRaises(ValueError):self.port.invoke('submit','submit',self.payload)
  self.observer.wrong=False;self.assertTrue(self.port.lookup('submit')['confirmed']);self.assertEqual(self.cli.calls,1)
 def test_isolated_trial_cannot_broaden_to_production_or_multiple_roots(self):
  from video_cloud_pipeline import isolated_scope
  cfg=dict(admission_not_before='100.0',approved_new_roots=['101.000001'],isolated_test_scope=dict(approved=True,approval_evidence='fixture owner scope',channel_id='Cfixture',owner_id='Ufixture',workspace_id='Tfixture'))
  route=dict(slack=dict(channel_id='Cfixture',approver_id='Ufixture',team_id='Tfixture'),video_execution=cfg)
  self.assertTrue(isolated_scope(route));cfg['approved_new_roots'].append('102.000001');self.assertFalse(isolated_scope(route))
  cfg['approved_new_roots'].pop();route['slack']['channel_id']='C0CDRTGJU1K';cfg['isolated_test_scope']['channel_id']='C0CDRTGJU1K';self.assertFalse(isolated_scope(route))

if __name__=='__main__':unittest.main()
