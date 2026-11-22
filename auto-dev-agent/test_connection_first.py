"""Data-free policy fixtures: no actual PC, Slack, Drive or Cloud operation."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
import test_device_dispatch as existing
import test_video_device_integration as integration
from connection_first import Broker,context_route
import device_dispatch as dd
from video_cloud_pipeline import Pipeline


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.now=1000
        self.reg=existing.registry()
        for r in self.reg.values():r['tools']=['drive_download']
        self.q=dd.Ledger(self.root,existing.COMMIT,self.reg,clock=lambda:self.now)
        self.b=Broker(self.q)
    def tearDown(self):self.tmp.cleanup()
    def connect(self,dev,epoch='one',configuration='cfg',online=True):
        self.b.connection(dev,'approved-'+dev,epoch=epoch,configuration=configuration,
                          authenticated_at=self.now,evidence='fixture authenticated host probe',online=online)
    def catalog(self,dev):
        return self.b.catalog(dev,'approved-'+dev,reason=self.b.refresh_reason(dev),facts={
          'capabilities':['development','writing'],'accounts':['test-account'],'files':['test-file'],
          'tools':['drive_download','not-approved'],'customer_scopes':[]},evidence='fixture inventory')
    def runtime(self,dev,**changes):
        old=getattr(self,'seq',{}).get(dev,0)+1
        info=existing.heartbeat(sequence=old,collected_at=self.now,active_operations=[],background_active=0,
             background_weight=0,active_jobs=0,active_weight=0,screen_active=0,queued_weight=0)
        info.update(changes);self.b.runtime(dev,'approved-'+dev,info)
        if not hasattr(self,'seq'):self.seq={}
        self.seq[dev]=old
    def ready(self,dev,**changes):
        self.connect(dev);self.catalog(dev);self.runtime(dev,**changes)
    def add(self,**changes):return self.q.accept(existing.job(**changes))['id']
    def test_connection_auth_and_inventory_are_required_before_runtime_or_grant(self):
        jid=self.add(tools=['drive_download'])
        with self.assertRaises(ValueError):self.runtime('pc')
        self.connect('pc')
        with self.assertRaises(ValueError):self.runtime('pc')
        decisions=self.b.reserve();self.assertEqual(self.q.status(jid)['state'],'queued')
        self.assertIn('connection_or_fresh_auth_missing',decisions[0]['reasons']['pc'])
        self.catalog('pc');self.runtime('pc');self.b.reserve()
        self.assertEqual(self.q.status(jid)['device'],'pc')
    def test_catalog_reused_and_runtime_assertions_cannot_expand_tools_or_access(self):
        self.ready('pc');self.now+=2;self.connect('pc')
        self.assertIsNone(self.b.refresh_reason('pc'))
        with self.assertRaises(ValueError):self.b.catalog('pc','approved-pc',reason='initial',facts={},evidence='not needed')
        self.runtime('pc',capabilities=['admin'],accounts=['admin'],tools=['not-approved'])
        with self.q.db() as db:w=json.loads(db.execute("SELECT info FROM workers WHERE device='pc'").fetchone()[0])
        self.assertEqual(w['tools'],['drive_download']);self.assertNotIn('admin',w['accounts'])
    def test_only_reconnection_configuration_and_specific_execution_error_refresh_inventory(self):
        self.ready('pc');self.connect('pc',online=False);self.connect('pc')
        self.assertEqual(self.b.refresh_reason('pc'),'reconnected');self.catalog('pc');self.runtime('pc')
        self.connect('pc',configuration='cfg2');self.assertEqual(self.b.refresh_reason('pc'),'configuration_changed')
        self.catalog('pc')
        self.runtime('pc');jid=self.add(text='PC로');self.b.reserve();adapter=existing.Adapter();adapter.lost=True
        self.b.drive(adapter)
        self.b.execution_error('pc','approved-pc',operation=self.q.status(jid)['operation'],evidence='tool-specific failure')
        self.assertEqual(self.b.refresh_reason('pc'),'execution_error');self.catalog('pc')
        self.assertIsNone(self.b.refresh_reason('pc'))
    def test_wrong_source_version_and_unbound_error_cannot_refresh_peer(self):
        self.connect('pc');self.catalog('pc')
        with self.assertRaises(ValueError):self.runtime('pc',source_revision='b'*40)
        with self.assertRaises(ValueError):self.b.execution_error('pc','approved-pc',operation='not-owned',evidence='claimed error')
    def test_new_catalog_requires_matching_runtime_before_reserved_job_can_start(self):
        self.ready('pc');jid=self.add(text='PC로');self.b.reserve()
        self.now+=1;self.connect('pc',configuration='changed');self.catalog('pc')
        adapter=existing.Adapter();self.b.drive(adapter);self.assertFalse(adapter.submits)
        self.runtime('pc');self.b.drive(adapter);self.assertEqual(len(adapter.submits),1)
    def test_legacy_runtime_after_reservation_cannot_bypass_realtime_guard(self):
        self.ready('pc');jid=self.add(text='PC로');self.b.reserve();self.now+=16
        self.q.heartbeat('pc','approved-pc',existing.heartbeat(sequence=2,collected_at=self.now))
        adapter=existing.Adapter();self.b.drive(adapter);self.assertFalse(adapter.submits)
    def test_auth_staleness_and_realtime_runtime_staleness_are_separate(self):
        self.ready('pc');jid=self.add(text='PC로')
        self.now+=16;self.connect('pc');d=self.b.reserve()[0]
        self.assertIn('realtime_runtime_stale',d['reasons']['pc']);self.assertEqual(self.q.status(jid)['state'],'queued')
        self.runtime('pc');self.now+=61
        with self.assertRaises(ValueError):self.runtime('pc')
        self.assertEqual(self.b.reserve()[0]['reason'],'required_device_unavailable')
    def test_auto_pc_selection_records_reasons_without_forced_device_or_channel_mapping(self):
        self.ready('mac',screen_state='user');self.ready('pc')
        jid=self.add(text='신규 비고객 다운로드',screen=True,tools=['drive_download'])
        d=self.b.reserve()[0]
        self.assertEqual(d['device'],'pc');self.assertEqual(d['reason'],'weighted_load_then_device_id')
        self.assertIn('screen_busy_locked_user_or_unknown',d['reasons']['mac'])
        self.assertIn('pc',d['candidate_scores'])
        self.assertIsNone(json.loads(self.q.status(jid)['payload'])['explicit_device'])
    def test_current_load_memory_disk_and_waiting_weight_affect_selection(self):
        self.ready('mac',queued_weight=3,ram_ratio=.9);self.ready('pc',ram_ratio=.2)
        self.add();d=self.b.reserve()[0]
        self.assertEqual(d['device'],'pc');self.assertGreater(d['candidate_scores']['mac']['total'],d['candidate_scores']['pc']['total'])
        self.assertEqual(d['candidate_scores']['pc']['ram_ratio'],.2)
    def test_raw_legacy_heartbeat_cannot_bypass_enabled_connection_first_queue(self):
        self.q.heartbeat('pc','approved-pc',existing.heartbeat())
        jid=self.add(text='PC로');self.q.reserve();self.assertEqual(self.q.status(jid)['state'],'queued')
        with self.assertRaises(ValueError):self.q.drive(existing.Adapter())
    def test_disconnect_after_grant_does_not_launch_or_move_it_and_reconnect_uses_same_right(self):
        self.ready('pc');jid=self.add(text='PC로');self.b.reserve();r=self.q.status(jid)
        self.connect('pc',online=False);adapter=existing.Adapter();self.b.drive(adapter)
        self.assertFalse(adapter.submits);self.assertEqual(self.q.status(jid)['token'],r['token'])
        self.connect('pc');self.catalog('pc');self.runtime('pc');self.b.drive(adapter);self.b.drive(adapter)
        self.assertEqual(len(adapter.submits),1);self.assertEqual(self.q.status(jid)['state'],'finished')
    def test_existing_cloud_precedes_local_offline_and_never_requests_new_task(self):
        scope={'order':'fixture'};context=dict(ownership_verified=True,scope=scope,device='pc',cloud_task_id='owned-cloud-task',cloud_task_binding_verified=True)
        d=context_route(context,scope=scope,cloud_authenticated=True,local_authenticated={'pc':False,'mac':False})
        self.assertEqual(d['task_id'],'owned-cloud-task');self.assertFalse(d['create_new_task'])
        self.assertEqual(d['action'],'same_cloud_task')
        d=context_route(context,scope=scope,cloud_authenticated=False,local_authenticated={'mac':True})
        self.assertEqual(d['action'],'observe_existing_cloud_when_reconnected');self.assertFalse(d['create_new_task'])
    def test_unconfirmed_local_acceptance_never_restarts_or_hands_off(self):
        scope={'order':'fixture'};context=dict(ownership_verified=True,scope=scope,device='pc',acceptance='uncertain')
        d=context_route(context,scope=scope,cloud_authenticated=True,local_authenticated={'pc':False,'mac':True})
        self.assertEqual(d['action'],'wait')
    def test_handoff_needs_termination_fence_checkpoint_access_and_respects_explicit_pin(self):
        scope={'order':'fixture'};proof=dict(old_operation_fenced=True,safe_checkpoint_verified=True,target_source_access_verified=True,
                   acceptance_state='terminated',target_device='mac',evidence='fixture exact owner stop/fence')
        context=dict(ownership_verified=True,scope=scope,device='pc',handoff=proof)
        d=context_route(context,scope=scope,cloud_authenticated=True,local_authenticated={'mac':True})
        self.assertEqual(d['action'],'verified_handoff_plan');self.assertFalse(d['execute'])
        for key in ('old_operation_fenced','safe_checkpoint_verified','target_source_access_verified'):
            changed=copy.deepcopy(context);changed['handoff'][key]=False
            self.assertEqual(context_route(changed,scope=scope,cloud_authenticated=True,local_authenticated={'mac':True})['action'],'wait')
        context['explicit_device']='pc'
        self.assertEqual(context_route(context,scope=scope,cloud_authenticated=True,local_authenticated={'mac':True})['action'],'wait')


class ExistingCloudTests(unittest.TestCase):
    def setUp(self):self.env=integration.IntegrationTests(methodName='runTest');self.env.setUp()
    def tearDown(self):self.env.tearDown()
    def plan(self):
        status=self.env.q.status(self.env.host.download_job)
        return dict(environment_id='fixture-cloud-only',project={'existing_remote_assembly':'fixture-only'},devices=[],assets=[self.env.host.mapping(status['device'])])
    def test_feedback_reuses_confirmed_cloud_input_with_both_local_devices_offline(self):
        self.env.start('신규 fixture');self.assertEqual(self.env.step()['state'],'done')
        task=self.env.remote.task
        self.env.slack.reply(self.env.parent,'201.123456','같은 업무 피드백');self.env.receive()
        request=self.env.host.requests()[-1][1];self.env.host.ports.adapters['download']=None
        pipeline=Pipeline(self.env.host.cloud,self.env.host.ports,self.env.root/'integration/recovered')
        result=pipeline.tick(request,self.plan());self.assertEqual(result['state'],'done',result)
        self.assertEqual(self.env.remote.task,task);self.assertEqual(self.env.remote.calls.count('submit'),1)
        self.assertEqual(self.env.remote.calls.count('followup'),1);self.assertEqual(len(self.env.device.starts),1)
        pipeline.tick(request,self.plan());self.assertEqual(self.env.remote.calls.count('followup'),1)
        self.assertEqual(len(self.env.returns.calls),2)  # one per actual instruction revision, not one per poll
    def test_running_cloud_task_is_observed_without_new_download_or_new_task(self):
        self.env.start('신규 fixture');self.env.remote.running=True;self.env.step()
        request=self.env.host.requests()[-1][1];self.env.host.ports.adapters['download']=None
        result=Pipeline(self.env.host.cloud,self.env.host.ports,self.env.root/'integration/recovered').tick(request,self.plan())
        self.assertEqual(result['state'],'continue',result);self.assertEqual(self.env.remote.calls.count('submit'),1)
        self.assertEqual(len(self.env.device.starts),1);self.assertFalse(self.env.returns.calls)
    def test_changed_sources_or_environment_cannot_silently_create_a_replacement_task(self):
        self.env.start('신규 fixture');self.env.step()
        self.env.slack.reply(self.env.parent,'201.123456','추가 피드백');self.env.receive();request=self.env.host.requests()[-1][1]
        plan=self.plan();plan['environment_id']='other-environment'
        result=Pipeline(self.env.host.cloud,self.env.host.ports,self.env.root/'integration/recovered').tick(request,plan)
        self.assertIn('EXISTING_TASK_ENVIRONMENT_CHANGED',result['blocked'])
        self.assertEqual(self.env.remote.calls.count('submit'),1);self.assertEqual(len(self.env.device.starts),1)


if __name__=='__main__':unittest.main()
