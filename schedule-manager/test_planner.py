import copy
from datetime import date, timedelta
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from planner import build_plan


HERE = Path(__file__).resolve().parent


def request(**changes):
    values = json.loads((HERE / 'examples/demo.json').read_text())
    values.update(changes)
    return values


class PlannerTests(unittest.TestCase):
    def test_four_reels_match_monthly_batch_dates_and_parent_deadlines(self):
        result = build_plan(request())
        self.assertEqual([r['number'] for r in result['reels']], [31, 32, 33, 34])
        self.assertEqual([r['deadline'] for r in result['reels']],
                         ['2026-10-12', '2026-10-20', '2026-10-28', '2026-11-05'])
        self.assertEqual(sum(len(r['tasks']) for r in result['reels']), 16)
        for reel in result['reels']:
            tasks = {task['title']: task for task in reel['tasks']}
            self.assertEqual(tasks['원고작성']['deadline'], '2026-10-06')
            self.assertEqual(tasks['촬영']['deadline'], '2026-10-08')
            self.assertIsNone(tasks['편집디렉팅']['deadline'])
            self.assertIsNone(tasks['업로드']['deadline'])
            self.assertEqual(reel['status'], '대기')
            self.assertTrue(all(task['status'] == '대기' for task in reel['tasks']))

    def test_three_reels_accept_exact_fifteen_day_gaps(self):
        result = build_plan(request(count=3, first_upload='2026-10-06', filming='2026-10-06'))
        self.assertEqual([r['deadline'] for r in result['reels']],
                         ['2026-10-06', '2026-10-21', '2026-11-05'])
        self.assertEqual(result['max_gap_days'], 15)

    def test_gap_is_a_maximum_and_long_window_can_finish_before_end(self):
        result = build_plan(request(end='2026-12-31'))
        self.assertEqual([r['deadline'] for r in result['reels']],
                         ['2026-10-12', '2026-10-28', '2026-11-13', '2026-11-29'])

    def test_contract_bounds_and_gap_caps_across_short_and_long_windows(self):
        first = date(2026, 10, 12)
        for count, cap in ((3, 15), (4, 16)):
            for remaining in range(76):
                with self.subTest(count=count, remaining=remaining):
                    end = first + timedelta(days=remaining)
                    result = build_plan(request(count=count, end=end.isoformat()))
                    dates = [date.fromisoformat(r['deadline']) for r in result['reels']]
                    self.assertEqual(len(dates), count)
                    self.assertEqual(dates[0], first)
                    self.assertTrue(all(first <= d <= end for d in dates))
                    self.assertTrue(all(0 <= (b-a).days <= cap for a, b in zip(dates, dates[1:])))

    def test_leap_day_and_contract_month_boundary(self):
        result = build_plan(request(start='2028-02-29', end='2028-03-28',
                                    writing='2028-02-29', filming='2028-03-01',
                                    first_upload='2028-03-04'))
        self.assertEqual(result['reels'][0]['deadline'], '2028-03-04')
        self.assertEqual(result['reels'][-1]['deadline'], '2028-03-28')

    def test_short_window_warns_instead_of_inventing_a_minimum_gap(self):
        result = build_plan(request(end='2026-10-12'))
        self.assertEqual({r['deadline'] for r in result['reels']}, {'2026-10-12'})
        self.assertTrue(result['warnings'])

    def test_invalid_dates_order_and_outside_period_are_rejected(self):
        cases = [dict(end='2026-10-05'), dict(writing='2026-10-05'),
                 dict(filming='2026-11-06'), dict(first_upload='2026-11-06'),
                 dict(writing='2026-10-09'), dict(first_upload='2026-10-07'),
                 dict(start='2026-02-30'), dict(start='20261006'), dict(start=None)]
        for changes in cases:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                build_plan(request(**changes))

    def test_unsupported_quantities_and_missing_inputs_are_rejected(self):
        for count in (0, 1, 2, 5, True, 3.0, '4'):
            with self.subTest(count=count), self.assertRaises(ValueError):
                build_plan(request(count=count))
        for number in (0, -1, True, '31'):
            with self.subTest(number=number), self.assertRaises(ValueError):
                build_plan(request(first_number=number))
        for key in request():
            data = request()
            del data[key]
            with self.subTest(missing=key), self.assertRaises(ValueError):
                build_plan(data)
        for data in ([], None, request(client=' '), request(unexpected='value')):
            with self.subTest(data=data), self.assertRaises(ValueError):
                build_plan(data)

    def test_repeat_preview_is_deterministic_and_does_not_mutate_input(self):
        data = request()
        before = copy.deepcopy(data)
        self.assertEqual(build_plan(data), build_plan(data))
        self.assertEqual(data, before)


class CliTests(unittest.TestCase):
    def test_example_json_can_be_run_from_another_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run([sys.executable, '-B', str(HERE / 'cli.py'),
                                     str(HERE / 'examples/demo.json'), '--json'],
                                    cwd=directory, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['count'], 4)

    def test_invalid_json_and_schedule_exit_without_success_output(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'input.json'
            for body in ('{invalid', json.dumps(request(count=5))):
                path.write_text(body)
                result = subprocess.run([sys.executable, '-B', str(HERE / 'cli.py'), str(path)],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, '')
                self.assertIn('error:', result.stderr)


if __name__ == '__main__':
    unittest.main()
