import copy
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from jobs import Jobs
from pipeline import poll_once, work_once
from work_db_watch import refresh, poll, current_target

SOURCE = 'work-source'


def row(pid, title, status='대기', parents=(), client='이용혁'):
    return {'id': pid, 'url': 'https://app.notion.com/p/' + pid,
            'parent': {'data_source_id': SOURCE}, 'last_edited_time': '2026-10-07T00:00:00Z',
            'properties': {'작업명': {'type': 'title', 'title': [{'plain_text': title}]},
                '클라이언트': {'type': 'select', 'select': {'name': client}},
                '작업 상태': {'type': 'select', 'select': {'name': status}},
                '콘텐츠': {'type': 'rich_text', 'rich_text': [{'plain_text': '직구 영양제'}]},
                '상위 항목': {'type': 'relation', 'relation': [{'id': p} for p in parents]}}}


class Gateway:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []
        self.response_pages = None

    def request(self, method, path, payload=None):
        self.calls.append((method, path, copy.deepcopy(payload)))
        if method == 'GET':
            return copy.deepcopy(next(r for r in self.rows if path == 'pages/' + r['id']))
        if self.response_pages:
            return copy.deepcopy(self.response_pages.pop(0))
        return {'results': copy.deepcopy(self.rows), 'has_more': False}


