import unittest
from copy import deepcopy
from post_performance import analyze, grade, validate


def sample(code='target', **changes):
    row = dict(post_url='https://www.instagram.com/reel/' + code + '/',
               account='test', captured_at='2026-10-28T21:00:00+09:00',
               scope='post', source='synthetic test fixture, not customer data',
               platform='instagram', media_type='reel', window='publish+7d',
               distribution='organic', views_definition='instagram_views',
               attribution_definition='post_attributed',
               metrics=dict(views=1000, shares=20, follows=10, link_clicks=5,
                            saves=30, comments=2, profile_visits=100,
                            average_watch_seconds=15, video_seconds=30))
    row.update(changes)
    return row


class PerformanceTests(unittest.TestCase):
    def test_rates_and_missing_zero_distinct(self):
        row = sample()
        got = analyze(row)['rates']
        self.assertEqual(got['saves_per_view_percent'], 3)
        self.assertEqual(got['follows_per_profile_visit_percent'], 10)
        self.assertEqual(got['links_per_profile_visit_percent'], 5)
        self.assertEqual(got['watch_length_ratio_percent'], 50)
        row['metrics'].update(views=0, follows=0, shares=None)
        got = analyze(row)['rates']
        self.assertIsNone(got['saves_per_view_percent'])
        self.assertEqual(got['follows_per_profile_visit_percent'], 0)
        self.assertIsNone(got['shares_per_view_percent'])

    def test_bad_counts_nan_bool_percent_and_timezone(self):
        for key, value in [('views', -1), ('views', 1.5), ('views', True),
                           ('views', float('nan')), ('skip_rate_percent', 101)]:
            row = sample()
            row['metrics'][key] = value
            with self.assertRaises(ValueError):
                validate(row)
        with self.assertRaises(ValueError):
            validate(sample(captured_at='2026-10-28T21:00:00'))

    def test_no_invented_skip_or_completion_rate(self):
        row = sample()
        row['metrics']['average_watch_seconds'] = 45
        rates = analyze(row)['rates']
        self.assertEqual(rates['watch_length_ratio_percent'], 150)
        self.assertNotIn('skip_rate_percent', rates)
        self.assertNotIn('completion_rate_percent', rates)

    def test_high_middle_low_and_ties(self):
        peers = [sample(str(i)) for i in range(10)]
        self.assertEqual(grade(sample(), peers)['grade'], '중')
        row = sample()
        row['metrics'] = {k: v * 2 for k, v in row['metrics'].items()}
        self.assertEqual(grade(row, peers)['grade'], '상')
        row['metrics'] = {k: 0 for k in row['metrics']}
        row['metrics']['views'] = 1
        self.assertEqual(grade(row, peers)['grade'], '하')

    def test_insufficient_missing_and_account_totals_never_grade(self):
        peers = [sample(str(i)) for i in range(10)]
        self.assertIsNone(grade(sample(), peers[:9])['grade'])
        row = sample()
        row['metrics']['link_clicks'] = None
        self.assertIsNone(grade(row, peers)['grade'])
        self.assertIsNone(grade(sample(scope='account'), peers)['grade'])
        self.assertIsNone(analyze(sample(scope='account'))['grade'])
        row = sample()
        row['metrics']['views'] = 0
        self.assertIsNone(grade(row, peers)['grade'])

    def test_exclude_other_accounts_windows_ads_and_definitions(self):
        peers = [sample(str(i)) for i in range(10)]
        for field, value in [('account', 'other'), ('window', 'lifetime'),
                             ('distribution', 'paid'), ('views_definition', 'facebook_views'),
                             ('attribution_definition', 'account_period')]:
            rows = deepcopy(peers)
            rows[0][field] = value
            self.assertEqual(grade(sample(), rows)['peer_count'], 9)
            self.assertIsNone(grade(sample(), rows)['grade'])

    def test_duplicate_tracking_urls_rejected(self):
        peers = [sample(str(i)) for i in range(10)]
        peers.append(sample('0', post_url='https://instagram.com/p/0/?igsh=example'))
        with self.assertRaises(ValueError):
            grade(sample(), peers)


if __name__ == '__main__':
    unittest.main()
