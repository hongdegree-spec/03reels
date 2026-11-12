"""Central bridge adapter: writing-channel jobs have no local/Mac fallback."""
import hashlib
import json
from pathlib import Path

import pc_dispatch


def advance(store, slack, route, ipc, home, bridge, panels=None):
    # Observe accepted legacy work without starting another local job or moving it.
    legacy = list(store.db.execute(
        "SELECT ts FROM messages WHERE state IN ('ide_dispatching','ide_running') ORDER BY ts"))
    for row in legacy:
        bridge._advance(store, slack, route, ipc, home, False, panels, row['ts'], False)
    cfg = route.get('pc_remote', {})
    if not cfg.get('enabled'):
        return {'state': 'waiting_for_pc_connection', 'device': 'pc', 'dispatched': False}
    checkout = Path(cfg['source_checkout']).resolve()
    queue = pc_dispatch.Queue(Path(cfg['queue_state']), pc_dispatch.revision(checkout))
    updates = []
    for raw in store.db.execute("SELECT * FROM messages WHERE state='pc_queued' ORDER BY ts").fetchall():
        row = dict(raw)
        job_id = store.get_meta('pc_job:' + row['ts'])
        state = queue.status(job_id)
        if state['state'] == 'cancelled':
            store.change(row['ts'], state='cancelled')
        elif state['result']:
            result = pc_dispatch.result_value(state['result'])
            text = result['summary'] + '\n\n검증: ' + result['verification']
            if result['question']: text += '\n\n' + result['question']
            bridge.send_public(slack, row, 'final_answer', text, 'pc:result:' + job_id)
            next_state = 'reported'
            if result['state'] == 'continue':
                attempt = int(store.get_meta('pc_attempt:' + row['ts']) or '0') + 1
                digest = hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()
                repeat = int(store.get_meta('pc_repeat:' + row['ts']) or '0') + 1 if digest == store.get_meta('pc_digest:' + row['ts']) else 0
                with store.db:
                    store.set_meta('pc_attempt:' + row['ts'], str(attempt))
                    store.set_meta('pc_digest:' + row['ts'], digest)
                    store.set_meta('pc_repeat:' + row['ts'], str(repeat))
                    store.set_meta('pc_payload:' + row['ts'], '')
                next_state = 'ide_stalled' if repeat >= 2 or attempt > 5 else 'queued'
            store.change(row['ts'], state=next_state, result=json.dumps(result, ensure_ascii=False))
        updates.append({'state': state['state'], 'device': 'pc'})
    # A stop never cancels unknown running PC work by assuming it has terminated.
    for raw in store.db.execute("SELECT * FROM messages WHERE state='control' AND acked=1").fetchall():
        row = dict(raw)
        stop = queue.cancel_pending(pc_dispatch.CHANNEL + ':' + row['parent'])
        bridge.send_public(slack, row, 'final_answer',
            'PC 대기 작업을 취소했습니다.' + (' 실행 중인 PC 작업은 종료 확인이 필요하며 재배정하지 않았습니다.'
                if stop['running_requires_targeted_stop'] else ''), 'pc:stop:' + row['ts'])
        store.change(row['ts'], state='reported')
    blocked = {r[0] for r in store.db.execute(
        "SELECT parent FROM messages WHERE state IN ('ide_dispatching','ide_running','ide_result_missing','ide_stalled','pc_queued')")}
    for raw in bridge.eligible_queue(store, route):
        row = dict(raw)
        if row['parent'] in blocked:
            continue
        # Old conversation/source ownership needs a confirmed handoff, not a stale PID.
        prior_owner = store.get_meta('ide_thread:' + row['parent']) or store.get_meta('headless_codex_session:' + row['parent'])
        if prior_owner and row['parent'] not in cfg.get('released_threads', []):
            updates.append({'state': 'waiting_for_owner_handoff', 'device': 'pc'})
            continue
        old = store.get_meta('pc_payload:' + row['ts'])
        if old:
            payload = json.loads(old)
        else:
            bridge.instruction_identity(store, route, row)
            previous = [dict(r) for r in store.db.execute(
                'SELECT ts,text,result FROM messages WHERE parent=? AND ts<? ORDER BY ts DESC LIMIT 6',
                (row['parent'], row['ts']))]
            payload = {'revision': queue.commit, 'channel_id': pc_dispatch.CHANNEL,
                       'attempt': int(store.get_meta('pc_attempt:' + row['ts']) or '0'),
                       'instruction': {k: row[k] for k in ('parent', 'ts', 'text', 'sender_id')},
                       'previous': list(reversed(previous)), 'previous_result': row.get('result', ''),
                       'pipeline_context': store.get_meta('pipeline_context:' + row['parent']) or ''}
            with store.db:
                store.set_meta('pc_payload:' + row['ts'], json.dumps(payload, ensure_ascii=False))
        job_id = queue.enqueue(payload)
        with store.db:
            store.set_meta('pc_job:' + row['ts'], job_id)
        store.change(row['ts'], state='pc_queued')
        blocked.add(row['parent'])
        bridge.send_public(slack, row, 'commentary', 'PC 전용 작업으로 접수했습니다. PC 연결과 동일 소스 버전 확인 후 실행합니다.',
                           'pc:queued:' + job_id)
        updates.append({'state': 'waiting_for_pc', 'device': 'pc', 'dispatched': False})
    return updates[-1] if updates else {'state': 'idle', 'device': 'pc'}
