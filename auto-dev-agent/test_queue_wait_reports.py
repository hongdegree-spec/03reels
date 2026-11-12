import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import ide_bridge
import queue_wait_reports as reports
from slack_dev import Store
from test_slack_dev import FakeSlack


class QueueWaitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.route = dict(label='개발지시', orchestrator='codex_headless', priority=100,
                          thread_id='11111111-1111-4111-8111-111111111111',
                          slack=dict(channel_id='C0123456789', approver_id='U0123456789'))
        self.store = Store(self.root / 'C0123456789')
        self.slack = FakeSlack()

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def accept(self, ts, title, parent=None, state='queued', runner='codex_headless'):
        with self.store.db:
            self.store.accept(dict(ts=ts, text=title, user=self.slack.approver_id,
                                   **({'thread_ts': parent} if parent else {})), self.slack.approver_id, '100.0')
            self.store.set_meta('ide_job:' + ts, json.dumps(dict(runner=runner)))
        self.store.change(ts, acked=1, state=state)

    def report(self, tasks=None, reason=''):
        return reports.report(self.store, self.slack, self.route,
                              reports.snapshot([self.route], self.root) if tasks is None else tasks,
                              1, reason, ide_bridge.durable_note)

    def test_names_occupying_work_and_reports_only_changed_blocker(self):
        self.accept('200.000001', '자막 추출 수정', state='ide_running')
        self.accept('201.000001', '대기 보고 개선')
        self.assertEqual(self.report(), 1)
        text, parent = list(self.slack.sent.values())[-1]
        self.assertEqual(parent, '201.000001')
        self.assertIn('선행 작업: 개발지시', text)
        self.assertIn('자막 추출 수정', text)
        self.assertIn('/C0123456789/p200000001', text)
        self.assertEqual(self.report(), 0)
        self.store.change('200.000001', state='reported')
        self.accept('202.000001', '검증 자동화', state='ide_running')
        self.assertEqual(self.report(), 1)
        self.assertIn('검증 자동화', list(self.slack.sent.values())[-1][0])
        # Returning to an earlier blocker is a new change, not a duplicate.
        self.store.change('202.000001', state='reported')
        self.store.change('200.000001', state='ide_running')
        self.assertEqual(self.report(), 1)
        self.assertEqual(len(self.slack.sent), 3)

    def test_same_thread_missing_result_is_not_called_running(self):
        self.accept('200.1', '접수 미확인 작업', state='ide_result_missing')
        self.accept('201.1', '후속 요청', parent='200.1')
        self.assertEqual(self.report(), 1)
        self.assertIn('이전 실행 결과 확인', list(self.slack.sent.values())[-1][0])
        self.assertNotIn('사용 중', list(self.slack.sent.values())[-1][0])

    def test_held_thread_is_preserved_without_resource_wait_report(self):
        self.accept('200.1', '보류')
        self.accept('201.1', '후속', parent='200.1')
        self.route['held_threads'] = {'200.1': '사용자 보류 지시'}
        self.assertEqual(self.report(reason='CPU 부하 높음'), 0)
        self.assertTrue(all(not t['eligible'] for t in reports.snapshot([self.route], self.root)))
        self.assertEqual(self.store.message('200.1')['state'], 'queued')

    def test_resources_and_fifo_wait_are_distinct_from_running(self):
        self.accept('200.1', '먼저 접수된 작업')
        self.accept('201.1', '다음 작업')
        self.assertEqual(self.report(reason='메모리 압박'), 2)
        for text, _ in self.slack.sent.values():
            self.assertIn('메모리 압박', text)
            self.assertNotIn('선행 작업:', text)
        self.assertEqual(self.report(), 1)
        text = list(self.slack.sent.values())[-1][0]
        self.assertIn('배정되기를', text)
        self.assertIn('먼저 접수된 작업', text)

    def test_legacy_work_does_not_consume_new_headless_slot(self):
        self.accept('200.1', '기존 실행', state='ide_running', runner='claude')
        self.accept('201.1', '독립 스레드')
        self.assertEqual(self.report(), 0)

    def test_unlimited_capacity_never_reports_independent_tasks_as_slot_blockers(self):
        self.accept('200.1', '진행중', state='ide_running')
        self.accept('201.1', '로딩중인 이전 독립 작업')
        self.accept('202.1', '다음 독립 작업')
        tasks = reports.snapshot([self.route], self.root)
        self.assertEqual(reports.report(self.store, self.slack, self.route, tasks,
                                       float('inf'), '', ide_bridge.durable_note), 0)
        self.accept('203.1', '같은 스레드 후속', parent='200.1')
        tasks = reports.snapshot([self.route], self.root)
        self.assertEqual(reports.report(self.store, self.slack, self.route, tasks,
                                       float('inf'), '', ide_bridge.durable_note), 1)
        self.assertIn('같은 스레드', list(self.slack.sent.values())[-1][0])

    def test_retry_uses_same_key_and_resumes_after_new_wait_episode(self):
        self.accept('200.1', '진행 작업', state='ide_running')
        self.accept('201.1', '대기 작업')
        with patch.object(self.slack, 'post', side_effect=RuntimeError('전송 미확인')) as post:
            with self.assertRaises(RuntimeError):
                self.report()
            key = post.call_args.args[0]
        self.assertEqual(self.report(), 1)
        self.assertIn(key, self.slack.sent)
        self.store.change('201.1', state='ide_running')
        self.report()
        self.store.change('201.1', state='queued')
        self.assertEqual(self.report(), 1)
        self.assertEqual(len(self.slack.sent), 2)

    def test_pause_allowlist_unacked_and_terminal_requests_are_not_notified(self):
        self.accept('200.1', '진행 작업', state='ide_running')
        self.accept('201.1', '미접수 작업')
        self.store.change('201.1', acked=0)
        self.accept('202.1', '완료 작업', state='reported')
        self.accept('203.1', '허용목록 제외')
        self.route['start_thread_allowlist'] = []
        self.assertEqual(self.report(), 0)
        self.route.pop('start_thread_allowlist')
        self.route['paused'] = True
        self.assertEqual(self.report(), 0)

    def test_task_title_escapes_mentions_and_masks_credentials(self):
        self.accept('200.1', '<@U0123456789> <!channel> sk-' + 'a' * 20, state='ide_running')
        self.accept('201.1', '대기 작업')
        self.report()
        text = list(self.slack.sent.values())[-1][0]
        self.assertNotIn('<@', text)
        self.assertNotIn('<!channel>', text)
        self.assertNotIn('a' * 20, text)

    def test_tick_reports_cross_channel_blocker_after_admission_without_models(self):
        other = {**self.route, 'label': '영상편집', 'priority': 0,
                 'slack': {**self.route['slack'], 'channel_id': 'C0222222222'}}
        self.accept('200.1', '대기 알림 개발', state='ide_running')
        second = Store(self.root / 'C0222222222')
        try:
            with second.db:
                second.accept(dict(ts='201.1', text='영상편집 수정', user=self.slack.approver_id),
                              self.slack.approver_id, '100.0')
            second.change('201.1', acked=1)
        finally:
            second.close()
        cfg = dict(enabled=True, routes=[other, self.route], ipc_socket='unused',
                   codex_home=str(self.root), cutover_at='100.0', codex=dict(parallel=1, resource_gate=False))
        clients = {r['slack']['channel_id']: FakeSlack() for r in cfg['routes']}
        with patch.object(ide_bridge, 'poll'), patch.object(ide_bridge, 'seed_pipeline_threads'), \
             patch.object(ide_bridge, 'advance', return_value=dict(state='ide_running')), \
             patch.object(ide_bridge.headless_codex, 'start') as start:
            ide_bridge.tick(cfg, self.root, ipc_factory=lambda _: None,
                            slack_factory=lambda settings, _: clients[settings['channel_id']])
            start.assert_not_called()
        text, parent = list(clients['C0222222222'].sent.values())[-1]
        self.assertEqual(parent, '201.1')
        self.assertIn('선행 작업: 개발지시', text)
        self.assertIn('대기 알림 개발', text)
        self.assertIn('/C0123456789/p2001', text)


if __name__ == '__main__':
    unittest.main()
