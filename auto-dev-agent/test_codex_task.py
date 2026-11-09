import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import codex_task

HERE = Path(__file__).resolve().parent
# Fake Codex: echoes a session id, sleeps per the brief, writes the last message.
FAKE = r'''#!/usr/bin/env python3
import json, sys, time
args = sys.argv[1:]
brief = sys.stdin.read()
session = args[args.index('resume') + 1] if 'resume' in args else 'new-' + str(abs(hash(brief)) % 10000)
out = args[args.index('--output-last-message') + 1]
print(json.dumps({'type': 'thread.started', 'thread_id': session}), flush=True)
if 'FAIL' in brief and 'resume' in args: sys.exit(1)
time.sleep(float(brief.split('SLEEP=')[1].split()[0]) if 'SLEEP=' in brief else 0)
open(out, 'w').write('done: ' + brief[:30])
'''


class CodexTaskTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
        self.fake = self.root / 'codex'; self.fake.write_text(FAKE)
        self.fake.chmod(self.fake.stat().st_mode | stat.S_IEXEC)
        self.job = self.root / 'job'
        self.env = {**os.environ, 'REELS_JOB_DIR': str(self.job), 'REELS_CODEX_PATH': str(self.fake),
                    'REELS_CODEX_SESSION': 'thread-session'}

    def tearDown(self):
        if (self.job / 'tasks').exists(): codex_task.stop_all(self.job)
        self.tmp.cleanup()

    def call(self, *args, brief=None):
        return subprocess.run([sys.executable, str(HERE / 'codex_task.py'), *args], input=brief, text=True,
                              capture_output=True, env=self.env, timeout=60)

    def test_blocking_task_resumes_thread_session_and_reports_only_final(self):
        result = self.call('--title', '구현', brief='작업 지시서입니다. 랜딩 문구를 고쳐 주세요.')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('CODEX_SESSION=thread-session', result.stdout)
        self.assertIn('--- Codex 최종 보고 ---\ndone:', result.stdout)
        self.assertEqual(json.loads((self.job / 'codex.json').read_text())['session'], 'thread-session')

    def test_background_returns_immediately_and_wait_collects_result(self):
        started = time.time()
        result = self.call('--title', '긴 구현', '--background', brief='작업 지시서입니다. SLEEP=2 오래 걸리는 구현')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertLess(time.time() - started, 1.5)
        self.assertIn('TASK=1 시작', result.stdout)
        self.assertIn('running', self.call('--status').stdout)
        waited = self.call('--wait', '1')
        self.assertEqual(waited.returncode, 0, waited.stderr)
        self.assertIn('done: 작업 지시서입니다', waited.stdout)
        self.assertIn('done', self.call('--status').stdout)

    def test_parallel_task_gets_own_session_and_limit_is_enforced(self):
        self.call('--title', 'A', '--background', brief='작업 지시서입니다. SLEEP=3 첫 번째 작업')
        self.call('--title', 'B', '--background', '--read-only', brief='작업 지시서입니다. SLEEP=3 두 번째 조사')
        third = self.call('--title', 'C', '--background', brief='작업 지시서입니다. 세 번째 작업 내용')
        self.assertNotEqual(third.returncode, 0)
        self.assertIn('2개 진행 중', third.stderr)
        first, second = codex_task.read_task(self.job, 1), codex_task.read_task(self.job, 2)
        self.assertEqual(first['session'], 'thread-session'); self.assertTrue(first['primary'])
        self.assertEqual(second['session'], ''); self.assertFalse(second['primary'])
        self.call('--wait', '1'); self.call('--wait', '2')
        # The parallel task must not replace the thread's main session.
        self.assertEqual(json.loads((self.job / 'codex.json').read_text())['session'], 'thread-session')

    def test_stop_all_ends_running_codex_processes(self):
        self.call('--title', '긴 작업', '--background', brief='작업 지시서입니다. SLEEP=30 매우 긴 작업')
        deadline = time.time() + 10
        while not codex_task.read_task(self.job, 1).get('codex_pid') and time.time() < deadline: time.sleep(0.1)
        pid = codex_task.read_task(self.job, 1)['codex_pid']
        self.assertEqual(codex_task.stop_all(self.job), 1)
        deadline = time.time() + 5
        while codex_task.alive(pid) and time.time() < deadline:
            try: os.waitpid(pid, os.WNOHANG)
            except ChildProcessError: pass
            time.sleep(0.1)
        self.assertFalse(codex_task.alive(pid))
        self.assertEqual(codex_task.read_task(self.job, 1)['exit'], 'stopped')

    def test_stale_session_falls_back_to_fresh_once(self):
        result = self.call('--title', '구현', brief='작업 지시서입니다. FAIL on resume')
        self.assertIn('새 세션으로 재실행', result.stdout)
        self.assertIn('done:', result.stdout)


if __name__ == '__main__':
    unittest.main()
