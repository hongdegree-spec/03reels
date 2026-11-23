"""Fake subprocess outputs only; no actual Cloud task."""
import json,subprocess,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from video_official_cli import OfficialCloudCLI
from video_cloud import fingerprint
class CloudTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name).resolve();self.binary=self.root/'codex';self.binary.touch();self.calls=[];self.loss=False;self.visible=True;self.wrong_title=False;self.pages=False
  self.target=dict(namespace='official_cli',environment_id='cli-env',discovery_source='official_cli_environment_picker',observed_environment_ids=['cli-env'],discovery_evidence='fixture approved picker',approved=True);self.release=dict(approved=True,neutral_only=True,authorization_evidence='fixture release',trial_id='a'*32);self.request=dict(scope={'trial_id':'a'*32},revision=1,nonce='a'*32,title='비미디어 연결 검증 · '+'a'*32,input=None,instruction='Return exactly NEUTRAL_PROBE_OK. Do not read files, access networks, render, upload, or change repositories.');self.c=self.make()
 def make(self):return OfficialCloudCLI(self.root/'cloud.sqlite3',binary=self.binary,workspace=self.root,target=self.target,release=self.release,runner=self.runner)
 def tearDown(self):self.c.close();self.tmp.cleanup()
 def runner(self,argv,**kwargs):
  a=argv[1:];self.calls.append(a)
  if a==['login','status']:return SimpleNamespace(returncode=0,stdout='',stderr='Logged in using ChatGPT')
  if a[:2]==['cloud','exec']:
   if self.loss:raise subprocess.TimeoutExpired('fixture',60)
   return SimpleNamespace(returncode=0,stdout='https://chatgpt.com/codex/tasks/fixture-task',stderr='')
  task=dict(id='fixture-task',url='https://chatgpt.com/codex/tasks/fixture-task',environment_id='cli-env',title='wrong' if self.wrong_title else self.request['title']);data=dict(tasks=[task] if self.visible else [])
  if self.pages and '--cursor' not in a:data=dict(tasks=[],cursor='page-two')
  return SimpleNamespace(returncode=0,stdout=json.dumps(data),stderr='')
 def count(self):return sum(a[:2]==['cloud','exec'] for a in self.calls)
 def test_pinned_official_argv_once_exact_readback(self):
  r=self.c.submit(self.request);self.assertTrue(r['confirmed']);self.assertEqual(r['task_id'],'fixture-task');self.assertFalse(r['create_again'])
  for _ in range(3):self.c.submit(self.request)
  self.assertEqual(self.count(),1);self.assertEqual(next(a for a in self.calls if a[:2]==['cloud','exec'])[2:6],['--env','cli-env','--attempts','1'])
 def test_unobserved_environment_app_id_or_no_release_zero_commands(self):
  for k,v in (('environment_id',None),('namespace','dot_catalog'),('observed_environment_ids',[])):
   old=self.c.target[k];self.c.target[k]=v
   with self.assertRaises(ValueError):self.c.submit(self.request)
   self.c.target[k]=old
  self.c.release['approved']=False
  with self.assertRaises(ValueError):self.c.submit(self.request)
  self.assertFalse(self.calls)
 def test_timeout_restart_never_reexecutes(self):
  self.loss=True
  with self.assertRaises(ValueError):self.c.submit(self.request)
  self.c.close();self.c=self.make();self.loss=False;self.visible=False;r=self.c.submit(self.request);self.assertEqual(r['state'],'uncertain');self.assertFalse(r['create_again']);self.assertEqual(self.count(),1)
 def test_wrong_title_keeps_first_task_never_replaces(self):
  self.wrong_title=True
  for _ in range(2):
   with self.assertRaises(ValueError):self.c.submit(self.request)
  self.assertEqual(self.c.db.execute('SELECT candidate FROM official_cloud').fetchone()[0],'fixture-task');self.assertEqual(self.count(),1)
 def test_followup_keeps_task_blocks_unsupported_cli_path(self):
  self.c.submit(self.request);r=self.c.followup(fingerprint(self.request['scope']),'feedback');self.assertEqual(r['task_id'],'fixture-task');self.assertFalse(r['create_again']);self.assertEqual(r['state'],'blocked')
  with self.assertRaises(ValueError):self.c.submit({**self.request,'revision':2})
  self.assertEqual(self.count(),1)
 def test_documented_cursor_followed(self):
  self.pages=True;self.assertTrue(self.c.submit(self.request)['confirmed']);self.assertTrue(any('--cursor' in a for a in self.calls));self.assertEqual(self.count(),1)
 def test_media_requires_existing_access_proof_before_exec(self):
  with self.assertRaises(ValueError):self.c.submit({**self.request,'input':dict(object_id='private',sha256='b'*64)})
  self.assertEqual(self.count(),0)
 def test_neutral_cannot_upload_or_read_customer(self):
  with self.assertRaises(ValueError):self.c.submit({**self.request,'instruction':'download customer'})
  self.assertEqual(self.count(),0)
 def test_server_auth_failure_blocks_before_submission_intent(self):
  original=self.c.runner
  def run(argv,**kw):
   if argv[1:3]==['cloud','list']:return SimpleNamespace(returncode=1,stdout='',stderr='private error not exported')
   return original(argv,**kw)
  self.c.runner=run
  with self.assertRaises(ValueError):self.c.submit(self.request)
  self.assertEqual(self.count(),0);self.assertEqual(self.c.db.execute('SELECT count(*) FROM official_cloud').fetchone()[0],0)
 def test_nonzero_submit_with_known_task_reconciles_without_second_exec(self):
  original=self.c.runner
  def run(argv,**kw):
   result=original(argv,**kw)
   if argv[1:3]==['cloud','exec']:result.returncode=1
   return result
  self.c.runner=run
  with self.assertRaises(ValueError):self.c.submit(self.request)
  self.assertEqual(self.c.db.execute('SELECT candidate FROM official_cloud').fetchone()[0],'fixture-task')
  self.assertTrue(self.c.submit(self.request)['confirmed']);self.assertEqual(self.count(),1)
 def test_neutral_customer_scope_or_multiline_title_cannot_be_submitted(self):
  for change in ({'scope':{'customer':'not allowed'}},{'title':self.request['title']+'\nread files'}):
   with self.assertRaises(ValueError):self.c.submit({**self.request,**change})
  self.assertEqual(self.count(),0)
 def test_one_trial_cannot_create_second_cloud_scope_or_use_another_release(self):
  self.c.submit(self.request)
  with self.assertRaisesRegex(ValueError,'TRIAL_ALREADY_HAS_ONE'):self.c.submit({**self.request,'scope':{'other':'order'}})
  self.c.release['trial_id']='b'*32
  with self.assertRaisesRegex(ValueError,'ONE_TRIAL'):self.c.submit(self.request)
  self.assertEqual(self.count(),1)
if __name__=='__main__':unittest.main()
