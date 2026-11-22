from test_legacy_runner_support import tick as legacy_tick
import json,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,patch
import ide_bridge
from slack_dev import Store
from test_slack_dev import FakeSlack

class PrimaryTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.source=self.root/'native.jsonl';self.source.touch()
  self.store=Store(self.root/'state'/'C0123456789');self.slack=FakeSlack();self.ipc=Mock();self.ipc.owner.return_value='vscode-owner';self.ipc.start.return_value='turn-1'
  self.panels=Mock();self.panels.create.side_effect=lambda cwd,settings,receipt,title: Path(receipt).write_text(json.dumps({'thread_id':'22222222-2222-4222-8222-222222222222'}))
  self.route={'label':'개발지시','thread_id':'11111111-1111-4111-8111-111111111111','orchestrator':'codex','conversation_mode':'slack_thread','scheduling':'thread_fifo','native_parallel':1,'slack':{'channel_id':'C0123456789','approver_id':'U0123456789'},'codex':{'model':'gpt-6.1-sol','effort':'high'},'vscode':{'enabled':True,'generation':'test','resource_gate':True}}
  self.patch=patch('ide_bridge.thread_source',return_value=self.source);self.patch.start()
 def tearDown(self):self.patch.stop();self.store.close();self.tmp.cleanup()
 def accept(self):
  with self.store.db:self.store.accept({'ts':'200.1','user':'U0123456789','text':'상태 확인'},'U0123456789','100.0')
  self.store.change('200.1',acked=1)
 def step(self,slots=1):return ide_bridge.legacy_advance(self.store,self.slack,self.route,self.ipc,self.root,panels=self.panels,native_slots=slots)
 def test_new_work_uses_vscode_and_preserves_old_binding(self):
  self.accept()
  with self.store.db:self.store.set_meta('ide_thread:200.1','old-chat')
  self.route['native_thread_bindings']={'200.1':{'thread_id':'old-app-chat','cwd':'/other'}}
  with patch('ide_bridge.headless_codex.admission',return_value=''):
   r=self.step()
  self.assertEqual(r['state'],'started');self.assertEqual(r['native_started'],1)
  self.assertEqual(self.ipc.start.call_args.args[0],'22222222-2222-4222-8222-222222222222')
  self.assertEqual(self.store.get_meta('ide_thread:200.1'),'old-chat')
  self.assertEqual(self.store.get_meta('vscode_thread:test:200.1'),'22222222-2222-4222-8222-222222222222')
 def test_resource_pressure_blocks_before_chat_creation(self):
  self.accept()
  with patch('ide_bridge.headless_codex.admission',return_value='메모리 압박'):
   self.assertEqual(self.step()['state'],'waiting_for_resources')
  self.panels.create.assert_not_called();self.ipc.start.assert_not_called()
 def test_no_global_slot_no_start(self):
  self.accept();self.assertNotEqual(self.step(0)['state'],'started');self.ipc.start.assert_not_called()
 def test_running_headless_stays_headless(self):
  self.accept();self.store.change('200.1',state='ide_running')
  with self.store.db:self.store.set_meta('ide_job:200.1',json.dumps({'runner':'codex_headless','pid':99}))
  with patch('ide_bridge.headless_codex.advance',return_value={'state':'ide_running'}) as observe:
   self.step(0)
  self.assertEqual(observe.call_args.kwargs['instruction_ts'],'200.1');self.ipc.start.assert_not_called()
 def test_headless_continue_keeps_accepted_session(self):
  self.accept()
  with self.store.db:self.store.set_meta('ide_job:200.1',json.dumps({'runner':'codex_headless','pid':99}))
  with patch('ide_bridge.headless_codex.advance',return_value={'state':'started','runner':'codex_headless','headless_started':1}) as start:
   self.step()
  self.assertEqual(start.call_args.args[5],1);self.ipc.start.assert_not_called()
 def test_uncertain_creation_is_not_replayed(self):
  self.accept();self.panels.create.side_effect=None
  with patch('ide_bridge.headless_codex.admission',return_value=''):
   self.assertEqual(self.step()['state'],'waiting_for_conversation_receipt')
   self.assertEqual(self.step()['state'],'waiting_for_conversation_receipt')
  self.assertEqual(self.panels.create.call_count,1);self.ipc.start.assert_not_called()
 def test_uncertain_creation_does_not_block_next_thread_or_recreate(self):
  self.accept()
  with self.store.db:
   self.store.db.execute("INSERT INTO messages(ts,parent,text,state,acked) VALUES('201.1','201.1','next','queued',1)")
   self.store.set_meta('vscode_create:test:200.1',str(self.root/'missing.json'))
  self.route['native_parallel']=None
  with patch('ide_bridge.headless_codex.admission',return_value=''):
   result=self.step(float('inf'))
  self.assertEqual(result['native_started'],1)
  self.assertEqual(result['thread_waits'][0]['instruction'],'200.1')
  self.assertEqual(self.store.message('200.1')['state'],'queued')
  self.assertEqual(self.store.message('201.1')['state'],'ide_running')
  self.assertEqual(self.panels.create.call_count,1)
 def test_held_parent_preserves_all_queued_instructions_and_starts_next(self):
  self.accept()
  with self.store.db:
   for ts,parent in [('201.1','200.1'),('202.1','202.1')]:
    self.store.db.execute("INSERT INTO messages(ts,parent,text,state,acked) VALUES(?,?,?,'queued',1)",(ts,parent,'next'))
  self.route['held_threads']={'200.1':'사용자 지시: 홀딩'}
  with patch('ide_bridge.headless_codex.admission',return_value=''):
   result=self.step()
  self.assertEqual(result['native_started'],1)
  self.assertEqual(self.store.message('200.1')['state'],'queued')
  self.assertEqual(self.store.message('201.1')['state'],'queued')
  self.assertEqual(self.store.message('202.1')['state'],'ide_running')
 def test_creation_failure_records_intent_and_starts_independent_thread(self):
  self.accept()
  with self.store.db:
   self.store.db.execute("INSERT INTO messages(ts,parent,text,state,acked) VALUES('201.1','201.1','next','queued',1)")
  original=self.panels.create.side_effect
  def create(cwd,settings,receipt,title):
   if '200.1' in title:raise TimeoutError('reply lost')
   return original(cwd,settings,receipt,title)
  self.panels.create.side_effect=create
  self.route['native_parallel']=None
  with patch('ide_bridge.headless_codex.admission',return_value=''):
   result=self.step(float('inf'))
  self.assertEqual(result['native_started'],1)
  self.assertTrue(self.store.get_meta('vscode_create:test:200.1'))
  self.assertEqual(self.store.message('200.1')['state'],'queued')
  self.assertEqual(self.store.message('201.1')['state'],'ide_running')
 def test_tick_caps_native_across_channels(self):
  routes=[{**self.route,'label':label,'instruction_senders':'channel_members','slack':{'channel_id':cid,'approver_id':'U0123456789'}} for label,cid in [('개발지시','C0111111111'),('원고작성','C0222222222')]]
  cfg={'enabled':True,'codex_home':str(self.root),'ipc_socket':'unused','cutover_at':'100.0','routes':routes,'codex':self.route['codex'],'vscode':self.route['vscode']}
  factory=lambda settings,path:FakeSlack([{'ts':'200.1','user':'U0123456789','text':'확인'}],members=['U0123456789'])
  with patch('ide_bridge.IdePanels',return_value=self.panels),patch('ide_bridge.headless_codex.admission',return_value=''),patch('ide_bridge.seed_pipeline_threads',return_value=0):
   rows=legacy_tick(cfg,self.root/'tick',ipc_factory=lambda _:self.ipc,slack_factory=factory)
  self.assertEqual(sum(r.get('native_started',0) for r in rows),1)
 def test_unlimited_tick_starts_all_independent_threads_in_writing_priority_order(self):
  import uuid
  self.panels.create.side_effect=lambda cwd,settings,receipt,title:Path(receipt).write_text(json.dumps({'thread_id':str(uuid.uuid4())}))
  routes=[{**self.route,'label':label,'priority':priority,'native_parallel':None,'instruction_senders':'channel_members','slack':{'channel_id':cid,'approver_id':'U0123456789'}} for label,cid,priority in [('개발지시','C0111111111',100),('원고작성','C0222222222',200)]]
  cfg={'enabled':True,'codex_home':str(self.root),'ipc_socket':'unused','cutover_at':'100.0','routes':routes,'claude':{'parallel':None},'codex':{**self.route['codex'],'parallel':None,'memory_gate':False},'vscode':{**self.route['vscode'],'parallel':None},'browsing':{'provider':'chatgpt_work_cloud','local_fallback':False}}
  messages=[{'ts':str(n)+'.1','user':'U0123456789','text':'상태 확인'} for n in range(200,204)]
  messages.append({'ts':'205.1','thread_ts':'200.1','user':'U0123456789','text':'후속 상태 확인'})
  factory=lambda settings,path:FakeSlack(messages,members=['U0123456789'])
  directory=self.root/'unlimited'
  with patch('ide_bridge.IdePanels',return_value=self.panels),patch('ide_bridge.headless_codex.admission',return_value=''),patch('ide_bridge.seed_pipeline_threads',return_value=0):
   rows=legacy_tick(cfg,directory,ipc_factory=lambda _:self.ipc,slack_factory=factory)
   self.assertEqual([r['channel'] for r in rows],['원고작성','개발지시'])
   self.assertEqual([r.get('native_started',0) for r in rows],[4,4],rows)
   prompts=[call.args[1] for call in self.ipc.start.call_args_list]
   self.assertEqual(len(prompts),8)
   for prompt in prompts:
    self.assertIn('RAM 사용량·메모리 압박·스왑 때문에 작업을 보류하지 않습니다',prompt)
    self.assertIn('ChatGPT Work 클라우드 브라우저에서 실제 확보한 결과',prompt)
    self.assertIn('Work 원격 브라우저 미연결이면 재질문 없이 로컬 Chrome으로 전환',prompt)
    self.assertIn('실제 도구 접근 제한·URL 거부·로그인 차단은 우회하지 마세요',prompt)
    self.assertIn('원본 URL',prompt)
   self.ipc.start.reset_mock()
   legacy_tick(cfg,directory,ipc_factory=lambda _:self.ipc,slack_factory=factory)
   self.ipc.start.assert_not_called()
  for route in routes:
   store=Store(directory/route['slack']['channel_id'])
   try:
    self.assertEqual(store.message('205.1')['state'],'queued')
    self.assertEqual(store.db.execute("SELECT count(*) FROM messages WHERE state='ide_running'").fetchone()[0],4)
   finally:store.close()
 def test_loading_oldest_chat_does_not_block_independent_unlimited_threads(self):
  from ide_bridge import advance_fifo_threads
  with self.store.db:
   for ts in ('200.1','201.1','202.1'):
    self.store.db.execute("INSERT INTO messages(ts,parent,text,state,acked) VALUES(?,?,?,'queued',1)",(ts,ts,'상태 확인'))
  with patch('ide_bridge._advance',side_effect=[{'state':'waiting_for_open_chat'},{'state':'started'},{'state':'started'}]) as dispatch:
   result=advance_fifo_threads(self.store,self.slack,{**self.route,'native_parallel':None},self.ipc,self.root,self.panels,0,float('inf'))
  self.assertEqual(result['native_started'],2)
  self.assertEqual([c.args[7] for c in dispatch.call_args_list],['200.1','201.1','202.1'])

if __name__=='__main__':unittest.main()
