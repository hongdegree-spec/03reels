"""Portable Pixel contract tests; existing HTTP host is not started or modified."""
import unittest
import test_dot_task_hub as fixtures
from pixel_dot import PixelDot

class PixelTests(unittest.TestCase):
 def setUp(self):
  self.fixture=fixtures.HubTests(methodName='runTest');self.fixture.setUp();self.addCleanup(self.fixture.tearDown)
  self.h=self.fixture.h;self.view=PixelDot(self.h);self.h.verifiers['pixel_read']=self.h.verifiers['pixel']
 def test_disconnected_view_reports_no_fake_queue_or_activity(self):
  p=PixelDot();self.assertIsNone(p.snapshot()['counts'])
  with self.assertRaises(ValueError):p.submit({})
 def test_same_logical_task_and_version_visible_without_ingress_loop(self):
  task=self.fixture.accept();self.view.submit(dict(request_id='a'*32,task_id=task,kind='feedback',base_revision=1,text='픽셀 피드백'),'verified')
  for _ in range(3):snapshot=self.view.snapshot('verified')
  self.assertEqual(len(snapshot['tasks']),1);self.assertEqual(snapshot['tasks'][0]['revision'],2)
  self.assertEqual(self.h.db.execute('SELECT count(*) FROM dot_events').fetchone()[0],2)
 def test_exact_receipt_reconciles_ambiguous_submit_without_second_event(self):
  task=self.fixture.accept();body=dict(request_id='a'*32,task_id=task,kind='feedback',base_revision=1,text='같은 접수')
  ack=self.view.submit(body,'verified');self.assertEqual(ack['request_id'],'a'*32)
  for _ in range(3):self.assertTrue(self.view.receipt('a'*32,'verified')['found'])
  self.assertEqual(self.h.db.execute('SELECT count(*) FROM dot_events').fetchone()[0],2)
  self.assertFalse(self.view.receipt('b'*32,'verified')['found'])
 def test_wrong_session_and_missing_csrf_cannot_read_or_control(self):
  with self.assertRaises(ValueError):self.view.snapshot('unverified')
  original=self.h.verifiers['pixel']
  self.h.verifiers['pixel']=lambda c,p:{**original(c,p),'csrf_valid':False}
  with self.assertRaises(ValueError):self.view.submit(dict(request_id='a'*32,channel_id='C0C69UN1N31',text='거부'),'verified')
 def test_arbitrary_command_or_forged_author_fields_are_not_controls(self):
  with self.assertRaises(ValueError):self.view.submit(dict(request_id='a'*32,channel_id='C0C69UN1N31',text='지시',command='shell',principal=self.fixture.cfg['author_id']),'verified')

if __name__=='__main__':unittest.main()
