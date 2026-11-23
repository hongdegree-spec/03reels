"""Single explicit receiver ACK fixtures. No real Slack event or device ACK."""
import sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'device-setup'))
from video_trial_preflight import read_ack

class SDK:
 def __init__(self,m):self.m=m;self.reads=0;self.edited=False
 def verify_connection(self):self.reads+=1;return {k:self.m[k] for k in ('team_id','channel_id','approver_id')}
 def call(self,method,payload):
  self.reads+=1
  message=dict(ts=self.m['root_ts'],user=self.m['approver_id'],text=self.m['expected_text'])
  if self.edited:message['edited']={'ts':'201.1'}
  return dict(ok=True,messages=[message])
class TrialTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name).resolve()
  self.m=dict(approved=True,approval_evidence='fixture explicit PC trial',receiver_device='pc',trial_id='a'*32,cutover='100.0',
    expected_text='PC로 영상 시험 '+'a'*32,team_id='Tfixture',channel_id='Cfixture',approver_id='Ufixture',root_ts='200.000001')
  self.sdk=SDK(self.m)
 def test_mac_does_not_read_or_ack_pc_trial(self):
  with self.assertRaisesRegex(ValueError,'RECEIVER_MISMATCH'):read_ack(self.m,self.sdk,source_sha='b'*40,actual_device='mac',state_root=self.root)
  self.assertEqual(self.sdk.reads,0);self.assertFalse((self.root/'video-trial-ack.sqlite3').exists())
 def test_exact_owner_root_ack_is_durable_once_and_does_not_execute(self):
  first=read_ack(self.m,self.sdk,source_sha='b'*40,actual_device='pc',state_root=self.root,clock=lambda:201)
  second=read_ack(self.m,self.sdk,source_sha='b'*40,actual_device='pc',state_root=self.root,clock=lambda:201)
  self.assertTrue(first['acknowledged']);self.assertTrue(second['duplicate']);self.assertFalse(first['cloud_started']);self.assertFalse(first['download_started'])
 def test_edited_or_old_root_cannot_be_replayed(self):
  self.sdk.edited=True
  with self.assertRaises(ValueError):read_ack(self.m,self.sdk,source_sha='b'*40,actual_device='pc',state_root=self.root,clock=lambda:201)
  self.sdk.edited=False;self.m['cutover']='201.0'
  with self.assertRaises(ValueError):read_ack(self.m,self.sdk,source_sha='b'*40,actual_device='pc',state_root=self.root,clock=lambda:201)

if __name__=='__main__':unittest.main()
