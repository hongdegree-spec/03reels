import json
import os
import stat
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import claude_runner
from ide_bridge import advance, tick
from slack_dev import Store
from test_slack_dev import FakeSlack

THREAD = '11111111-1111-4111-8111-111111111111'
FAKE = r'''#!/usr/bin/env python3
import json, os, re, sys, time
from pathlib import Path
prompt = sys.stdin.read()
mode = (Path(__file__).parent / 'mode.txt').read_text().strip()
(Path(__file__).parent / 'argv.json').write_text(json.dumps(sys.argv[1:]))
if mode == 'fail':
    print(json.dumps({'is_error': True, 'result': 'usage limit reached'})); sys.exit(1)
if mode == 'crash':
    print(json.dumps({'is_error': True, 'result': 'tool loop aborted'})); sys.exit(1)
if mode == 'hang':
    time.sleep(30); sys.exit(0)
job = Path(os.environ['REELS_JOB_DIR'])
with (job / 'progress.jsonl').open('a') as f: f.write(json.dumps({'round': 1, 'title': '1차 구현: 랜딩 문구'}) + '\n')
(job / 'codex.json').write_text(json.dumps({'session': 'codex-session-1'}))
path = re.search(r'Write로 기록하고 종료하세요: (\S+)', prompt).group(1)
state = 'continue' if mode == 'continue' else 'done'
Path(path).write_text(json.dumps({'state': state, 'headline': '랜딩 신뢰 구간 **교체** 완료',
    'results': ['클립 노출 문구를 단정형으로 수정', '모바일 화면 확인'], 'remaining': [],
    'question': '', 'links': ['[사이트](https://example.com)'], 'verification': '테스트 12개 통과', 'body': ''}))
print(json.dumps({'total_cost_usd': 0.12, 'num_turns': 4, 'is_error': False}))
'''


class ClaudeReportTests(unittest.TestCase):
    def test_report_has_fixed_short_shape_and_slack_markup(self):
        result = claude_runner.validate({
            'state': 'needs_input', 'headline': '후킹 10안 중 추천 1개', 'results': ['10안 작성', '반응 비교'],
            'remaining': ['선택 후 대본 작성'], 'question': '추천: **A안**. A/B 중 골라주세요.',
            'links': ['[노션 원고](https://app.notion.com/p/1)'], 'verification': '노션 재조회 확인', 'body': ''})
        text = claude_runner.render(result).splitlines()
        self.assertEqual(text[0], '❓ 답변 필요 · *후킹 10안 중 추천 1개*')
        self.assertIn('• 10안 작성', text)
        self.assertIn('추천: *A안*. A/B 중 골라주세요.', text)
        self.assertIn('🔗 <https://app.notion.com/p/1|노션 원고>', text)
        self.assertEqual(text[-1], '_검증: 노션 재조회 확인_')
        self.assertNotIn('**', '\n'.join(text))

    def test_invalid_results_are_rejected(self):
        with self.assertRaises(ValueError):
            claude_runner.validate({'state': 'needs_input', 'headline': 'x', 'verification': 'y', 'question': ''})
        with self.assertRaises(ValueError):
            claude_runner.validate({'state': 'review', 'headline': 'x', 'verification': 'y'})
        with self.assertRaises(ValueError):
            claude_runner.validate({'state': 'done', 'headline': '', 'verification': 'y'})


class ClaudeBridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.fake = self.root / 'bin' / 'claude'
        self.fake.parent.mkdir(); self.fake.write_text(FAKE)
        self.fake.chmod(self.fake.stat().st_mode | stat.S_IEXEC)
        self.mode('ok')
        self.store = Store(self.root / 'state' / 'C0123456789')
        self.slack = FakeSlack()
        self.ipc = Mock(); self.ipc.owner.return_value = 'owner'; self.ipc.start.return_value = 'native-turn'
        self.source = self.root / 'native.jsonl'; self.source.touch()
        self.patch = patch('ide_bridge.thread_source', return_value=self.source); self.patch.start()
        self.route = {'label': '개발지시', 'orchestrator': 'claude', 'thread_id': THREAD,
                      'slack': {'channel_id': 'C0123456789', 'approver_id': 'U0123456789'},
                      'claude': {'claude_path': str(self.fake)}, 'codex': {}}

    def tearDown(self):
        for row in self.store.db.execute("SELECT key,value FROM meta WHERE key LIKE 'ide_job:%'"):
            pid = json.loads(row['value']).get('pid')
            if pid:
                try: os.kill(pid, 9)
                except OSError: pass
        self.patch.stop(); self.store.close(); self.tmp.cleanup()

    def mode(self, value): (self.fake.parent / 'mode.txt').write_text(value)

    def accept(self, ts='200.1', text='랜딩 문구 고쳐줘', parent=None):
        with self.store.db:
            self.store.accept({'ts': ts, 'user': 'U0123456789', 'text': text,
                               **({'thread_ts': parent} if parent else {})}, 'U0123456789', '100.0')
        self.store.change(ts, acked=1)

    def step(self, ipc=None): return advance(self.store, self.slack, self.route, ipc, self.root)

    def manifest(self, ts='200.1'): return json.loads(self.store.get_meta('ide_job:' + ts))

    def wait_exit(self, ts='200.1'):
        deadline = time.time() + 15
        while claude_runner.alive(self.manifest(ts)['pid']):
            if time.time() > deadline: self.fail('fake claude did not exit')
            time.sleep(0.05)

    def test_instruction_runs_in_claude_and_reports_progress_and_one_final(self):
        self.accept()
        started = self.step()
        self.assertEqual(started['state'], 'started'); self.assertEqual(started['runner'], 'claude')
        self.ipc.start.assert_not_called()
        prompt = (Path(self.manifest()['job_dir']) / 'prompt.md').read_text()
        self.assertIn('CLAUDE_ORCHESTRATOR.md', prompt); self.assertIn('랜딩 문구 고쳐줘', prompt)
        self.assertIn(self.manifest()['result_file'], prompt)
        self.wait_exit()
        argv = json.loads((self.fake.parent / 'argv.json').read_text())
        self.assertIn('--append-system-prompt-file', argv); self.assertIn('--session-id', argv)
        self.assertEqual(self.step()['state'], 'reported')
        keys = list(self.slack.sent)
        self.assertEqual(len([k for k in keys if k.startswith('claude:progress:')]), 1)
        finals = [v[0] for k, v in self.slack.sent.items() if k.startswith('claude:final:')]
        self.assertEqual(len(finals), 1)
        self.assertTrue(finals[0].startswith('✅ 완료 · *랜딩 신뢰 구간'))
        self.assertNotIn('**', finals[0])
        self.assertIn('<https://example.com|사이트>', finals[0])
        self.assertEqual(self.store.get_meta('codex_session:200.1'), 'codex-session-1')
        stored = json.loads(self.store.message('200.1')['result'])
        self.assertEqual(set(stored), {'state', 'summary', 'verification', 'question'})
        self.assertEqual(self.manifest()['claude_cost_usd'], 0.12)
        self.assertEqual(self.step()['state'], 'idle')
        self.assertEqual(len(self.slack.sent), len(keys))

    def test_follow_up_in_same_thread_receives_previous_result_and_codex_session(self):
        self.accept(); self.step(); self.wait_exit(); self.step()
        self.accept('201.1', '버튼 색도 바꿔', parent='200.1')
        self.assertEqual(self.step()['state'], 'started')
        job = Path(self.manifest('201.1')['job_dir'])
        prompt = (job / 'prompt.md').read_text()
        self.assertIn('랜딩 문구 고쳐줘', prompt); self.assertIn('같은 Slack 스레드의 이전 결과', prompt)
        self.wait_exit('201.1'); self.step()

    def test_early_claude_failure_falls_back_to_existing_codex_route(self):
        self.mode('fail'); self.accept(); self.step(); self.wait_exit()
        self.assertEqual(self.step()['state'], 'claude_unavailable')
        self.assertEqual(self.store.message('200.1')['state'], 'queued')
        self.assertTrue((self.root / 'state' / 'claude-unavailable.json').exists())
        notice = [v[0] for k, v in self.slack.sent.items() if k.startswith('claude:unavailable:')]
        self.assertIn('Codex가 직접 처리', notice[0]); self.assertIn('usage limit', notice[0])
        result = self.step(self.ipc)
        self.assertEqual(result['state'], 'started'); self.ipc.start.assert_called_once()
        self.assertNotIn('runner', self.manifest())

    def test_usage_limit_mid_job_hands_over_to_codex_with_claude_log(self):
        self.mode('fail'); self.accept(); self.step(); self.wait_exit()
        (Path(self.manifest()['job_dir']) / 'progress.jsonl').write_text('{"round": 1, "title": "구현"}\n')
        log = self.root / 'claude-session.jsonl'; log.touch()
        with patch('claude_runner.transcript', return_value=str(log)):
            self.assertEqual(self.step()['state'], 'claude_unavailable')
        notice = [v[0] for k, v in self.slack.sent.items() if k.startswith('claude:unavailable:')]
        self.assertIn('Codex가 이어서 처리', notice[0])
        self.assertEqual(self.step(self.ipc)['state'], 'started')
        self.assertIn(str(log), str(self.ipc.start.call_args))

    def test_failure_after_delegation_is_reported_and_not_rerun(self):
        self.mode('crash'); self.accept(); self.step(); self.wait_exit()
        (Path(self.manifest()['job_dir']) / 'progress.jsonl').write_text('{"round": 1, "title": "구현"}\n')
        self.assertEqual(self.step()['state'], 'claude_failed')
        self.assertEqual(self.store.message('200.1')['state'], 'claude_failed')
        self.assertEqual(self.step()['state'], 'idle')
        self.assertFalse((self.root / 'state' / 'claude-unavailable.json').exists())

    def test_stop_message_terminates_running_claude(self):
        self.mode('hang'); self.accept(); self.step()
        pid = self.manifest()['pid']
        self.accept('201.1', '중지', parent='200.1')
        self.assertEqual(self.step()['state'], 'cancelled')
        deadline = time.time() + 5
        while claude_runner.alive(pid) and time.time() < deadline: time.sleep(0.05)
        self.assertFalse(claude_runner.alive(pid))
        self.assertEqual(self.store.message('200.1')['state'], 'cancelled')

    def test_continue_requeues_with_limit_on_repeated_results(self):
        self.mode('continue'); self.accept()
        states = []
        for _ in range(4):
            self.assertEqual(self.step()['state'], 'started'); self.wait_exit()
            states.append(self.step()['state'])
            if states[-1] == 'stalled': break
        self.assertEqual(states, ['continuing', 'continuing', 'stalled'])
        self.assertEqual(self.store.message('200.1')['state'], 'claude_stalled')

    def test_accepted_codex_continuation_keeps_its_codex_chat(self):
        self.accept()
        with self.store.db:
            self.store.set_meta('ide_job:200.1', json.dumps({'thread_id': THREAD, 'client_message_id': 'old'}))
        self.assertEqual(self.step(self.ipc)['state'], 'started')
        self.ipc.start.assert_called_once()

    def test_every_instruction_starts_at_once_and_same_thread_follow_up_forks(self):
        self.mode('hang')
        self.accept('200.1', '랜딩 고쳐줘'); self.accept('300.1', '영상 편집해줘')
        self.accept('201.1', '버튼도', parent='200.1')
        with patch('claude_runner.glob.glob', side_effect=lambda pattern: [pattern]):
            result = advance(self.store, self.slack, self.route, None, self.root, claude_slots=6)
        self.assertEqual(result['claude_started'], 3)
        self.assertEqual({self.store.message(ts)['state'] for ts in ('200.1', '300.1', '201.1')}, {'ide_running'})
        main, follow = self.manifest('200.1'), self.manifest('201.1')
        self.assertFalse(main['forked']); self.assertTrue(follow['forked'])
        self.assertNotEqual(main['session_id'], follow['session_id'])
        # The thread keeps resuming its main conversation, not the fork.
        self.assertEqual(self.store.get_meta('claude_session:200.1'), main['session_id'])
        prompt = (Path(follow['job_dir']) / 'prompt.md').read_text()
        self.assertIn('동시에 진행 중', prompt); self.assertIn('랜딩 고쳐줘', prompt)
        # The total slot cap is still respected.
        self.accept('400.1', '새 스레드')
        self.assertEqual(advance(self.store, self.slack, self.route, None, self.root, claude_slots=0)['claude_started'], 0)
        self.assertEqual(self.store.message('400.1')['state'], 'queued')
        for ts in ('200.1', '300.1', '201.1'): os.kill(self.manifest(ts)['pid'], 9)

    def test_tick_serializes_claude_jobs_across_routes(self):
        self.mode('hang')
        routes = [{**{k: v for k, v in self.route.items() if k not in ('claude', 'codex')}, 'label': label,
                   'thread_id': THREAD[:-1] + str(i), 'instruction_senders': 'channel_members',
                   'slack': {'channel_id': channel, 'approver_id': 'U0123456789'}}
                  for i, (label, channel) in enumerate([('스케줄관리', 'C0111111111'), ('개발지시', 'C0222222222')])]
        cfg = {'enabled': True, 'codex_home': str(self.root), 'ipc_socket': 'unused', 'cutover_at': '100.0',
               'routes': routes, 'claude': {'claude_path': str(self.fake), 'parallel': 1}}
        factory = lambda settings, path: FakeSlack([{'ts': '200.1', 'user': 'U0123456789', 'text': '지시'}],
                                                   members=['U0123456789'])
        directory = self.root / 'tick'
        with patch('ide_bridge.seed_pipeline_threads', return_value=0):
            first = tick(cfg, directory, ipc_factory=lambda _: None, slack_factory=factory)
            second = tick(cfg, directory, ipc_factory=lambda _: None, slack_factory=factory)
        self.assertEqual([r['state'] for r in first], ['started', 'waiting_for_project_turn'])
        self.assertEqual([r['state'] for r in second], ['ide_running', 'waiting_for_project_turn'])
        # With parallel=2 the waiting channel starts too.
        cfg['claude']['parallel'] = 2
        with patch('ide_bridge.seed_pipeline_threads', return_value=0):
            third = tick(cfg, directory, ipc_factory=lambda _: None, slack_factory=factory)
        self.assertEqual([r['state'] for r in third], ['ide_running', 'started'])
        for channel in ('C0111111111', 'C0222222222'):
            store = Store(directory / channel)
            try: os.kill(json.loads(store.get_meta('ide_job:200.1'))['pid'], 9)
            finally: store.close()


if __name__ == '__main__':
    unittest.main()
