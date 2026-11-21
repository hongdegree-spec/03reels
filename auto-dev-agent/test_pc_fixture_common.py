"""Offline production-contract regression: no live Slack or Windows transport."""
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import channel_ownership
import direct_slack
import ide_bridge
import pc_fixture as pc
from slack_dev import Slack, Store

TEAM, OWNER = 'T012345678', 'U012345678'
CONFIG = {'team_id':TEAM, 'channel_id':pc.CHANNEL, 'approver_id':OWNER}
ROUTE = {'slack':CONFIG, pc.ACTIVATION:'100.01'}


class FixtureCommonTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.store = Store(self.path)
        self.addCleanup(lambda:self.store.close())

    def accept(self, text, ts, *, actor=OWNER, parent=None, after='100.01'):
        row = {'ts':ts,'user':actor,'text':text,**({'thread_ts':parent} if parent else {})}
        with self.store.db:
            fresh = self.store.accept(row,OWNER,'100.00',{OWNER,actor},channel=pc.CHANNEL,pc_after=after)
        if fresh:
            self.store.change(ts,acked=1)
        return fresh

    def test_source_defaults_mac_and_old_receiver_cannot_open_state_or_slack(self):
        self.assertEqual(channel_ownership.owner('C0C6JKKBCHH'),'mac')
        self.assertEqual(channel_ownership.owner(pc.CHANNEL),'mac')
        with patch('direct_slack.load_config') as config, patch('direct_slack.DirectSlack') as slack:
            for mode in ('doctor','run','once'):
                with patch('sys.argv',['direct_slack',mode]), self.assertRaisesRegex(ValueError,'on hold'):
                    direct_slack.main()
            config.assert_not_called()
            slack.assert_not_called()
        cfg = {'state_directory':str(self.path/'missing'),'enabled':True,'source_revision':pc.PIN}
        out = io.StringIO()
        with patch('direct_slack.load_config',return_value=cfg), patch('sys.argv',['direct_slack','status']), redirect_stdout(out):
            direct_slack.main()
        self.assertFalse((self.path/'missing').exists())
        self.assertIn('"held": true',out.getvalue())
        self.assertEqual(direct_slack.tick({'enabled':True},None,None,None),{'state':'legacy_direct_hold'})
        stale = dict(ROUTE,execution_target='pc')
        with patch.object(channel_ownership,'local_device',return_value='mac'):
            self.assertTrue(ide_bridge.local_route(ROUTE))
            self.assertFalse(ide_bridge.local_route(stale))


    def test_mac_default_pc_disabled_prior_and_denied_never_replay_as_mac(self):
        self.accept('버전 확인','101.01')
        self.accept('PC에서 실행: 버전 확인','102.01',after=None)
        self.accept('PC에서 실행: 버전 확인','103.01',after='103.01')
        self.accept('PC에서 실행: 버전 확인','104.01',actor='UABCDEFGHI')
        self.accept('PC에서 실행: 실제 개발','105.01')
        self.accept('PC에서 실행: 버전 확인','106.01',parent='101.01')
        self.accept('PC에서 실행: 버전 확인','107.01')
        self.accept('버전 확인','108.01',parent='107.01')
        self.assertEqual([r['ts'] for r in ide_bridge.eligible_queue(self.store,ROUTE)],['101.01'])
        self.assertTrue(all(self.store.message(n)['state']==pc.BLOCKED for n in
                            ('102.01','103.01','104.01','105.01','106.01')))
        self.assertEqual(self.store.message('108.01')['state'],pc.WAITING)
        self.assertIsNone(pc.claim(self.store,ROUTE,'108.01','pc',ready=True))

    def test_reopen_after_claim_and_slack_send_ambiguity_no_second_send(self):
        self.assertTrue(self.accept('PC에서 실행: 버전 확인','101.01'))
        self.assertFalse(self.accept('PC에서 실행: 버전 확인','101.01'))
        self.assertIsNone(pc.claim(self.store,ROUTE,'101.01','pc'))
        proof = pc.claim(self.store,ROUTE,'101.01','pc',ready=True)
        self.store.close()
        self.store = Store(self.path)
        self.assertIsNone(pc.claim(self.store,ROUTE,'101.01','pc',ready=True))
        pc.uncertain(self.store,'101.01',proof)
        result = dict(platform='win32',node='v24.22.1',fixture=pc.FIXTURE,
                      revision=pc.PIN,manifest_sha256=pc.MANIFEST)
        with self.assertRaisesRegex(ValueError,'claim mismatch'):
            pc.complete(self.store,ROUTE,'101.01',{**proof,'worker':'wrong'},result)
        pc.complete(self.store,ROUTE,'101.01',proof,result)
        pc.complete(self.store,ROUTE,'101.01',proof,result)
        outbox = self.path/'outbox.sqlite3'
        slack = Slack(CONFIG,outbox)
        accepted = []
        def ambiguous(method,payload):
            self.assertEqual(method,'chat.postMessage')
            self.assertEqual(payload['thread_ts'],'101.01')
            accepted.append({**payload,'ts':'111.01'})
            raise RuntimeError('unconfirmed')
        with patch.object(slack,'call',side_effect=ambiguous), self.assertRaisesRegex(RuntimeError,'unconfirmed'):
            pc.publish_ready(self.store,slack,ROUTE)
        slack.close()
        self.store.close()
        self.store = Store(self.path)
        slack = Slack(CONFIG,outbox)
        try:
            with patch.object(slack,'replies',return_value=accepted), patch.object(slack,'call') as post:
                self.assertEqual(pc.publish_ready(self.store,slack,ROUTE),1)
                self.assertEqual(pc.publish_ready(self.store,slack,ROUTE),0)
                post.assert_not_called()
            self.assertEqual(self.store.message('101.01')['state'],'reported')
        finally:
            slack.close()
