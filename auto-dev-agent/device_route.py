"""Bridge ingress for existing authorized Slack/Pixel queues; no device-side polling."""
from decimal import Decimal
import json
from pathlib import Path

import channel_ownership
from device_dispatch import Ledger, raw

LEGACY_BLOCKED = ('ide_dispatching','ide_running','ide_result_missing','ide_stalled','pc_queued','pc_legacy_hold')
FEATURES = {'원고작성': 'writing', '개발지시': 'development', '영상편집': 'video_download',
            '스케줄관리': 'scheduling', '영업채널': 'sales'}


def enabled(config):
    return config.get('enabled') is True and config.get('migration_verified') is True


def ledger(config, directory):
    return Ledger(Path(directory) / 'device-dispatch', config['source_revision'], config.get('devices', {}))


def observe(store, slack, route, ipc, home, bridge, panels=None):
    for row in store.db.execute("SELECT ts FROM messages WHERE state IN ('ide_dispatching','ide_running') ORDER BY ts").fetchall():
        bridge._advance(store, slack, route, ipc, home, False, panels, row['ts'], False)


def stage(store, slack, route, ipc, home, bridge, panels=None):
    observe(store, slack, route, ipc, home, bridge, panels)
    config = route.get('device_dispatch', {})
    if not enabled(config):
        return {'state': 'device_migration_not_verified', 'started': False}
    if not channel_ownership.may_receive(route['slack']['channel_id']):
        return {'state': 'central_intake_only', 'started': False}
    q = ledger(config, store.directory.parent)
    count, waiting = 0, []
    def wait(row, reason):
        waiting.append({'instruction':row['ts'], 'reason':reason})
        store.change(row['ts'], error=reason)
    if route['label'] in q.policy['paused_channels'] or route.get('paused'):
        return {'state':'paused', 'accepted':0, 'started':False}
    for row in bridge.eligible_queue(store, route):
        row = dict(row)
        parent, ts = row['parent'], row['ts']
        if store.db.execute('SELECT 1 FROM messages WHERE parent=? AND state IN (?,?,?,?,?,?)', (parent,*LEGACY_BLOCKED)).fetchone():
            wait(row, '기존 실행·접수 미확인 담당권 확인 대기')
            continue
        # An existing conversation is not a transferable checkpoint. Default: wait.
        if any(store.get_meta(prefix + parent) for prefix in ('ide_thread:', 'headless_codex_session:', 'claude_thread:')):
            checkpoint = config.get('verified_context_bindings', {}).get(route['slack']['channel_id'], {}).get(parent)
            if not checkpoint or not checkpoint.get('receipt'):
                wait(row, '기존 스레드 담당·체크포인트 확인 대기')
                continue
            q.bind_checkpoint(raw([route['slack']['channel_id'],parent]), checkpoint['device'], checkpoint['receipt'])
        feature = FEATURES.get(route['label'])
        profile = config.get('profiles', {}).get(route['slack']['channel_id'])
        if not profile or not feature or feature not in profile.get('capabilities', []):
            wait(row, '승인된 기능·계정·파일 요구사항 프로필 미설정')
            continue  # Missing trusted requirements cannot be guessed from a message.
        origin = store.get_meta('ide_origin:' + ts) or 'slack_participant'
        sender = store.get_meta('instruction_sender:' + ts)
        if origin == 'pixel_owner':
            receipt = store.get_meta('pixel_receipt:' + ts)
            if not receipt or store.get_meta('pixel_request:' + receipt) != ts or not sender:
                wait(row, '원 Pixel 인증 접수 영수증·발신자 확인 대기')
                continue
            source, destination = 'pixel', {'kind': 'pixel', 'receipt': receipt}
        elif origin in ('authorized_schedule', 'authorized_reference_schedule', 'authorized_comment_watch'):
            source, sender = 'schedule', origin
            destination = {'kind':'slack', 'channel_id':route['slack']['channel_id'], 'parent':parent}
        elif origin == 'slack_participant' and sender:
            source = 'slack'
            destination = {'kind':'slack', 'channel_id':route['slack']['channel_id'], 'parent':parent}
        else:
            wait(row, '정상 접수 발신자 확인 대기')
            continue  # No fallback impersonation of approver for old unidentified rows.
        prior = []
        for previous in store.db.execute('SELECT ts,text,result FROM messages WHERE parent=?', (parent,)):
            if Decimal(previous['ts']) < Decimal(ts):
                prior.append({**dict(previous), 'sender_id':store.get_meta('instruction_sender:' + previous['ts']) or ''})
        prior.sort(key=lambda r: Decimal(r['ts']))
        received = store.get_meta('instruction_received_at:' + ts)
        if not received:
            import time
            received = str(time.time())
            with store.db: store.set_meta('instruction_received_at:' + ts, received)
        pipeline_context = store.get_meta('pipeline_context:' + parent) or ''
        scopes, requirements = [], profile
        if pipeline_context:
            bound = json.loads(pipeline_context)
            client = bound.get('client')
            if client:
                customer = profile.get('customer_requirements', {}).get(client)
                if not customer:
                    wait(row, '검증된 고객 범위의 계정·파일·기능 권한 프로필 확인 대기')
                    continue
                scopes = [client]
                requirements = {key: sorted(set(profile.get(key, [])) | set(customer.get(key, [])))
                                for key in ('capabilities','accounts','files')}
        job = dict(accepted_at=float(received), origin=source, channel_id=route['slack']['channel_id'], parent=parent,
                   instruction_id=ts, revision=int(store.get_meta('device_revision:' + ts) or '0'), text=row['text'], sender_id=sender,
                   destination=destination, context=prior, previous_result=row.get('result', ''),
                   input_kind=store.get_meta('pixel_kind:' + ts) or 'instruction',
                   pipeline_context=pipeline_context, customer_scopes=scopes,
                   feature=feature, label=route['label'],
                   capabilities=requirements['capabilities'], accounts=requirements.get('accounts', []),
                   files=requirements.get('files', []), screen=profile.get('screen', True),
                   weight=profile.get('weight', 1), stage=profile.get('stage', 'task'),
                   priority=q.policy['channel_priority'].get(route['label'], 0))
        if route['label'] == '영상편집' and job['stage'] not in ('download', 'screen'):
            wait(row, '영상 원본 다운로드·화면 단계만 기기 배정 가능; 나머지는 Cloud 정책')
            continue  # Cloud policy owns the rest; never submit a whole video task locally.
        accepted = q.accept(job)
        with store.db:
            store.set_meta('device_job:' + ts, accepted['id'])
            store.db.execute("UPDATE messages SET state='device_queued' WHERE ts=? AND state='queued'", (ts,))
        count += 1
    return {'state': 'device_queue', 'accepted': count, 'waiting': waiting, 'started': False}


