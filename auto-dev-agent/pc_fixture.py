"""Per-request PC opt-in; local protocol only. No listener or remote transport."""
from decimal import Decimal
import hashlib
import json
import re
import uuid

CHANNEL = 'C0C69UN1N31'
PREFIX = 'PC에서 실행:'
REQUEST = '버전 확인'
FIXTURE = 'source-version-v1'
WAITING, CLAIMED, READY = 'pc_waiting', 'pc_claimed', 'pc_result_ready'
BLOCKED, UNCERTAIN = 'pc_blocked', 'pc_uncertain'
PENDING = (WAITING, CLAIMED, READY, UNCERTAIN)
ACTIVE_LOCAL = ('queued', 'ide_dispatching', 'ide_running', 'running',
                'cancel_requested', 'ide_result_missing', 'ide_stalled')
PIN = 'c3d851e0a37c1334314beea7f86ba7bea693e458'
ACTIVATION = 'pc_fixture_after'
MANIFEST = '480d04a36b967ee90710b8bfd1a53cc0f3f2ae0ee11c9af23a136b742246708b'


def slack_target(text):
    text = text.strip()
    return 'pc' if text.startswith(PREFIX) else 'mac'


def activated(after, ts):
    # Missing gate means disabled. This value may be installed locally only
    # after a verified transport is explicitly enabled, never from GitHub.
    if not all(isinstance(x,str) and re.fullmatch(r'[0-9]+\.[0-9]{1,9}',x) for x in (after,ts)):
        return False
    return Decimal(ts)>Decimal(after)>0


def decision(target, text, channel, owner, *, slack=False, root=True, enabled=False):
    if target != 'pc':
        return None, ''
    if not owner:
        return BLOCKED, 'PC 실행 시험은 인증된 소유자의 지시만 접수합니다.'
    if not root:
        return BLOCKED, 'PC 실행 시험은 기존 업무의 담당을 변경하지 않습니다. 새 업무에서 선택하세요.'
    if channel != CHANNEL:
        return BLOCKED, 'PC 실행 시험은 개발지시 채널에서만 지원합니다.'
    body = text.strip()
    if slack and body.startswith(PREFIX):
        body = body[len(PREFIX):].strip()
    if body != REQUEST:
        return BLOCKED, '현재 PC 실행 시험은 버전 확인만 지원합니다. Mac으로 대신 실행하지 않습니다.'
    if not enabled:
        return BLOCKED, 'PC 실행 시험 연결이 아직 활성화되지 않았습니다. Mac으로 대신 실행하지 않습니다.'
    return WAITING, ''


def record(store, ts, target, error):
    if target == 'pc':
        store.set_meta('job_executor:' + ts, 'pc')
        if error:
            store.db.execute('UPDATE messages SET error=? WHERE ts=?', (error, ts))


def assignment(store, ts):
    return store.get_meta('job_executor:' + ts) or 'mac'


def ack_text(row):
    if row['state'] == WAITING:
        return 'PC 버전 확인을 대기로 접수했습니다. PC가 준비되기 전에는 실행되지 않으며 Mac에서 대신 실행하지 않습니다.'
    if row['state'] == BLOCKED:
        return row['error'] or '이 PC 작업은 현재 실행할 수 없습니다.'
    return None


def relevant(route, parent):
    allowed = route.get('start_thread_allowlist')
    return (route.get('slack',{}).get('channel_id') == CHANNEL and not route.get('paused')
            and route.get('execution_target') != 'pc'  # never enable old whole-channel receiver
            and parent not in route.get('held_threads', {})
            and (allowed is None or parent in allowed))


def needs_reconciliation(store, parent):
    return bool(store.db.execute(
        'SELECT 1 FROM messages WHERE parent=? AND state IN (?,?,?,?) LIMIT 1',
        (parent, *PENDING)).fetchone())


def abandon_on_stop(store, parent):
    # A stop before claim is conclusive. A stop after claim cannot prove the
    # worker never started. Preserve receipt/ownership and do not redispatch.
    store.db.execute('UPDATE messages SET state=? WHERE parent=? AND state IN (?,?)',
                     ('cancelled', parent, WAITING, READY))
    store.db.execute('UPDATE messages SET state=?,error=? WHERE parent=? AND state=?',
                     (UNCERTAIN, 'PC 실행 또는 종료를 확인하지 못했습니다.', parent, CLAIMED))


def _identity(route, parent, ts):
    cfg = route['slack']
    # Task ID and instruction ID are internal; do not fabricate a Slack timestamp.
    team = cfg.get('team_id')
    if not isinstance(team, str) or not re.fullmatch(r'T[A-Z0-9]{8,}', team):
        raise ValueError('Verified workspace required')
    def digest(values):
        return hashlib.sha256(json.dumps(values, separators=(',', ':')).encode()).hexdigest()
    task = digest([team, cfg['channel_id'], parent])
    return task, digest([task, ts, FIXTURE])