class WatchTests(unittest.TestCase):
    def setUp(self):
        self.report_sync = patch('pipeline.sync_reports', return_value={'state': 'reports_reconciled'})
        self.report_sync.start(); self.addCleanup(self.report_sync.stop)
        self.report_start = patch('pipeline.start_reporting', return_value={'state': 'linked'})
        self.report_start.start(); self.addCleanup(self.report_start.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.jobs = Jobs(Path(self.tmp.name) / 'jobs.sqlite3')
        self.parent = row('parent', '릴스27_마감', '진행 중')
        self.script = row('script', '원고작성', parents=['parent'])
        self.n = Gateway([self.parent, self.script])
        self.cfg = {'watch_work_db': True, 'data_source_id': SOURCE, 'clients': {}, 'allowed_page_ids': []}
        self.stamp = datetime(2026, 10, 7, tzinfo=timezone.utc)

    def tearDown(self):
        self.jobs.db.close()
        self.tmp.cleanup()

    def count(self):
        return self.jobs.db.execute('SELECT COUNT(*) FROM runs').fetchone()[0]

    def test_bootstrap_watches_all_clients_and_only_script_own_status_triggers(self):
        self.n.rows += [row('new-parent', '릴스01_마감', client='새 고객'),
                       row('new-script', '원고작성', parents=['new-parent'], client='새 고객')]
        self.assertEqual(poll(self.cfg, self.jobs, self.n)['watched_scripts'], 2)
        self.assertEqual(self.count(), 0)
        self.script['properties']['작업 상태']['select']['name'] = '진행 중'
        self.assertEqual(poll(self.cfg, self.jobs, self.n)['enqueued'], 1)
        self.assertEqual(poll(self.cfg, self.jobs, self.n)['enqueued'], 0)
        self.assertEqual(self.count(), 1)

    def test_existing_in_progress_are_baselined_atomically_not_mass_started(self):
        self.script['properties']['작업 상태']['select']['name'] = '진행 중'
        refresh(self.n, self.jobs, SOURCE, clock=self.stamp)
        self.assertEqual(self.jobs.db.execute('SELECT status FROM observed WHERE page_id=?', ('script',)).fetchone()[0], '진행 중')
        self.assertEqual(poll(self.cfg, self.jobs, self.n)['enqueued'], 0)
        self.assertEqual(self.count(), 0)

    def test_new_in_progress_page_is_enqueued_once_after_baseline(self):
        poll(self.cfg, self.jobs, self.n)
        self.n.rows += [row('parent2', '릴스28_마감'), row('script2', '원고작성', '진행 중', ['parent2'])]
        self.assertEqual(poll(self.cfg, self.jobs, self.n)['enqueued'], 1)
        self.assertEqual(poll(self.cfg, self.jobs, self.n)['active'], 1)
        self.assertEqual(self.count(), 1)

    def test_shooting_nested_script_wrong_client_and_incomplete_relation_excluded(self):
        malformed = row('incomplete', '원고작성', parents=['parent'])
        malformed['properties']['상위 항목']['has_more'] = True
        self.n.rows += [row('shoot', '촬영', '진행 중', ['parent']),
                       row('nested', '원고작성', '진행 중', ['script']),
                       row('other-client', '원고작성', parents=['parent'], client='다른 고객'), malformed]
        targets, stats = refresh(self.n, self.jobs, SOURCE, clock=self.stamp)
        self.assertEqual([p['id'] for p in targets], ['script'])

    def test_pagination_is_complete_and_bad_cursor_does_not_move_checkpoint(self):
        self.n.response_pages = [{'results': [self.parent], 'has_more': True, 'next_cursor': 'next'},
                                 {'results': [self.script], 'has_more': False}]
        targets, _ = refresh(self.n, self.jobs, SOURCE, clock=self.stamp, pause=lambda _: None)
        self.assertEqual(len(targets), 1)
        saved = dict(self.jobs.db.execute('SELECT * FROM watch_sync').fetchone())
        self.n.response_pages = [{'results': [], 'has_more': True, 'next_cursor': 'loop'},
                                 {'results': [], 'has_more': True, 'next_cursor': 'loop'}]
        with self.assertRaises(ValueError):
            refresh(self.n, self.jobs, SOURCE, clock=self.stamp + timedelta(minutes=1), pause=lambda _: None)
        self.assertEqual(dict(self.jobs.db.execute('SELECT * FROM watch_sync').fetchone()), saved)
        self.assertEqual(self.jobs.db.execute('SELECT COUNT(*) FROM watch_targets').fetchone()[0], 1)

    def test_delta_overlaps_five_minutes_and_hourly_reconciliation_removes_deleted(self):
        refresh(self.n, self.jobs, SOURCE, clock=self.stamp)
        self.n.rows = []
        targets, _ = refresh(self.n, self.jobs, SOURCE, clock=self.stamp + timedelta(minutes=1))
        self.assertEqual(len(targets), 1)
        self.assertEqual(self.n.calls[-1][2]['filter']['last_edited_time']['on_or_after'],
                         (self.stamp - timedelta(minutes=5)).isoformat())
        targets, _ = refresh(self.n, self.jobs, SOURCE, clock=self.stamp + timedelta(hours=1))
        self.assertEqual(targets, [])
        self.assertNotIn('filter', self.n.calls[-1][2])

    def test_archiving_or_reparenting_stops_watching(self):
        refresh(self.n, self.jobs, SOURCE, clock=self.stamp)
        self.parent['archived'] = True
        targets, _ = refresh(self.n, self.jobs, SOURCE, clock=self.stamp + timedelta(minutes=1))
        self.assertEqual(targets, [])
        with self.assertRaises(ValueError):
            current_target(self.n, 'script', SOURCE)

    def test_foreign_database_is_rejected_without_partial_catalog(self):
        self.script['parent']['data_source_id'] = 'different'
        with self.assertRaises(ValueError):
            refresh(self.n, self.jobs, SOURCE, clock=self.stamp)
        self.assertEqual(self.jobs.db.execute('SELECT COUNT(*) FROM watch_pages').fetchone()[0], 0)

    def test_poll_never_invokes_writer_and_work_validates_current_parent_before_ai(self):
        with patch('pipeline.Pipeline.process') as writer:
            poll_once(self.cfg, self.jobs, self.n, None)
            self.script['properties']['작업 상태']['select']['name'] = '진행 중'
            poll_once(self.cfg, self.jobs, self.n, None)
            writer.assert_not_called()
            self.parent['properties']['클라이언트']['select']['name'] = '다른 고객'
            with patch('pipeline.report_collaboration'):
                self.assertEqual(work_once(self.cfg, self.jobs, self.n, None)['state'], 'waiting')
            writer.assert_not_called()

    def test_unknown_client_is_watched_but_waits_without_writer_or_repeat(self):
        poll(self.cfg, self.jobs, self.n)
        self.script['properties']['작업 상태']['select']['name'] = '진행 중'
        poll(self.cfg, self.jobs, self.n)
        with patch('work_db_watch.start_thread'), patch('pipeline.report_collaboration'), patch('pipeline.Pipeline.process') as writer:
            self.assertEqual(work_once(self.cfg, self.jobs, self.n, None)['state'], 'waiting')
            self.assertEqual(work_once(self.cfg, self.jobs, self.n, None)['state'], 'idle')
            writer.assert_not_called()
        stats = poll(self.cfg, self.jobs, self.n)
        self.assertEqual((stats['active'], stats['waiting'], stats['enqueued']), (0, 1, 0))

    def test_worker_reuses_pipeline_for_connected_client(self):
        poll(self.cfg, self.jobs, self.n)
        self.script['properties']['작업 상태']['select']['name'] = '진행 중'
        poll(self.cfg, self.jobs, self.n)
        cfg = dict(self.cfg, clients={'이용혁': {}})
        with patch('work_db_watch.start_thread'), patch('pipeline.Pipeline.process', return_value={'state': 'fixture'}) as writer:
            self.assertEqual(work_once(cfg, self.jobs, self.n, None)['state'], 'fixture')
            writer.assert_called_once()

    def test_reporting_failure_does_not_stop_connected_worker(self):
        poll(self.cfg, self.jobs, self.n)
        self.script['properties']['작업 상태']['select']['name'] = '진행 중'
        poll(self.cfg, self.jobs, self.n)
        rid = self.jobs.db.execute('SELECT id FROM runs').fetchone()[0]
        with patch('pipeline.start_reporting', side_effect=RuntimeError('Slack unavailable')), \
             patch('pipeline.Pipeline.process', return_value={'state': 'fixture'}) as writer:
            self.assertEqual(work_once(dict(self.cfg, clients={'이용혁': {}}), self.jobs, self.n, None)['state'], 'fixture')
        writer.assert_called_once()
        self.assertEqual(self.jobs.get(rid)['state'], 'active')


if __name__ == '__main__':
    unittest.main()
