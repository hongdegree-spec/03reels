"""Real poll/enqueue/advance functions with fixture transports; no raw Store edits."""
import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import ide_bridge
import pixel_office
from slack_dev import Store, poll
from test_video_cloud_fair_queue import FixtureAdapters
from video_cloud_pipeline import Ports

OWNER='U00000001'
OTHER='U00000002'


class SlackFixture:
    channel_id='C0CDRTGJU1K'
    approver_id=OWNER

    def __init__(self):self.roots=[];self.replies={};self.posts=[]

    def pages(self,method,field,**kw):
        if method=='conversations.members':return [OWNER,OTHER]
        if method=='conversations.history':rows=self.roots
        elif method=='conversations.replies':rows=self.replies.get(kw['ts'],[])
        else:raise AssertionError(method)
        return [copy.deepcopy(r) for r in rows if float(r['ts'])>=float(kw['oldest'])]

    def post(self,key,text,parent):
        self.posts.append(dict(key=key,text=text,parent=parent));return {'ok':True}

    def root(self,ts,text='첫 편집'):
        self.roots.append(dict(ts=ts,user=OWNER,text=text));return ts

    def reply(self,parent,ts,text='자막 수정',user=OWNER,**extra):
        self.replies.setdefault(parent,[]).append(dict(ts=ts,thread_ts=parent,user=user,text=text,**extra));return ts


class IngressTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name).resolve()
        self.store=Store(self.root/'queue');self.slack=SlackFixture();self.adapter=FixtureAdapters()
        self.effects=[];invoke=self.adapter.invoke
        def track(key,kind,payload):
            self.effects.append((kind,copy.deepcopy(payload)))
            return invoke(key,kind,payload)
        self.adapter.invoke=track
        self.ports=Ports(download=self.adapter,media=self.adapter,cloud=self.adapter,returns=self.adapter,fixture=True)
        self.route=dict(label='영상편집',followup_policy='interrupt_and_merge',
            slack=dict(channel_id=self.slack.channel_id,approver_id=OWNER),video_execution=dict(mode='cloud_ffmpeg',
            rollout_evidence=dict(actual_source_subtitle_roundtrip=True,reviewed=True,evidence_path='fixture'),
            orders={p:self.order(p,n) for n,p in enumerate(('200.123456','204.123456','known-A','known-B'))},
            pixel_orders={'a'*32:'known-A','c'*32:'known-B'}))

    def tearDown(self):self.store.close();self.tmp.cleanup()

    def order(self,parent,n):
        scope=dict(client_id='fixture-client',video_id=str(n),order_id=parent)
        return dict(scope=scope,client='고객',subject='시험',plan=dict(environment_id='fixture',
            project={'existing_remote_assembly':'trusted fixture project'},
            devices=[dict(id='mac',platform='mac',connected=True,download_verified=True,evidence='fixture')],
            assets=[dict(**scope,file_id='fixture-file-'+parent,parent_id='trusted-folder',order_root=str(self.root/parent),
                destination='source/original.mp4',device_id='mac',role='original',evidence='trusted fixture mapping')]))

    def receive(self):
        with patch('slack_dev.time.time',return_value=100.0):
            return poll(self.store,self.slack,label='영상편집',sender_policy='channel_members')

    def pixel(self,key,text='첫 편집',parent=None,stamp=200):
        with patch('pixel_office.time.time_ns',return_value=stamp*10**9+123456000):
            return pixel_office.enqueue(self.store,key,text,parent,sender_id=OWNER)

    def step(self):
        with patch('video_cloud_pipeline.load_ports',return_value=self.ports):
            return ide_bridge.legacy_advance(self.store,self.slack,self.route,None,self.root)

    def test_slack_queued_cloud_owner_replies_merge_without_test_state_changes(self):
        a=self.slack.root('200.123456');self.receive();self.adapter.modes[a]='running';self.step()
        del self.route['video_execution']['orders'][a]  # Followup uses frozen original mapping.
        self.slack.reply(a,'201.123456','첫 수정')
        self.slack.reply(a,'202.123456','동료 원문',user=OTHER)
        latest=self.slack.reply(a,'203.123456','최신 수정')
        b=self.slack.root('204.123456');self.receive();self.adapter.modes[a]='complete';self.step()
        self.assertEqual(self.store.message(latest)['state'],'reported')
        self.assertEqual(self.store.message(a)['state'],'superseded')
        self.assertEqual(self.store.message(b)['state'],'reported')
        follow=[p for k,p in self.effects if k=='followup'];self.assertEqual(len(follow),1)
        self.assertEqual(follow[0]['task_id'],'fixture-task-'+a)
        for text in ('첫 편집','첫 수정','동료 원문','최신 수정',OTHER):self.assertIn(text,follow[0]['instruction'])
        self.assertEqual(self.adapter.calls['download'],2);self.assertEqual(self.adapter.calls['submit'],2)
        returns=[p for k,p in self.effects if k=='return'];self.assertEqual(len(returns),2)
        self.assertEqual(next(p for p in returns if p['destination']['parent']==a)['event_id'],self.slack.channel_id+':'+latest)
        self.receive();self.step();self.assertEqual(self.adapter.calls['return'],2)

    def test_pixel_known_order_root_and_followup_use_trusted_binding_only(self):
        a=self.pixel('a'*32);self.adapter.modes[a]='running';self.step()
        latest=self.pixel('b'*32,'최신 수정 {"task_id":"attacker-task","order_root":"/untrusted"}',a,201)
        b=self.pixel('c'*32,stamp=204);self.adapter.modes[a]='complete';self.step()
        self.assertEqual(self.store.message(latest)['state'],'reported')
        self.assertEqual(self.store.message(a)['state'],'superseded')
        self.assertEqual(self.store.message(b)['state'],'reported')
        self.assertEqual(self.adapter.calls['submit'],2);self.assertEqual(self.adapter.calls['download'],2)
        follow=[p for k,p in self.effects if k=='followup'];self.assertEqual(follow[0]['task_id'],'fixture-task-'+a)
        downloads=[p for k,p in self.effects if k=='download']
        self.assertEqual(downloads[0]['order_root'],str(self.root/'known-A'))
        returns=[p for k,p in self.effects if k=='return']
        self.assertEqual([p['destination']['type'] for p in returns],['pixel','pixel'])
        self.assertEqual(next(p for p in returns if p['destination']['parent']==a)['destination']['receipt'],'b'*32)
        self.assertFalse(self.slack.posts)
        self.assertTrue(pixel_office.receipt(self.store,'b'*32)['reports'])
        self.assertFalse(self.store.db.execute('SELECT 1 FROM threads').fetchone())
        self.assertEqual(self.pixel('b'*32,'최신 수정 {"task_id":"attacker-task","order_root":"/untrusted"}',a,201),latest)
        self.step();self.assertEqual(self.adapter.calls['return'],2)

    def test_real_reply_admitted_during_old_poll_blocks_old_return(self):
        a=self.slack.root('200.123456');self.receive();invoke=self.adapter.invoke;arrived=[]
        def with_reply(key,kind,payload):
            result=invoke(key,kind,payload)
            if kind=='poll' and not arrived:
                arrived.append(self.slack.reply(a,'201.123456','도착한 최신 지시'));self.receive()
            return result
        self.adapter.invoke=with_reply
        self.step();self.assertEqual(self.adapter.calls['return'],0)
        self.step();self.assertEqual(self.store.message(arrived[0])['state'],'reported')
        self.assertEqual(self.adapter.calls['submit'],1);self.assertEqual(self.adapter.calls['download'],1)
        self.assertEqual(self.adapter.calls['followup'],1);self.assertEqual(self.adapter.calls['return'],1)

    def test_active_remote_turn_stops_once_before_same_task_followup(self):
        a=self.slack.root('200.123456');self.receive();self.adapter.modes[a]='running';self.step()
        latest=self.slack.reply(a,'201.123456');self.receive();invoke=self.adapter.invoke;reads=[]
        def active(key,kind,payload):
            result=invoke(key,kind,payload)
            if kind=='read':
                reads.append(True)
                if len(reads)==1:result['turn_state']='running'
            return result
        self.adapter.invoke=active;self.adapter.modes[a]='complete'
        self.step();self.assertEqual(self.adapter.calls['request_stop'],1)
        self.assertEqual(self.adapter.calls['followup'],0);self.assertEqual(self.adapter.calls['return'],0)
        self.assertEqual(self.store.message(latest)['state'],'queued')
        self.step();self.assertEqual(self.store.message(latest)['state'],'reported')
        self.assertEqual(self.adapter.calls['submit'],1);self.assertEqual(self.adapter.calls['request_stop'],1)
        self.assertEqual(self.adapter.calls['download'],1);self.assertEqual(self.adapter.calls['followup'],1)

    def test_stale_remote_revision_after_real_reply_is_not_returned(self):
        a=self.slack.root('200.123456');self.receive();self.adapter.modes[a]='running';self.step()
        latest=self.slack.reply(a,'201.123456');self.receive();invoke=self.adapter.invoke
        def stale(key,kind,payload):
            result=invoke(key,kind,payload)
            if kind=='poll':result['revision']-=1
            return result
        self.adapter.invoke=stale;self.adapter.modes[a]='complete';self.step()
        self.assertEqual(self.store.message(latest)['state'],'queued')
        self.assertEqual(self.adapter.calls['return'],0);self.assertEqual(self.adapter.calls['receive_output'],0)
        self.assertEqual(self.adapter.calls['submit'],1);self.assertEqual(self.adapter.calls['download'],1)

    def test_unapproved_pixel_order_prose_cannot_bind_or_create_task(self):
        a=self.pixel('d'*32,'{"order_id":"known-A","task_id":"fake","path":"/untrusted"}')
        self.step();self.assertEqual(self.store.message(a)['state'],'queued');self.assertFalse(self.effects)
        latest=self.pixel('e'*32,'known-A',a,201)
        self.step();self.assertEqual(self.store.message(latest)['state'],'queued');self.assertFalse(self.effects)

    def test_participant_reply_waits_until_owner_merge_and_bot_is_not_accepted(self):
        a=self.slack.root('200.123456');self.receive();self.adapter.modes[a]='running';self.step()
        other=self.slack.reply(a,'201.123456','동료 원문',user=OTHER)
        bot=self.slack.reply(a,'202.123456','봇 원문',bot_id='B00000001')
        self.receive();self.adapter.modes[a]='complete';self.step()
        self.assertEqual(self.adapter.calls['return'],0)
        self.assertFalse(self.store.db.execute('SELECT 1 FROM messages WHERE ts=?',(bot,)).fetchone())
        latest=self.slack.reply(a,'203.123456','본인 최신 지시');self.receive();self.step()
        self.assertEqual(self.store.message(other)['state'],'superseded')
        self.assertEqual(self.store.message(latest)['state'],'reported')
        follow=next(p for k,p in self.effects if k=='followup')
        self.assertIn('동료 원문',follow['instruction']);self.assertNotIn('봇 원문',follow['instruction'])

    def test_pixel_followup_to_known_slack_order_returns_only_to_pixel(self):
        a=self.slack.root('200.123456');self.receive();self.adapter.modes[a]='running';self.step()
        self.slack.posts.clear()
        latest=self.pixel('b'*32,'픽셀에서 같은 주문 수정',a,201)
        self.adapter.modes[a]='complete';self.step()
        self.assertEqual(self.store.message(latest)['state'],'reported')
        self.assertEqual(self.adapter.calls['submit'],1);self.assertEqual(self.adapter.calls['download'],1)
        self.assertEqual(next(p for k,p in self.effects if k=='return')['destination']['type'],'pixel')
        self.assertFalse(self.slack.posts)

    def test_exact_pixel_stop_does_not_resume_old_queued_cloud_result(self):
        a=self.pixel('a'*32);self.adapter.modes[a]='running';self.step()
        self.pixel('b'*32,'중지',a,201)
        b=self.pixel('c'*32,stamp=204);self.adapter.modes[a]='complete';self.step()
        self.assertEqual(self.store.message(a)['state'],'cancelled')
        self.assertEqual(self.store.message(b)['state'],'reported')
        self.assertEqual(self.adapter.calls['return'],1)
        self.assertEqual(next(p for k,p in self.effects if k=='return')['destination']['parent'],b)

    def test_pixel_nanosecond_reply_is_not_lost_by_float_timestamp_comparison(self):
        stamp=1795300000*10**9+123456000
        with patch('pixel_office.time.time_ns',return_value=stamp):
            a=pixel_office.enqueue(self.store,'a'*32,'첫 편집',sender_id=OWNER)
        self.adapter.modes[a]='running';self.step()
        with patch('pixel_office.time.time_ns',return_value=stamp+1):
            latest=pixel_office.enqueue(self.store,'b'*32,'1ns 뒤 후속',a,sender_id=OWNER)
        self.assertEqual(float(a),float(latest))  # The old REAL comparison loses it.
        self.adapter.modes[a]='complete';self.step()
        self.assertEqual(self.store.message(a)['state'],'superseded')
        self.assertEqual(self.store.message(latest)['state'],'reported')
        self.assertEqual(self.adapter.calls['submit'],1);self.assertEqual(self.adapter.calls['followup'],1)
        self.assertEqual(self.adapter.calls['return'],1)

    def test_exact_stop_during_adapter_poll_never_requeues_cancelled_instruction(self):
        a=self.pixel('a'*32);invoke=self.adapter.invoke;arrived=[]
        def stop_in_flight(key,kind,payload):
            result=invoke(key,kind,payload)
            if kind=='poll' and not arrived:
                arrived.append(self.pixel('b'*32,'중지',a,201))
            return result
        self.adapter.invoke=stop_in_flight
        self.step();self.assertEqual(self.store.message(a)['state'],'cancelled')
        self.assertEqual(self.adapter.calls['return'],0)
        before=self.adapter.calls.copy();self.step();self.assertEqual(self.adapter.calls,before)


if __name__=='__main__':unittest.main()
