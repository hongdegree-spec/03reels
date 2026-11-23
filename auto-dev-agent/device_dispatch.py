"""Durable Mac coordinator. No listener, credentials, shell commands or lease retries.

The host supplies an already authenticated existing device adapter. A JSON user
message can never register a worker or choose an executable, account, file or path.
"""
from contextlib import contextmanager, closing
import hashlib
import hmac
import json
from pathlib import Path
import re
import sqlite3
import time
import uuid

import device_assignment as allocation

LIVE = ('assigned', 'running', 'uncertain')
RESULT_STATES = ('done', 'continue', 'needs_input')


def raw(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def result_value(value, job=None):
    if (not isinstance(value, dict) or value.get('state') not in RESULT_STATES
            or any(not isinstance(value.get(k), str) for k in ('summary', 'verification', 'question'))
            or not value['summary'].strip() or not value['verification'].strip()
            or (value['state'] == 'needs_input' and not value['question'].strip())):
        raise ValueError('Existing result contract required')
    if job and job.get('result_policy')=='internal_video_download_v1':
        from video_download_contract import result
        return result(value, job)
    return {k: value[k] for k in ('state', 'summary', 'verification', 'question')}


def checkout_revision(root):
    """Local trusted source path only; never takes a path from a task payload."""
    import subprocess
    def git(*args):
        return subprocess.check_output(['git','-C',str(root),*args],text=True,stderr=subprocess.DEVNULL,timeout=10).strip()
    revision = git('rev-parse','HEAD')
    if not re.fullmatch('[0-9a-f]{40}',revision) or git('status','--porcelain'):
        raise ValueError('Worker must use a clean pinned checkout')
    return revision


class Ledger:
    def __init__(self, directory, source_revision, registry, policy=None, clock=time.time):
        if not re.fullmatch('[0-9a-f]{40}', source_revision):
            raise ValueError('Pinned source commit required')
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.directory / 'dispatch.sqlite3'
        self.source, self.registry = source_revision, registry
        self.policy, self.clock = policy or allocation.load_policy(), clock
        if any(d not in ('pc', 'mac') or not c.get('identity') for d, c in registry.items()):
            raise ValueError('Approved device identity registry required')
        if len({c['identity'] for c in registry.values()}) != len(registry):
            raise ValueError('Device identities must be unique')
        if self.path.exists():
            if self.path.is_symlink():raise ValueError('Device ledger symlink rejected')
            with closing(sqlite3.connect(self.path.absolute().as_uri()+'?mode=ro',uri=True)) as previous_db:
                old=previous_db.execute("SELECT value FROM metadata WHERE key='source'").fetchone()
                previous=previous_db.execute("SELECT value FROM metadata WHERE key='registry'").fetchone()
            if old and old[0]!=self.source:raise ValueError('Reconcile/drain pinned release before changing source')
            if previous and previous[0]!=hashlib.sha256(raw(registry).encode()).hexdigest():
                raise ValueError('Approved identity/inventory registry changed; reconcile pinned release')
        with self.db() as db:
            db.executescript('''
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY,value TEXT);
                CREATE TABLE IF NOT EXISTS workers(device TEXT PRIMARY KEY,sequence INTEGER,info TEXT);
                CREATE TABLE IF NOT EXISTS bindings(thread TEXT PRIMARY KEY,device TEXT);
                CREATE TABLE IF NOT EXISTS jobs(sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                  id TEXT UNIQUE,thread TEXT,payload TEXT,digest TEXT,state TEXT,device TEXT,
                  token TEXT,operation TEXT,result TEXT,reason TEXT,sent INTEGER DEFAULT 0);
                CREATE TABLE IF NOT EXISTS deliveries(id TEXT PRIMARY KEY,state TEXT,receipt TEXT);
                CREATE TABLE IF NOT EXISTS stops(id TEXT PRIMARY KEY,job TEXT,operation TEXT,sent INTEGER,state TEXT);
            ''')
            db.execute('BEGIN IMMEDIATE')
            old = db.execute("SELECT value FROM metadata WHERE key='source'").fetchone()
            if old and old[0] != self.source:
                raise ValueError('Reconcile/drain pinned release before changing source')
            db.execute("INSERT OR IGNORE INTO metadata VALUES('source',?)", (self.source,))
            fingerprint = hashlib.sha256(raw(registry).encode()).hexdigest()
            previous = db.execute("SELECT value FROM metadata WHERE key='registry'").fetchone()
            if previous and previous[0] != fingerprint:
                raise ValueError('Approved identity/inventory registry changed; reconcile pinned release')
            db.execute("INSERT OR IGNORE INTO metadata VALUES('registry',?)", (fingerprint,))
        self.path.chmod(0o600)

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def heartbeat(self, device, authenticated_identity, info):
        config = self.registry.get(device)
        if not config or authenticated_identity != config['identity'] or info.get('source_revision') != self.source:
            raise ValueError('Existing approved connection identity and matching source required')
        seq = info.get('sequence')
        if type(seq) is not int or seq < 0 or type(info.get('ready')) is not bool:
            raise ValueError('Invalid heartbeat sequence/readiness')
        collected = allocation.number(info.get('collected_at'))
        if not 0 <= self.clock() - collected <= self.policy['availability_max_age_seconds']:
            raise ValueError('Stale/future probe cannot refresh availability')
        # Identity/permissions do not come from info. Ignore any user-provided extras.
        w = {key: sorted(set(info.get(key, [])) & set(config.get(key, [])))
             for key in ('capabilities', 'accounts', 'files', 'customer_scopes')}
        w.update(device=device, observed_at=collected, ready=info['ready'], source_revision=self.source)
        state = info.get('screen_state', 'unknown')
        if state not in ('free', 'busy', 'locked', 'user', 'unknown'):
            raise ValueError('Invalid screen state')
        operations = info.get('active_operations', [])
        if not isinstance(operations, list) or len(operations) != len(set(operations)) or any(not isinstance(v, str) or not re.fullmatch('[0-9a-f]{32}', v) for v in operations):
            raise ValueError('Invalid active operation inventory')
        w['active_operations'] = operations
        w['screen_state'] = state
        for key in ('active_jobs', 'screen_active', 'background_active'):
            if type(info.get(key, 0)) is not int or info.get(key, 0) < 0:
                raise ValueError('Invalid active slot count')
            w[key] = info.get(key, 0)
        for key in ('active_weight', 'background_weight', 'queued_weight', 'load_ratio', 'ram_ratio', 'disk_free_gib'):
            w[key] = allocation.number(info.get(key, 0))
        for key, default in (('background_slots', self.policy['default_background_slots']),
                             ('background_weight_limit', self.policy['default_background_weight_limit'])):
            allowed = config.get(key, default)
            reported = info.get(key, allowed)
            if type(allowed) is not int or type(reported) is not int or min(allowed, reported) < 0:
                raise ValueError('Invalid device capacity')
            w[key] = min(allowed, reported)
        with self.db() as db:
            old = db.execute('SELECT sequence FROM workers WHERE device=?', (device,)).fetchone()
            if old and seq <= old[0]:
                raise ValueError('Delayed/replayed heartbeat cannot refresh availability')
            db.execute('INSERT OR REPLACE INTO workers VALUES(?,?,?)', (device, seq, raw(w)))
        return w

    def accept(self, job):
        """Host-only: job is normalized from authorized Store/Pixel receipt + route profile."""
        required = ('origin', 'channel_id', 'parent', 'instruction_id', 'revision', 'text', 'sender_id',
                    'destination', 'capabilities', 'accounts', 'files', 'screen', 'weight', 'stage', 'priority')
        if any(k not in job for k in required) or job['origin'] not in ('slack', 'pixel', 'schedule'):
            raise ValueError('Normalized approved intake required')
        if not job['sender_id'] or not job['text'].strip() or type(job['revision']) is not int or job['revision'] < 0:
            raise ValueError('Verified sender and instruction revision required')
        for k in ('capabilities', 'accounts', 'files'):
            if not isinstance(job[k], list) or any(not isinstance(v, str) or not v for v in job[k]):
                raise ValueError('Trusted requirements inventory required')
        if not job['capabilities'] or type(job['screen']) is not bool:
            raise ValueError('Explicit workload profile required')
        if type(job['weight']) is not int or not 1 <= job['weight'] <= 4:
            raise ValueError('Weight must be 1..4')
        if job.get('result_policy') is not None:
            if (job['result_policy']!='internal_video_download_v1' or job.get('feature')!='video_download'
                    or job['stage']!='download' or not job.get('download_source')
                    or not job.get('input_provider_id') or not job.get('input_owner_id')):
                raise ValueError('Unsupported internal result policy/profile')
        allocation.number(job['priority'])
        for k in ('channel_id', 'parent', 'instruction_id'):
            if not isinstance(job[k], str) or not job[k]:
                raise ValueError('Source identity required')
        destination = job['destination']
        if job['origin'] == 'pixel':
            if set(destination) != {'kind', 'receipt'} or destination['kind'] != 'pixel' or not re.fullmatch('[0-9a-f]{32}', destination['receipt']):
                raise ValueError('Original Pixel receipt required')
        elif destination != {'kind': 'slack', 'channel_id': job['channel_id'], 'parent': job['parent']}:
            raise ValueError('Original Slack thread required')
        accepted_at = allocation.number(job.get('accepted_at', self.clock()))
        if accepted_at > self.clock():
            raise ValueError('Future intake receipt')
        # No revision/attempt is inferred from runtime reconnects.
        identity = [job[k] for k in ('channel_id', 'parent', 'instruction_id', 'revision')]
        jid = hashlib.sha256(raw(identity).encode()).hexdigest()
        digest = hashlib.sha256(raw(job).encode()).hexdigest()
        with self.db() as db:
            old = db.execute('SELECT digest FROM jobs WHERE id=?', (jid,)).fetchone()
            if old and old[0] != digest:
                raise ValueError('Conflicting duplicate intake; original preserved')
            if not old:
                payload = {**job, 'id': jid, 'thread': raw([job['channel_id'], job['parent']]),
                           'source_revision': self.source, 'received_at': accepted_at, 'explicit_device': allocation.explicit_device(job['text'])}
                db.execute('INSERT INTO jobs(id,thread,payload,digest,state,device,token,operation,result,reason) VALUES(?,?,?,?,?,?,?,?,?,?)',
                           (jid, payload['thread'], raw(payload), digest, 'queued', '', '', '', '', ''))
        return {'id': jid, 'accepted': True}

    def status(self, jid):
        with self.db() as db:
            row = db.execute('SELECT * FROM jobs WHERE id=?', (jid,)).fetchone()
            if row is None:
                raise ValueError('Unknown job')
            return dict(row)

    def cancel_unstarted(self,jid,reason):
        with self.db() as db:
            return bool(db.execute("UPDATE jobs SET state='cancelled',reason=? WHERE id=? AND sent=0 AND state IN ('queued','assigned')",
                                   (raw(dict(reason=reason)),jid)).rowcount)

    def bind_checkpoint(self, thread, device, receipt):
        if device not in self.registry or not isinstance(receipt, str) or not receipt.strip():
            raise ValueError('Verified existing device checkpoint required')
        with self.db() as db:
            old = db.execute('SELECT device FROM bindings WHERE thread=?', (thread,)).fetchone()
            if old and old[0] != device:
                raise ValueError('Existing owner cannot be replaced')
            db.execute('INSERT OR IGNORE INTO bindings VALUES(?,?)', (thread,device))
            db.execute('INSERT OR IGNORE INTO metadata VALUES(?,?)', ('checkpoint:'+thread, receipt))

    def reserve(self, blocked_threads=(), paused_threads=()):
        """Schedule ALL channels in one transaction; reservations never expire."""
        with self.db() as db:
            rows = db.execute('SELECT * FROM jobs').fetchall()
            jobs, reservations = [], []
            for row in rows:
                j = {**json.loads(row['payload']), 'sequence': row['sequence'], 'device': row['device'], 'operation': row['operation']}
                if row['state'] == 'queued':
                    j['paused'] = j['thread'] in paused_threads
                    jobs.append(j)
                elif row['state'] in LIVE:
                    reservations.append(j)
            workers = {r['device']: json.loads(r['info']) for r in db.execute('SELECT * FROM workers')}
            if db.execute("SELECT 1 FROM metadata WHERE key='connection_first_required' AND value='1'").fetchone():
                for device in self.registry:
                    workers.setdefault(device,{'device':device,'ready':False,'observed_at':0,'capabilities':[],
                        'accounts':[],'files':[],'customer_scopes':[],'tools':[],'screen_state':'unknown',
                        'background_slots':self.policy['default_background_slots'],
                        'background_weight_limit':self.policy['default_background_weight_limit']})
                for worker in workers.values():worker['connection_first']=True
            snapshot = dict(ownership_verified=True, workers=workers, jobs=jobs, reservations=reservations,
                            bindings=dict(db.execute('SELECT thread,device FROM bindings')),
                            blocked_threads=list(blocked_threads))
            decisions = allocation.plan(snapshot, self.policy, self.clock())['decisions']
            for d in decisions:
                if d['state'] == 'proposed':
                    token, operation = uuid.uuid4().hex, uuid.uuid4().hex
                    db.execute("UPDATE jobs SET state='assigned',device=?,token=?,operation=?,reason=? WHERE id=? AND state='queued'",
                               (d['device'], token, operation, raw(d), d['id']))
                    thread = next(j['thread'] for j in jobs if j['id'] == d['id'])
                    db.execute('INSERT OR IGNORE INTO bindings VALUES(?,?)', (thread, d['device']))
                else:
                    db.execute('UPDATE jobs SET reason=? WHERE id=?', (raw(d), d['id']))
        return decisions

    def proof(self, db, device, identity, jid, token):
        row = db.execute('SELECT * FROM jobs WHERE id=?', (jid,)).fetchone()
        config = self.registry.get(device, {})
        if (not row or not config or identity != config.get('identity') or row['device'] != device
                or not token or not hmac.compare_digest(row['token'], token)):
            raise ValueError('Work right does not match approved device')
        return row

    def acknowledge(self, device, identity, jid, token):
        with self.db() as db:
            row = self.proof(db, device, identity, jid, token)
            if row['state'] not in LIVE + ('finished',):
                raise ValueError('Not assigned')
            if row['state'] != 'finished':
                db.execute("UPDATE jobs SET state='running',sent=1 WHERE id=?", (jid,))
        return {'acknowledged': True}

    def finish(self, device, identity, jid, token, result):
        with self.db() as db:
            row = self.proof(db, device, identity, jid, token)
            job = {**json.loads(row['payload']), 'assigned_device':device, 'dispatch_operation':row['operation']}
            value = raw(result_value(result,job))
            if row['state'] == 'finished':
                if row['result'] != value:
                    raise ValueError('Conflicting completion receipt')
            elif row['state'] != 'running':
                raise ValueError('Execution ACK required')
            else:
                db.execute("UPDATE jobs SET state='finished',result=? WHERE id=?", (value, jid))
        return {'stored': True}

    def pending(self):
        with self.db() as db:
            return [dict(r) for r in db.execute("SELECT * FROM jobs WHERE state IN ('assigned','running','uncertain','finished') ORDER BY sequence")]

    def cancel_queued(self, thread):
        with self.db() as db:
            db.execute("UPDATE jobs SET state='cancelled' WHERE thread=? AND state='queued'", (thread,))
            return bool(db.execute("SELECT 1 FROM jobs WHERE thread=? AND state IN ('assigned','running','uncertain')", (thread,)).fetchone())

    def stop_before(self, thread, cutoff, adapter):
        """Only acknowledged exact stop controls; no forced termination or slot expiry."""
        from decimal import Decimal
        with self.db() as db:
            targets = [dict(r) for r in db.execute('SELECT * FROM jobs WHERE thread=?', (thread,))
                       if Decimal(json.loads(r['payload'])['instruction_id']) < Decimal(cutoff)]
            for row in targets:
                if row['state'] == 'finished':
                    db.execute("INSERT INTO deliveries VALUES(?,'superseded','') ON CONFLICT(id) DO UPDATE SET state='superseded' WHERE state!='delivered'", (row['id'],))
                if row['state'] == 'queued':
                    db.execute("UPDATE jobs SET state='cancelled' WHERE id=?", (row['id'],))
        waiting = False
        for row in targets:
            if row['state'] not in LIVE:
                continue
            sid = hashlib.sha256(raw([row['id'], cutoff]).encode()).hexdigest()
            with self.db() as db:
                db.execute("INSERT OR IGNORE INTO stops VALUES(?,?,?,0,'pending')", (sid, row['id'], uuid.uuid4().hex))
                stop = dict(db.execute('SELECT * FROM stops WHERE id=?', (sid,)).fetchone())
                if stop['state'] == 'stopped':
                    continue
                # A reserved operation never sent cannot have executed. Recheck sent
                # atomically so a concurrent driver cannot submit it after cancellation.
                current = db.execute('SELECT sent FROM jobs WHERE id=?', (row['id'],)).fetchone()
                if not current[0]:
                    db.execute("UPDATE jobs SET state='cancelled',sent=1 WHERE id=?", (row['id'],))
                    db.execute("UPDATE stops SET state='stopped' WHERE id=?", (sid,))
                    continue
                first = db.execute('UPDATE stops SET sent=1 WHERE id=? AND sent=0', (sid,)).rowcount
            try:
                receipt = (adapter.stop(row['device'], stop['operation'], row['operation']) if first
                           else adapter.lookup_stop(row['device'], stop['operation']))
                if (receipt and receipt.get('stopped') is True
                        and receipt.get('identity') == self.registry[row['device']]['identity']
                        and receipt.get('operation') == stop['operation']):
                    with self.db() as db:
                        db.execute("UPDATE jobs SET state='stopped' WHERE id=? AND state IN ('assigned','running','uncertain')", (row['id'],))
                        db.execute("UPDATE stops SET state='stopped' WHERE id=?", (sid,))
                else:
                    waiting = True
            except (ConnectionError, TimeoutError, OSError):
                waiting = True
        return not waiting

    def drive(self, adapter, blocked_threads=(), admission_guard=None,submit_claim=None):
        """adapter is an installed trusted object, never selected by a message.

        lookup must use operation IDs. No response is 'unknown', not 'not started'.
        Once an intent has been stored, submit is never repeated, even after crash.
        """
        with self.db() as db:
            required=db.execute("SELECT 1 FROM metadata WHERE key='connection_first_required' AND value='1'").fetchone()
        if required and admission_guard is None:
            raise ValueError('Connection-first admission guard required')
        pending = self.pending()
        pending.sort(key=lambda row: (
            -(json.loads(row['payload'])['priority'] + max(0, self.clock() - json.loads(row['payload'])['received_at']) / self.policy['aging_seconds']),
            row['sequence']))
        for row in pending:
            if row['state'] == 'finished':
                continue
            job = json.loads(row['payload'])
            if job['thread'] in blocked_threads and not row['sent']:
                continue
            if admission_guard is not None:
                allowed,reason=admission_guard(row,job)
                if not allowed:
                    with self.db() as db:db.execute('UPDATE jobs SET reason=? WHERE id=?',(raw({'reason':reason}),row['id']))
                    continue
            device = row['device']
            identity = self.registry[device]['identity']
            try:
                if row['sent']:
                    receipt = adapter.lookup(device, row['operation'])
                else:
                    if submit_claim is not None:changed=submit_claim(row,job)
                    else:
                        with self.db() as db:
                            changed = db.execute("UPDATE jobs SET sent=1,state='uncertain' WHERE id=? AND sent=0 AND state='assigned'", (row['id'],)).rowcount
                    if not changed:
                        continue
                    receipt = adapter.submit(device, row['operation'], row['token'], {**job, 'assigned_device': device, 'dispatch_operation':row['operation']})
                if not receipt:
                    continue
                if receipt.get('identity') != identity or receipt.get('operation') != row['operation']:
                    raise ValueError('Unverified execution receipt')
                if receipt.get('acknowledged') is True:
                    self.acknowledge(device, identity, row['id'], row['token'])
                    if receipt.get('result') is not None:
                        self.finish(device, identity, row['id'], row['token'], receipt['result'])
            except (ValueError, RuntimeError):
                with self.db() as db:
                    db.execute('UPDATE jobs SET reason=? WHERE id=?', (raw({'reason':'adapter_receipt_rejected_reconcile'}), row['id']))
            except (TimeoutError, ConnectionError, OSError):
                pass  # Assigned ownership and operation remain durable; no second submit.

    def deliver(self, adapter, blocked_threads=()):
        """Original destination + idempotency key only; uncertain sends use lookup."""
        for row in self.pending():
            if row['state'] != 'finished':
                continue
            job = json.loads(row['payload'])
            if job['thread'] in blocked_threads or job.get('result_policy')=='internal_video_download_v1':
                continue
            with self.db() as db:
                # Suppress stale results after a newer accepted instruction in the SAME thread.
                newer = db.execute("SELECT 1 FROM jobs WHERE thread=? AND sequence>? AND state!='cancelled'", (row['thread'], row['sequence'])).fetchone()
                if newer:
                    db.execute("INSERT INTO deliveries VALUES(?,'superseded','') ON CONFLICT(id) DO UPDATE SET state='superseded' WHERE state!='delivered'", (row['id'],))
                    continue
                existing = db.execute('SELECT * FROM deliveries WHERE id=?', (row['id'],)).fetchone()
                if existing and existing['state'] in ('delivered', 'superseded'):
                    continue
                if not existing:
                    db.execute("INSERT INTO deliveries VALUES(?,'uncertain','')", (row['id'],))
            try:
                receipt = (adapter.lookup_delivery(row['id'], job['destination']) if existing else
                           adapter.deliver(row['id'], job['destination'], json.loads(row['result'])))
                if receipt:
                    if receipt.get('id') != row['id'] or receipt.get('destination') != job['destination'] or receipt.get('delivered') is not True:
                        raise ValueError('Original-destination delivery receipt required')
                    with self.db() as db:
                        db.execute("UPDATE deliveries SET state='delivered',receipt=? WHERE id=?", (raw(receipt), row['id']))
            except (TimeoutError, ConnectionError, OSError):
                pass
            except (RuntimeError, ValueError):
                with self.db() as db:
                    db.execute('UPDATE jobs SET reason=? WHERE id=?', (raw({'reason':'original_destination_delivery_requires_reconcile'}), row['id']))


class WorkerJournal:
    """Device-side at-most-once starts + durable screen/background reservations.

    preflight is the approved local probe, executor the existing local runner.
    A crash keeps the reservation. No timeout is a release or retry permission.
    """
    def __init__(self, directory, device, source_revision):
        if not re.fullmatch('[0-9a-f]{40}', source_revision):
            raise ValueError('Pinned worker source required')
        self.source_revision = source_revision
        if device not in ('mac', 'pc'):
            raise ValueError('Known device required')
        import channel_ownership
        if channel_ownership.local_device() != device:
            raise ValueError('Actual local Mac/WSL2 device does not match approved worker')
        self.device = device
        self.path = Path(directory)
        self.path.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.database = self.path / 'worker.sqlite3'
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS operations(id TEXT PRIMARY KEY,job TEXT,state TEXT,result TEXT)')
        self.database.chmod(0o600)

    def execute(self, operation, job, executor, preflight):
        if not re.fullmatch('[0-9a-f]{32}', operation):
            raise ValueError('Invalid operation')
        if job.get('source_revision') != self.source_revision or job.get('assigned_device') != self.device:
            raise ValueError('Worker source/device mismatch')
        serialized = raw(job)
        db = sqlite3.connect(self.database, timeout=10)
        try:
            db.execute('BEGIN IMMEDIATE')
            prior = db.execute('SELECT job,state,result FROM operations WHERE id=?', (operation,)).fetchone()
            if prior:
                if prior[0] != serialized:
                    raise ValueError('Operation payload changed')
                return {'state': prior[1], 'result': json.loads(prior[2]) if prior[2] else None}
            if checkout_revision(Path(__file__).resolve().parent.parent) != self.source_revision:
                raise ValueError('Actual worker checkout differs from approved source')
            worker = preflight()  # Read current screen/user priority/resources, never manipulate UI.
            if worker.get('device') != self.device:
                raise ValueError('Wrong local device probe')
            p = allocation.load_policy()
            reservations = [{**json.loads(r[0]), 'device':self.device, 'operation':r[1]} for r in
                            db.execute("SELECT job,id FROM operations WHERE state='starting'")]
            errors = allocation.reasons(job, worker, reservations, p, time.time())
            if job['stage'] not in ('task', 'screen', 'download') or 'render' in job['capabilities']:
                errors.append('cloud_only_stage')
            if errors:
                raise ValueError('Local preflight blocked: ' + ','.join(errors))
            db.execute("INSERT INTO operations VALUES(?,?,'starting','')", (operation, serialized))
            db.commit()  # Persist intent and reserve slot BEFORE invoking the real runner.
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()
        # Executor must respect this screen lease and user-priority checks throughout
        # screen actions; this journal never opens/steals an app or closes a save dialog.
        result = result_value(executor(job),job)
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("UPDATE operations SET state='finished',result=? WHERE id=?", (raw(result), operation))
        return {'state':'finished', 'result':result}
