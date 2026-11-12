import copy
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from urllib.error import HTTPError

import pc_dispatch as pc

COMMIT = 'a' * 40
WORKER = '1' * 16


def info(worker=WORKER):
    return dict(id=worker, device='pc', system='Linux', wsl=True, revision=COMMIT,
                ready=True, backend='codex-exec')


def payload(ts='100.1', parent=None, text='요식업 사업 주제 후보를 기존 가이드로 준비'):
    return dict(channel_id=pc.CHANNEL, revision=COMMIT, attempt=0,
                instruction=dict(ts=ts, parent=parent or ts, text=text, sender_id='U_TEST'))


RESULT = dict(state='needs_input', summary='요식업 주제 후보 준비',
              verification='모의 실행 결과; 실제 PC 원고 아님', question='세부 주제를 선택해주세요.')


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.queue = pc.Queue(self.tmp.name, COMMIT)
        self.queue.register(info())

    def test_duplicate_event_does_not_create_another_execution(self):
        first = self.queue.enqueue(payload())
        self.assertEqual(first, self.queue.enqueue(payload()))
        claim = self.queue.claim(WORKER)
        self.assertEqual(claim['id'], first)
        self.assertIsNone(self.queue.claim(WORKER))
        with self.assertRaises(ValueError):
            self.queue.enqueue(payload(text='Changed payload'))

    def test_disconnected_claim_is_not_reassigned_and_other_threads_progress(self):
        self.queue.enqueue(payload())
        self.queue.enqueue(payload('100.2', '100.1'))
        other = self.queue.enqueue(payload('101.1'))
        self.queue.claim(WORKER)
        reopened = pc.Queue(self.tmp.name, COMMIT)
        reopened.register(info('2' * 16))
        self.assertEqual(reopened.claim('2' * 16)['id'], other)
        self.assertIsNone(reopened.claim('2' * 16))

    def test_two_coordinators_cannot_claim_same_job(self):
        job = self.queue.enqueue(payload())
        other = pc.Queue(self.tmp.name, COMMIT)
        barrier = threading.Barrier(2)
        claims = []
        def claim(q):
            barrier.wait()
            claims.append(q.claim(WORKER))
        threads = [threading.Thread(target=claim, args=(q,)) for q in (self.queue, other)]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        self.assertEqual([c['id'] for c in claims if c], [job])

    def test_wrong_receipt_early_result_and_conflicting_result_are_rejected(self):
        job = self.queue.enqueue(payload())
        claim = self.queue.claim(WORKER)
        with self.assertRaises(ValueError):
            self.queue.finish(WORKER, job, claim['receipt'], RESULT)
        with self.assertRaises(ValueError):
            self.queue.acknowledge(WORKER, job, 'wrong')
        self.queue.acknowledge(WORKER, job, claim['receipt'])
        self.queue.finish(WORKER, job, claim['receipt'], RESULT)
        self.queue.finish(WORKER, job, claim['receipt'], RESULT)
        with self.assertRaises(ValueError):
            self.queue.finish(WORKER, job, claim['receipt'], {**RESULT, 'summary': 'different'})
        self.assertEqual(self.queue.status(job)['result'], RESULT)

    def test_pc_revision_identity_freshness_and_channel_are_required(self):
        for change in ({'device': 'mac'}, {'wsl': False}, {'revision': 'b' * 40}, {'ready': False}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.queue.register({**info(), **change})
        with self.assertRaises(ValueError):
            self.queue.enqueue({**payload(), 'channel_id': 'OTHER'})
        with patch.object(pc.time, 'time', return_value=pc.time.time() + 61):
            with self.assertRaises(ValueError): self.queue.claim(WORKER)
        with self.assertRaises(ValueError): pc.Queue(self.tmp.name, 'b' * 40)

    def test_stop_cancels_only_pending_and_preserves_live_receipt(self):
        first = self.queue.enqueue(payload())
        self.queue.claim(WORKER)
        followup = self.queue.enqueue(payload('100.2', '100.1'))
        answer = self.queue.cancel_pending(pc.CHANNEL + ':100.1')
        self.assertTrue(answer['running_requires_targeted_stop'])
        self.assertEqual(self.queue.status(first)['state'], 'claimed')
        self.assertEqual(self.queue.status(followup)['state'], 'cancelled')

    def test_authenticated_http_receipt_roundtrip_is_not_a_live_pc_test(self):
        token = 't' * 40
        server = pc.server(self.queue, token, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = 'http://127.0.0.1:' + str(server.server_port)
            with self.assertRaises(HTTPError) as error:
                pc.request(base, 'wrong', '/claim', {'worker': WORKER})
            self.assertEqual(error.exception.code, 401)
            pc.request(base, token, '/register', info())
            job = self.queue.enqueue(payload())
            claim = pc.request(base, token, '/claim', {'worker': WORKER})
            proof = dict(worker=WORKER, job_id=job, receipt=claim['receipt'])
            pc.request(base, token, '/ack', proof)
            pc.request(base, token, '/result', {**proof, 'result': RESULT})
            self.assertEqual(self.queue.status(job)['state'], 'needs_input')
        finally:
            server.shutdown(); server.server_close(); thread.join()

    def test_non_tls_remote_endpoint_and_cloud_worker_are_blocked(self):
        for url in ('http://192.0.2.1:8765', 'https://user:pass@example.com', 'https://example.com/?token=x'):
            with self.assertRaises(ValueError): pc.request(url, 'token', '/claim', {})
        with patch.dict(pc.os.environ, {}, clear=True):
            with self.assertRaises(ValueError): pc.readiness()

    def test_worker_builds_existing_guides_runs_sandboxed_and_returns_same_receipt(self):
        # Model execution and WSL readiness are mocked; HTTP/queue/files are real local I/O.
        token = 't' * 40
        server = pc.server(self.queue, token, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.queue.enqueue(payload())
        captured = []
        def run(command, **kwargs):
            captured.append((command, kwargs))
            output = Path(command[command.index('--output-last-message') + 1])
            output.write_text(json.dumps(RESULT))
            kwargs['stdout'].write(json.dumps({'type': 'thread.started', 'thread_id': 'session-test'}) + '\n')
            kwargs['stdout'].write(json.dumps({'type': 'turn.completed', 'usage': {'input_tokens': 123, 'output_tokens': 45}}) + '\n')
            kwargs['stdout'].flush()
            return SimpleNamespace(returncode=0)
        try:
            root = Path(self.tmp.name) / 'pc-source'
            root.mkdir()
            with patch.object(pc, 'readiness', return_value=info()), \
                 patch.object(pc, 'revision', return_value=COMMIT), \
                 patch.object(pc.shutil, 'which', return_value='/mock/codex'), \
                 patch('workflow_context.build', return_value='EXISTING_GUIDES') as workflow, \
                 patch.object(pc.subprocess, 'run', side_effect=run), \
                 patch.dict(pc.os.environ, {'REELS_PC_TOKEN': token}):
                answer = pc.worker_once('http://127.0.0.1:' + str(server.server_port), token, root)
            self.assertEqual(answer['state'], 'needs_input')
            self.assertEqual(workflow.call_args.args[1], '원고작성')
            command, options = captured[0]
            self.assertIn('sandbox_mode="workspace-write"', command)
            self.assertNotIn('REELS_PC_TOKEN', options['env'])
            self.assertNotIn('danger-full-access', ' '.join(command))
            local = next((root / 'device-setup/local/pc-jobs').iterdir())
            metrics = json.loads((local / 'metrics.json').read_text())
            self.assertEqual(metrics['usage'], [{'input_tokens': 123, 'output_tokens': 45}])
            self.assertEqual(self.queue.status(answer['job'])['result'], RESULT)
            self.assertIn('EXISTING_GUIDES', (local / 'prompt.md').read_text())
        finally:
            server.shutdown(); server.server_close(); thread.join()


if __name__ == '__main__':
    unittest.main()
