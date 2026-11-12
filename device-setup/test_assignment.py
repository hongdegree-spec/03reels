import copy
import unittest

import assignment


def job(parent='100.1', ts=None, channel='원고작성', kind='writing', resources=None, channel_id='C1'):
    return dict(parent=parent, ts=ts or parent, channel=channel, kind=kind,
                channel_id=channel_id, resources=resources or [])


class AllocationTests(unittest.TestCase):
    def setUp(self):
        self.policy = assignment.load_policy()
        self.snapshot = dict(ownership_verified=True, bindings={}, blocked_threads=[],
                             resource_locks={}, workers={
                                 d: dict(ready=True, observed_at=1000, active_jobs=0)
                                 for d in ('mac', 'pc')}, jobs=[job()])

    def run_plan(self):
        return assignment.plan(self.snapshot, self.policy, now=1000)['decisions']

    def test_tie_prefers_pc_for_writing_and_mac_for_development(self):
        self.assertEqual(self.run_plan()[0]['device'], 'pc')
        self.snapshot['jobs'] = [job(channel='개발지시', kind='development')]
        self.assertEqual(self.run_plan()[0]['device'], 'mac')

    def test_lower_active_count_wins_and_pc_cannot_take_development(self):
        self.snapshot['workers']['pc']['active_jobs'] = 2
        self.assertEqual(self.run_plan()[0]['device'], 'mac')
        self.snapshot['workers']['mac']['active_jobs'] = 20
        self.snapshot['jobs'] = [job(channel='개발지시', kind='development')]
        self.assertEqual(self.run_plan()[0]['device'], 'mac')

    def test_batch_reservations_balance_without_global_or_channel_cap(self):
        self.snapshot['jobs'] = [job(str(100 + n) + '.1') for n in range(8)]
        self.assertEqual([d['device'] for d in self.run_plan()], ['pc', 'mac'] * 4)

    def test_existing_thread_keeps_mac_even_when_pc_is_idle(self):
        self.snapshot['bindings']['C1:100.1'] = 'mac'
        self.snapshot['workers']['mac']['active_jobs'] = 100
        self.assertEqual(self.run_plan()[0]['device'], 'mac')
        self.assertEqual(self.run_plan()[0]['reason'], 'existing_owner')

    def test_missing_offline_stale_future_and_unsupported_owner_never_move(self):
        self.snapshot['bindings']['C1:100.1'] = 'pc'
        for change in (dict(ready=False), dict(observed_at=939), dict(observed_at=1001)):
            with self.subTest(change=change):
                self.snapshot['workers']['pc'].update(ready=True, observed_at=1000)
                self.snapshot['workers']['pc'].update(change)
                self.assertIsNone(self.run_plan()[0]['device'])
        del self.snapshot['workers']['pc']
        self.assertIsNone(self.run_plan()[0]['device'])
        self.snapshot['bindings']['C1:100.1'] = 'legacy-worker'
        self.assertIsNone(self.run_plan()[0]['device'])

    def test_missing_pc_uses_mac_for_new_thread(self):
        del self.snapshot['workers']['pc']
        self.assertEqual(self.run_plan()[0]['device'], 'mac')

    def test_busy_or_uncertain_thread_does_not_block_independent_thread(self):
        self.snapshot['blocked_threads'] = ['C1:100.1']
        self.snapshot['jobs'].append(job('101.1'))
        decisions = self.run_plan()
        self.assertIsNone(decisions[0]['device'])
        self.assertEqual(decisions[1]['device'], 'pc')

    def test_priority_parent_fifo_and_comment_serialization(self):
        self.snapshot['jobs'] = [job('100.1', '400.1'), job('200.1'),
                                 job('100.1', '300.1'),
                                 job('1.1', channel='개발지시', kind='development', channel_id='C2')]
        decisions = self.run_plan()
        self.assertEqual([d['ts'] for d in decisions], ['300.1', '400.1', '200.1', '1.1'])
        self.assertIsNone(decisions[1]['device'])

    def test_shared_page_or_file_conflict_blocks_only_related_work(self):
        self.snapshot['jobs'] = [job(resources=['page:123']), job('101.1', resources=['page:123']),
                                 job('102.1', resources=['file:mac:/other'])]
        self.assertEqual([d['state'] for d in self.run_plan()], ['proposed', 'waiting', 'proposed'])
        self.snapshot['resource_locks'] = {'page:123': 'C1:100.1'}
        self.assertEqual(self.run_plan()[0]['reason'], 'shared_resource_busy')

    def test_blocked_earlier_comment_cannot_be_overtaken(self):
        self.snapshot['resource_locks'] = {'page:123': 'C9:1.1'}
        self.snapshot['jobs'] = [job(ts='101.1', resources=['page:123']), job(ts='102.1')]
        self.assertEqual([d['reason'] for d in self.run_plan()],
                         ['shared_resource_busy', 'earlier_instruction_in_thread'])

    def test_same_timestamp_in_different_channels_is_independent(self):
        self.snapshot['jobs'].append(job(channel_id='C2'))
        self.assertEqual([d['device'] for d in self.run_plan()], ['pc', 'mac'])

    def test_sales_and_paused_route_stay_paused(self):
        self.snapshot['jobs'] = [job(channel='영업채널', kind='other'), job('101.1')]
        self.snapshot['jobs'][1]['paused'] = True
        self.assertEqual([d['reason'] for d in self.run_plan()], ['channel_paused'] * 2)

    def test_unverified_ownership_and_bad_worker_counts_are_rejected(self):
        self.snapshot['ownership_verified'] = False
        with self.assertRaises(ValueError):
            self.run_plan()
        self.snapshot['ownership_verified'] = True
        self.snapshot['bindings']['C1:100.1'] = None
        with self.assertRaises(ValueError):
            self.run_plan()
        self.snapshot['bindings'].clear()
        for count in (-1, True, '1'):
            self.snapshot['workers']['pc']['active_jobs'] = count
            with self.assertRaises(ValueError):
                self.run_plan()

    def test_bad_timestamps_duplicate_requests_and_unknown_work_are_rejected(self):
        for value in ('NaN', 'Infinity', '-1', 'bad'):
            self.snapshot['jobs'] = [job(value)]
            with self.assertRaises(ValueError):
                self.run_plan()
        self.snapshot['jobs'] = [job(), job()]
        with self.assertRaises(ValueError):
            self.run_plan()
        self.snapshot['jobs'] = [job(kind='guessed-from-keyword')]
        with self.assertRaises(ValueError):
            self.run_plan()

    def test_no_ram_gate_and_no_snapshot_mutation_or_dispatch(self):
        self.snapshot['workers']['pc']['memory_pressure'] = 'high'
        original = copy.deepcopy(self.snapshot)
        result = assignment.plan(self.snapshot, self.policy, now=1000)
        self.assertEqual(result['decisions'][0]['device'], 'pc')
        self.assertFalse(result['dispatched'])
        self.assertEqual(self.snapshot, original)

    def test_real_writing_channel_is_pc_only_even_when_mac_is_less_busy(self):
        self.snapshot['jobs'] = [job(channel_id='C0C6JKKBCHH')]
        self.snapshot['workers']['pc']['active_jobs'] = 100
        self.assertEqual(self.run_plan()[0]['device'], 'pc')
        self.snapshot['workers']['pc']['ready'] = False
        self.assertEqual(self.run_plan()[0]['reason'], 'required_device_unavailable')
        self.assertIsNone(self.run_plan()[0]['device'])

    def test_existing_mac_owner_in_pc_only_channel_requires_handoff(self):
        self.snapshot['jobs'] = [job(channel_id='C0C6JKKBCHH')]
        self.snapshot['bindings']['C0C6JKKBCHH:100.1'] = 'mac'
        self.assertEqual(self.run_plan()[0]['reason'], 'owner_handoff_required')
        self.assertIsNone(self.run_plan()[0]['device'])


if __name__ == '__main__':
    unittest.main()