def collect_blocks(routes, directory):
    """Recheck holds/controls/old owners at every reservation and return attempt."""
    from slack_dev import Store
    blocked, paused = set(), set()
    for route in routes:
        channel = route['slack']['channel_id']
        store = Store(Path(directory) / channel)
        try:
            for r in store.db.execute('SELECT DISTINCT parent FROM messages'):
                parent = r[0]
                key = raw([channel, parent])
                if route.get('paused') or route['label'] == '영업채널' or parent in route.get('held_threads', {}) or (
                        route.get('start_thread_allowlist') is not None and parent not in route['start_thread_allowlist']):
                    paused.add(key)
                if store.db.execute('SELECT 1 FROM messages WHERE parent=? AND state IN (?,?,?,?,?,?)', (parent,*LEGACY_BLOCKED)).fetchone():
                    blocked.add(key)
                # An acknowledged exact stop has priority over dispatch and output.
                if store.db.execute("SELECT 1 FROM messages WHERE parent=? AND state='control' AND acked=1", (parent,)).fetchone():
                    paused.add(key)
        finally:
            store.close()
    return blocked, paused


def controls(q, routes, directory, adapter):
    from slack_dev import Store
    for route in routes:
        store = Store(Path(directory) / route['slack']['channel_id'])
        try:
            for control in store.db.execute("SELECT * FROM messages WHERE state='control' AND acked=1 AND text='중지'").fetchall():
                if store.db.execute('SELECT 1 FROM messages WHERE parent=? AND state IN (?,?,?,?,?,?)', (control['parent'],*LEGACY_BLOCKED)).fetchone():
                    continue
                thread = raw([route['slack']['channel_id'], control['parent']])
                if q.stop_before(thread, control['ts'], adapter):
                    store.change(control['ts'], state='reported')
        finally:
            store.close()


