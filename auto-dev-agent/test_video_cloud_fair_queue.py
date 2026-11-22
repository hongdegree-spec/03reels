"""Queue/adapter fixtures only. No real Cloud, Slack, media command or device."""
from collections import Counter
import copy
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import ide_bridge
from slack_dev import Store
from video_cloud import canonical, file_identity, Ledger
from video_cloud_pipeline import advance_host, Blocked, Ports


class FixtureAdapters:
    def __init__(self):
        self.calls=Counter();self.receipts={};self.tasks={};self.modes={};self.pending={}
        self.hold_download=set()

    def capabilities(self):
        return dict(verification='fixture',evidence='queue fixture',test_only=True,
                    private_input=True,private_output=True,same_owner=True,owner_id='fixture-owner')

    def lookup(self,key):return self.receipts.get(key)

    @staticmethod
    def reference(name,data):
        return dict(library_file_id='lib_fixture_'+name,file_id='file_fixture_'+name,name=name,
                    bytes=len(data),version=0,sha256=hashlib.sha256(data).hexdigest())

    def finish_download(self,key,p):
        target=Path(p['order_root'])/p['destination'];target.parent.mkdir(parents=True,exist_ok=True)
        data=b'fixture source';target.write_bytes(data)
        receipt=dict(operation_id=key,confirmed=True,evidence='completed fixture download',completed=True,
                     file_id=p['file_id'],destination=p['destination'],local_path=str(target),bytes=len(data),
                     sha256=hashlib.sha256(data).hexdigest(),file_identity=file_identity(target))
        self.receipts[key]=receipt
        return receipt

    def invoke(self,key,kind,p):
        self.calls[kind]+=1
        receipt=dict(operation_id=key,confirmed=True,evidence='fixture operation')
        if kind=='download':
            if p['file_id'] in self.hold_download:
                self.pending[key]=p
                raise Blocked('FIXTURE_DOWNLOAD_PENDING')
            return self.finish_download(key,p)
        if kind=='publish_inputs':receipt['input']=self.reference('input.zip',b'fixture input')
        elif kind=='submit':
            task='fixture-task-'+p['scope']['order_id']
            self.tasks[task]=dict(revision=p['revision'],title=p['title'],parent=p['scope']['order_id'])
            receipt.update(task_id=task,title=p['title'],runtime='codexCloud')
        elif kind=='read':receipt.update(task_id=p['task_id'],turn_state='completed')
        elif kind=='followup':
            self.tasks[p['task_id']]['revision']=p['revision']
            receipt.update(task_id=p['task_id'])
        elif kind=='poll':
            task=self.tasks[p['task_id']];mode=self.modes.get(task['parent'],'complete')
            out=self.reference('review.mp4',b'fixture MP4 bytes')
            receipt.update(task_id=p['task_id'],revision=task['revision'],state='running' if mode=='running' else 'completed')
            if mode!='running':
                receipt.update(output=out,worker_receipt=dict(task_id=p['task_id'],revision=task['revision'],
                    input_sha256=self.reference('input.zip',b'fixture input')['sha256'],output_sha256=out['sha256'],
                    engine='ffmpeg',automatic_checks='passed'))
                if mode!='review':
                    receipt['review']=dict(task_id=p['task_id'],engine='ffmpeg',remote_runtime_verified=True,
                        local_render_count=0,hyperframes_count=0,guide_report='fixture bound guide',
                        source_binding='fixture bound source',visual_sync_checked=True,whole_audio_asr=True,
                        listened=True,decision='review_ready',output=out)
        elif kind=='receive_output':
            target=Path(p['destination']);target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(b'fixture MP4 bytes')
            receipt.update(output=p['output'],local_path=str(target))
        elif kind=='return':receipt.update(destination=p['destination'],sha256=p['output']['sha256'])
        else:raise AssertionError(kind)
        self.receipts[key]=receipt
        return receipt


class FairQueueTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name).resolve()
        self.store=Store(self.root/'queue');self.adapter=FixtureAdapters()
        self.ports=Ports(download=self.adapter,media=self.adapter,cloud=self.adapter,returns=self.adapter,fixture=True)
        self.route=dict(label='영상편집',slack={'channel_id':'C0CDRTGJU1K'},video_execution=dict(mode='cloud_ffmpeg',
            rollout_evidence=dict(actual_source_subtitle_roundtrip=True,reviewed=True,evidence_path='fixture-only'),orders={}))
        self.reports=[]
        self.bridge=SimpleNamespace(eligible_queue=ide_bridge.eligible_queue,
            send_public=lambda *args:self.reports.append(args))

    def tearDown(self):self.store.close();self.tmp.cleanup()

    def add(self,n,*,bind=True,device='mac-1',parent=None):
        ts=f'{200+n}.123456';parent=parent or ts
        with self.store.db:
            self.store.accept(dict(ts=ts,thread_ts=parent,user='fixture-user',text='fixture edit'), 'fixture-user','100.0')
        self.store.change(ts,acked=1)
        if bind and parent not in self.route['video_execution']['orders']:
            scope=dict(client_id='fixture-client',video_id=str(n),order_id=parent)
            plan=dict(environment_id='fixture',project={'existing_remote_assembly':'fixture'},
                devices=[dict(id=device,platform='mac',connected=True,download_verified=True,evidence='fixture')],
                assets=[dict(**scope,file_id='fixture-drive-'+parent,parent_id='fixture-folder',
                    order_root=str(self.root/parent),destination='source/original.mp4',device_id=device,
                    role='original',evidence='fixture source mapping')])
            self.route['video_execution']['orders'][parent]=dict(scope=scope,client='고객',subject='시험',plan=plan)
        return ts

    def step(self):return advance_host(self.store,None,self.route,self.bridge,ports=self.ports)

    def test_running_a_does_not_block_b_separate_task(self):
        a=self.add(0);b=self.add(1);self.adapter.modes[a]='running'
        self.step()
        self.assertEqual(set(self.adapter.tasks),{'fixture-task-'+a,'fixture-task-'+b})
        self.assertEqual(self.store.message(a)['state'],'queued')
        self.assertEqual(self.store.message(b)['state'],'reported')
        self.step()
        self.assertEqual(self.adapter.calls['submit'],2)
        self.assertEqual(self.adapter.calls['return'],1)

    def test_review_a_does_not_block_b(self):
        a=self.add(0);b=self.add(1);self.adapter.modes[a]='review'
        self.step()
        self.assertEqual(len(self.adapter.tasks),2)
        self.assertEqual(self.store.message(a)['state'],'queued')
        self.assertEqual(self.store.message(b)['state'],'reported')

    def test_unbound_a_does_not_block_b(self):
        a=self.add(0,bind=False);b=self.add(1)
        self.step()
        self.assertEqual(set(self.adapter.tasks),{'fixture-task-'+b})
        self.assertEqual(self.store.message(a)['state'],'queued')
        self.assertEqual(self.store.message(b)['state'],'reported')

    def test_invalid_a_configuration_does_not_block_b(self):
        a=self.add(0);b=self.add(1)
        self.route['video_execution']['orders'][a]['plan']=None
        self.step()
        self.assertEqual(set(self.adapter.tasks),{'fixture-task-'+b})
        self.assertEqual(self.store.message(a)['state'],'queued')

    def test_invalid_review_limit_has_no_external_effects(self):
        self.add(0)
        for limit in (0,33,True,None):
            with self.subTest(limit=limit):
                self.route['video_execution']['review_limit']=limit
                self.assertEqual(self.step()['reason'],'INVALID_REVIEW_LIMIT')
                self.assertFalse(self.adapter.calls)

    def test_bounded_scan_cursor_survives_restart_and_reaches_tail(self):
        self.route['video_execution']['review_limit']=2
        for n in range(6):self.add(n,bind=False)
        tail=self.add(6)
        visited=[]
        for _ in range(4):
            result=self.step()
            visited += [r['parent'] for r in result.get('updates',[])]
            self.assertLessEqual(result.get('checked_parents',0),2)
            directory=self.store.directory;self.store.close();self.store=Store(directory)
        self.assertIn(tail,visited)
        self.assertEqual(self.store.message(tail)['state'],'reported')

    def test_same_video_followup_reuses_task_and_downloads(self):
        a=self.add(0);self.adapter.modes[a]='running';self.step()
        reply=self.add(1,parent=a);b=self.add(2)
        self.adapter.modes[a]='complete'
        self.step()  # An unmerged older row may wait, but another parent proceeds.
        self.assertEqual(self.store.message(b)['state'],'reported')
        self.assertEqual(self.adapter.calls['submit'],2)
        # Existing interrupt-and-merge resolves the older instruction; this is
        # a fixture receipt of that host operation, not an automatic merge here.
        self.store.change(a,state='reported')
        self.step()
        self.assertEqual(self.store.message(reply)['state'],'reported')
        self.assertEqual(self.adapter.calls['submit'],2)
        self.assertEqual(self.adapter.calls['followup'],1)
        self.assertEqual(self.adapter.calls['download'],2)

    def test_cursor_after_removed_parent_does_not_reset_to_blocked_prefix(self):
        self.route['video_execution']['review_limit']=1
        a=self.add(0,bind=False);b=self.add(1,bind=False);c=self.add(2)
        self.assertEqual(self.step()['updates'][0]['parent'],a)
        self.store.change(a,state='reported')
        self.assertEqual(self.step()['updates'][0]['parent'],b)
        self.assertEqual(self.step()['updates'][0]['parent'],c)
        self.assertEqual(self.store.message(c)['state'],'reported')

    def test_pending_download_is_not_reclicked_or_overlapped_on_same_device(self):
        a=self.add(0);b=self.add(1)
        self.adapter.hold_download.add('fixture-drive-'+a)
        self.step();self.step()
        self.assertEqual(self.adapter.calls['download'],1)
        self.assertEqual(self.adapter.calls['submit'],0)
        for key,payload in self.adapter.pending.items():self.adapter.finish_download(key,payload)
        self.step()
        self.assertEqual(self.adapter.calls['download'],2)
        self.assertEqual(self.adapter.calls['submit'],2)
        self.assertEqual(self.adapter.calls['return'],2)

    def test_pending_download_only_blocks_its_device(self):
        a=self.add(0,device='mac-1');b=self.add(1,device='mac-2')
        self.adapter.hold_download.add('fixture-drive-'+a)
        self.step()
        self.assertEqual(set(self.adapter.tasks),{'fixture-task-'+b})
        self.assertEqual(self.store.message(b)['state'],'reported')

    def test_unknown_legacy_dialog_is_preserved_and_blocks_downloads(self):
        self.add(0);self.add(1,device='mac-2')
        ledger=Ledger(self.store.directory/'video-cloud.sqlite3')
        try:
            with ledger.transaction():ledger.db.execute("INSERT INTO dialog VALUES(1,'unknown-owner')")
        finally:ledger.close()
        self.step()
        self.assertEqual(self.adapter.calls['download'],0)
        ledger=Ledger(self.store.directory/'video-cloud.sqlite3')
        try:self.assertEqual(ledger.db.execute('SELECT action FROM dialog').fetchone()[0],'unknown-owner')
        finally:ledger.close()

    def test_legacy_a_is_observed_while_b_can_be_admitted(self):
        a=self.add(0);b=self.add(1)
        self.store.change(a,state='ide_running')
        with self.store.db:self.store.set_meta('ide_job:'+a,canonical(dict(runner='codex_headless',pid=123)))
        with patch.object(ide_bridge,'_advance',return_value={'state':'observed'}) as observe, \
             patch('video_cloud_pipeline.load_ports',return_value=self.ports),patch.object(ide_bridge,'send_public'):
            ide_bridge.advance(self.store,None,self.route,None,self.root)
        observe.assert_called_once()
        self.assertEqual(self.store.message(b)['state'],'reported')
        self.assertEqual(json.loads(self.store.get_meta('ide_job:'+a))['pid'],123)


if __name__=='__main__':unittest.main()
