import json,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from cloud_cli_preflight import probe
class ProbeTests(unittest.TestCase):
 def test_readonly_commands_no_task_body_or_creation_no_env_assumption(self):
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp)/'codex';p.touch();calls=[]
   def run(argv,**kw):
    calls.append(argv[1:]);command=argv[1:]
    out=('codex-cli 0.1' if command==['--version'] else 'Logged in using ChatGPT' if command==['login','status'] else json.dumps(dict(tasks=[dict(environment_id='existing-env',title='PRIVATE-TITLE',summary='PRIVATE-SUMMARY')])) if command[1:2]==['list'] else '  exec  Submit\n  status  Status\n  list  List\n')
    return SimpleNamespace(returncode=0,stdout=out,stderr='')
   r=probe(p,runner=run,clock=lambda:1000)
   self.assertEqual(calls,[['--version'],['login','status'],['cloud','list','--json','--limit','1'],['cloud','--help']]);self.assertNotIn('PRIVATE',json.dumps(r));self.assertIsNone(r['approved_environment_id']);self.assertEqual(r['create_count'],0);self.assertEqual(r['task_observed_environment_ids'],['existing-env'])
 def test_errors_never_dump_credentials_or_guess_environment(self):
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp)/'codex';p.touch()
   r=probe(p,runner=lambda *a,**k:SimpleNamespace(returncode=1,stdout='credential-like-private-body',stderr='secret'),clock=lambda:1000)
   self.assertFalse(r['login_verified']);self.assertNotIn('secret',json.dumps(r));self.assertIsNone(r['approved_environment_id'])
if __name__=='__main__':unittest.main()
