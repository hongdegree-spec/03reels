import unittest
from unittest.mock import patch
import desktop_app_control as app
class AppTests(unittest.TestCase):
 def test_preexisting_app_never_quit(self):
  state={}
  with patch.object(app,'app_pid',return_value=123),patch.object(app,'normal_quit') as quit:
   self.assertFalse(app.acquire(state,'job')['owned']);self.assertEqual(app.release(state,'job')['state'],'preserved');quit.assert_not_called()
 def test_owned_idle_app_normal_quit(self):
  state={}
  with patch.object(app,'app_pid',side_effect=[None,123,123,None]),patch.object(app,'snapshot',return_value={}),patch.object(app,'launch',return_value=123),patch.object(app,'normal_quit') as quit:
   self.assertTrue(app.acquire(state,'job')['owned']);self.assertEqual(app.release(state,'job')['state'],'closed');quit.assert_called_once()
 def test_busy_thread_blocks(self):
  state={'owned':True,'pid':123,'before':{},'leases':{'job':{}}}
  with patch.object(app,'app_pid',return_value=123),patch.object(app,'snapshot',return_value={'new':{'path':'x'}}),patch.object(app,'terminal',return_value=False),patch.object(app,'normal_quit') as quit:
   self.assertEqual(app.release(state,'job')['state'],'blocked');quit.assert_not_called()
 def test_other_lease_and_unknown_ownership_block(self):
  self.assertEqual(app.release({},'unknown')['state'],'blocked')
  self.assertEqual(app.release({'leases':{'a':{},'b':{}}},'a')['state'],'blocked')
 def test_pid_changed_never_quit(self):
  state={'owned':True,'pid':1,'leases':{'job':{}}}
  with patch.object(app,'app_pid',return_value=2),patch.object(app,'normal_quit') as quit:
   self.assertEqual(app.release(state,'job')['state'],'preserved');quit.assert_not_called()
 def test_completed_lease_does_not_deadlock_other_owner(self):
  state={'owned':False,'pid':123,'leases':{'a':{},'b':{}}}
  self.assertEqual(app.release(state,'a')['state'],'blocked')
  self.assertEqual(app.release(state,'b')['state'],'preserved')
 def test_partial_and_active_rollouts_block_quit(self):
  import tempfile,json
  from pathlib import Path
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'events.jsonl'
   p.write_text(json.dumps({'type':'event_msg','payload':{'type':'task_complete'}})+'\n')
   self.assertTrue(app.terminal(p))
   with p.open('a') as f:f.write(json.dumps({'type':'event_msg','payload':{'type':'task_started'}})+'\n')
   self.assertFalse(app.terminal(p))
   p.write_text('{"type":')
   self.assertFalse(app.terminal(p))
 def test_host_cleanup_is_scoped_and_failure_is_nonfatal(self):
  import tempfile,json,subprocess
  from pathlib import Path
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'control.json'
   with patch.object(app,'STATE',p),patch.object(app.subprocess,'run') as run:
    self.assertEqual(app.finish_instruction('200.1')['state'],'unused');run.assert_not_called()
    p.write_text(json.dumps({'leases':{'slack_200_1':{}}}))
    run.return_value=subprocess.CompletedProcess([],75,stdout=json.dumps({'state':'blocked'}))
    self.assertEqual(app.finish_instruction('200.1')['state'],'blocked')
    self.assertIn('slack_200_1',run.call_args.args[0])
    run.side_effect=subprocess.TimeoutExpired('cleanup',15)
    self.assertEqual(app.finish_instruction('200.1')['state'],'blocked')
 def test_invalid_task_no_launch(self):
  with patch.object(app,'launch') as launch:
   with self.assertRaises(ValueError):app.acquire({},'../../bad')
   launch.assert_not_called()
if __name__=='__main__':unittest.main()
