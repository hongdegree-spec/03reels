"""Noncustomer fixtures: no network, UI, model, customer files or real devices."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
import channel_ownership
import device_dispatch as d
import device_ingress
import device_route
import ide_bridge
from slack_dev import Store, poll, work
from test_slack_dev import FakeSlack, OWNER, message
COMMIT='a'*40
RESULT=dict(state='done',summary='비고객 개발 fixture 결과',verification='모의 검사',question='')


def registry():
    return {dev:dict(identity='approved-'+dev,capabilities=['writing','development','video_download'],accounts=['test-account'],files=['test-file']) for dev in ('mac','pc')}


def heartbeat(**changes):
    v=dict(source_revision=COMMIT,sequence=1,collected_at=1000,ready=True,capabilities=['writing','development','video_download'],accounts=['test-account'],files=['test-file'],screen_state='free',active_jobs=0,active_weight=0,screen_active=0,background_active=0,background_weight=0,queued_weight=0,load_ratio=.1,ram_ratio=.5,disk_free_gib=100)
    return {**v,**changes}


def job(n=1,**kw):
    v=dict(origin='slack',channel_id='CDEV',parent=str(n)+'.1',instruction_id=str(n)+'.1',revision=0,text='비고객 개발 테스트',sender_id=OWNER,destination={'kind':'slack','channel_id':'CDEV','parent':kw.get('parent',str(n)+'.1')},capabilities=['development'],accounts=['test-account'],files=['test-file'],screen=False,weight=1,stage='task',priority=100)
    return {**v,**kw}


class Adapter:
    def __init__(self):
        self.submits=[];self.lookups=[];self.deliveries=[];self.delivery_lookups=[];self.responses={};self.output={};self.lost=False;self.delivery_lost=False
    def heartbeat(self,device): return None
    def submit(self,device,operation,token,payload):
        self.submits.append((device,operation,token,payload))
        self.responses[operation]=dict(identity='approved-'+device,operation=operation,acknowledged=True,result=RESULT)
        if self.lost: raise TimeoutError('fixture response loss')
        return self.responses[operation]
    def lookup(self,device,operation):
        self.lookups.append((device,operation));return self.responses.get(operation)
    def deliver(self,jid,destination,result):
        self.deliveries.append((jid,destination,result));self.output[jid]=dict(id=jid,destination=destination,delivered=True)
        if self.delivery_lost: raise TimeoutError('fixture response loss')
        return self.output[jid]
    def lookup_delivery(self,jid,destination):
        self.delivery_lookups.append(jid);return self.output.get(jid)
    def stop(self,device,operation,target): return dict(identity='approved-'+device,operation=operation,stopped=True)
    def lookup_stop(self,device,operation): return None


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name);self.now=1000
        self.q=d.Ledger(self.path,COMMIT,registry(),clock=lambda:self.now)
        for dev in registry(): self.q.heartbeat(dev,'approved-'+dev,heartbeat())
    def tearDown(self): self.tmp.cleanup()
    def add(self,n=1,**kw): return self.q.accept(job(n,**kw))['id']
    def right(self,jid):
        r=self.q.status(jid);return r['device'],'approved-'+r['device'],jid,r['token']
    def test_task_independent_ties_balance_batch_and_separate_slots(self):
        ids=[self.add(n,capabilities=['writing' if n%2 else 'development']) for n in range(1,5)]
        self.q.reserve();self.assertEqual([self.q.status(i)['device'] for i in ids],['mac','pc','mac','pc'])
        screen=[self.add(n,screen=True) for n in (5,6,7)];self.q.reserve()
        self.assertEqual([self.q.status(i)['state'] for i in screen],['assigned','assigned','queued'])
    def test_inventory_requirements_and_identity_permissions(self):
        for n,key in enumerate(('capabilities','accounts','files'),1):
            jid=self.add(n,**{key:['unapproved']});dec=next(x for x in self.q.reserve() if x['id']==jid)
            self.assertIn('missing_'+key,dec['reasons']['mac'])
        with self.assertRaises(ValueError): self.q.heartbeat('pc','user-claimed',heartbeat())
        w=self.q.heartbeat('pc','approved-pc',heartbeat(sequence=2,accounts=['admin']))
        self.assertEqual(w['accounts'],[])
    def test_stale_delayed_heartbeat_and_explicit_never_fallback(self):
        self.now+=61
        with self.assertRaises(ValueError): self.q.heartbeat('pc','approved-pc',heartbeat())
        self.q.heartbeat('mac','approved-mac',heartbeat(sequence=2,collected_at=self.now))
        jid=self.add(text='PC로 개발해');dec=self.q.reserve()[0]
        self.assertEqual(dec['reason'],'required_device_unavailable');self.assertEqual(self.q.status(jid)['state'],'queued')
    def test_screen_busy_locked_user_unknown_and_background_still_runs(self):
        for seq,state in enumerate(('busy','locked','user','unknown'),2):
            self.q.heartbeat('pc','approved-pc',heartbeat(sequence=seq,screen_state=state))
            jid=self.add(seq,text='PC로 화면 테스트',screen=True)
            dec=next(x for x in self.q.reserve() if x['id']==jid)
            self.assertIn('screen_busy_locked_user_or_unknown',dec['reasons']['pc'])
        jid=self.add(9,text='PC로 background');self.q.reserve();self.assertEqual(self.q.status(jid)['state'],'assigned')
    def test_per_device_slots_and_weight(self):
        self.q.heartbeat('pc','approved-pc',heartbeat(sequence=2,background_slots=1,background_weight_limit=2))
        heavy=self.add(1,text='PC로',weight=4);light=self.add(2,text='PC로');extra=self.add(3,text='PC로')
        self.q.reserve();self.assertEqual([self.q.status(j)['state'] for j in (heavy,light,extra)],['queued','assigned','queued'])
    def test_load_disk_gates_weighted_backlog_ram_soft(self):
        self.q.heartbeat('mac','approved-mac',heartbeat(sequence=2,queued_weight=3))
        jid=self.add();self.q.reserve();self.assertEqual(self.q.status(jid)['device'],'pc')
        for seq,changes in enumerate(({'load_ratio':.96},{'disk_free_gib':19}),3):
            self.q.heartbeat('mac','approved-mac',heartbeat(sequence=seq,**changes))
            jid=self.add(seq,text='맥북으로');self.q.reserve();self.assertEqual(self.q.status(jid)['state'],'queued')
        self.q.heartbeat('mac','approved-mac',heartbeat(sequence=5,ram_ratio=1))
        self.q.reserve();self.assertTrue(any(r['device']=='mac' for r in self.q.pending()))
    def test_disconnect_and_late_ack_never_reassign(self):
        jid=self.add();self.q.reserve();right=self.right(jid);self.now+=100
        self.q.heartbeat('pc','approved-pc',heartbeat(sequence=2,collected_at=self.now));self.q.reserve()
        self.assertEqual(self.right(jid),right);self.q.acknowledge(*right)
        self.assertEqual(self.q.status(jid)['state'],'running')
    def test_followup_context_owner_and_conflicting_explicit(self):
        jid=self.add(text='PC로');self.q.reserve();self.q.acknowledge(*self.right(jid));self.q.finish(*self.right(jid),RESULT)
        follow=self.add(2,parent='1.1',text='맥북으로');dec=self.q.reserve()[0]
        self.assertEqual(dec['reason'],'explicit_device_context_handoff_required')
        other=self.add(3,parent='1.1');self.q.reserve();self.assertEqual(self.q.status(other)['state'],'queued')
        with self.q.db() as db: db.execute("UPDATE jobs SET state='cancelled' WHERE id=?",(follow,))
        self.q.reserve();self.assertEqual(self.q.status(other)['device'],'pc')
    def test_fifo_independent_queues_and_aging(self):
        first=self.add(accounts=['missing']);follow=self.add(2,parent='1.1');other=self.add(3)
        self.q.reserve();self.assertEqual(self.q.status(first)['state'],'queued');self.assertEqual(self.q.status(follow)['state'],'queued');self.assertEqual(self.q.status(other)['state'],'assigned')
        old=self.add(4,priority=0);self.now+=6030
        for dev in registry(): self.q.heartbeat(dev,'approved-'+dev,heartbeat(sequence=2,collected_at=self.now))
        self.add(5,priority=200)
        decisions=self.q.reserve();self.assertLess([x['id'] for x in decisions].index(old),[x['id'] for x in decisions].index(self.add(5,priority=200)))
    def test_hold_and_cloud_only_stages(self):
        jid=self.add();thread=self.q.status(jid)['thread'];self.q.reserve(paused_threads={thread})
        self.assertEqual(self.q.status(jid)['state'],'queued')
        for n,stage in enumerate(('render','asr','assemble'),2): self.add(n,stage=stage)
        dec=self.q.reserve(paused_threads={thread});self.assertTrue(all(x['reason']=='cloud_only_stage' for x in dec if x['id']!=jid))
    def test_duplicates_payload_revision_and_destination(self):
        jid=self.add();self.assertEqual(self.add(),jid)
        with self.assertRaises(ValueError): self.add(text='changed')
        with self.assertRaises(ValueError): self.add(destination={'kind':'slack','channel_id':'OTHER','parent':'1.1'})
        self.assertNotEqual(self.add(revision=1),jid)
    def test_concurrent_reservations_atomically_enforce_screen_slots(self):
        ids=[self.add(n,screen=True) for n in range(1,9)]
        def reserve(_): return d.Ledger(self.path,COMMIT,registry(),clock=lambda:self.now).reserve()
        with ThreadPoolExecutor(max_workers=4) as pool: list(pool.map(reserve,range(4)))
        live=[self.q.status(j) for j in ids if self.q.status(j)['state']=='assigned']
        self.assertEqual(len(live),2);self.assertEqual({r['device'] for r in live},{'mac','pc'})
    def test_lost_submit_late_receipts_duplicate_ack_result_after_restart(self):
        jid=self.add();self.q.reserve();adapter=Adapter();adapter.lost=True;self.q.drive(adapter)
        self.assertEqual(self.q.status(jid)['state'],'uncertain')
        q=d.Ledger(self.path,COMMIT,registry(),clock=lambda:self.now+1000);q.drive(adapter);q.drive(adapter)
        self.assertEqual(len(adapter.submits),1);self.assertEqual(q.status(jid)['state'],'finished')
        self.q.acknowledge(*self.right(jid));self.q.finish(*self.right(jid),RESULT)
        with self.assertRaises(ValueError): self.q.finish(*self.right(jid),{**RESULT,'summary':'conflict'})
    def test_unknown_lookup_and_wrong_worker_result_without_ack(self):
        jid=self.add();self.q.reserve()
        with self.assertRaises(ValueError): self.q.finish(*self.right(jid),RESULT)
        with self.assertRaises(ValueError): self.q.acknowledge('pc','approved-pc',jid,self.right(jid)[-1])
        adapter=Adapter();adapter.lost=True;self.q.drive(adapter);adapter.responses.clear();self.q.drive(adapter)
        self.assertEqual(len(adapter.submits),1);self.assertEqual(self.q.status(jid)['state'],'uncertain')
    def test_slack_pixel_original_return_lost_delivery_lookup_and_stale_revision(self):
        ids=[self.add(),self.add(2,origin='pixel',destination={'kind':'pixel','receipt':'b'*32})]
        self.q.reserve();adapter=Adapter();self.q.drive(adapter);adapter.delivery_lost=True
        self.q.deliver(adapter);self.q.deliver(adapter)
        self.assertEqual(len(adapter.deliveries),2);self.assertEqual(set(adapter.delivery_lookups),set(ids))
        self.assertEqual(adapter.deliveries[0][1],job()['destination']);self.assertEqual(adapter.deliveries[1][1],{'kind':'pixel','receipt':'b'*32})
        jid=self.add(3);self.q.reserve();self.q.drive(adapter);self.add(4,parent='3.1');self.q.deliver(adapter)
        self.assertFalse(any(r[0]==jid for r in adapter.deliveries))
    def test_stop_before_send_and_after_lost_receipt(self):
        jid=self.add();self.q.reserve();adapter=Adapter();r=self.q.status(jid)
        self.q.stop_before(r['thread'],'2.1',adapter);self.q.drive(adapter);self.assertFalse(adapter.submits)
        jid=self.add(3);self.q.reserve();adapter.lost=True;self.q.drive(adapter);r=self.q.status(jid)
        self.assertTrue(self.q.stop_before(r['thread'],'4.1',adapter));self.q.drive(adapter)
        self.assertEqual(self.q.status(jid)['state'],'stopped');self.assertEqual(len(adapter.submits),1)
    def test_source_revision_pin(self):
        with self.assertRaises(ValueError): d.Ledger(self.path,'b'*40,registry())

    def test_future_and_delayed_probe_cannot_refresh_availability(self):
        for collected in (self.now+1,self.now-61):
            with self.assertRaises(ValueError):
                self.q.heartbeat('pc','approved-pc',heartbeat(sequence=2,collected_at=collected))
    def test_external_work_plus_unsent_reservation_and_reflected_operations(self):
        self.q.heartbeat('pc','approved-pc',heartbeat(sequence=2,active_jobs=1,background_active=1,background_weight=1,active_weight=1))
        first=self.add(1,text='PC로');second=self.add(2,text='PC로')
        self.q.reserve()
        self.assertEqual(self.q.status(first)['state'],'assigned');self.assertEqual(self.q.status(second)['state'],'queued')
        # Heartbeat now includes the reserved operation; do not count it twice.
        self.q.heartbeat('pc','approved-pc',heartbeat(sequence=3,active_jobs=1,background_active=1,background_weight=1,active_weight=1,active_operations=[self.q.status(first)['operation']]))
        self.q.reserve();self.assertEqual(self.q.status(second)['state'],'assigned')
    def test_registry_drift_cannot_replace_approved_identity(self):
        changed=registry();changed['pc']['identity']='new-unverified-identity'
        with self.assertRaises(ValueError): d.Ledger(self.path,COMMIT,changed)

    def test_customer_scope_is_a_hard_requirement(self):
        jid=self.add(customer_scopes=['approved-development-client'])
        dec=self.q.reserve()[0]
        self.assertIn('missing_customer_scopes',dec['reasons']['mac'])
        self.assertEqual(self.q.status(jid)['state'],'queued')


class WorkerTests(unittest.TestCase):
    def payload(self, **kw): return job(source_revision=COMMIT,assigned_device='mac',**kw)
    def setUp(self):
        self.local=patch.object(channel_ownership,'local_device',return_value='mac');self.local.start()
        self.source=patch.object(d,'checkout_revision',return_value=COMMIT);self.source.start()
        self.tmp=tempfile.TemporaryDirectory();self.worker=d.WorkerJournal(self.tmp.name,'mac',COMMIT)
        self.w={**heartbeat(),'device':'mac','observed_at':time.time(),'background_slots':2,'background_weight_limit':4}
    def tearDown(self): self.source.stop();self.local.stop();self.tmp.cleanup()
    def test_crash_start_is_never_rerun_and_screen_reservation_persists(self):
        executor=Mock(side_effect=RuntimeError('fixture disconnect'));payload=job(screen=True,source_revision=COMMIT,assigned_device='mac')
        with self.assertRaises(RuntimeError): self.worker.execute('a'*32,payload,executor,lambda:self.w)
        self.assertEqual(self.worker.execute('a'*32,payload,executor,lambda:self.w)['state'],'starting')
        with self.assertRaises(ValueError): self.worker.execute('b'*32,job(2,screen=True,source_revision=COMMIT,assigned_device='mac'),executor,lambda:self.w)
        self.assertEqual(executor.call_count,1)
    def test_local_preflight_user_priority_background_capacity_and_completed_retry(self):
        executor=Mock(return_value=RESULT);self.w['screen_state']='user'
        with self.assertRaises(ValueError): self.worker.execute('a'*32,self.payload(screen=True),executor,lambda:self.w)
        self.w['background_active']=2
        with self.assertRaises(ValueError): self.worker.execute('a'*32,self.payload(),executor,lambda:self.w)
        executor.assert_not_called();self.w['background_active']=0
        self.worker.execute('a'*32,self.payload(),executor,lambda:self.w);self.worker.execute('a'*32,self.payload(),executor,lambda:self.w)
        self.assertEqual(executor.call_count,1)
        with self.assertRaises(ValueError): self.worker.execute('a'*32,self.payload(text='changed'),executor,lambda:self.w)

    def test_actual_worker_source_and_device_must_match_before_execution(self):
        executor=Mock(return_value=RESULT)
        with patch.object(d,'checkout_revision',return_value='b'*40),self.assertRaises(ValueError):
            self.worker.execute('a'*32,self.payload(),executor,lambda:self.w)
        with self.assertRaises(ValueError): self.worker.execute('a'*32,{**self.payload(),'assigned_device':'pc'},executor,lambda:self.w)
        executor.assert_not_called()


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.config=dict(enabled=True,migration_verified=True,source_revision=COMMIT,devices=registry(),profiles={'CDEV':dict(capabilities=['development'],accounts=['test-account'],files=['test-file'],screen=False)})
        self.route=dict(label='개발지시',slack={'channel_id':'CDEV','approver_id':OWNER},device_dispatch=self.config)
        self.cfg=dict(device_dispatch=self.config,routes=[self.route]);self.store=Store(self.root/'CDEV');self.slack=FakeSlack();self.slack.channel_id='CDEV'
        self.local=patch.object(channel_ownership,'local_device',return_value='mac');self.local.start()
    def tearDown(self): self.local.stop();self.store.close();self.tmp.cleanup()
    def accept(self,ts='200.1',text='비고객 개발 테스트',parent=None):
        self.slack.history=[message(ts,text,parent)]
        with self.store.db: self.store.set_meta('start','100.1');self.store.set_meta('cursor','100.1')
        poll(self.store,self.slack)
    def stage(self): return ide_bridge.advance(self.store,self.slack,self.route,None,self.root)
    def cycle(self,adapter): return device_route.cycle(self.cfg,self.root,adapter,lambda *_:self.slack)
    def adapter(self):
        adapter=Adapter();counter={'mac':0,'pc':0}
        def probe(dev):
            counter[dev]+=1;return dict(identity='approved-'+dev,info=heartbeat(sequence=counter[dev],collected_at=time.time()))
        adapter.heartbeat=probe;return adapter
    def test_real_slack_poll_dispatch_and_return_same_parent(self):
        self.accept();self.stage();adapter=self.adapter();self.cycle(adapter)
        self.assertEqual(self.store.message('200.1')['state'],'reported')
        self.assertTrue(any(RESULT['summary'] in body and parent=='200.1' for body,parent in self.slack.sent.values()))
        self.stage();self.cycle(adapter);self.assertEqual(len(adapter.submits),1)
    def test_pixel_authenticated_ingress_idempotent_and_pixel_only_return(self):
        with self.assertRaises(ValueError): device_ingress.enqueue_pixel(self.store,'attacker',{OWNER},'b'*32,'fixture')
        ts=device_ingress.enqueue_pixel(self.store,OWNER,{OWNER},'b'*32,'비고객 개발 테스트')
        self.assertEqual(device_ingress.enqueue_pixel(self.store,OWNER,{OWNER},'b'*32,'비고객 개발 테스트'),ts)
        self.stage();self.cycle(self.adapter());self.assertFalse(self.slack.sent);self.assertEqual(self.store.message(ts)['state'],'reported')
        report=json.loads(self.store.db.execute("SELECT value FROM meta WHERE key LIKE 'pixel_report:%'").fetchone()[0])
        self.assertEqual(report['instruction'],ts);self.assertIn(RESULT['summary'],report['text']);self.assertFalse(self.store.db.execute('SELECT 1 FROM threads').fetchone())
    def test_missing_migration_adapter_hold_and_old_context_are_blockers(self):
        self.accept();self.config['migration_verified']=False;self.assertEqual(self.stage()['state'],'device_migration_not_verified')
        self.config['migration_verified']=True;self.route['held_threads']={'200.1':'hold'};self.assertEqual(self.stage()['accepted'],0)
        del self.route['held_threads']
        with self.store.db: self.store.set_meta('ide_thread:200.1','old-chat')
        self.assertEqual(self.stage()['accepted'],0)
        with self.store.db: self.store.set_meta('ide_thread:200.1','')
        self.stage();self.assertEqual(self.cycle(None)['state'],'approved_device_adapter_missing')
    def test_message_commands_paths_accounts_cannot_expand_inventory(self):
        self.accept(text='PC로 /bin/sh --account admin /private-file 사용');self.stage()
        q=device_route.ledger(self.config,self.root);payload=json.loads(q.status(self.store.get_meta('device_job:200.1'))['payload'])
        self.assertEqual(payload['accounts'],['test-account']);self.assertEqual(payload['files'],['test-file'])
    def test_followup_context_actual_senders_and_device_affinity(self):
        self.accept();self.stage();adapter=self.adapter();self.cycle(adapter)
        with self.store.db: self.store.accept(message('201.1','후속','200.1'),OWNER,'100.1')
        self.store.change('201.1',acked=1);self.stage();self.cycle(adapter)
        payload=adapter.submits[-1][3];self.assertEqual(payload['context'][0]['sender_id'],OWNER);self.assertTrue(payload['context'][0]['result'])
        self.assertEqual(adapter.submits[0][0],adapter.submits[-1][0])
    def test_retired_consumers_and_pc_intake_cannot_bypass_work_rights(self):
        self.accept();runner=Mock();self.assertEqual(work(self.store,self.slack,{},runner)['state'],'central_dispatch_required');runner.run.assert_not_called()
        for name in ('direct_slack','pc_dispatch','pc_route'):
            with self.assertRaises(RuntimeError): __import__(name).main()
        with patch.object(channel_ownership,'local_device',return_value='pc'): self.assertFalse(channel_ownership.may_receive('CDEV'))
    def test_exact_stop_suppresses_old_result_without_resubmit(self):
        self.accept();self.stage();adapter=self.adapter();adapter.lost=True;self.cycle(adapter)
        with self.store.db: self.store.accept(message('201.1','중지','200.1'),OWNER,'100.1')
        self.store.change('201.1',acked=1);self.cycle(adapter)
        self.assertEqual(self.store.message('200.1')['state'],'cancelled');self.assertEqual(len(adapter.submits),1)
        self.assertFalse(any(RESULT['summary'] in body for body,_ in self.slack.sent.values()))

    def test_confirmed_continue_uses_new_revision_same_device_and_is_bounded(self):
        self.accept();self.stage();adapter=self.adapter()
        original=adapter.submit
        def continuation(*args):
            receipt=original(*args)
            receipt['result']={**RESULT,'state':'continue'}
            return receipt
        adapter.submit=continuation
        for _ in range(5):
            self.cycle(adapter);self.stage()
        self.assertEqual(len(adapter.submits),3)
        self.assertEqual(self.store.message('200.1')['state'],'ide_stalled')
        self.assertEqual({r[0] for r in adapter.submits},{'mac'})
        self.assertEqual([r[3]['revision'] for r in adapter.submits],[0,1,2])
    def test_current_tick_stages_all_channels_before_global_dispatch(self):
        import uuid
        routes=[];slacks={}
        for channel,label,text in [('CDEV','개발지시','개발 fixture'),('CWRITE','원고작성','원고 fixture')]:
            routes.append(dict(label=label,thread_id=str(uuid.uuid4()),slack={'channel_id':channel,'approver_id':OWNER}))
            slack=FakeSlack([message('200.1',text)]);slack.channel_id=channel;slacks[channel]=slack
            self.config['profiles'][channel]=dict(capabilities=['writing' if label=='원고작성' else 'development'],screen=False)
        cfg=dict(enabled=True,device_dispatch=self.config,routes=routes,cutover_at='100.1',codex_home=str(self.root),ipc_socket='unused')
        directory=self.root/'tick';adapter=self.adapter();ipc=Mock()
        result=ide_bridge.tick(cfg,directory,ipc_factory=lambda _:ipc,slack_factory=lambda settings,path:slacks[settings['channel_id']],device_adapter=adapter)
        self.assertEqual(result[-1]['state'],'device_dispatch')
        self.assertEqual([x[3]['label'] for x in adapter.submits],['원고작성','개발지시'])
        ipc.start.assert_not_called()
        self.assertTrue(all(any(RESULT['summary'] in body for body,_ in slack.sent.values()) for slack in slacks.values()))

    def test_accepted_stop_or_followup_during_submit_blocks_late_result(self):
        adapter=self.adapter();original=adapter.submit
        for new_text in ('중지','추가 개발 지시'):
            with self.subTest(new_text=new_text):
                # Each case uses an independent noncustomer intake receipt/thread.
                ts='300.1' if new_text=='중지' else '400.1'
                self.accept(ts=ts);self.stage()
                def submit(*args):
                    with self.store.db: self.store.accept(message(str(int(float(ts))+1)+'.1',new_text,ts),OWNER,'100.1')
                    self.store.change(str(int(float(ts))+1)+'.1',acked=1)
                    return original(*args)
                adapter.submit=submit
                self.cycle(adapter)
                self.assertFalse(any(RESULT['summary'] in body and parent==ts for body,parent in self.slack.sent.values()))
                # Processing the stop on the next cycle must not revive the output.
                if new_text=='중지':
                    self.cycle(adapter)
                    self.assertFalse(any(RESULT['summary'] in body and parent==ts for body,parent in self.slack.sent.values()))

    def test_verified_customer_context_requires_explicit_permission_profile(self):
        self.accept()
        with self.store.db: self.store.set_meta('pipeline_context:200.1',json.dumps({'client':'development-client'}))
        result=self.stage()
        self.assertEqual(result['accepted'],0)
        self.assertIn('고객',self.store.message('200.1')['error'])

    def test_pixel_feedback_answer_stop_and_nanosecond_receipts(self):
        with patch.object(device_ingress.time,'time_ns',return_value=1795000000000000001):
            parent=device_ingress.enqueue_pixel(self.store,OWNER,{OWNER},'a'*32,'비고객 fixture')
            follow=device_ingress.enqueue_pixel(self.store,OWNER,{OWNER},'b'*32,'피드백',parent,kind='feedback')
            answer=device_ingress.enqueue_pixel(self.store,OWNER,{OWNER},'c'*32,'답변',parent,kind='answer')
            stop=device_ingress.enqueue_pixel(self.store,OWNER,{OWNER},'d'*32,'중지',parent,kind='stop')
        self.assertEqual([x.split('.')[1] for x in (parent,follow,answer,stop)],['000000001','000000002','000000003','000000004'])
        self.assertEqual(self.store.message(stop)['state'],'control')
        self.assertEqual(self.store.message(follow)['state'],'cancelled')
        self.assertEqual(self.store.get_meta('pixel_kind:'+answer),'answer')
        with self.assertRaises(ValueError): device_ingress.enqueue_pixel(self.store,OWNER,{OWNER},'c'*32,'답변',parent,kind='feedback')

    def test_uncertain_return_does_not_mark_reported_or_rerun_work(self):
        self.accept();self.stage();adapter=self.adapter();post=self.slack.post
        self.slack.post=Mock(side_effect=RuntimeError('fixture ambiguous return'))
        self.cycle(adapter)
        self.assertEqual(self.store.message('200.1')['state'],'device_queued')
        self.slack.post=post;self.cycle(adapter)
        self.assertEqual(self.store.message('200.1')['state'],'reported')
        self.assertEqual(len(adapter.submits),1)


if __name__=='__main__': unittest.main()
