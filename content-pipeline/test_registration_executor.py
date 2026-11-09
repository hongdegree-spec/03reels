import copy
import json
import tempfile
import unittest
from pathlib import Path

from task_registration import registration_plan
from registration_executor import execute_registration


class RegistrationRecoveryTests(unittest.TestCase):
    def setUp(self):
        request = {'intent': 'create', 'client': '고객', 'topic': '주방칼', 'original': '원고 요청',
                   'count': 1, 'request_id': '1.1', 'channel_id': 'C', 'thread_id': 'B', 'user_id': 'U'}
        self.plan = registration_plan(request, [{'properties': {'클라이언트': '고객', '작업명': '릴스07_마감'}}], 'source', True)
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'checkpoint.json'
        self.remote = {}
        self.writes = 0

    def tearDown(self):
        self.tmp.cleanup()

    def persist(self, state):
        self.path.write_text(json.dumps(state))

    def find(self, key):
        return [pid for pid, payload in self.remote.items() if
                payload['children'][-1]['paragraph']['rich_text'][0]['text']['content'] == '03reels 생성 항목: ' + key]

    def create(self, payload):
        self.writes += 1
        pid = str(self.writes)
        self.remote[pid] = copy.deepcopy(payload)
        return pid

    def verify(self, pid, payload):
        return self.remote[pid] == payload

    def run_registration(self, create=None, verify=None, find=None):
        state = json.loads(self.path.read_text()) if self.path.exists() else {}
        return execute_registration(self.plan, state, self.persist, find or self.find,
                                    create or self.create, verify or self.verify)

    def test_register_and_restart_without_duplicate_preserves_thread_and_waiting(self):
        result = self.run_registration()
        self.assertEqual(self.writes, 5)
        self.assertEqual(result['videos'][0]['collaboration']['thread_id'], 'B')
        for payload in self.remote.values():
            self.assertEqual(payload['properties']['작업 상태']['select']['name'], '대기')
        self.run_registration()
        self.assertEqual(self.writes, 5)

    def test_lost_response_recovers_same_page_and_remaining_stages(self):
        def lost(payload):
            self.create(payload)
            raise RuntimeError('response lost')
        with self.assertRaises(RuntimeError): self.run_registration(create=lost)
        self.run_registration()
        self.assertEqual(self.writes, 5)
        self.assertEqual(self.remote['2']['properties']['상위 항목']['relation'], [{'id': '1'}])

    def test_unknown_write_never_retries(self):
        def failed(payload):
            raise RuntimeError('timeout')
        with self.assertRaises(RuntimeError): self.run_registration(create=failed)
        with self.assertRaisesRegex(RuntimeError, '미확인'): self.run_registration()
        self.assertEqual(self.writes, 0)

    def test_partial_generation_failure_recovers_after_restart(self):
        def fail_third(payload):
            pid = self.create(payload)
            if self.writes == 3: raise RuntimeError('connection lost')
            return pid
        with self.assertRaises(RuntimeError): self.run_registration(create=fail_third)
        self.run_registration()
        self.assertEqual(self.writes, 5)

    def test_changed_input_cannot_overwrite_previous_registration(self):
        self.run_registration()
        self.plan['input_sha256'] = 'new version'
        with self.assertRaisesRegex(ValueError, '변경'): self.run_registration()
        self.assertEqual(self.writes, 5)

    def test_remote_duplicates_stop_before_write(self):
        with self.assertRaises(ValueError): self.run_registration(find=lambda key: ['1', '2'])
        self.assertEqual(self.writes, 0)

    def test_verification_failure_keeps_created_page_for_retry(self):
        with self.assertRaises(ValueError): self.run_registration(verify=lambda pid, payload: False)
        self.assertEqual(self.writes, 1)
        self.run_registration()
        self.assertEqual(self.writes, 5)

    def test_persistence_failure_blocks_external_create(self):
        def fail(state): raise OSError('disk full')
        with self.assertRaises(OSError):
            execute_registration(self.plan, {}, fail, self.find, self.create, self.verify)
        self.assertEqual(self.writes, 0)


if __name__ == '__main__': unittest.main()
