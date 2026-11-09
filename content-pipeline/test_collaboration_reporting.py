import fcntl
import json
import sqlite3
from datetime import datetime
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from collaboration_reporting import report_current, report_snapshot, reconcile, start_reporting, read_ide_instruction
from jobs import Jobs
from slack_api import Slack

CFG = {'team_id': 'T1234567890', 'channel_id': 'C1234567890', 'approver_id': 'U1234567890'}
PID = '00000000-0000-4000-8000-000000000001'
SOURCE = 'source'


class ReportingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
        self.config = self.root / 'slack.json'; self.config.write_text(json.dumps({'slack': CFG}))
        self.outbox = self.root / 'outbox.sqlite3'
        self.jobs = Jobs(self.root / 'jobs.sqlite3')
        self.page = {'id': PID, 'properties': {'작업명': '원고작성', '클라이언트': '최태영',
                                              '콘텐츠': '', '작업 상태': '진행 중'}}
        self.rid = self.jobs.observe(self.page, [PID], 'new')['run_id']
        self.jobs.link_script(PID, '최태영', SOURCE, {'channel_id': CFG['channel_id'],
                              'user_id': CFG['approver_id'], 'thread_id': '100.1'}, {})
        self.calls = []
        def call(method, payload=None):
            self.calls.append((method, payload))
            return {'channel': CFG['channel_id'], 'ts': f'200.{len(self.calls):06d}'}
        api_patch = patch.object(Slack, 'call', side_effect=call)
        self.api = api_patch.start(); self.addCleanup(api_patch.stop)
        # Test transport must never load a credential even if another test changes mocks.
        credential_patch = patch('slack_api.token', side_effect=AssertionError('No test credentials'))
        credentials = credential_patch.start(); self.addCleanup(credential_patch.stop)
        self.addCleanup(credentials.assert_not_called)

    def tearDown(self):
        self.jobs.db.close(); self.tmp.cleanup()

    def send(self):
        return report_current(self.jobs, self.rid, config_path=self.config, outbox=self.outbox)

    def sync(self, limit=10):
        return reconcile(self.jobs, SOURCE, config_path=self.config, outbox=self.outbox, limit=limit)

    def topic(self):
        for stage in ('keywords', 'collection', 'selection', 'extraction'):
            self.jobs.advance(self.rid, stage)
        self.jobs.wait(self.rid, '세부 주제 승인 필요: 추천 제목. 원문·후보 정리는 보존하며 최종 작성은 시작하지 않습니다.')

    def test_topic_wait_is_a_question_and_not_an_error(self):
        self.topic(); self.send()
        text = self.calls[0][1]['text']
        self.assertIn('세부 주제 선택 대기', text)
        self.assertIn('추천 세부 주제: 추천 제목', text)
        self.assertIn('필요한 답변:', text)
        self.assertNotIn('차단 원인', text)
        self.assertNotIn('중단 원인', text)
        self.assertEqual(self.calls[0][1]['thread_ts'], '100.1')

    def test_manual_recovery_is_reported_by_idle_reconcile_without_resuming_writer(self):
        self.jobs.wait(self.rid, 'DATA 설정 연결이 없습니다.'); self.send()
        self.topic()
        before = self.jobs.get(self.rid)
        result = self.sync()
        self.assertEqual(result['attempted'], 1)
        self.assertEqual(len(self.calls), 2)
        self.assertIn('이전 중단 안내를 현재 실행 상태로 갱신', self.calls[-1][1]['text'])
        self.assertIn('세부 주제 선택 대기', self.calls[-1][1]['text'])
        self.assertEqual(self.jobs.get(self.rid), before)

    def test_repeated_identical_wait_and_restart_do_not_duplicate_reports(self):
        self.topic(); self.send()
        self.jobs.wait(self.rid, self.jobs.get(self.rid)['error'])
        self.jobs.db.close(); self.jobs = Jobs(self.root / 'jobs.sqlite3')
        self.assertEqual(self.send()['state'], 'reused')
        self.assertEqual(self.sync()['attempted'], 0)
        self.assertEqual(len(self.calls), 1)

    def test_error_change_in_same_stage_does_not_collide_with_old_outbox_key(self):
        self.jobs.wait(self.rid, '설정 없음'); self.send()
        self.jobs.wait(self.rid, '브라우저 접근 오류'); self.send()
        self.assertEqual(len(self.calls), 2)
        self.assertIn('브라우저 접근 오류', self.calls[-1][1]['text'])

    def test_same_error_after_explicit_resume_is_a_new_event(self):
        self.jobs.advance(self.rid, 'keywords')
        self.jobs.wait(self.rid, '접근 오류'); self.send()
        self.jobs.resume(self.rid, '복구 확인'); self.send()
        self.jobs.wait(self.rid, '접근 오류'); self.send()
        self.assertEqual(len(self.calls), 3)
        self.assertIn('진행 중', self.calls[1][1]['text'])

    def test_ambiguous_post_is_reconciled_not_resent(self):
        self.api.side_effect = RuntimeError('response lost')
        self.assertEqual(self.send()['state'], 'report_pending')
        payload = self.api.call_args.args[1]
        self.api.side_effect = None
        self.api.return_value = {'messages': [{'ts': '200.1', 'text': payload['text'], 'blocks': payload['blocks']}]}
        self.assertEqual(self.sync()['results'][0]['state'], 'reported')
        self.assertEqual([c.args[0] for c in self.api.call_args_list], ['chat.postMessage', 'conversations.replies'])

    def test_unconfirmed_post_stops_after_three_failures_and_preserves_job(self):
        before = self.jobs.get(self.rid)
        self.api.side_effect = RuntimeError('response lost')
        self.send()
        self.api.side_effect = None; self.api.return_value = {'messages': []}
        self.sync(); self.sync()
        self.assertEqual(self.sync()['results'][0]['state'], 'report_blocked')
        self.assertEqual(self.api.call_count, 3)
        self.assertEqual(self.jobs.get(self.rid), before)

    def test_failure_in_one_report_does_not_block_another(self):
        p = {**self.page, 'id': '00000000-0000-4000-8000-000000000002'}
        r2 = self.jobs.observe(p, [p['id']], 'next')['run_id']
        self.jobs.link_script(p['id'], '최태영', SOURCE, {'channel_id': CFG['channel_id'],
                              'user_id': CFG['approver_id'], 'thread_id': '100.2'}, {})
        self.api.side_effect = [RuntimeError('response lost'), {'channel': CFG['channel_id'], 'ts': '200.1'}]
        result = self.sync()
        self.assertEqual([x['state'] for x in result['results']], ['report_pending', 'reported'])
        self.assertEqual({x['run_id'] for x in result['results']}, {self.rid, r2})

    def test_scope_checked_before_post_or_credentials(self):
        cfg = {**CFG, 'approver_id': 'U0987654321'}
        self.config.write_text(json.dumps({'slack': cfg}))
        with self.assertRaises(ValueError): self.send()
        self.api.assert_not_called()

    def test_report_lock_prevents_concurrent_posts(self):
        with self.outbox.with_suffix('.report.lock').open('a+') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(self.send()['state'], 'report_busy')
        self.api.assert_not_called()

    def test_only_latest_run_and_bounded_number_are_reported(self):
        self.jobs.cancel(self.rid, 'old run')
        latest = self.jobs.observe(self.page, [PID], 'next')['run_id']
        result = self.sync(limit=1)
        self.assertEqual([r['run_id'] for r in result['results']], [latest])
        self.assertEqual(self.api.call_count, 1)
        self.assertEqual(self.send()['state'], 'superseded')
        with self.assertRaises(ValueError): self.sync(limit=100)

    def test_history_terminal_run_not_broadcast_on_first_sync(self):
        for stage in ('keywords', 'collection', 'selection', 'extraction', 'writing', 'saving', 'verified'):
            self.jobs.advance(self.rid, stage)
        self.assertEqual(self.sync()['attempted'], 0)
        self.api.assert_not_called()

    def test_completion_after_prior_report_is_reconciled(self):
        self.send()
        for stage in ('keywords', 'collection', 'selection', 'extraction', 'writing', 'saving', 'verified'):
            self.jobs.advance(self.rid, stage)
        self.sync()
        self.assertIn('작성 완료', self.calls[-1][1]['text'])
        self.assertEqual(len(self.calls), 2)

    def test_sent_start_receipt_can_restore_missing_thread_link(self):
        self.jobs.db.execute('DELETE FROM script_links'); self.jobs.db.commit()
        p = {**self.page, 'reel_number': 27, 'data_source_id': SOURCE, 'url': 'https://app.notion.com/p/' + PID}
        text = '[최태영] 릴스27 원고 진행하겠습니다.\n소재 확인부터 진행\n' + p['url']
        slack = Slack(CFG, self.outbox)
        slack.post('notion-start:' + self.rid, text); slack.close()
        self.api.reset_mock()
        start_reporting(self.jobs, self.jobs.get(self.rid), p, config_path=self.config, outbox=self.outbox)
        self.assertIsNotNone(self.jobs.script_link(PID))
        self.api.assert_not_called()

    def test_legacy_wait_uses_verified_newer_result_and_rejects_wrong_context(self):
        self.jobs.wait(self.rid, '옛 주제 선택 대기; 최신 자료 연결 미완료')
        run = self.jobs.get(self.rid); before = dict(run)
        linked = self.jobs.script_link(PID)
        here = self.root / 'project' / 'content-pipeline'; here.mkdir(parents=True)
        path = here.parent / 'auto-dev-agent' / 'ide-bridge-state' / CFG['channel_id'] / 'inbox.sqlite3'
        path.parent.mkdir(parents=True)
        with sqlite3.connect(path) as db:
            db.executescript('CREATE TABLE messages(ts TEXT,parent TEXT,state TEXT,result TEXT,text TEXT); CREATE TABLE meta(key TEXT,value TEXT);')
            ts = str(datetime.fromisoformat(run['updated_at']).timestamp() + 10)
            db.execute('INSERT INTO messages VALUES(?,?,?,?,?)', (ts, '100.1', 'reported',
                       json.dumps({'state': 'done', 'summary': '후속 원고 저장·재조회 검증 완료'}), '원고 반영'))
            context = {'page_id': PID, 'channel_id': CFG['channel_id'], 'parent': '100.1'}
            db.execute('INSERT INTO meta VALUES(?,?)', ('pipeline_context:100.1', json.dumps(context)))
        with patch('collaboration_reporting.HERE', here):
            snapshot = report_snapshot(self.jobs, self.rid)
            self.assertIn('지시 반영 완료', snapshot['text'])
            self.assertNotIn('최신 자료 연결 미완료', snapshot['text'])
            self.assertEqual(self.jobs.get(self.rid), before)
            with sqlite3.connect(path) as db:
                db.execute('UPDATE meta SET value=?', (json.dumps({**context, 'page_id': 'other-page'}),))
            self.assertIsNone(read_ide_instruction(linked, run))
            self.assertIsNone(read_ide_instruction(linked, {**run, 'state': 'complete'}))

    def test_newer_same_thread_ide_reply_replaces_old_approval_question_without_approving(self):
        self.topic(); before = self.jobs.get(self.rid)
        reply = {'state': 'ide_running', 'ts': '300.1', 'text': '비염 약국 방향으로 다시 수집', 'result_data': {}}
        with patch('collaboration_reporting.read_ide_instruction', return_value=reply):
            self.send()
        text = self.calls[0][1]['text']
        self.assertIn('새 답변 반영 중', text)
        self.assertNotIn('이 추천 주제로 진행할까요', text)
        self.assertEqual(self.jobs.get(self.rid), before)

    def test_newer_reply_waiting_and_completed_results_are_distinct(self):
        self.topic()
        reply = {'state': 'queued', 'ts': '300.1', 'text': '숙취 약국 제품 조합', 'result_data': {}}
        with patch('collaboration_reporting.read_ide_instruction', return_value=reply): self.send()
        self.assertIn('실행 대기', self.calls[-1][1]['text'])
        reply = {**reply, 'state': 'reported', 'result_data': {'state': 'needs_input', 'summary': '새 후보를 정리했습니다', 'question': '후보 A로 진행할까요?'}}
        with patch('collaboration_reporting.read_ide_instruction', return_value=reply): self.send()
        self.assertIn('새 지시의 필수 답변 대기', self.calls[-1][1]['text'])
        self.assertIn('후보 A로 진행할까요?', self.calls[-1][1]['text'])

    def test_final_overlay_keeps_actual_candidate_question_without_old_instruction_noise(self):
        self.topic(); before = self.jobs.get(self.rid)
        question = '추천안: 세금 50% 줄이는 업종의 이유와 숫자. ' + '선택 근거 ' * 110 + '이 안으로 확정할까요?'
        reply = {'state': 'reported', 'ts': '300.1', 'text': '이전 사용자 메시지',
                 'result_data': {'state': 'needs_input', 'summary': '후보 비교를 마쳤습니다.', 'question': question}}
        with patch('collaboration_reporting.read_ide_instruction', return_value=reply):
            result = report_snapshot(self.jobs, self.rid)
        self.assertIn(question, result['text'])
        self.assertIn('\n\n필요한 답변:', result['text'])
        for noise in ('접수 ID', '이전 사용자 메시지', '공통지침', '이전 추천 주제 질문'):
            self.assertNotIn(noise, result['text'])
        self.assertEqual(self.jobs.get(self.rid), before)


if __name__ == '__main__':
    unittest.main()