def cycle(cfg, directory, adapter=None, slack_factory=None):
    """Called AFTER all routes poll/stage, so channels share one aging queue.

    adapter is injected by the host's existing approved connection bootstrap. This
    source snapshot has no approved two-device transport, so the default blocks.
    It is deliberately impossible to choose a transport via Slack/Pixel JSON.
    """
    config = cfg.get('device_dispatch', {})
    if not enabled(config):
        return {'state': 'device_migration_not_verified', 'started': False}
    if channel_ownership.local_device() != 'mac':
        return {'state': 'central_intake_only', 'started': False}
    if adapter is None:
        return {'state': 'approved_device_adapter_missing', 'started': False}
    q = ledger(config, directory)
    controls(q, cfg['routes'], directory, adapter)
    blocked, paused = collect_blocks(cfg['routes'], directory)
    probe_errors = {}
    for device in config.get('devices', {}):
        try:
            receipt = adapter.heartbeat(device)
            if receipt:
                q.heartbeat(device, receipt['identity'], receipt['info'])
        except (ConnectionError, TimeoutError, OSError):
            probe_errors[device] = 'connection_unavailable'
        except (ValueError, KeyError, TypeError):
            probe_errors[device] = 'heartbeat_rejected_without_refresh'
    # Pause/hold never cancels or releases existing reservations.
    decisions = q.reserve(blocked, paused)
    # Do not submit a reserved but not-yet-sent task after a new pause/hold.
    blocked2, paused2 = collect_blocks(cfg['routes'], directory)
    q.drive(adapter, blocked2 | paused2)
    if slack_factory is not None:
        blocked3, paused3 = collect_blocks(cfg['routes'], directory)
        q.deliver(ReturnAdapter(adapter, q, cfg['routes'], directory, slack_factory), blocked3 | paused3)
        apply_returns(q, cfg['routes'], directory)
        report_waits(q, cfg['routes'], directory, slack_factory)
    return {'state': 'device_dispatch', 'decisions': decisions, 'probe_errors':probe_errors}


class ReturnAdapter:
    """Existing Slack durable outbox / Pixel meta reports; no arbitrary destination."""
    def __init__(self, worker_adapter, q, routes, directory, slack_factory):
        self.worker = worker_adapter
        self.q, self.directory, self.slack_factory = q, Path(directory), slack_factory
        self.routes = {r['slack']['channel_id']: r for r in routes}

    def __getattr__(self, name):
        return getattr(self.worker, name)

    def _return(self, jid, destination, result=None):
        from slack_dev import Store
        import ide_bridge
        row = self.q.status(jid)
        job = json.loads(row['payload'])
        if job.get('result_policy')=='internal_video_download_v1':
            raise ValueError('Internal video downloads cannot issue generic final returns')
        if destination != job['destination'] or row['state'] != 'finished':
            raise ValueError('Immutable original destination required')
        route = self.routes[job['channel_id']]
        store = Store(self.directory / job['channel_id'])
        slack = None
        try:
            source = store.db.execute('SELECT * FROM messages WHERE ts=?', (job['instruction_id'],)).fetchone()
            if not source or source['parent'] != job['parent']:
                raise ValueError('Original intake disappeared; reconcile before return')
            later = [r for r in store.db.execute('SELECT ts FROM messages WHERE parent=? AND acked=1', (job['parent'],))
                     if Decimal(r['ts']) > Decimal(job['instruction_id'])]
            if later:
                return None  # A newly accepted followup/stop beats a late worker result.
            if route.get('paused') or job['parent'] in route.get('held_threads', {}):
                return None
            result = json.loads(row['result'])
            text = result['summary'] + '\n\n검증: ' + result['verification']
            if result['question']:
                text += '\n\n' + result['question']
            if destination['kind'] == 'pixel':
                receipt = destination['receipt']
                if (store.get_meta('pixel_receipt:' + source['ts']) != receipt
                        or store.get_meta('pixel_request:' + receipt) != source['ts']
                        or store.get_meta('ide_origin:' + source['ts']) != 'pixel_owner'):
                    raise ValueError('Original Pixel intake receipt required')
                key = 'pixel_report:' + source['parent'] + ':device-' + jid
                with store.db:
                    old = store.get_meta(key)
                    value = {'instruction': source['ts'], 'text': text, 'at': job['received_at']}
                    if old and json.loads(old) != value:
                        raise ValueError('Conflicting Pixel result report')
                    store.db.execute('INSERT OR IGNORE INTO meta VALUES(?,?)', (key, raw(value)))
            else:
                slack = self.slack_factory(route['slack'], store.directory / 'outbox.sqlite3')
                # Slack.post already has durable intent + lookup of ambiguous writes.
                # Re-entering this path cannot submit an ambiguous Slack write again.
                ide_bridge.send_public(slack, dict(source), 'final_answer', text, 'device:result:' + jid)
            return {'id': jid, 'destination': destination, 'delivered': True}
        finally:
            store.close()
            if slack:
                slack.close()

    def deliver(self, jid, destination, result):
        return self._return(jid, destination, result)

    def lookup_delivery(self, jid, destination):
        return self._return(jid, destination)


