"""Portable pin/offline policy fixtures, no GitHub/network/credentials."""
from pathlib import Path
from types import SimpleNamespace
import tempfile,unittest
import github_runtime as runtime

SHA='a'*40;NEW='b'*40;REF='refs/heads/codex/integration'
class PinTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name).resolve();self.calls=[];self.origin=runtime.REMOTE;self.head=SHA;self.remote=SHA;self.dirty=False;self.offline=False
 def tearDown(self):self.tmp.cleanup()
 def fake_run(self,argv,**kw):
  self.calls.append(argv);args=argv[3:]
  if args==['remote','get-url','origin']:out=self.origin
  elif args==['rev-parse','HEAD']:out=self.head
  elif args==['status','--porcelain']:out=' M source.py' if self.dirty else ''
  elif args[:1]==['ls-remote']:
   if self.offline:return SimpleNamespace(returncode=1,stdout='',stderr='private auth detail must never escape')
   out=self.remote+'\t'+REF
  elif args[:1]==['merge-base']:out=''
  else:raise AssertionError(args)
  return SimpleNamespace(returncode=0,stdout=out,stderr='')
 def inspect(self,**kw):return runtime.inspect(self.root,REF,SHA,runner=self.fake_run,integrity=lambda p:dict(verified=True,manifest_sha256='c'*64),**kw)
 def test_same_official_ref_and_sha_can_start_only_after_online_proof(self):
  r=self.inspect();self.assertTrue(r['new_work_allowed']);self.assertEqual(r['source_revision'],SHA);self.assertEqual(r['remote_head'],SHA)
 def test_offline_cache_allows_observation_never_new_work(self):
  r=self.inspect(online=False);self.assertFalse(r['new_work_allowed']);self.assertEqual(r['mode'],'offline_observe_only');self.assertFalse(any('ls-remote' in x for x in self.calls))
 def test_network_failure_is_typed_offline_no_fallback_execution(self):
  self.offline=True;r=self.inspect();self.assertFalse(r['new_work_allowed']);self.assertNotIn('private',str(r))
  with self.assertRaises(ValueError):runtime.smoke(self.root,r)
 def test_new_remote_head_requires_reviewed_common_pin(self):
  self.remote=NEW
  with self.assertRaisesRegex(ValueError,'REMOTE_REF_MOVED'):self.inspect()
 def test_explicit_rollback_proves_old_pin_is_on_canonical_remote_history(self):
  self.remote=NEW;r=self.inspect(rollback=True);self.assertTrue(r['new_work_allowed']);self.assertEqual(r['source_revision'],SHA);self.assertTrue(any('merge-base' in c for c in self.calls))
 def test_dirty_wrong_sha_or_unofficial_source_is_rejected(self):
  for field,value in (('dirty',True),('head',NEW),('origin','/local/unofficial-copy')):
   old=getattr(self,field);setattr(self,field,value)
   with self.assertRaises(ValueError):self.inspect()
   setattr(self,field,old)
 def test_ref_flags_and_shell_text_are_not_source_instructions(self):
  for ref in ('main','--upload-pack=bad','refs/heads/a;echo bad','refs/heads/../../private'):
   with self.assertRaises(ValueError):runtime.validate(ref,SHA)
 def test_manifest_integrity_failure_cannot_be_bypassed_by_matching_sha(self):
  with self.assertRaises(ValueError):runtime.inspect(self.root,REF,SHA,runner=self.fake_run,integrity=lambda p:dict(verified=False))
 def test_windows_autocrlf_keeps_identical_markdown_json_python_bytes(self):
  import subprocess
  from verify_source import ATTRIBUTES
  seed=self.root/'seed';seed.mkdir();(seed/'.gitattributes').write_text(ATTRIBUTES,encoding='utf-8',newline='\n')
  data='한글 source\n같은 SHA/같은 bytes\n'.encode('utf-8')
  for name in ('guide.md','profile.json','worker.py'):(seed/name).write_bytes(data)
  def git(*args):
   r=subprocess.run(['git',*args],capture_output=True,text=True,timeout=15)
   self.assertEqual(r.returncode,0,r.stderr)
  git('init',str(seed));git('-C',str(seed),'add','.')
  git('-C',str(seed),'-c','user.name=source-fixture','-c','user.email=fixture@example.invalid','commit','-m','neutral source fixture')
  copied=self.root/'windows-checkout';git('clone','--no-hardlinks','--config','core.autocrlf=true',str(seed),str(copied))
  for name in ('guide.md','profile.json','worker.py'):self.assertEqual((copied/name).read_bytes(),data)
if __name__=='__main__':unittest.main()
