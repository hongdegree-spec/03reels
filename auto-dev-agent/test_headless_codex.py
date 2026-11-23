import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import headless_codex as worker
import claude_consult
import ide_bridge
from slack_dev import Store
from test_slack_dev import FakeSlack

FAKE='''#!/usr/bin/env python3
import json,re,sys
from pathlib import Path
prompt=sys.stdin.read()
print(json.dumps({'type':'thread.started','thread_id':'fake-session'}),flush=True)
m=re.search(r'"result_file": "([^"]+)"',prompt)
if m: Path(m[1]).write_text(json.dumps({'state':'done','summary':'검증 완료','verification':'fake 실행','question':''}))
'''

class HeadlessTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
  self.exe=self.root/'codex';self.exe.write_text(FAKE);self.exe.chmod(0o755)
  self.store=Store(self.root/'state'/'C0123456789');self.slack=FakeSlack()
  self.route={'label':'개발지시','thread_id':'11111111-1111-4111-8111-111111111111','orchestrator':'codex_headless','conversation_mode':'slack_thread','scheduling':'thread_fifo','slack':{'channel_id':'C0123456789','approver_id':'U0123456789'},'codex':{'codex_path':str(self.exe),'resource_gate':False}}
 def tearDown(self):
  for p in list(worker.PROCESSES.values()):
   if p.poll() is None:p.terminate()
   p.wait()
  worker.PROCESSES.clear();self.store.close();self.tmp.cleanup()
 def accept(self,ts='200.1',parent=None,text='읽기 검증'):
  with self.store.db:self.store.accept({'ts':ts,'user':'U0123456789','text':text,**({'thread_ts':parent} if parent else {})},'U0123456789','100.0')
  self.store.change(ts,acked=1)
 def step(self,slots=1):return ide_bridge.advance(self.store,self.slack,self.route,None,self.root,headless_slots=slots)
 def manifest(self,ts='200.1'):return json.loads(self.store.get_meta('ide_job:'+ts))
 def finish(self):
  m=self.manifest()
  worker.PROCESSES[m['pid']].wait(timeout=5)
  return self.step(0)
 def test_start_report_without_vscode_and_resume_same_thread(self):
  self.accept();self.assertEqual(self.step()['state'],'started')
  self.assertEqual(self.finish()['state'],'reported')
  self.assertEqual(self.store.get_meta('headless_codex_session:200.1'),'fake-session')
  self.accept('201.1','200.1');self.assertEqual(self.step()['state'],'started')
  self.assertEqual(self.manifest('201.1')['session_id'],'fake-session')
  self.assertNotIn('resume',worker.command(self.route['codex'],'',Path('/tmp/out')))
  self.assertIn('fake-session',worker.command(self.route['codex'],'fake-session',Path('/tmp/out')))
 def test_global_slots_and_same_thread_serialization(self):
  self.accept();self.assertEqual(self.step(0)['state'],'idle')
  self.step();self.accept('201.1','200.1')
  with patch.object(worker,'alive',return_value=True):self.assertNotEqual(self.step()['state'],'started')
 def test_new_jobs_record_metrics_without_changing_result_or_session(self):
  self.exe.write_text(FAKE+"\nprint(json.dumps({'type':'turn.completed','usage':{'input_tokens':100,'cached_input_tokens':40,'output_tokens':20}}),flush=True)\n")
  with patch.object(worker.execution_metrics,'process_rss',return_value={'state':'observed','rss_kib':200}):
   self.accept();self.assertEqual(self.step()['state'],'started')
  manifest=self.manifest()
  self.assertEqual(self.finish()['state'],'reported')
  metrics=json.loads((Path(manifest['job_dir'])/'execution-metrics.json').read_text())
  self.assertEqual(metrics['usage']['tokens']['input_tokens'],100)
  self.assertEqual(metrics['rss_sampled_peak_kib'],200)
  self.assertEqual(self.store.get_meta('headless_codex_session:200.1'),'fake-session')
  self.assertEqual(worker.result(manifest)['state'],'done')
 def test_metrics_permission_failure_never_replays_or_blocks_job(self):
  with patch.object(worker.execution_metrics,'process_rss',side_effect=PermissionError()):
   self.accept();self.assertEqual(self.step()['state'],'started')
  self.assertEqual(self.finish()['state'],'reported')
  self.assertEqual(self.store.db.execute('SELECT count(*) FROM messages').fetchone()[0],1)
 def test_real_dispatch_prompt_includes_workflows_for_both_channels(self):
  self.route['label']='원고작성';self.accept();self.step()
  prompt=(Path(self.manifest()['job_dir'])/'prompt.md').read_text()
  self.assertIn('reel_writer.py prepare',prompt)
  self.assertIn('SENTENCE_GUIDE.md',prompt)
  self.assertIn('sha256=',prompt)
  self.finish()
  self.route['label']='영상편집';self.accept('202.1');self.step()
  prompt=(Path(self.manifest('202.1')['job_dir'])/'prompt.md').read_text()
  self.assertIn('guide_check.py',prompt)
  self.assertIn('node 영상편집기능/editor/cli.mjs apply',prompt)
  self.assertIn('.runs/orders/202.1/',prompt)
 def test_missing_workflow_blocks_before_spawn_and_preserves_queue(self):
  self.route['label']='원고작성';self.accept()
  original=ide_bridge.workflow_context.read_required
  def read(root,path):
   if path=='reel-writer/HOOK_GUIDE.md':raise ValueError('필수 지침 누락: '+path)
   return original(root,path)
  with patch.object(ide_bridge.workflow_context,'read_required',side_effect=read),patch.object(worker,'start') as start:
   with self.assertRaisesRegex(ValueError,'HOOK_GUIDE.md'):self.step()
   start.assert_not_called()
  self.assertEqual(self.store.message('200.1')['state'],'queued')
  self.assertIsNone(self.store.get_meta('ide_job:200.1'))
 def test_cross_channel_followup_uses_only_same_thread_context(self):
  self.accept(text='원고작성 검증 경로 수정')
  self.store.change('200.1',state='reported')
  self.accept('201.1','200.1')
  self.accept('202.1',text='영상편집 촬영본 다른스레드비공개')
  self.store.change('202.1',state='reported')
  row=dict(self.store.message('201.1'))
  prompt=ide_bridge.instruction_prompt(self.store,self.route,row,self.root/'out.json')
  self.assertIn('reel_writer.py prepare',prompt)
  self.assertNotIn('다른스레드비공개',prompt)
  self.assertNotIn('node 영상편집기능/editor/cli.mjs apply',prompt)
 def test_pressure_blocks_new_work(self):
  self.accept()
  with patch.object(worker,'admission',return_value='메모리 압박'):
   self.assertEqual(self.step()['state'],'waiting_for_resources')
  self.assertIsNone(self.store.get_meta('ide_job:200.1'))
 def test_uncertain_spawn_never_replayed(self):
  self.accept()
  with patch.object(worker,'start',side_effect=OSError('failed')):
   with self.assertRaises(OSError):self.step()
  with patch.object(worker,'start') as start:
   self.step();start.assert_not_called()
  self.assertEqual(self.store.db.execute('SELECT state FROM messages').fetchone()[0],'ide_result_missing')
 def test_invalid_result_blocks_and_preserves_original_thread(self):
  self.accept();self.step();m=self.manifest();worker.PROCESSES[m['pid']].wait(timeout=5)
  Path(m['result_file']).write_text('{}');self.step(0)
  self.assertEqual(self.store.db.execute('SELECT state FROM messages').fetchone()[0],'ide_result_missing')
 def test_continue_limit(self):
  self.accept();self.step();m=self.manifest();worker.PROCESSES[m['pid']].wait(timeout=5)
  Path(m['result_file']).write_text(json.dumps(dict(state='continue',summary='진행',verification='검사',question='')))
  m['continuations']=5
  with self.store.db:self.store.set_meta('ide_job:200.1',json.dumps(m))
  self.step(0);self.assertEqual(self.store.db.execute('SELECT state FROM messages').fetchone()[0],'ide_stalled')
 def test_native_running_job_retained(self):
  self.accept();self.store.change('200.1',state='ide_running')
  with self.store.db:self.store.set_meta('ide_job:200.1',json.dumps({'thread_id':self.route['thread_id']}))
  with patch.object(ide_bridge,'_advance',return_value={'state':'ide_running'}) as advance:
   self.step(0);advance.assert_called_once()
 def test_claude_readonly_and_timeout(self):
  with patch.object(claude_consult.claude_runner,'claude_path',return_value='/fake/claude'):
   cmd=claude_consult.command({});self.assertEqual(cmd[cmd.index('--tools')+1],'Read,Grep,Glob')
  with patch.object(claude_consult.claude_runner,'claude_path',return_value='/fake/claude'),patch.object(claude_consult.subprocess,'Popen') as popen:
   popen.return_value.communicate.return_value=('not json','')
   self.assertFalse(claude_consult.consult('review',{})['ok'])
 def test_stop_and_timeout_preserve_saved_files(self):
  self.accept();self.step();m=self.manifest();m['started_at']=0
  with self.store.db:self.store.set_meta('ide_job:200.1',json.dumps(m))
  with patch.object(worker,'alive',return_value=True),patch.object(worker,'stop') as stop:
   self.step(0);stop.assert_called_once()
  self.assertEqual(self.store.message('200.1')['state'],'cancelled')
 def test_tick_global_limit_without_ipc(self):
  routes=[{**self.route,'label':label,'instruction_senders':'channel_members','slack':{'channel_id':channel,'approver_id':'U0123456789'}} for label,channel in [('개발지시','C0111111111'),('스케줄관리','C0222222222')]]
  cfg={'enabled':True,'codex_home':str(self.root),'ipc_socket':'unused','cutover_at':'100.0','routes':routes,'codex':{**self.route['codex'],'parallel':1}}
  factory=lambda settings,path: FakeSlack([{'ts':'200.1','user':'U0123456789','text':'지시'}],members=['U0123456789'])
  with patch.object(ide_bridge,'seed_pipeline_threads',return_value=0):
   rows=ide_bridge.tick(cfg,self.root/'tick',ipc_factory=lambda _:None,slack_factory=factory)
  self.assertEqual(sum(r.get('headless_started',0) for r in rows),1)
 def test_priority_wins_over_configuration_order_and_paused_route_never_polls(self):
  routes=[{**self.route,'label':label,'priority':priority,'paused':paused,'instruction_senders':'channel_members','slack':{'channel_id':channel,'approver_id':'U0123456789'}} for label,channel,priority,paused in [('영업채널','C0111111111',0,True),('스케줄관리','C0222222222',0,False),('원고작성','C0333333333',100,False),('개발지시','C0444444444',100,False)]]
  cfg={'enabled':True,'codex_home':str(self.root),'ipc_socket':'unused','cutover_at':'100.0','routes':routes,'codex':{**self.route['codex'],'parallel':1}}
  factory=lambda settings,path: FakeSlack([{'ts':'200.1','user':'U0123456789','text':'지시'}],members=['U0123456789'])
  with patch.object(ide_bridge,'seed_pipeline_threads',return_value=0):
   rows=ide_bridge.tick(cfg,self.root/'priority',ipc_factory=lambda _:None,slack_factory=factory)
  self.assertEqual(rows[0]['channel'],'원고작성')
  self.assertEqual(rows[0]['headless_started'],1)
  self.assertEqual(sum(r.get('headless_started',0) for r in rows),1)
  sales=next(r for r in rows if r['channel']=='영업채널')
  self.assertEqual(sales['state'],'paused')
  store=Store(self.root/'priority'/'C0111111111')
  self.assertEqual(store.db.execute('SELECT count(*) FROM messages').fetchone()[0],0);store.close()
 def test_pause_stops_owned_job_and_preserves_queue_and_session(self):
  self.accept();self.step();self.accept('201.1','200.1')
  manifest=self.manifest()
  with patch.object(worker,'alive',side_effect=[True,False]),patch.object(worker,'stop') as stop,patch.object(worker,'session',return_value='saved-session'):
   self.assertEqual(worker.pause(self.store,'사용자 중단')['state'],'pausing')
   self.assertEqual(worker.pause(self.store,'사용자 중단')['state'],'paused')
   self.assertEqual(stop.call_count,2)
  self.assertEqual(self.store.message('200.1')['state'],'cancelled')
  self.assertEqual(self.store.message('201.1')['state'],'queued')
  self.assertEqual(self.store.get_meta('headless_codex_session:200.1'),'saved-session')
  self.assertTrue(Path(manifest['job_dir']).exists())
 def test_admission_failure_closed(self):
  with patch.object(worker.subprocess,'check_output',return_value='4'):
   self.assertIn('메모리',worker.admission({}))
  with patch.object(worker.subprocess,'check_output',side_effect=OSError()):
   self.assertIn('검사 실패',worker.admission({}))
 def test_memory_disabled_skips_pressure_probe_but_keeps_disk_and_cpu_checks(self):
  from types import SimpleNamespace
  with patch.object(worker.subprocess,'check_output',side_effect=OSError('pressure unavailable')) as pressure,patch('shutil.disk_usage',return_value=SimpleNamespace(free=30*1024**3)) as disk,patch.object(worker.os,'getloadavg',return_value=(0,0,0)) as load:
   self.assertEqual(worker.admission({'memory_gate':False}),'')
   pressure.assert_not_called();disk.assert_called_once();load.assert_called_once()
   disk.return_value=SimpleNamespace(free=10*1024**3)
   self.assertIn('디스크',worker.admission({'memory_gate':False}))
   disk.return_value=SimpleNamespace(free=30*1024**3);load.return_value=(10000,0,0)
   self.assertIn('CPU',worker.admission({'memory_gate':False}))
 def test_unlimited_headless_continuations_start_other_threads_without_legacy_wait(self):
  self.route['codex']['parallel']=None;self.route['legacy_running']=2
  for n in range(200,204):self.accept(str(n)+'.1')
  with patch.object(worker,'alive',return_value=True):
   self.assertEqual(self.step(float('inf'))['headless_started'],4)
  for n in range(200,204):
   prompt=(Path(self.manifest(str(n)+'.1')['job_dir'])/'prompt.md').read_text()
   self.assertNotIn('새로운 무거운 로컬 작업은 기존 실행의 종료',prompt)
 def test_claude_timeout_kills_only_owned_group(self):
  import subprocess
  with patch.object(claude_consult.claude_runner,'claude_path',return_value='/fake/claude'),patch.object(claude_consult.subprocess,'Popen') as popen,patch.object(claude_consult.os,'killpg') as kill:
   popen.return_value.pid=12345
   popen.return_value.communicate.side_effect=[subprocess.TimeoutExpired('claude',1),('','')]
   self.assertFalse(claude_consult.consult('review',{},1)['ok'])
   kill.assert_called_once_with(12345,claude_consult.signal.SIGTERM)
 def test_session_isolation(self):
  self.accept();self.step();self.finish();self.accept('202.1')
  self.step();self.assertEqual(self.manifest('202.1')['session_id'],'')

if __name__=='__main__':unittest.main()