def apply_returns(q, routes, directory):
    """Resume only a confirmed continue receipt; never resume from disconnection."""
    from slack_dev import Store
    import hashlib
    for route in routes:
        store = Store(Path(directory) / route['slack']['channel_id'])
        try:
            for row in store.db.execute("SELECT * FROM messages WHERE state='device_queued'").fetchall():
                jid = store.get_meta('device_job:' + row['ts'])
                status = q.status(jid)
                if json.loads(status['payload']).get('result_policy')=='internal_video_download_v1':
                    continue
                if status['state'] in ('cancelled', 'stopped'):
                    store.change(row['ts'], state='cancelled')
                    continue
                with q.db() as db:
                    delivery = db.execute('SELECT state FROM deliveries WHERE id=?', (jid,)).fetchone()
                if not delivery or delivery[0] not in ('delivered','superseded'):
                    continue
                result = json.loads(status['result'])
                state = 'device_superseded' if delivery[0] == 'superseded' else 'reported'
                with store.db:
                    if delivery[0] == 'delivered' and result['state'] == 'continue':
                        attempt = int(store.get_meta('device_revision:' + row['ts']) or '0') + 1
                        digest = hashlib.sha256(raw(result).encode()).hexdigest()
                        repeat = int(store.get_meta('device_repeat:' + row['ts']) or '0') + 1 if store.get_meta('device_digest:' + row['ts']) == digest else 0
                        store.set_meta('device_revision:' + row['ts'], str(attempt))
                        store.set_meta('device_digest:' + row['ts'], digest)
                        store.set_meta('device_repeat:' + row['ts'], str(repeat))
                        state = 'ide_stalled' if repeat >= 2 or attempt > 5 else 'queued'
                    store.db.execute('UPDATE messages SET state=?,result=? WHERE ts=?', (state, raw(result), row['ts']))
        finally:
            store.close()


WAIT_LABELS = {
    'heartbeat_missing':'기기 연결 증명 없음', 'heartbeat_stale_or_not_ready':'Heartbeat 오래됨/실행 준비 안 됨',
    'missing_customer_scopes':'승인된 고객 접근 범위 없음', 'missing_capabilities':'필수 기능 없음', 'missing_accounts':'필수 계정 권한 없음', 'missing_files':'필수 파일 없음',
    'disk_below_minimum':'여유 디스크 20GiB 미만', 'cpu_load_above_limit':'CPU load 시작 기준 초과',
    'screen_busy_locked_user_or_unknown':'화면 사용 중·잠금·사용자 우선·상태 미확인',
    'background_slots_or_weight_full':'백그라운드 슬롯/가중 부담 가득 참',
    'explicit_device_context_handoff_required':'명시 기기와 기존 컨텍스트가 충돌하여 검증된 이관 필요',
    'thread_running_or_unconfirmed':'같은 스레드 실행·영수증 확인 대기',
    'earlier_instruction_in_thread':'같은 스레드 앞선 지시 대기',
    'cloud_only_stage':'Cloud 전용 단계', 'paused_or_held':'보류 상태 유지',
    'no_eligible_device':'필수 조건을 만족하는 기기 없음',
    'required_device_unavailable':'명시한 기기 대기', 'context_device_unavailable':'기존 컨텍스트 기기 대기',
}


def report_waits(q, routes, directory, slack_factory):
    from slack_dev import Store
    import hashlib
    import ide_bridge
    for route in routes:
        if route.get('paused'):
            continue
        store = Store(Path(directory) / route['slack']['channel_id'])
        slack = None
        try:
            for row in store.db.execute("SELECT * FROM messages WHERE state='device_queued'").fetchall():
                jid = store.get_meta('device_job:' + row['ts'])
                status = q.status(jid)
                if json.loads(status['payload']).get('result_policy')=='internal_video_download_v1':
                    continue
                if status['state'] != 'queued' or not status['reason']:
                    continue
                why = json.loads(status['reason'])
                text = '기기 배정 대기: ' + WAIT_LABELS.get(why['reason'], why['reason'])
                for device, reasons in why.get('reasons', {}).items():
                    text += '\n' + device + ': ' + ', '.join(WAIT_LABELS.get(r,r) for r in reasons)
                store.change(row['ts'], error=text)
                event = 'device:wait:' + row['ts'] + ':' + hashlib.sha256((jid+text).encode()).hexdigest()
                if store.get_meta('ide_origin:' + row['ts']) == 'pixel_owner':
                    key = 'pixel_report:' + row['parent'] + ':' + hashlib.sha256(event.encode()).hexdigest()
                    with store.db:
                        store.db.execute('INSERT OR IGNORE INTO meta VALUES(?,?)', (key, raw({'instruction':row['ts'],'text':text})))
                else:
                    if slack is None:
                        slack = slack_factory(route['slack'], store.directory/'outbox.sqlite3')
                    try:
                        ide_bridge.send_public(slack,dict(row),'commentary',text,event)
                    except (RuntimeError, OSError):
                        pass  # Existing outbox preserves ambiguous delivery for lookup.
        finally:
            store.close()
            if slack:
                slack.close()
