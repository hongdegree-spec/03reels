"""Explicit user-authorized recovery through the bridge host; never scheduled."""
import argparse
import fcntl
import json
import time
from pathlib import Path
import ide_bridge as bridge
from ide_ipc import IdeIPC
from slack_dev import Store
import claude_runner

FAILED = ('claude_failed', 'claude_stalled', 'ide_stalled', 'ide_result_missing', 'ide_interrupted')


def close_stale_native(store, row, cfg, panels, authorization, stale_seconds=1800):
    """Explicit stop-only recovery; never requeue work or mark its deliverable done."""
    if not authorization.strip():
        raise ValueError('Explicit stop authorization is required')
    if row['state'] != 'ide_running':
        return 'skipped'
    manifest = json.loads(store.get_meta('ide_job:' + row['ts']) or '{}')
    if manifest.get('runner') == 'claude':
        return 'skipped_non_native'
    path = bridge.thread_source(cfg['codex_home'], manifest['thread_id'])
    before = path.stat()
    if Path(manifest['result_file']).exists():
        return 'result_pending'
    status = panels.native_status(bridge.ROOT, manifest['thread_id'])
    if status.get('thread_id') != manifest['thread_id']:
        raise ValueError('Native status belongs to a different thread')
    kind = status.get('status', {}).get('type')
    if kind == 'active':
        if time.time() - before.st_mtime < stale_seconds:
            return 'live_preserved'
        panels.interrupt_native(bridge.ROOT, manifest['thread_id'], manifest['turn_id'], authorization)
        return 'interrupted_wait_for_terminal'
    if kind != 'idle':
        return 'blocked_native_status'
    if bridge.native_termination(path, manifest['turn_id']):
        return 'terminal_pending'
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        return 'changed_retry'
    # Preserve existing results and later activity. Only this confirmed-idle prefix is ignored.
    if Path(manifest['result_file']).exists():
        return 'result_pending'
    receipt = bridge.idle_receipt_path(path)
    receipt.parent.mkdir(parents=True, exist_ok=True)
    receipt.write_text(json.dumps({'path': str(path.resolve()), 'offset': after.st_size,
        'authorization': authorization, 'response': status, 'at': time.time()}))
    audit = {'authorization': authorization, 'state': row['state'], 'manifest': manifest,
             'native_status': status, 'action': 'close_without_restart', 'at': time.time()}
    with store.db:
        store.set_meta('recovery:' + row['ts'] + ':' + str(time.time_ns()), json.dumps(audit, ensure_ascii=False))
        store.change(row['ts'], state='cancelled', error='')
    return 'cancelled_without_restart'


def recover(store, row, cfg, ipc, authorization, stale_seconds=1800):
    manifest = json.loads(store.get_meta('ide_job:' + row['ts']) or '{}')
    state = row['state']
    if state in ('ide_running', 'ide_dispatching'):
        if manifest.get('runner') == 'claude':
            if claude_runner.alive(manifest.get('pid', 0)):
                return 'live_preserved'
        else:
            path = bridge.thread_source(cfg['codex_home'], manifest['thread_id'])
            if time.time() - path.stat().st_mtime < stale_seconds:
                return 'live_preserved'
            owner = ipc.owner(manifest['thread_id'])
            if not owner:
                return 'blocked_no_owner'
            offset = path.stat().st_size
            response = ipc.interrupt(manifest['thread_id'], manifest['turn_id'], owner)['result']
            if not response.get('ok'):
                raise RuntimeError('Native interrupt did not confirm idle')
            if response.get('interruptedTurnId') is not None:
                return 'interrupted_wait_for_terminal'
            # Native owner confirms there is no active turn. Ignore only the
            # historical prefix; every later task_started remains busy.
            if path.stat().st_size != offset:
                return 'changed_retry'
            receipt = bridge.idle_receipt_path(path)
            receipt.parent.mkdir(parents=True, exist_ok=True)
            receipt.write_text(json.dumps({'path': str(path.resolve()), 'offset': offset,
                'authorization': authorization, 'response': response, 'at': time.time()}))
    elif state not in FAILED:
        return 'skipped'
    elif manifest.get('runner') == 'claude' and claude_runner.alive(manifest.get('pid', 0)):
        return 'live_preserved'
    # Preserve the old execution and artifacts in the host audit. The next
    # instruction reads current files before continuing, rather than replaying.
    audit = {'authorization': authorization, 'state': state, 'manifest': manifest, 'at': time.time()}
    context = ('사용자가 채널의 막힌 작업 전체 복구와 즉시 진행을 명시적으로 지시했습니다. '
        '이전 실행의 저장 파일·결과·Slack 전달 여부를 먼저 확인하고 남은 작업만 이어서 수행하세요. '
        '완성된 산출물을 중복 작성하거나 이미 전달한 파일을 재전송하지 마세요. '
        '동일 스레드의 후속 대기 지시도 확인해 최신 피드백을 반영하세요. '
        '원고 세부 주제 미승인 단계는 그대로 지키세요. 이전 실행 기록: '
        + json.dumps(manifest, ensure_ascii=False))
    with store.db:
        store.set_meta('recovery:' + row['ts'] + ':' + str(time.time_ns()), json.dumps(audit, ensure_ascii=False))
        store.set_meta('recovery_context:' + row['ts'], context)
    store.change(row['ts'], state='queued', error='')
    return 'requeued'


