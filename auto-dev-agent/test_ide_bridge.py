import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from ide_bridge import advance, _advance, job_prompt, new_public, thread_busy, tick, seed_pipeline_threads, adopt_current_turn, send_public, report_start, wait_report
from slack_dev import Store
from test_slack_dev import FakeSlack

THREAD = '11111111-1111-4111-8111-111111111111'


class IdeBridgeTests(unittest.TestCase):
    def bind_manual_chat(self):
        self.route.update(conversation_mode='slack_thread', orchestrator='claude', scheduling='thread_fifo',
            native_thread_bindings={'200.1': {'thread_id': '22222222-2222-4222-8222-222222222222',
                'cwd': str(self.root / 'manual-project'), 'authorization': '사용자 직접 연결 요청'}})
        return self.route['native_thread_bindings']['200.1']

    def test_manual_binding_routes_feedback_to_native_chat_and_reports_same_parent(self):
        binding = self.bind_manual_chat(); self.accept()
        panels = Mock()
        with patch('ide_bridge.start_claude') as claude:
            result = advance(self.store, self.slack, self.route, self.ipc, self.root, panels=panels, claude_slots=0)
        self.assertEqual(result['state'], 'started')
        self.assertEqual(self.ipc.start.call_args.args[0], binding['thread_id'])
        self.assertEqual(self.manifest()['cwd'], binding['cwd'])
        self.assertIn('root', self.patch.target.thread_source.call_args.kwargs)
        self.assertEqual(self.patch.target.thread_source.call_args.kwargs['root'], Path(binding['cwd']))
        self.assertIsNone(self.store.get_meta('ide_thread:200.1'))
        panels.create.assert_not_called(); claude.assert_not_called()
        Path(self.manifest()['result_file']).write_text(json.dumps(
            {'state':'done','summary':'점검 답변','verification':'검증','question':''}))
        self.record('event_msg', {'type':'task_started','turn_id':'native-turn'})
        self.record('event_msg', {'type':'task_complete','turn_id':'native-turn'})
        self.assertEqual(advance(self.store,self.slack,self.route,self.ipc,self.root,panels=panels)['state'],'reported')
        self.assertEqual(list(self.slack.sent.values())[-1][1], '200.1')

    def test_manual_binding_waits_for_direct_work_without_submitting_again(self):
        self.bind_manual_chat(); self.accept()
        self.record('event_msg', {'type':'task_started','turn_id':'direct-turn'})
        result = advance(self.store,self.slack,self.route,self.ipc,self.root,panels=Mock(),claude_slots=0)
        self.assertEqual(result['state'], 'waiting_for_ide_turn')
        self.ipc.start.assert_not_called()

    def test_manual_binding_rejects_another_slack_parents_chat(self):
        binding = self.bind_manual_chat(); self.accept()
        with self.store.db: self.store.set_meta('ide_thread:100.1', binding['thread_id'])
        with self.assertRaisesRegex(ValueError, '다른 Slack 스레드'):
            advance(self.store,self.slack,self.route,self.ipc,self.root,panels=Mock(),claude_slots=0)
        self.ipc.start.assert_not_called()

    def test_manual_binding_rejects_invalid_source_without_creating_chat(self):
        self.bind_manual_chat(); self.accept(); panels = Mock()
        with patch('ide_bridge.thread_source', side_effect=ValueError('wrong workspace')):
            with self.assertRaisesRegex(ValueError, 'wrong workspace'):
                advance(self.store,self.slack,self.route,self.ipc,self.root,panels=panels,claude_slots=0)
        panels.create.assert_not_called(); self.ipc.start.assert_not_called()

    def test_new_binding_preserves_current_running_manifest_and_continuation(self):
        self.accept(); self.start(); original = self.manifest()['thread_id']
        self.bind_manual_chat()
        advance(self.store,self.slack,self.route,self.ipc,self.root,panels=Mock(),claude_slots=0)
        self.assertEqual(self.manifest()['thread_id'], original)
        self.record('event_msg', {'type':'task_complete','turn_id':'native-turn'})
        with self.store.db: self.store.change('200.1', state='queued')
        self.ipc.start.reset_mock()
        advance(self.store,self.slack,self.route,self.ipc,self.root,panels=Mock(),claude_slots=0)
        self.assertEqual(self.ipc.start.call_args.args[0], original)

    def test_start_allowlist_preserves_other_pending_instructions(self):
        from ide_bridge import eligible_queue
        with self.store.db:
            for ts, parent in [('301.1', 'other'), ('302.1', 'target')]:
                self.store.db.execute("INSERT INTO messages(ts,parent,text,state,acked) VALUES(?,?,?,'queued',1)", (ts, parent, parent))
        self.assertEqual([r['ts'] for r in eligible_queue(self.store, {'start_thread_allowlist': ['target']})], ['302.1'])
        self.assertEqual(self.store.message('301.1')['state'], 'queued')
        self.assertEqual(eligible_queue(self.store, {'start_thread_allowlist': []}), [])
        self.assertIn('301.1', [r['ts'] for r in eligible_queue(self.store, {})])

    def test_fifo_uses_thread_creation_order_and_one_instruction_per_thread(self):
        from ide_bridge import advance_fifo_threads
        with self.store.db:
            for ts, parent in [('500.1','100.1'),('300.1','200.1'),('501.1','100.1')]:
                self.store.db.execute("INSERT INTO messages(ts,parent,text,state,acked) VALUES(?,?,?,'queued',1)", (ts,parent,parent))
            self.store.set_meta('ide_priority:300.1', '1')
        with patch('ide_bridge._advance', return_value={'state':'started'}) as dispatch:
            advance_fifo_threads(self.store,self.slack,{'native_parallel':2},self.ipc,self.root,Mock(),0)
        self.assertEqual([c.args[7] for c in dispatch.call_args_list], ['500.1','300.1'])

    def test_fifo_preserves_live_thread_and_admits_other_thread_without_project_wait(self):
        from ide_bridge import advance_fifo_threads
        with self.store.db:
            self.store.db.execute("INSERT INTO messages(ts,parent,text,state,acked) VALUES('250.1','100.1','live','ide_running',1)")
            self.store.set_meta('ide_job:250.1', '{}')
            for ts,parent in [('300.1','100.1'),('400.1','200.1')]:
                self.store.db.execute("INSERT INTO messages(ts,parent,text,state,acked) VALUES(?,?,?,'queued',1)", (ts,parent,parent))
        with patch('ide_bridge._advance', side_effect=[{'state':'ide_running'},{'state':'started'}]) as dispatch:
            advance_fifo_threads(self.store,self.slack,{'native_parallel':2},self.ipc,self.root,Mock(),0)
        self.assertEqual([c.args[7] for c in dispatch.call_args_list], ['250.1','400.1'])
        self.assertTrue(dispatch.call_args_list[-1].args[5])

    def test_fifo_does_not_exceed_native_capacity(self):
        from ide_bridge import advance_fifo_threads
        with self.store.db:
            self.store.db.execute("INSERT INTO messages(ts,parent,text,state,acked) VALUES('250.1','100.1','live','ide_running',1)")
            self.store.set_meta('ide_job:250.1', '{}')
            self.store.db.execute("INSERT INTO messages(ts,parent,text,state,acked) VALUES('300.1','200.1','wait','queued',1)")
        with patch('ide_bridge._advance', return_value={'state':'ide_running'}) as dispatch:
            advance_fifo_threads(self.store,self.slack,{'native_parallel':1},self.ipc,self.root,Mock(),0)
        self.assertEqual(dispatch.call_count,1)
        self.assertEqual(self.store.message('300.1')['state'],'queued')

    def test_reports_preserve_decision_paragraphs_without_repeated_labels(self):
        slack = Mock(); row = {'parent': '100.1'}
        paragraphs = ['추천: 세금 50% 줄이는 업종 비교. 이 안으로 진행할까요?'] + ['내용 ' * 240] * 3
        send_public(slack, row, 'commentary', '\n\n'.join(paragraphs), 'event')
        parts = [c.args[1] for c in slack.post.call_args_list]
        self.assertEqual('\n\n'.join(parts), '\n\n'.join(paragraphs).strip())
        self.assertTrue(all(len(p) <= 2600 for p in parts))
        self.assertNotIn('진행 보고', parts[0])
        self.assertIn('진행할까요?', parts[0])
        self.assertTrue(all(c.args[2] == '100.1' for c in slack.post.call_args_list))

    def test_short_start_and_wait_reports_keep_actual_state_without_intake_id(self):
        slack = Mock(); row = {'parent': '100.1', 'ts': '200.1'}
        route = {'label': '원고작성'}
        report_start(slack, route, row, {'turn_id': 'turn'})
        wait_report(slack, route, row, 'waiting_for_vscode')
        texts = [c.args[1] for c in slack.post.call_args_list]
        self.assertIn('결과', texts[0])
        self.assertIn('연결을 기다리고', texts[1])
        self.assertNotIn('접수 ID', '\n'.join(texts))

    def test_legacy_notifications_replay_original_payload_without_duplicate(self):
        from slack_api import Slack
        slack = Slack({'team_id': 'T0123456789', 'channel_id': 'C0123456789',
                       'approver_id': 'U0123456789'}, self.root / 'legacy.sqlite3')
        row = {'parent': '100.1', 'ts': '200.1'}
        start = 'ide:start:200.1:turn'
        try:
            for key, text in [(start, '예전 시작 안내'), ('report:0', '진행 보고\n\n예전 내용\n')]:
                with slack.db:
                    slack.db.execute('INSERT INTO slack_outbox VALUES(?,?,?,?,?,?,?,?)',
                                     (key, slack.channel_id, '100.1', text, key, 1, 'sent', '300.1'))
            with patch.object(slack, 'call') as network:
                report_start(slack, {'label': '원고작성'}, row, {'turn_id': 'turn'})
                send_public(slack, row, 'commentary', '새 문구 ' * 1000, 'report')
                network.assert_not_called()
                self.assertEqual(slack.db.execute('SELECT count(*) FROM slack_outbox').fetchone()[0], 2)
                with self.assertRaises(ValueError):
                    report_start(slack, {'label': '원고작성'}, {**row, 'parent': '999.1'}, {'turn_id': 'turn'})
        finally:
            slack.close()

    def test_partial_delivery_keeps_remaining_current_fragments(self):
        from slack_api import Slack
        slack = Slack({'team_id': 'T0123456789', 'channel_id': 'C0123456789',
                       'approver_id': 'U0123456789'}, self.root / 'partial.sqlite3')
        paragraphs = [('문단 ' * 350).strip()] * 3
        text = '\n\n'.join(paragraphs).strip(); original = slack.post
        def fail_second(key, body, parent):
            if key == 'report:1': raise RuntimeError('delivery stopped before enqueue')
            return original(key, body, parent)
        try:
            with patch.object(slack, 'call', return_value={'channel': slack.channel_id, 'ts': '300.1'}):
                with patch.object(slack, 'post', side_effect=fail_second):
                    with self.assertRaises(RuntimeError):
                        send_public(slack, {'parent': '100.1'}, 'commentary', text, 'report')
                send_public(slack, {'parent': '100.1'}, 'commentary', text, 'report')
                stored = slack.db.execute('SELECT text FROM slack_outbox ORDER BY event_key').fetchall()
                self.assertEqual('\n\n'.join(row['text'] for row in stored), text)
        finally:
            slack.close()

    def test_pending_legacy_report_reconciles_original_text(self):
        from slack_api import Slack
        import uuid
        slack = Slack({'team_id': 'T0123456789', 'channel_id': 'C0123456789',
                       'approver_id': 'U0123456789'}, self.root / 'pending.sqlite3')
        key = 'report:0'; text = '진행 보고\n\n원래 문구\n'
        message_id = str(uuid.uuid5(uuid.NAMESPACE_URL, '03reels:' + slack.team_id + ':' + slack.channel_id + ':' + key))
        try:
            with slack.db:
                slack.db.execute('INSERT INTO slack_outbox VALUES(?,?,?,?,?,?,?,?)',
                                 (key, slack.channel_id, '100.1', text, message_id, 1, 'pending', ''))
            with patch.object(slack, 'replies', return_value=[{'client_msg_id': message_id, 'text': text, 'ts': '300.1'}]), patch.object(slack, 'call') as network:
                send_public(slack, {'parent': '100.1'}, 'commentary', '바뀐 문구', 'report')
                network.assert_not_called()
                self.assertEqual(slack.db.execute('SELECT state FROM slack_outbox').fetchone()[0], 'sent')
        finally:
            slack.close()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source = self.root / 'native.jsonl'; self.source.touch()
        self.store = Store(self.root / 'queue')
        self.slack = FakeSlack()
        self.ipc = Mock(); self.ipc.owner.return_value = 'live-vscode-owner'; self.ipc.start.return_value = 'native-turn'
        self.route = {'label': '개발지시', 'thread_id': THREAD, 'slack': {'channel_id': 'C0123456789'}}
        self.patch = patch('ide_bridge.thread_source', return_value=self.source); self.patch.start()

    def tearDown(self):
        self.patch.stop(); self.store.close(); self.tmp.cleanup()

    def accept(self, ts='200.1', text='개발하고 테스트해', parent=None, owner='U0123456789'):
        with self.store.db:
            accepted = self.store.accept({'ts': ts, 'user': owner, 'text': text,
                                         **({'thread_ts': parent} if parent else {})}, 'U0123456789', '100.0')
        if accepted: self.store.change(ts, acked=1)
        return accepted

    def record(self, kind, payload):
        with self.source.open('a') as f: f.write(json.dumps({'type': kind, 'payload': payload}) + '\n')

    def run_step(self): return advance(self.store, self.slack, self.route, self.ipc, self.root)

    def manifest(self): return json.loads(self.store.get_meta('ide_job:200.1'))

    def start(self):
        self.accept(); self.assertEqual(self.run_step()['state'], 'started')
        self.record('event_msg', {'type': 'task_started', 'turn_id': 'native-turn'})

    def public(self, text, phase='commentary'):
        self.record('response_item', {'type': 'message', 'role': 'assistant', 'phase': phase,
                                     'content': [{'type': 'output_text', 'text': text}]})

    def finish(self, state='done', question=''):
        Path(self.manifest()['result_file']).write_text(json.dumps({'state': state, 'summary': '결과', 'verification': '테스트 통과', 'question': question}))
        self.record('event_msg', {'type': 'task_complete', 'turn_id': 'native-turn'})

    def test_same_assigned_ide_chat_receives_instruction_no_cli_or_history_copy(self):
        self.accept()
        with patch('slack_dev.subprocess.Popen') as cli:
            self.run_step(); cli.assert_not_called()
        args = self.ipc.start.call_args.args
        self.assertEqual(args[0], THREAD)
        self.assertIn('개발하고 테스트해', args[1])
        self.assertNotIn('ide_chat_history', args[1]); self.assertNotIn('current-chat.json', args[1])
        self.assertIn('시간15분 또는 중간보고를 이유로 종료하지', args[1])
        self.assertIn('추천안의 실제 내용과 선택 질문을 메시지 본문에 포함', args[1])
        self.assertIn('짧은 문단과 줄바꿈', args[1])

    def test_all_four_routes_forward_member_policy_and_keep_project_serial(self):
        from slack_dev import poll
        import uuid
        member = 'U0CAD6YR8RJ'
        routes = [{**self.route, 'label': label, 'thread_id': str(uuid.uuid4()),
                   'instruction_senders': 'channel_members', 'members_since': '150.0',
                   'slack': {'channel_id': channel, 'approver_id': 'U0123456789'}}
                  for label, channel in [('스케줄관리', 'C0111111111'), ('개발지시', 'C0222222222'),
                                         ('원고작성', 'C0333333333'), ('영업채널', 'C0444444444')]]
        cfg = {'enabled': True, 'codex_home': str(self.root), 'ipc_socket': 'unused',
               'cutover_at': '100.0', 'routes': routes}
        def slack_factory(settings, path):
            return FakeSlack([{'ts': '200.1', 'user': member, 'text': '채널 참여자 지시'}],
                             members=['U0123456789', member])
        with patch('ide_bridge.seed_pipeline_threads', return_value=0), patch('ide_bridge.poll', wraps=poll) as intake:
            result = tick(cfg, self.root / 'four-routes', ipc_factory=lambda _: self.ipc, slack_factory=slack_factory)
        self.assertEqual([r['state'] for r in result].count('started'), 1)
        self.assertEqual([r['state'] for r in result].count('waiting_for_project_turn'), 3)
        self.assertEqual(self.ipc.start.call_count, 1)
        self.assertEqual(intake.call_count, 4)
        for call in intake.call_args_list:
            self.assertEqual(call.kwargs['sender_policy'], 'channel_members')
            self.assertEqual(call.kwargs['members_since'], '150.0')
        for route in routes:
            store = Store(self.root / 'four-routes' / route['slack']['channel_id'])
            try:
                self.assertEqual(store.get_meta('instruction_sender:200.1'), member)
                self.assertEqual(store.message('200.1')['acked'], 1)
            finally: store.close()

    def test_member_root_and_owner_followup_reuse_isolated_chat_with_actual_senders(self):
        from slack_dev import poll
        member, owner = 'U0CAD6YR8RJ', 'U0123456789'
        panels = self.isolated()
        with self.store.db:
            self.store.set_meta('start', '100.0')
            self.store.set_meta('cursor', '100.0')
        slack = FakeSlack([{'ts': '200.1', 'user': member, 'text': '참여자 새 지시'}],
                          {'200.1': [{'ts': '201.1', 'thread_ts': '200.1', 'user': owner, 'text': '기존 참여자 후속 지시'}]},
                          members=[member, owner])
        poll(self.store, slack, sender_policy='channel_members')
        first = advance(self.store, self.slack, self.route, self.ipc, self.root, panels=panels)
        first_prompt = self.ipc.start.call_args.args[1]
        self.assertIn('"slack_sender_id": "' + member + '"', first_prompt)
        self.assertIn('접수 권한이 확인된 참여자', first_prompt)
        self.record('event_msg', {'type': 'task_started', 'turn_id': 'native-turn'})
        self.finish()
        # The isolated dispatcher starts an already-queued followup in this tick.
        second = advance(self.store, self.slack, self.route, self.ipc, self.root, panels=panels)
        self.assertEqual(first['thread_id'], second['thread_id'])
        self.assertEqual(panels.create.call_count, 1)
        prompt = self.ipc.start.call_args.args[1]
        self.assertIn('"slack_sender_id": "' + owner + '"', prompt)
        self.assertIn('"slack_sender_id": "' + member + '"', prompt)
        self.assertIn('각 발신자를 구분', prompt)

    def test_busy_or_unloaded_chat_waits_without_duplicate_or_alternative_model(self):
        self.accept(); self.record('event_msg', {'type': 'task_started', 'turn_id': 'manual-ide-turn'})
        self.assertEqual(self.run_step()['state'], 'waiting_for_ide_turn')
        self.ipc.start.assert_not_called()
        self.record('event_msg', {'type': 'task_complete', 'turn_id': 'manual-ide-turn'})
        self.ipc.owner.return_value = None
        with patch('ide_bridge.IdePanels') as panels:
            self.assertEqual(self.run_step()['state'], 'waiting_for_open_chat')
            panels.return_value.open.assert_called_once()
        self.assertEqual(self.store.message('200.1')['state'], 'queued')

    def test_progress_then_verified_final_only_new_turn_public_text_is_sent(self):
        self.public('OLD_PUBLIC', 'final_answer')
        self.start(); self.public('진행 중')
        self.record('response_item', {'type': 'message', 'role': 'assistant', 'channel': 'analysis', 'phase': 'commentary', 'content': [{'type': 'output_text', 'text': 'PRIVATE_REASONING'}]})
        self.run_step()
        self.public('구현과 검증 결과입니다.', 'final_answer')
        self.run_step()
        self.assertEqual(len(self.slack.sent), 1)
        self.finish(); self.assertEqual(self.run_step()['state'], 'reported')
        sent = str(self.slack.sent)
        self.assertIn('진행 중', sent); self.assertIn('구현과 검증 결과', sent)
        self.assertNotIn('OLD_PUBLIC', sent); self.assertNotIn('PRIVATE_REASONING', sent)

    def test_final_delivery_retry_does_not_restart_ide_turn_or_lose_completion(self):
        self.start(); self.public('최종 답변', 'final_answer'); self.finish()
        original = self.slack.post; once = [True]
        def fail_once(key, text, parent):
            if once[0]: once[0] = False; raise RuntimeError('offline')
            return original(key, text, parent)
        self.slack.post = fail_once
        with self.assertRaises(RuntimeError): self.run_step()
        self.assertEqual(self.run_step()['state'], 'reported')
        self.assertEqual(self.ipc.start.call_count, 1)

    def test_incomplete_result_continues_in_same_chat_without_approval(self):
        self.start(); self.public('추가 검증을 이어갑니다.', 'final_answer'); self.finish('continue')
        self.assertEqual(self.run_step()['state'], 'continuing')
        self.assertEqual(self.store.message('200.1')['state'], 'queued')
        self.ipc.start.return_value = 'continued-native-turn'
        self.assertEqual(self.run_step()['state'], 'started')
        self.assertEqual(self.ipc.start.call_count, 2)
        self.assertEqual(self.ipc.start.call_args.args[0], THREAD)
        self.record('event_msg', {'type': 'task_started', 'turn_id': 'continued-native-turn'})
        self.assertEqual(self.run_step()['state'], 'ide_running')
        self.assertEqual(self.store.message('200.1')['state'], 'ide_running')
        self.assertNotIn('결과 기록이 없습니다', str(self.slack.sent))

    def test_required_input_waits_for_actual_user_reply(self):
        self.start(); self.public('계약 시작일이 필요합니다.', 'final_answer'); self.finish('needs_input', '시작일을 알려주세요.')
        self.assertEqual(self.run_step()['outcome'], 'needs_input')
        self.assertEqual(self.run_step()['state'], 'idle')
        self.assertEqual(self.ipc.start.call_count, 1)

    def test_uncertain_submit_never_replays_development_and_reports_uncertainty(self):
        self.accept(); self.ipc.start.side_effect = TimeoutError('response lost')
        with self.assertRaises(TimeoutError): self.run_step()
        self.assertEqual(self.run_step()['state'], 'uncertain_submission')
        self.assertEqual(self.ipc.start.call_count, 1)
        self.assertIn('중복 개발', str(self.slack.sent))

    def test_lost_ipc_reply_recovers_only_the_exact_dispatched_prompt(self):
        self.accept()
        self.ipc.start.side_effect = TimeoutError('lost after acceptance')
        with self.assertRaises(TimeoutError):
            self.run_step()
        prompt = self.ipc.start.call_args.args[1]
        def user_turn(turn, text):
            self.record('event_msg', {'type':'task_started', 'turn_id':turn})
            self.record('response_item', {'type':'message', 'role':'user',
                'content':[{'type':'input_text','text':text}]})
        user_turn('other-turn', prompt + ' amended')
        self.record('event_msg', {'type':'task_complete', 'turn_id':'other-turn'})
        self.assertEqual(self.run_step()['state'], 'uncertain_submission')
        user_turn('native-turn', prompt)
        self.public('원래 스레드의 편집 결과', 'final_answer')
        self.finish()
        self.assertEqual(self.run_step()['state'], 'reported')
        self.assertEqual(self.manifest()['turn_id'], 'native-turn')
        self.assertEqual(self.ipc.start.call_count, 1)
        self.assertEqual(list(self.slack.sent.values())[-1][1], '200.1')

    def test_conflicting_receipts_do_not_bind_or_resend_a_dispatch(self):
        self.accept()
        self.ipc.start.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.run_step()
        prompt = self.ipc.start.call_args.args[1]
        for turn in ('first-turn', 'second-turn'):
            self.record('event_msg', {'type':'task_started','turn_id':turn})
            self.record('response_item', {'type':'message','role':'user',
                'content':[{'type':'input_text','text':prompt}]})
            self.record('event_msg', {'type':'task_complete','turn_id':turn})
        self.assertEqual(self.run_step()['state'], 'uncertain_submission')
        self.assertEqual(self.ipc.start.call_count, 1)

    def test_late_result_reaches_original_thread_then_releases_next_comment(self):
        self.start()
        self.public('원래 실행의 편집 결과', 'final_answer')
        self.record('event_msg', {'type':'task_complete','turn_id':'native-turn'})
        self.assertEqual(self.run_step()['state'], 'result_missing')
        self.accept('201.1', '다음 편집', '200.1')
        Path(self.manifest()['result_file']).write_text(json.dumps({
            'state':'done','summary':'편집 완료','verification':'확인','question':''}))
        self.ipc.start.return_value = 'next-edit-turn'
        self.run_step()
        self.assertEqual(self.store.message('200.1')['state'], 'reported')
        self.assertIn(('원래 실행의 편집 결과', '200.1'), self.slack.sent.values())
        self.run_step()
        self.assertEqual(self.store.message('201.1')['state'], 'ide_running')
        self.assertEqual(self.ipc.start.call_count, 2)

    def test_missing_result_is_not_reported_as_success(self):
        self.start(); self.public('끝났습니다.', 'final_answer')
        self.record('event_msg', {'type': 'task_complete', 'turn_id': 'native-turn'})
        self.assertEqual(self.run_step()['state'], 'result_missing')
        self.assertNotEqual(self.store.message('200.1')['state'], 'reported')
        self.assertNotIn('최종 결과', str(self.slack.sent))

    def test_late_continuation_after_stop_never_restarts_work(self):
        self.start()
        self.record('event_msg', {'type':'task_complete','turn_id':'native-turn'})
        self.assertEqual(self.run_step()['state'], 'result_missing')
        self.accept('201.1', '중지', '200.1')
        self.finish('continue')
        self.run_step()
        self.assertEqual(self.store.message('200.1')['state'], 'cancelled')
        self.assertEqual(self.ipc.start.call_count, 1)

    def test_optional_result_evidence_does_not_block_finished_job_or_reexecute(self):
        self.start(); self.finish()
        path = Path(self.manifest()['result_file'])
        result = json.loads(path.read_text())
        result['pages'] = [{'url': 'https://example.com/evidence'}]
        path.write_text(json.dumps(result))
        self.assertEqual(self.run_step()['state'], 'reported')
        self.assertEqual(self.run_step()['state'], 'idle')
        self.assertEqual(self.ipc.start.call_count, 1)
        self.assertIn('pages', json.loads(path.read_text()))
        self.assertNotIn('pages', json.loads(self.store.message('200.1')['result']))

    def test_invalid_required_result_fields_cannot_be_bypassed_by_extra_evidence(self):
        self.start(); self.finish()
        path = Path(self.manifest()['result_file'])
        for result in [[], {'state': 'done'},
                       {'state': 'done', 'summary': [], 'verification': 'ok', 'question': '', 'pages': []},
                       {'state': 'needs_input', 'summary': '입력 부족', 'verification': 'ok', 'question': '', 'pages': []}]:
            with self.subTest(result=result):
                path.write_text(json.dumps(result))
                with self.assertRaisesRegex(ValueError, '결과 기록 형식'):
                    self.run_step()
                self.assertEqual(self.store.message('200.1')['state'], 'ide_running')

    def test_stop_only_interrupts_own_running_turn_and_does_not_restart_it(self):
        self.start(); self.accept('201.1', '중지', '200.1')
        self.assertEqual(self.run_step()['state'], 'cancelled')
        self.ipc.interrupt.assert_called_once_with(THREAD, 'native-turn', 'live-vscode-owner')
        self.assertEqual(self.ipc.start.call_count, 1)

    def test_other_owner_rejected_and_idle_does_not_start_turn(self):
        self.assertFalse(self.accept(owner='other'))
        self.assertEqual(self.run_step()['state'], 'idle')
        self.ipc.start.assert_not_called()

    def test_partial_record_and_other_turn_are_not_forwarded(self):
        self.record('event_msg', {'type': 'task_started', 'turn_id': 'other'})
        self.public('다른 대화 답변')
        with self.source.open('ab') as f: f.write(b'{"type":')
        _, _, messages, done = new_public(self.source, 0, 'wanted')
        self.assertEqual(messages, []); self.assertFalse(done)
        self.assertTrue(thread_busy(self.source))

    def test_disabled_bridge_calls_no_ipc_or_slack_api(self):
        ipc = Mock(); slack = Mock()
        cfg = {'enabled': False, 'routes': [self.route]}
        result = tick(cfg, self.root / 'disabled', ipc_factory=ipc, slack_factory=slack)
        self.assertEqual(result[0]['state'], 'disabled'); ipc.assert_not_called()
        slack.return_value.pages.assert_not_called(); slack.return_value.post.assert_not_called()

    def test_project_busy_blocks_new_start_but_keeps_instruction_queued(self):
        self.accept()
        self.assertEqual(advance(self.store, self.slack, self.route, self.ipc, self.root, allow_start=False)['state'], 'waiting_for_project_turn')
        self.ipc.start.assert_not_called()

    def test_closed_vscode_keeps_instruction_for_later_without_fallback(self):
        self.accept()
        self.assertEqual(advance(self.store, self.slack, self.route, None, self.root)['state'], 'waiting_for_vscode')
        self.assertEqual(self.store.message('200.1')['state'], 'queued')

    def test_authorized_recurring_job_is_not_presented_as_user_message_or_posting_approval(self):
        prompt = job_prompt(self.route, {'ts': '200.1', 'parent': '200.1', 'text': '문의 수집', 'origin': 'authorized_schedule'}, self.root / 'result.json')
        self.assertIn('기존에 허용한', prompt)
        self.assertIn('사용자 메시지나 게시 승인을 생성한 것이 아닙니다', prompt)

    def test_sales_feedback_is_handed_to_guide_with_real_sender_and_source_scope(self):
        row = {'ts': '200.1', 'parent': '100.1', 'sender_id': 'U_member', 'text': '이 시안은 말투를 더 살려줘'}
        prompt = job_prompt({**self.route, 'label': '영업채널'}, row, self.root / 'result.json')
        self.assertIn('OUR_SERVICE_WRITING_GUIDE.md', prompt)
        self.assertIn('record_feedback()', prompt)
        self.assertIn('특정 원문ID', prompt)
        self.assertIn('C0123456789', prompt)
        self.assertIn('스레드 100.1, 메시지 200.1', prompt)
        self.assertIn('"slack_sender_id": "U_member"', prompt)
        self.assertIn('supersedes', prompt)
        other = job_prompt(self.route, row, self.root / 'result.json')
        self.assertNotIn('record_feedback()', other)

    def test_writing_handoff_rules_reach_both_runners_without_authorizing_examples(self):
        row = {'ts': '200.1', 'parent': '100.1', 'sender_id': 'U_member',
               'text': '최종원고다 구글드라이브에 적용해라 라고 하면 이 절차를 개발에 적용해'}
        for runner in ('codex', 'claude'):
            with self.subTest(runner=runner):
                prompt = job_prompt({**self.route, 'label': '원고작성'}, row, self.root / 'result.json', runner=runner)
                self.assertIn('final_handoff.py', prompt)
                self.assertIn('01~04', prompt)
                self.assertIn('배포자료 자식 페이지', prompt)
                self.assertIn('실제 전달 명령과 구분', prompt)
                self.assertIn('키워드 일치만으로 외부 작업을 시작하지 않는다', prompt)
                self.assertIn('"slack_sender_id": "U_member"', prompt)
        # The common feature map is available in every channel; an actual
        # handoff policy body/order is still scoped to the writing route.
        self.assertNotIn('키워드 일치만으로 외부 작업을 시작하지 않는다', job_prompt(self.route, row, self.root / 'result.json'))

    def test_video_order_prompt_binds_project_and_delivery_to_its_own_thread(self):
        row = {'ts': '200.1', 'parent': '100.1', 'sender_id': 'U_member', 'text': '이 촬영본 편집해줘'}
        prompt = job_prompt({**self.route, 'label': '영상편집'}, row, self.root / 'result.json', runner='claude')
        self.assertIn('SLACK_COMMANDS.md', prompt)
        self.assertIn('.runs/orders/100.1/', prompt)
        self.assertIn('채널ID C0123456789, 부모 thread_ts 100.1', prompt)
        self.assertNotIn('채널ID C0123456789, 부모 thread_ts 100.1', job_prompt(self.route, row, self.root / 'result.json'))

    def test_authorized_daily_reference_job_stays_in_assigned_chat_without_user_identity(self):
        self.route['label'] = '영업채널'
        self.accept(text='1번 진행하자')
        with self.store.db:
            self.store.set_meta('ide_origin:200.1', 'authorized_reference_schedule')
        self.assertEqual(self.run_step()['state'], 'started')
        prompt = self.ipc.start.call_args.args[1]
        self.assertEqual(self.ipc.start.call_args.args[0], self.route['thread_id'])
        self.assertIn('하루1회 1번', prompt)
        self.assertIn('"slack_sender_id": ""', prompt)
        self.assertIn('Notion 저장/재조회', prompt)
        self.assertIn('완료 결과를 보고', prompt)
        self.assertIn('Threads 실제 게시를 실행하지', prompt)

    def test_daily_reference_tick_hook_enqueues_once_and_rejects_wrong_channel(self):
        source = self.root / 'reference-config.json'
        (self.root / 'reference_schedule.py').symlink_to(
            Path(__file__).resolve().parent.parent / '02/threads-sales/reference_schedule.py')
        schedule = {'slack': self.route['slack'], 'reference_schedule': {'enabled': True, 'hour': 0}}
        source.write_text(json.dumps(schedule))
        route = {**self.route, 'label': '영업채널', 'scheduled_reference_source': str(source)}
        cfg = {'enabled': True, 'codex_home': str(self.root), 'ipc_socket': 'unused',
               'cutover_at': '100.0', 'routes': [route]}
        directory = self.root / 'daily-hook'
        with patch('ide_bridge.seed_pipeline_threads'), patch('ide_bridge.poll') as intake, \
                patch('ide_bridge.advance', return_value={'state': 'idle'}) as advance_job:
            for _ in range(2):
                result = tick(cfg, directory, ipc_factory=lambda _: self.ipc,
                              slack_factory=lambda *_: self.slack)
                self.assertEqual(result[0]['state'], 'idle')
            store = Store(directory / route['slack']['channel_id'])
            try:
                rows = store.db.execute('SELECT * FROM messages').fetchall()
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]['text'], '1번 진행하자')
                self.assertEqual(store.get_meta('ide_origin:' + rows[0]['ts']), 'authorized_reference_schedule')
            finally:
                store.close()
            intake.side_effect = RuntimeError('Slack 호출 제한. Retry-After=60')
            result = tick(cfg, directory, ipc_factory=lambda _: self.ipc,
                          slack_factory=lambda *_: self.slack)
            self.assertEqual(result[0]['state'], 'idle')
            self.assertIn('Retry-After=60', result[0]['poll_error'])
            calls = intake.call_count
            result = tick(cfg, directory, ipc_factory=lambda _: self.ipc,
                          slack_factory=lambda *_: self.slack)
            self.assertEqual(intake.call_count, calls)
            self.assertEqual(result[0]['state'], 'idle')
            # Non-rate-limit errors still stop the route; no authorization bypass.
            store = Store(directory / route['slack']['channel_id'])
            try:
                with store.db: store.set_meta('poll_retry_at', '')
            finally:
                store.close()
            intake.side_effect = RuntimeError('Slack API not_authed')
            advance_job.reset_mock()
            result = tick(cfg, directory, ipc_factory=lambda _: self.ipc,
                          slack_factory=lambda *_: self.slack)
            self.assertEqual(result[0]['state'], 'blocked')
            advance_job.assert_not_called()
            intake.side_effect = None
            schedule['slack'] = {'channel_id': 'C0999999999'}
            source.write_text(json.dumps(schedule))
            result = tick(cfg, directory, ipc_factory=lambda _: self.ipc,
                          slack_factory=lambda *_: self.slack)
            self.assertEqual(result[0]['state'], 'blocked')
            self.assertIn('영업채널 연결이 다릅니다', result[0]['reason'])

    def test_all_routes_keep_accepted_work_and_results_moving_during_rate_limit(self):
        cfg = {'enabled': True, 'codex_home': str(self.root), 'ipc_socket': 'unused',
               'cutover_at': '100.0', 'routes': [self.route]}
        with patch('ide_bridge.seed_pipeline_threads'), \
                patch('ide_bridge.poll', side_effect=RuntimeError('Slack 호출 제한. Retry-After=60')) as intake, \
                patch('ide_bridge.advance', return_value={'state': 'reported'}) as jobs:
            result = tick(cfg, self.root / 'rate-limit', ipc_factory=lambda _: self.ipc,
                          slack_factory=lambda *_: self.slack)
            self.assertEqual(result[0]['state'], 'reported')
            self.assertIn('Retry-After=60', result[0]['poll_error'])
            result = tick(cfg, self.root / 'rate-limit', ipc_factory=lambda _: self.ipc,
                          slack_factory=lambda *_: self.slack)
            self.assertEqual(intake.call_count, 1)
            self.assertEqual(jobs.call_count, 2)
            self.assertEqual(result[0]['state'], 'reported')

    def test_membership_failure_still_blocks_new_intake_and_execution(self):
        cfg = {'enabled': True, 'codex_home': str(self.root), 'ipc_socket': 'unused',
               'cutover_at': '100.0', 'routes': [self.route]}
        with patch('ide_bridge.seed_pipeline_threads'), \
                patch('ide_bridge.poll', side_effect=RuntimeError('Slack conversations.members: missing_scope')), \
                patch('ide_bridge.advance') as jobs:
            result = tick(cfg, self.root / 'membership-error', ipc_factory=lambda _: self.ipc,
                          slack_factory=lambda *_: self.slack)
            self.assertEqual(result[0]['state'], 'blocked')
            jobs.assert_not_called()

    def test_prior_aborted_turn_does_not_keep_completed_chat_busy_forever(self):
        self.record('event_msg', {'type': 'task_started', 'turn_id': 'old-unfinished'})
        self.record('event_msg', {'type': 'task_started', 'turn_id': 'new'})
        self.record('event_msg', {'type': 'task_complete', 'turn_id': 'new'})
        self.assertFalse(thread_busy(self.source))

    def test_aborted_turn_without_result_releases_running_state_without_replay(self):
        self.start(); self.record('event_msg', {'type': 'turn_aborted', 'turn_id': 'native-turn'})
        self.assertEqual(self.run_step()['state'], 'interrupted')
        self.assertEqual(self.store.message('200.1')['state'], 'ide_interrupted')
        self.assertEqual(self.run_step()['state'], 'idle')
        self.assertEqual(self.ipc.start.call_count, 1)

    def test_abort_before_old_cursor_is_backfilled_and_trusted_completed_result_used(self):
        self.start(); self.record('event_msg', {'type': 'turn_aborted', 'turn_id': 'native-turn'})
        manifest = self.manifest(); manifest['offset'] = self.source.stat().st_size
        with self.store.db: self.store.set_meta('ide_job:200.1', json.dumps(manifest))
        Path(manifest['result_file']).write_text(json.dumps({'state': 'done', 'summary': '직접 복구·검증 완료', 'verification': '저장 재조회 완료', 'question': ''}))
        self.assertEqual(self.run_step()['state'], 'reported')
        self.assertEqual(self.ipc.start.call_count, 1)
        self.assertIn('직접 복구·검증 완료', str(self.slack.sent))

    def test_abort_for_another_turn_does_not_end_current_job(self):
        self.start(); self.record('event_msg', {'type': 'turn_aborted', 'turn_id': 'other-turn'})
        self.assertEqual(self.run_step()['state'], 'ide_running')
        self.assertEqual(self.store.message('200.1')['state'], 'ide_running')

    def test_replaced_turn_waits_for_live_replacement_then_reports_own_result(self):
        self.start(); self.run_step()  # Cache the original turn's lack of a terminal.
        self.record('event_msg', {'type': 'task_started', 'turn_id': 'replacement'})
        self.public('REPLACEMENT_PRIVATE_TO_ITS_TURN', 'final_answer')
        result = {'state': 'done', 'summary': '원래 지시 검증됨', 'verification': '저장 재조회', 'question': ''}
        Path(self.manifest()['result_file']).write_text(json.dumps(result))
        self.assertEqual(self.run_step()['state'], 'ide_running')
        self.record('event_msg', {'type': 'task_complete', 'turn_id': 'replacement'})
        self.assertEqual(self.run_step()['state'], 'reported')
        self.assertEqual(self.manifest()['native_terminal'], 'turn_superseded')
        self.assertNotIn('REPLACEMENT_PRIVATE_TO_ITS_TURN', str(self.slack.sent))
        self.assertEqual(self.ipc.start.call_count, 1)

    def test_replaced_turn_missing_result_is_interrupted_without_replay(self):
        self.start(); self.run_step()
        self.record('event_msg', {'type': 'task_started', 'turn_id': 'replacement'})
        self.record('event_msg', {'type': 'turn_aborted', 'turn_id': 'replacement'})
        self.assertEqual(self.run_step()['state'], 'interrupted')
        self.assertEqual(self.store.message('200.1')['state'], 'ide_interrupted')
        self.assertEqual(self.run_step()['state'], 'idle')
        self.assertEqual(self.ipc.start.call_count, 1)

    def test_replaced_turn_continue_checkpoint_is_not_automatically_restarted(self):
        self.start()
        Path(self.manifest()['result_file']).write_text(json.dumps({
            'state': 'continue', 'summary': '저장된 중간본', 'verification': '미완료', 'question': ''}))
        self.record('event_msg', {'type': 'task_started', 'turn_id': 'replacement'})
        self.record('event_msg', {'type': 'task_complete', 'turn_id': 'replacement'})
        self.assertEqual(self.run_step()['state'], 'interrupted')
        self.assertEqual(self.run_step()['state'], 'idle')
        self.assertEqual(self.ipc.start.call_count, 1)

    def test_prior_unrelated_turn_does_not_supersede_current_job(self):
        self.record('event_msg', {'type': 'task_started', 'turn_id': 'older'})
        self.record('event_msg', {'type': 'task_complete', 'turn_id': 'older'})
        self.start()
        self.record('event_msg', {'type': 'task_complete', 'turn_id': 'older'})
        self.assertEqual(self.run_step()['state'], 'ide_running')

    def test_aborted_turn_with_continue_checkpoint_is_not_automatically_replayed(self):
        self.start()
        Path(self.manifest()['result_file']).write_text(json.dumps({'state': 'continue', 'summary': '중간 저장됨', 'verification': '원고 미완료', 'question': ''}))
        self.record('event_msg', {'type': 'turn_aborted', 'turn_id': 'native-turn'})
        self.assertEqual(self.run_step()['state'], 'interrupted')
        self.assertEqual(self.store.message('200.1')['state'], 'ide_interrupted')
        self.assertEqual(self.run_step()['state'], 'idle')
        self.assertEqual(self.ipc.start.call_count, 1)

    def test_writing_reply_includes_exact_page_context_and_reports_execution_start_once(self):
        self.route['label'] = '원고작성'
        context = {'page_id': '00000000-0000-4000-8000-000000000028', 'client': '최태영', 'parent': '200.1'}
        with self.store.db: self.store.set_meta('pipeline_context:200.1', json.dumps(context))
        self.start(); self.run_step()
        self.assertIn(context['page_id'], self.ipc.start.call_args.args[1])
        self.assertEqual(sum(k.startswith('ide:start:') for k in self.slack.sent), 1)

    def test_waiting_reply_does_not_claim_running_or_start_another_agent(self):
        self.route['label'] = '원고작성'; self.accept()
        self.record('event_msg', {'type': 'task_started', 'turn_id': 'manual'})
        self.run_step(); self.run_step()
        self.assertEqual(len(self.slack.sent), 1)
        self.assertIn('아직 새 실행이 시작되지 않았습니다', str(self.slack.sent))
        self.ipc.start.assert_not_called()

    def test_original_pipeline_threads_seeded_with_channel_and_owner_scope(self):
        from jobs import Jobs
        db = self.root / 'jobs.sqlite3'; jobs = Jobs(db)
        self.route = {'label': '원고작성', 'thread_id': THREAD, 'slack': {'channel_id': 'C0123456789', 'approver_id': 'U0123456789'}}
        with self.store.db: self.store.set_meta('start', '100.0')
        for suffix, channel, owner, parent in [('28','C0123456789','U0123456789','200.1'),
                ('29','C0987654321','U0123456789','200.2'),('30','C0123456789','U0987654321','200.3')]:
            jobs.link_script('00000000-0000-4000-8000-0000000000'+suffix, '최태영', 'source',
                             {'channel_id': channel, 'user_id': owner, 'thread_id': parent}, {})
        jobs.db.close()
        self.assertEqual(seed_pipeline_threads(self.store, self.route, db), 1)
        self.assertEqual(seed_pipeline_threads(self.store, self.route, db), 0)
        self.assertEqual(self.store.thread('200.1')['cursor'], '200.1')
        self.assertIn('최태영', self.store.get_meta('pipeline_context:200.1'))
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM threads').fetchone()[0], 1)

    def test_current_turn_recovery_is_scoped_and_does_not_start_a_model(self):
        self.accept()
        self.record('event_msg', {'type': 'task_started', 'turn_id': 'current-ide-turn'})
        context = {'page_id': '00000000-0000-4000-8000-000000000028', 'channel_id': self.route['slack']['channel_id'], 'parent': '200.1'}
        with self.store.db: self.store.set_meta('pipeline_context:200.1', json.dumps(context))
        adopted = adopt_current_turn(self.store, self.route, self.root, '200.1', 'current-ide-turn')
        self.assertEqual(self.store.message('200.1')['state'], 'ide_running')
        self.assertFalse(Path(adopted['result_file']).exists())
        self.assertEqual(self.manifest()['turn_id'], 'current-ide-turn')
        self.ipc.start.assert_not_called()
        with self.assertRaises(ValueError): adopt_current_turn(self.store, self.route, self.root, '200.1', 'current-ide-turn')

    def test_old_verified_pipeline_parent_seeds_only_new_reply_watermark(self):
        from jobs import Jobs
        db = self.root / 'jobs.sqlite3'; jobs = Jobs(db)
        self.route = {'label': '원고작성', 'thread_id': THREAD, 'slack': {'channel_id': 'C0123456789', 'approver_id': 'U0123456789'}}
        with self.store.db: self.store.set_meta('start', '300.0')
        jobs.link_script('00000000-0000-4000-8000-000000000028', '최태영', 'source',
                         {'channel_id': 'C0123456789', 'user_id': 'U0123456789', 'thread_id': '200.1'}, {})
        jobs.db.close()
        self.assertEqual(seed_pipeline_threads(self.store, self.route, db), 1)
        self.assertEqual(self.store.thread('200.1')['cursor'], '300.0')

    def test_current_turn_recovery_rejects_wrong_turn_and_unlinked_reply(self):
        self.accept(); self.record('event_msg', {'type': 'task_started', 'turn_id': 'current'})
        with self.assertRaises(ValueError): adopt_current_turn(self.store, self.route, self.root, '200.1', 'other')
        with self.assertRaises(ValueError): adopt_current_turn(self.store, self.route, self.root, '200.1', 'current')
        self.assertEqual(self.store.message('200.1')['state'], 'queued')

    def test_legacy_priority_does_not_jump_older_request(self):
        self.accept('199.1', '과거 지시'); self.accept('200.1', '현재 복구 지시')
        with self.store.db: self.store.set_meta('ide_priority:200.1', '1')
        self.run_step()
        self.assertEqual(self.store.message('199.1')['state'], 'ide_running')
        self.assertEqual(self.store.message('200.1')['state'], 'queued')

    def isolated(self):
        self.route.update(label='원고작성', conversation_mode='slack_thread')
        panels = Mock()
        def create(cwd, settings, receipt, title):
            import uuid
            thread = str(uuid.uuid4())
            receipt.write_text(json.dumps({'thread_id': thread}))
            return thread
        panels.create.side_effect = create
        return panels

    def test_slack_parents_get_distinct_tabs_and_followup_reuses_own_tab(self):
        panels = self.isolated(); self.accept()
        first = advance(self.store, self.slack, self.route, self.ipc, self.root, panels=panels)
        first_thread = first['thread_id']; self.assertNotEqual(first_thread, THREAD)
        self.record('event_msg', {'type': 'task_started', 'turn_id': 'native-turn'})
        self.finish(); advance(self.store, self.slack, self.route, self.ipc, self.root, panels=panels)
        self.accept('201.1', '이 원고 수정', '200.1')
        followup = advance(self.store, self.slack, self.route, self.ipc, self.root, panels=panels)
        self.assertEqual(followup['thread_id'], first_thread)
        self.store.change('201.1', state='reported')
        self.accept('202.1', '다른 원고 시작')
        second = advance(self.store, self.slack, self.route, self.ipc, self.root, panels=panels)
        self.assertNotEqual(second['thread_id'], first_thread)
        self.assertEqual(panels.create.call_count, 2)
        self.assertNotIn('이 원고 수정', self.ipc.start.call_args.args[1])

    def test_development_channel_uses_new_native_thread_and_reopens_it_for_followup(self):
        panels = self.isolated(); self.route['label'] = '개발지시'; self.accept()
        first = advance(self.store, self.slack, self.route, self.ipc, self.root, panels=panels)
        self.assertNotEqual(first['thread_id'], THREAD)
        self.record('event_msg', {'type': 'task_started', 'turn_id': 'native-turn'})
        self.finish(); advance(self.store, self.slack, self.route, self.ipc, self.root, panels=panels)
        self.accept('201.1', '추가 개발', '200.1')
        self.ipc.owner.side_effect = [None, 'reopened-owner']
        second = advance(self.store, self.slack, self.route, self.ipc, self.root, panels=panels)
        self.assertEqual(second['thread_id'], first['thread_id'])
        self.assertEqual(panels.create.call_count, 1)
        panels.open.assert_called_once()
        self.assertEqual(self.ipc.start.call_args.args[3], 'reopened-owner')

    def test_discovery_timeout_reopens_same_tab_without_replaying_submission(self):
        panels = self.isolated(); self.accept()
        self.ipc.owner.side_effect = [TimeoutError('timed out'), 'reopened-owner']
        result = advance(self.store, self.slack, self.route, self.ipc, self.root, panels=panels)
        self.assertEqual(result['state'], 'started')
        panels.open.assert_called_once()
        self.assertEqual(panels.open.call_args.args[1], result['thread_id'])
        self.ipc.start.assert_called_once()

    def test_submission_timeout_stays_uncertain_and_is_not_retried(self):
        panels = self.isolated(); self.accept()
        self.ipc.start.side_effect = TimeoutError('timed out')
        with self.assertRaises(TimeoutError):
            advance(self.store, self.slack, self.route, self.ipc, self.root, panels=panels)
        self.assertEqual(self.store.message('200.1')['state'], 'ide_dispatching')
        result = advance(self.store, self.slack, self.route, self.ipc, self.root, panels=panels)
        self.assertEqual(result['state'], 'uncertain_submission')
        self.ipc.start.assert_called_once()

    def test_explicit_recovery_handoff_is_sent_only_to_its_instruction(self):
        panels = self.isolated(); self.accept()
        with self.store.db:
            self.store.set_meta('ide_handoff:200.1', '같은 스레드의 저장된 원문과 확정된 주제')
            self.store.set_meta('ide_handoff:201.1', '다른 원고의 복구 내용')
        result = advance(self.store, self.slack, self.route, self.ipc, self.root, panels=panels)
        self.assertNotEqual(result['thread_id'], THREAD)
        prompt = self.ipc.start.call_args.args[1]
        self.assertIn('같은 스레드의 저장된 원문과 확정된 주제', prompt)
        self.assertIn('이전 대화를 재개하지 말고', prompt)
        self.assertNotIn('다른 원고의 복구 내용', prompt)

    def test_tab_creation_timeout_preserves_queue_and_never_recreates_or_falls_back(self):
        panels = self.isolated(); self.accept()
        panels.create.side_effect = TimeoutError('native reply unknown')
        with self.assertRaisesRegex(RuntimeError, '응답 미확인'): advance(self.store, self.slack, self.route, self.ipc, self.root, panels=panels)
        with self.assertRaisesRegex(RuntimeError, '중복 생성하지'):
            advance(self.store, self.slack, self.route, self.ipc, self.root, panels=panels)
        self.assertEqual(panels.create.call_count, 1)
        self.assertEqual(self.store.message('200.1')['state'], 'queued')
        self.ipc.start.assert_not_called()

    def test_received_creation_after_timeout_is_recovered_without_second_creation(self):
        panels = self.isolated(); self.accept()
        original = panels.create.side_effect
        def lost_response(*args):
            original(*args); raise TimeoutError('lost reply')
        panels.create.side_effect = lost_response
        with self.assertRaisesRegex(RuntimeError, '응답 미확인'): advance(self.store, self.slack, self.route, self.ipc, self.root, panels=panels)
        result = advance(self.store, self.slack, self.route, self.ipc, self.root, panels=panels)
        self.assertEqual(result['state'], 'started'); self.assertEqual(panels.create.call_count, 1)

    def test_migration_keeps_active_manifest_target_and_prepares_queued_tab(self):
        self.start(); panels = self.isolated(); self.accept('201.1', '별도 원고', '201.1')
        original_post = self.slack.post; sent_payloads = {}
        def immutable_post(key, text, parent):
            if key in sent_payloads: self.assertEqual(sent_payloads[key], (text, parent))
            sent_payloads[key] = (text, parent)
            return original_post(key, text, parent)
        self.slack.post = immutable_post
        result = advance(self.store, self.slack, self.route, self.ipc, self.root, panels=panels)
        advance(self.store, self.slack, self.route, self.ipc, self.root, panels=panels)
        self.assertEqual(result['state'], 'waiting_for_project_turn')
        self.assertEqual(self.manifest()['thread_id'], THREAD)
        self.assertNotEqual(self.store.get_meta('ide_thread:201.1'), THREAD)
        self.assertEqual(self.store.message('201.1')['state'], 'queued')
        self.assertEqual(self.ipc.start.call_count, 1)

    def test_legacy_writing_start_report_is_unchanged_after_switch_to_isolated_mode(self):
        self.route['label'] = '원고작성'; self.start()
        sent_before = dict(self.slack.sent)
        panels = self.isolated()
        advance(self.store, self.slack, self.route, self.ipc, self.root, panels=panels)
        self.assertEqual(sent_before, self.slack.sent)

    def test_missing_result_in_other_parent_does_not_block_isolated_task(self):
        panels = self.isolated(); self.accept('199.1', '과거 원고')
        self.store.change('199.1', state='ide_result_missing'); self.accept()
        self.assertEqual(advance(self.store, self.slack, self.route, self.ipc, self.root, panels=panels)['state'], 'started')

    def test_isolated_control_interrupts_actual_native_target(self):
        panels = self.isolated(); self.accept()
        result = advance(self.store, self.slack, self.route, self.ipc, self.root, panels=panels)
        self.accept('201.1', '중지', '200.1')
        advance(self.store, self.slack, self.route, self.ipc, self.root, panels=panels)
        self.ipc.interrupt.assert_called_once_with(result['thread_id'], 'native-turn', 'live-vscode-owner')

    def test_closed_isolated_tab_reopens_same_native_thread_without_recreating(self):
        panels = self.isolated(); self.accept()
        self.ipc.owner.side_effect = [None, 'loaded-owner']
        result = advance(self.store, self.slack, self.route, self.ipc, self.root, panels=panels)
        panels.open.assert_called_once()
        self.assertEqual(panels.open.call_args.args[1], result['thread_id'])
        self.assertEqual(self.ipc.start.call_args.args[3], 'loaded-owner')
        self.assertEqual(panels.create.call_count, 1)

    def test_both_preserved_and_explicitly_started_isolated_turns_are_monitored(self):
        self.route['label'] = '원고작성'; self.start(); panels = self.isolated()
        self.accept('201.1', '별도 원고', '201.1')
        self.ipc.start.return_value = 'isolated-turn'
        with patch('ide_bridge.thread_busy', return_value=False):
            started = _advance(self.store, self.slack, self.route, self.ipc, self.root, panels=panels, instruction_ts='201.1')
        self.assertEqual(started['state'], 'started')
        self.record('event_msg', {'type': 'task_started', 'turn_id': 'isolated-turn'})
        self.public('별도 스레드 진행 보고')
        result = advance(self.store, self.slack, self.route, self.ipc, self.root, panels=panels)
        self.assertEqual(len(result['running_updates']), 2)
        reports = [value for key, value in self.slack.sent.items() if key.startswith('ide:report:')]
        self.assertTrue(any('별도 스레드 진행 보고' in text and parent == '201.1' for text, parent in reports))
        self.assertFalse(any('별도 스레드 진행 보고' in text and parent == '200.1' for text, parent in reports))


if __name__ == '__main__': unittest.main()