def claim(store, route, ts, worker, *, ready=False):
    """Host-only call. Must receive transport-verified worker readiness later.

    Until transport is implemented, only isolated test code calls this function.
    Any claimed instruction remains assigned across process restart.
    """
    if not ready:
        return None
    if not isinstance(worker, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', worker):
        raise ValueError('Invalid verified worker ID')
    with store.db:
        store.db.execute('BEGIN IMMEDIATE')
        item = store.db.execute('SELECT * FROM messages WHERE ts=?', (ts,)).fetchone()
        if (not item or item['state'] != WAITING or not item['acked']
                or assignment(store, ts) != 'pc' or not relevant(route, item['parent'])
                or not activated(route.get(ACTIVATION), ts)):
            return None
        if store.db.execute(
                'SELECT 1 FROM messages WHERE parent=? AND ts<>? AND (state IN (?,?,?,?,?,?,?,?,?,?) '
                'OR (state=? AND CAST(ts AS REAL)<CAST(? AS REAL))) LIMIT 1',
                (item['parent'], ts, *ACTIVE_LOCAL, CLAIMED, UNCERTAIN, READY, WAITING, ts)).fetchone():
            return None
        task, job = _identity(route, item['parent'], ts)
        proof = {'task_id':task, 'job_id':job, 'claim':uuid.uuid4().hex, 'worker':worker,
                 'fixture':FIXTURE, 'revision':PIN, 'manifest_sha256':MANIFEST}
        store.set_meta('pc_claim:' + ts, json.dumps(proof, sort_keys=True))
        store.db.execute('UPDATE messages SET state=? WHERE ts=?', (CLAIMED,ts))
        return proof


def uncertain(store, ts, proof):
    """Record an ambiguous execution or result; never reset to waiting."""
    with store.db:
        store.db.execute('BEGIN IMMEDIATE')
        if json.loads(store.get_meta('pc_claim:' + ts) or 'null') != proof or not proof:
            raise ValueError('PC claim mismatch')
        store.db.execute('UPDATE messages SET state=?,error=? WHERE ts=? AND state=?',
                         (UNCERTAIN,'PC 결과 미확인. 중복 실행하지 않습니다.',ts,CLAIMED))


def complete(store, route, ts, proof, result):
    """Accept the same bounded result idempotently; no route or data from worker."""
    if (not isinstance(result, dict)
        or set(result) != {'fixture','revision','manifest_sha256','platform','node'}
        or result['fixture'] != FIXTURE or result['revision'] != PIN
        or result['manifest_sha256'] != MANIFEST or result['platform'] != 'win32'
        or not isinstance(result['node'], str) or not re.fullmatch(r'v[0-9]+\.[0-9]+\.[0-9]+',result['node'])):
        raise ValueError('Unexpected PC fixture result')
    raw = json.dumps(result, sort_keys=True)
    with store.db:
        store.db.execute('BEGIN IMMEDIATE')
        row = store.db.execute('SELECT * FROM messages WHERE ts=?', (ts,)).fetchone()
        saved = json.loads(store.get_meta('pc_claim:' + ts) or 'null')
        if (not row or not proof or saved != proof
                or _identity(route, row['parent'], ts) != (proof['task_id'],proof['job_id'])):
            raise ValueError('PC claim mismatch')
        previous = store.get_meta('pc_fixture_result:' + ts)
        if previous:
            if previous != raw:
                raise ValueError('Conflicting PC result')
            return
        if row['state'] not in (CLAIMED, UNCERTAIN):
            raise ValueError('PC job is not awaiting reconciliation')
        store.set_meta('pc_fixture_result:' + ts, raw)
        summary = f'PC 버전 확인 완료: Windows, Node {result["node"]}, 소스 {PIN[:7]}.'
        value = {'status':'done','summary':summary,
                 'verification':'고정 소스 manifest SHA-256 일치. 실제 Codex 실행은 검증하지 않았습니다.'}
        # A stop may have arrived while the fixture was in flight: acknowledge
        # the receipt for reconciliation without sending a stale result.
        stopped = store.db.execute(
            "SELECT 1 FROM messages WHERE parent=? AND CAST(ts AS REAL)>CAST(? AS REAL) AND text='중지'",
            (row['parent'],ts)).fetchone()
        store.db.execute('UPDATE messages SET state=?,result=?,error=? WHERE ts=?',
                         ('cancelled' if stopped else READY,
                          '' if stopped else json.dumps(value, ensure_ascii=False),'',ts))


def publish_ready(store, slack, route):
    """Use the existing origin-aware wrapper and its immutable event key."""
    sent = 0
    for row in store.db.execute('SELECT * FROM messages WHERE state=? ORDER BY ts', (READY,)).fetchall():
        if not relevant(route, row['parent']):
            continue
        proof = json.loads(store.get_meta('pc_claim:' + row['ts']) or '{}')
        result = json.loads(row['result'])
        # Including instruction timestamp lets Pixel Reports resolve the
        # original source, without ever sending to a synthetic parent.
        slack.post('pc-fixture:result:' + row['ts'] + ':' + proof['job_id'],
                   result['summary'] + '\n' + result['verification'],row['parent'])
        store.change(row['ts'], state='reported')
        sent += 1
    return sent
