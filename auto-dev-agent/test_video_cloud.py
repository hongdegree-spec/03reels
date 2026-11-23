import copy
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

from video_cloud import Ledger, file_identity, local_instructions, select_downloader, title_for


class VideoCloudTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.ledger = Ledger(self.root / 'handoff.sqlite3')
        self.request = dict(event_id='slack:1', scope=dict(client_id='client-a', video_id='05', order_id='123.456'),
                            client='꽃나음', subject='생리 중 다이어트', instruction='영상편집',
                            destination=dict(type='slack', channel='C0CDRTGJU1K', parent='123.456'),
                            authenticated=True, sender_id='verified-fixture-user')
        self.video_id = self.ledger.intake(**self.request)['video_id']
        self.file = dict(library_file_id='libfile_fixture', file_id='file_fixture', name='input.zip',
                         version=0, bytes=20, sha256='a'*64)

    def tearDown(self):
        self.ledger.close()
        self.tmp.cleanup()

    def submit(self):
        p = dict(title=title_for('꽃나음', '05', '생리 중 다이어트'), environment_id='fixture', input=self.file)
        a = self.ledger.claim(self.video_id, 'submit', p)
        return a, p

    def submitted(self):
        a, p = self.submit()
        receipt = dict(confirmed=True, evidence='official task read', task_id='remote-1', title=p['title'], runtime='codexCloud')
        self.ledger.acknowledge(a['action_id'], receipt)
        return a, receipt

    def reviewed(self, limits=False):
        self.submitted()
        proof = dict(task_id='remote-1', engine='ffmpeg', remote_runtime_verified=True,
                     local_render_count=0, hyperframes_count=0, guide_report='bound-guide',
                     source_binding='bound-source', visual_sync_checked=True, whole_audio_asr=True,
                     listened=not limits, decision='review_ready_with_limits' if limits else 'review_ready',
                     output=self.file, audio_tool_unsupported=limits, limitations=['청취 미실행'] if limits else [])
        self.ledger.review(self.video_id, 1, proof)
        return proof

    def test_title_and_korean_status(self):
        s = self.ledger.status(self.video_id)
        self.assertEqual(s['title'], '[영상편집] 꽃나음 05 | 생리 중 다이어트')
        self.assertEqual(s['status'], '접수')

    def test_duplicate_ingress_after_restart(self):
        self.ledger.close()
        self.ledger = Ledger(self.root / 'handoff.sqlite3')
        self.assertTrue(self.ledger.intake(**self.request)['duplicate'])

    def test_duplicate_changed_body_denied(self):
        with self.assertRaises(ValueError):
            self.ledger.intake(**{**self.request, 'instruction':'다른 지시'})

    def test_same_video_followup_reuses_task(self):
        self.submitted()
        r = self.ledger.intake(**{**self.request, 'event_id':'slack:2', 'instruction':'자막 수정'})
        self.assertEqual(r['video_id'], self.video_id)
        self.assertEqual(self.ledger.status(self.video_id)['task_id'], 'remote-1')
        a = self.ledger.claim(self.video_id, 'followup', dict(task_id='remote-1', previous_turn_stopped=True))
        self.assertTrue(a['execute'])

    def test_pixel_destination_preserved(self):
        request = {**self.request, 'event_id':'pixel:1', 'scope':{**self.request['scope'], 'order_id':'789.123'},
                   'destination':dict(type='pixel', parent='789.123', receipt='b'*32)}
        r = self.ledger.intake(**request)
        self.assertNotEqual(r['video_id'], self.video_id)
        body = self.ledger.db.execute('SELECT body FROM events WHERE id=?', ('pixel:1',)).fetchone()[0]
        self.assertIn('pixel', body)

    def test_wrong_slack_destination_denied(self):
        with self.assertRaises(ValueError):
            self.ledger.intake(**{**self.request, 'destination':dict(type='slack', channel='OTHER', parent='123.456')})

    def test_unauthenticated_denied(self):
        with self.assertRaises(ValueError):
            self.ledger.intake(**{**self.request, 'authenticated':False})

    def test_legacy_stopped_held_running_uncertain_denied(self):
        for state in ('stopped', 'held', 'cancelled', 'running', 'uncertain'):
            with self.subTest(state=state), self.assertRaises(ValueError):
                self.ledger.intake(**self.request, legacy_state=state)

    def test_submit_uncertain_never_repeated(self):
        a, p = self.submit()
        self.assertFalse(self.ledger.claim(self.video_id, 'submit', p)['execute'])
        self.ledger.intake(**{**self.request, 'event_id':'slack:2', 'instruction':'상태'})
        with self.assertRaises(ValueError):
            self.ledger.claim(self.video_id, 'submit', p)

    def test_submit_race_executes_once(self):
        # Fetch shared immutable input outside threads; connections remain thread-local.
        title = self.ledger.status(self.video_id)['title']
        def operation(_):
            ledger = Ledger(self.root / 'handoff.sqlite3')
            try:
                return ledger.claim(self.video_id, 'submit', dict(title=title, environment_id='fixture', input=self.file))['execute']
            finally:
                ledger.close()
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(operation, range(2))), [False, True])

    def test_prompt_title_not_enough(self):
        a, p = self.submit()
        with self.assertRaises(ValueError):
            self.ledger.acknowledge(a['action_id'], dict(confirmed=True, evidence='prompt first line',
                                    task_id='id', title='Auto generated wrong title', runtime='codexCloud'))

    def test_receipt_replay_and_collision(self):
        a, r = self.submitted()
        self.ledger.acknowledge(a['action_id'], r)
        with self.assertRaises(ValueError):
            self.ledger.acknowledge(a['action_id'], {**r, 'task_id':'another'})

    def test_late_receipt_cannot_revive_stop(self):
        a, p = self.submit()
        self.ledger.intake(**{**self.request, 'event_id':'stop', 'instruction':'중지'})
        self.ledger.acknowledge(a['action_id'], dict(confirmed=True, evidence='read', task_id='id', title=p['title'], runtime='codexCloud'))
        self.assertEqual(self.ledger.status(self.video_id)['status'], '중지')
        with self.assertRaises(ValueError):
            self.ledger.intake(**{**self.request, 'event_id':'auto', 'instruction':'다시'})

    def test_new_instruction_invalidates_prepared_action(self):
        a, p = self.submit()
        self.assertEqual(self.ledger.preflight(a['action_id'])['revision'], 1)
        self.ledger.intake(**{**self.request,'event_id':'new','instruction':'샘플만'})
        with self.assertRaises(ValueError):
            self.ledger.preflight(a['action_id'])

    def test_stale_review_and_local_renderer_denied(self):
        proof = self.reviewed()
        self.ledger.intake(**{**self.request, 'event_id':'new', 'instruction':'새 자막'})
        with self.assertRaises(ValueError):
            self.ledger.review(self.video_id, 1, proof)
        with self.assertRaises(ValueError):
            self.ledger.claim(self.video_id, 'return', dict(event_id='slack:1', destination=self.request['destination'], output=self.file))

    def test_local_render_and_missing_asr_denied(self):
        proof = self.reviewed()
        for field, value in [('local_render_count',1), ('hyperframes_count',1), ('whole_audio_asr',False)]:
            self.ledger.db.execute("UPDATE videos SET state='remote_running' WHERE id=?", (self.video_id,))
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.ledger.review(self.video_id, 1, {**proof, field:value})

    def test_limits_preserved_and_return_same_file(self):
        self.reviewed(limits=True)
        payload = dict(event_id='slack:1', destination=self.request['destination'], output=self.file)
        wrong = copy.deepcopy(payload)
        wrong['output']['sha256'] = 'c'*64
        with self.assertRaises(ValueError):
            self.ledger.claim(self.video_id, 'return', wrong)
        a = self.ledger.claim(self.video_id, 'return', payload)
        self.ledger.acknowledge(a['action_id'], dict(confirmed=True,evidence='attachment read',
                                destination=payload['destination'],sha256=self.file['sha256']))
        self.assertEqual(self.ledger.status(self.video_id)['status'], '결과 전달 확인')

    def test_mac_preferred_windows_only_when_proven(self):
        pc = dict(id='pc',platform='windows',connected=True,download_verified=False,evidence='')
        mac = dict(id='mac',platform='mac',connected=True,download_verified=True,evidence='actual receipt')
        self.assertEqual(select_downloader([pc,mac]), 'mac')
        self.assertIsNone(select_downloader([pc]))
        self.assertEqual(select_downloader([{**pc,'download_verified':True,'evidence':'actual Windows receipt'}]), 'pc')

    def mapping(self):
        return dict(**self.request['scope'], file_id='drive-fixture',parent_id='folder-fixture',
                    order_root=str(self.root), destination='source/input.mp4',role='original',device_id='mac',evidence='metadata fixture')

    def test_download_uncertain_and_dialog_overlap(self):
        a = self.ledger.claim(self.video_id,'download',self.mapping())
        self.assertFalse(self.ledger.claim(self.video_id,'download',self.mapping())['execute'])
        other = {**self.request,'event_id':'other','scope':{**self.request['scope'],'video_id':'06'}}
        vid = self.ledger.intake(**other)['video_id']
        with self.assertRaises(ValueError):
            self.ledger.claim(vid,'download',{**self.mapping(),'video_id':'06','file_id':'other'})

    def test_completed_download_reused_without_hash_or_decoder(self):
        p = self.mapping()
        a = self.ledger.claim(self.video_id,'download',p)
        target = self.root / p['destination']
        target.parent.mkdir()
        target.write_bytes(b'fixture')
        r = dict(confirmed=True,evidence='completed download fixture',file_id=p['file_id'],completed=True,
                 destination=p['destination'],bytes=7,sha256='a'*64,file_identity=file_identity(target),local_path=str(target))
        self.ledger.acknowledge(a['action_id'],r)
        self.ledger.intake(**{**self.request,'event_id':'followup','instruction':'수정'})
        self.assertFalse(self.ledger.claim(self.video_id,'download',p)['execute'])
        target.write_bytes(b'changed')
        with self.assertRaises(ValueError):
            self.ledger.claim(self.video_id,'download',p)

    def test_download_scope_and_traversal(self):
        for change in ({'video_id':'06'},{'destination':'../other.mp4'},{'destination':'/tmp/other'}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.ledger.claim(self.video_id,'download',{**self.mapping(),**change})

    def test_policy_hook_for_both_ingress_types(self):
        self.assertEqual(local_instructions({'label':'영상편집'}), '')
        self.assertEqual(local_instructions({'label':'개발지시','video_execution':{'mode':'cloud_ffmpeg'}}), '')
        text=local_instructions({'label':'영상편집','video_execution':{'mode':'cloud_ffmpeg'}})
        self.assertIn('로컬 전사',text)
        self.assertIn('원래 Slack 스레드/픽셀',text)

    def test_actual_worker_prompt_hook_for_slack_and_pixel_fixtures(self):
        import headless_codex
        from slack_dev import Store
        store = Store(self.root/'queue')
        route = dict(label='영상편집', video_execution={'mode':'cloud_ffmpeg'})
        try:
            for n, origin in enumerate(('slack', 'pixel_owner')):
                proc = Mock(pid=900000+n)
                row = dict(ts=f'200.{n}',parent=f'200.{n}',origin=origin)
                with patch.object(headless_codex,'binary',return_value='/fake/codex'),patch.object(headless_codex.subprocess,'Popen',return_value=proc):
                    m = headless_codex.start(store,route,row,'fixture instruction',self.root/'result.json')
                text = (Path(m['job_dir'])/'prompt.md').read_text()
                self.assertIn('로컬 전사',text)
                self.assertIn('원래 Slack 스레드/픽셀',text)
                headless_codex.PROCESSES.pop(proc.pid,None)
        finally:
            store.close()


if __name__ == '__main__':
    unittest.main()
