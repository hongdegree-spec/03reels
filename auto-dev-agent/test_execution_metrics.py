import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import execution_metrics as metrics


class MetricsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.directory = Path(self.tmp.name)
        self.log = self.directory / 'events.jsonl'

    def tearDown(self):
        self.tmp.cleanup()

    def write_events(self, *events):
        self.log.write_text(''.join(json.dumps(e) + '\n' for e in events), encoding='utf-8')

    def completed(self, **values):
        return {'type': 'turn.completed', 'usage': {
            'input_tokens': 100, 'cached_input_tokens': 40, 'output_tokens': 20, **values}}

    def test_multiple_turns_sum_and_repeated_scan_does_not_accumulate(self):
        self.write_events({'type': 'turn.started'}, self.completed(),
                          {'type': 'turn.started'}, self.completed(input_tokens=200))
        result = metrics.codex_usage(self.log)
        self.assertEqual(result['tokens'], dict(input_tokens=300, cached_input_tokens=80, output_tokens=40))
        self.assertEqual(result, metrics.codex_usage(self.log))
        self.assertIsNone(result['cost_usd'])
        self.assertIsNone(result['reasoning_tokens'])

    def test_missing_and_empty_logs_are_unknown_not_zero(self):
        for exists in (False, True):
            if exists:
                self.log.write_text('')
            result = metrics.codex_usage(self.log)
            self.assertEqual(result['state'], 'unavailable')
            self.assertIsNone(result['tokens'])

    def test_invalid_counters_and_missing_fields_fail_closed(self):
        for values in ({'input_tokens': True}, {'output_tokens': -1},
                       {'cached_input_tokens': 101}, {'output_tokens': '20'}):
            self.write_events(self.completed(**values))
            self.assertIsNone(metrics.codex_usage(self.log)['tokens'])
        self.write_events({'type': 'turn.completed', 'usage': {'input_tokens': 100}})
        self.assertIsNone(metrics.codex_usage(self.log)['tokens'])

    def test_failed_or_unfinished_turn_preserves_only_partial_observation(self):
        for ending in ({'type': 'turn.failed'}, {'type': 'turn.started'}):
            self.write_events({'type': 'turn.started'}, self.completed(), ending)
            result = metrics.codex_usage(self.log)
            self.assertEqual(result['state'], 'partial')
            self.assertIsNone(result['tokens'])
            self.assertEqual(result['observed_tokens']['input_tokens'], 100)

    def test_corruption_and_log_limits_are_explicit(self):
        self.write_events(self.completed())
        with self.log.open('a') as output:
            output.write('not json\n')
        self.assertEqual(metrics.codex_usage(self.log)['state'], 'partial')
        with patch.object(metrics, 'MAX_LINE_BYTES', 5):
            self.assertEqual(metrics.codex_usage(self.log)['reason'], 'log_limit_exceeded')
        with patch.object(metrics, 'MAX_LOG_BYTES', 5):
            self.assertEqual(metrics.codex_usage(self.log)['reason'], 'log_limit_exceeded')

    def test_non_usage_content_never_appears_in_report(self):
        self.write_events({'type': 'item.completed', 'item': {'text': 'PRIVATE_PAGE_AND_SECRET'}}, self.completed())
        self.assertNotIn('PRIVATE_PAGE_AND_SECRET', json.dumps(metrics.codex_usage(self.log)))

    def test_process_tree_includes_children_but_excludes_existing_browser(self):
        table = '10 1 100\n11 10 200\n12 11 50\n20 1 9999\n'
        with patch.object(metrics.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, table)), \
             patch.object(metrics.os, 'name', 'posix'):
            result = metrics.process_rss(10)
        self.assertEqual(result['rss_kib'], 350)
        self.assertEqual(result['process_count'], 3)

    def test_sampling_errors_exited_pid_and_unsupported_platform(self):
        with patch.object(metrics.subprocess, 'run', side_effect=OSError()):
            self.assertEqual(metrics.process_rss(10)['reason'], 'process_sample_failed')
        with patch.object(metrics.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, '20 1 50\n')):
            self.assertEqual(metrics.process_rss(10)['reason'], 'process_exited')
        with patch.object(metrics.os, 'name', 'nt'):
            self.assertEqual(metrics.process_rss(10)['reason'], 'platform_not_supported')

    def test_observation_lifecycle_retains_peak_and_never_resamples_departed_pid(self):
        manifest = {'metrics_version': 1, 'job_dir': str(self.directory), 'pid': 10, 'started_at': 100}
        self.write_events(self.completed())
        with patch.object(metrics, 'process_rss', side_effect=[
            {'state': 'observed', 'rss_kib': 200}, {'state': 'observed', 'rss_kib': 150}]) as sample:
            metrics.observe(manifest)
            metrics.observe(manifest)
            metrics.observe(manifest, finished=True)
            self.assertEqual(sample.call_count, 2)
        report = json.loads((self.directory / 'execution-metrics.json').read_text())
        self.assertEqual(report['rss_first_kib'], 200)
        self.assertEqual(report['rss_sampled_peak_kib'], 200)
        self.assertEqual(report['rss_samples'], 2)
        self.assertEqual(report['usage']['state'], 'observed')

    def test_old_manifest_and_write_failure_do_not_affect_dispatch(self):
        with patch.object(metrics, 'process_rss') as sample:
            metrics.observe({'job_dir': str(self.directory)})
            sample.assert_not_called()
        with patch.object(metrics.Path, 'exists', side_effect=PermissionError()):
            metrics.observe({'metrics_version': 1, 'job_dir': str(self.directory), 'pid': 10, 'started_at': 100})


if __name__ == '__main__':
    unittest.main()
