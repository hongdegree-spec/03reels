"""Paused status automation must leave queued work and explicit commands intact."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from jobs import Jobs
from pipeline import main, poll_once, work_once


class StatusTriggerPauseTests(unittest.TestCase):
    def test_disabled_poll_skips_both_discovery_modes_and_all_clients(self):
        for watch in (True, False):
            with self.subTest(watch_work_db=watch):
                jobs, notion, ai = Mock(), Mock(), Mock()
                config = {'notion_status_trigger_enabled': False, 'watch_work_db': watch}
                with patch('pipeline.sync_reports') as reports:
                    result = poll_once(config, jobs, notion, ai)
                self.assertEqual(result[0]['state'], 'disabled')
                for client in (jobs, notion, ai, reports):
                    self.assertEqual(client.mock_calls, [])

    def test_disabled_worker_preserves_existing_active_run(self):
        with tempfile.TemporaryDirectory() as directory:
            jobs = Jobs(Path(directory) / 'jobs.sqlite3')
            try:
                page = {'id': 'script', 'properties': {
                    '작업명': '원고작성', '작업 상태': '대기',
                    '클라이언트': '고객', '콘텐츠': '소재'},
                    'page_last_edited_at': '2026-11-08T00:00:00Z'}
                jobs.observe(page, ['script'])
                page['properties']['작업 상태'] = '진행 중'
                rid = jobs.observe(page, ['script'])['run_id']
                before = list(jobs.db.iterdump())
                notion, ai = Mock(), Mock()
                with patch('pipeline.sync_reports') as reports:
                    result = work_once({'notion_status_trigger_enabled': False}, jobs, notion, ai)
                self.assertEqual(result['state'], 'disabled')
                self.assertEqual(list(jobs.db.iterdump()), before)
                self.assertEqual(jobs.get(rid)['state'], 'active')
                for client in (notion, ai, reports):
                    self.assertEqual(client.mock_calls, [])
            finally:
                jobs.db.close()

    def test_scheduled_cli_exits_before_db_auth_model_or_browser(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / 'config.json'
            config.write_text(json.dumps({'notion_status_trigger_enabled': False}))
            for command in ('poll', 'work'):
                with self.subTest(command=command), contextlib.ExitStack() as stack:
                    clients = [stack.enter_context(patch('pipeline.' + name)) for name in
                               ('Jobs', 'Notion', 'make_model', 'ChromeTab')]
                    stack.enter_context(patch('sys.argv', ['pipeline.py', '--config', str(config), command]))
                    output = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
                    self.assertEqual(main(), 0)
                    self.assertEqual(json.loads(output.getvalue())['state'], 'disabled')
                    for client in clients:
                        self.assertEqual(client.mock_calls, [])

    def test_explicit_resume_is_still_available(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / 'config.json'
            config.write_text(json.dumps({'notion_status_trigger_enabled': False}))
            argv = ['pipeline.py', '--config', str(config), 'resume', '--run-id', 'run',
                    '--directory', directory, '--agent']
            with patch('sys.argv', argv), patch('pipeline.Jobs'), patch('pipeline.ChromeTab'), \
                    patch('pipeline.Pipeline') as pipeline, contextlib.redirect_stdout(io.StringIO()):
                pipeline.return_value.process.return_value = {'state': 'complete'}
                self.assertEqual(main(), 0)
                pipeline.return_value.process.assert_called_once_with('run', Path(directory))


if __name__ == '__main__':
    unittest.main()