def start_independent_latest(store, route, cfg, ipc, parent, authorization, panels=None):
    """Explicit user-requested independent start; preserve other live jobs."""
    if not authorization.strip() or parent not in route.get('start_thread_allowlist', []):
        raise ValueError('Explicit authorization and an allowed thread are required')
    if store.db.execute("SELECT 1 FROM messages WHERE parent=? AND state IN ('ide_running','ide_dispatching')", (parent,)).fetchone():
        return {'state': 'live_preserved'}
    pending = [r for r in bridge.eligible_queue(store, route) if r['parent'] == parent]
    if not pending: return {'state': 'idle'}
    row = pending[-1]
    if store.get_meta('ide_job:' + row['ts']):
        raise ValueError('Existing execution must be reconciled before independent start')
    panels = panels or bridge.IdePanels()
    key = 'independent_start:' + row['ts']
    audit = store.get_meta(key)
    if audit:
        audit = json.loads(audit)
    else:
        old_thread = store.get_meta('ide_thread:' + parent) or route['thread_id']
        receipt = (store.directory / 'conversations' / (row['ts'] + '-independent.json')).resolve()
        receipt.parent.mkdir(parents=True, exist_ok=True)
        panels.probe(bridge.ROOT)
        settings = bridge.inherited_settings(bridge.thread_source(cfg['codex_home'], old_thread), bridge.ROOT)
        audit = {'authorization': authorization, 'previous_thread': old_thread, 'receipt': str(receipt)}
        with store.db: store.set_meta(key, json.dumps(audit, ensure_ascii=False))
        panels.create(bridge.ROOT, settings, receipt, route['label'] + ' · 우선 · ' + parent)
    receipt = Path(audit['receipt'])
    if not receipt.exists(): raise RuntimeError('Conversation creation unconfirmed; do not recreate')
    creation = json.loads(receipt.read_text())
    if creation.get('error'): raise RuntimeError(str(creation['error']))
    with store.db:
        store.set_meta('ide_thread:' + parent, creation['thread_id'])
        store.set_meta('recovery_context:' + row['ts'], '사용자 명시적 지시로 다른 작업을 유지한 채 별도 대화에서 즉시 진행합니다. 같은 스레드의 이전 지시 전체와 최신 저장 상태를 확인하고 최신 수정·확정 주제를 반영하세요. 중복 저장을 피하고 원래 Slack 스레드에 결과를 보고하세요. ' + authorization)
    slack = bridge.Slack(route['slack'], store.directory / 'outbox.sqlite3')
    try:
        result = bridge._advance(store, slack, {**route, 'orchestrator': 'codex'}, ipc, cfg['codex_home'],
                                 allow_start=True, panels=panels, instruction_ts=row['ts'], allow_claude=False)
    finally: slack.close()
    if result['state'] == 'started':
        with store.db:
            for older in pending[:-1]:
                store.set_meta('superseded_by:' + older['ts'], row['ts'])
                store.change(older['ts'], state='superseded')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--authorization', required=True)
    parser.add_argument('--instruction', action='append', required=True)
    parser.add_argument('--stop-only', action='store_true', help='Close confirmed stale native executions without requeueing')
    args = parser.parse_args()
    cfg = bridge.config()
    with (bridge.STATE / 'tick.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        ipc = IdeIPC(cfg['ipc_socket'])
        try:
            found = set()
            for route in cfg['routes']:
                store = Store(bridge.STATE / route['slack']['channel_id'])
                try:
                    for ts in args.instruction:
                        row = store.db.execute('SELECT * FROM messages WHERE ts=?', (ts,)).fetchone()
                        if row:
                            found.add(ts)
                            outcome = (close_stale_native(store, dict(row), cfg, bridge.IdePanels(), args.authorization)
                                       if args.stop_only else recover(store, dict(row), cfg, ipc, args.authorization))
                            print(json.dumps({'channel': route['label'], 'instruction': ts,
                                'state': outcome}, ensure_ascii=False), flush=True)
                finally:
                    store.close()
            if found != set(args.instruction):
                raise ValueError('Unknown recovery instruction')
        finally:
            ipc.close()


if __name__ == '__main__':
    main()
