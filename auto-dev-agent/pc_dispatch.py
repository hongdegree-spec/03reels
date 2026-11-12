"""Single-coordinator PC queue. HTTP is loopback-only; remote access needs a TLS/SSH tunnel.

No Slack credentials, source code, or customer media are stored in Git. Claims never
expire into a retry: a missing PC receipt remains assigned until reconciled.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from decimal import Decimal
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
from urllib.parse import urlparse
from urllib.request import Request, urlopen
import uuid

CHANNEL = 'C0C6JKKBCHH'
ROOT = Path(__file__).resolve().parent.parent
MAX_BYTES = 4 * 1024 * 1024
TERMINAL = ('done', 'continue', 'needs_input', 'failed', 'cancelled')


def revision(root=ROOT):
    def git(*args):
        return subprocess.check_output(['git', '-C', str(root), *args], text=True,
                                       stderr=subprocess.DEVNULL, timeout=10).strip()
    commit = git('rev-parse', 'HEAD')
    if not re.fullmatch('[0-9a-f]{40}', commit) or git('status', '--porcelain'):
        raise ValueError('A clean pinned Git checkout is required')
    return commit


def result_value(value):
    if (not isinstance(value, dict) or value.get('state') not in ('done', 'continue', 'needs_input')
            or any(not isinstance(value.get(k), str) for k in ('summary', 'verification', 'question'))
            or not value['summary'].strip() or not value['verification'].strip()
            or (value['state'] == 'needs_input' and not value['question'].strip())):
        raise ValueError('Invalid existing writer result contract')
    return {k: value[k] for k in ('state', 'summary', 'verification', 'question')}


class Queue:
    def __init__(self, directory, commit):
        if not re.fullmatch('[0-9a-f]{40}', commit):
            raise ValueError('Pinned source commit required')
        self.directory, self.commit = Path(directory), commit
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.directory / 'pc.sqlite3'
        with self.db() as db:
            db.executescript('''
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS workers(id TEXT PRIMARY KEY, revision TEXT, at REAL);
                CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY, value TEXT);
                CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, thread TEXT, ts TEXT,
                  payload TEXT, digest TEXT, state TEXT, worker TEXT, receipt TEXT,
                  result TEXT, at REAL);
            ''')
            # executescript commits its caller's transaction; reacquire for release pinning.
            db.execute('BEGIN IMMEDIATE')
            old = db.execute("SELECT value FROM metadata WHERE key='revision'").fetchone()
            if old and old[0] != commit:
                raise ValueError('Queue belongs to a different source release; drain/reconcile before updating')
            db.execute("INSERT OR IGNORE INTO metadata VALUES('revision',?)", (commit,))
        os.chmod(self.path, 0o600)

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

    def register(self, info):
        if (info.get('device') != 'pc' or info.get('system') != 'Linux' or info.get('wsl') is not True
                or info.get('revision') != self.commit or info.get('ready') is not True
                or info.get('backend') != 'codex-exec'
                or not re.fullmatch('[0-9a-f]{16}', info.get('id', ''))):
            raise ValueError('Verified WSL PC, backend readiness, and matching source required')
        with self.db() as db:
            db.execute('INSERT OR REPLACE INTO workers VALUES(?,?,?)',
                       (info['id'], self.commit, time.time()))
        return {'registered': True, 'device': 'pc', 'revision': self.commit}

    def enqueue(self, payload):
        row = payload.get('instruction', {})
        if payload.get('channel_id') != CHANNEL or payload.get('revision') != self.commit:
            raise ValueError('PC writing channel and pinned source required')
        for key in ('parent', 'ts'):
            if not re.fullmatch(r'[0-9]+\.[0-9]{1,6}', row.get(key, '')):
                raise ValueError('Invalid Slack timestamp')
        if Decimal(row['ts']) < Decimal(row['parent']) or not isinstance(row.get('text'), str) or not row['text'].strip():
            raise ValueError('Invalid writing instruction')
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        if len(raw.encode()) > MAX_BYTES:
            raise ValueError('Writing input too large')
        attempt = payload.get('attempt', 0)
        if type(attempt) is not int or attempt < 0:
            raise ValueError('Invalid continuation attempt')
        identity = CHANNEL + ':' + row['ts'] + ':' + str(attempt)
        job_id = hashlib.sha256(identity.encode()).hexdigest()
        digest = hashlib.sha256(raw.encode()).hexdigest()
        with self.db() as db:
            old = db.execute('SELECT digest FROM jobs WHERE id=?', (job_id,)).fetchone()
            if old and old['digest'] != digest:
                raise ValueError('Existing instruction payload changed; reconcile before dispatch')
            if not old:
                db.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?)',
                           (job_id, CHANNEL + ':' + row['parent'], row['ts'], raw, digest,
                            'queued', '', '', '', time.time()))
        return job_id

    def status(self, job_id):
        with self.db() as db:
            row = db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
        if not row:
            raise ValueError('Unknown PC job')
        return {'id': row['id'], 'state': row['state'], 'worker': row['worker'],
                'revision': self.commit, 'result': json.loads(row['result']) if row['result'] else None}

    def claim(self, worker):
        with self.db() as db:
            registered = db.execute('SELECT * FROM workers WHERE id=?', (worker,)).fetchone()
            if (not registered or registered['revision'] != self.commit
                    or not 0 <= time.time() - registered['at'] <= 60):
                raise ValueError('PC readiness is stale or unknown')
            blocked = {r[0] for r in db.execute(
                "SELECT thread FROM jobs WHERE state IN ('claimed','running')")}
            rows = db.execute("SELECT * FROM jobs WHERE state='queued'").fetchall()
            rows = sorted(rows, key=lambda r: (Decimal(r['thread'].split(':')[1]), Decimal(r['ts']), r['at']))
            # The first pending instruction in a thread is its only eligible one.
            row = next((r for r in rows if r['thread'] not in blocked), None)
            if row is None:
                return None
            receipt = uuid.uuid4().hex
            db.execute("UPDATE jobs SET state='claimed',worker=?,receipt=? WHERE id=?",
                       (worker, receipt, row['id']))
            return {'id': row['id'], 'receipt': receipt, 'payload': json.loads(row['payload'])}

    def acknowledge(self, worker, job_id, receipt):
        with self.db() as db:
            row = db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
            self.owns(row, worker, receipt)
            if row['state'] not in ('claimed', 'running'):
                raise ValueError('Job is not executable')
            db.execute("UPDATE jobs SET state='running' WHERE id=?", (job_id,))
        return {'acknowledged': True}

    @staticmethod
    def owns(row, worker, receipt):
        if not row or row['worker'] != worker or not hmac.compare_digest(row['receipt'], receipt):
            raise ValueError('PC claim receipt does not match')

    def finish(self, worker, job_id, receipt, result):
        result = result_value(result)
        raw = json.dumps(result, ensure_ascii=False, sort_keys=True)
        with self.db() as db:
            row = db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
            self.owns(row, worker, receipt)
            if row['state'] in TERMINAL:
                if row['result'] != raw:
                    raise ValueError('Conflicting result; original receipt preserved')
            elif row['state'] != 'running':
                raise ValueError('Execution acknowledgement required before result')
            else:
                db.execute('UPDATE jobs SET state=?,result=? WHERE id=?', (result['state'], raw, job_id))
        return {'stored': True}

    def cancel_pending(self, thread):
        with self.db() as db:
            db.execute("UPDATE jobs SET state='cancelled' WHERE thread=? AND state='queued'", (thread,))
            live = db.execute("SELECT 1 FROM jobs WHERE thread=? AND state IN ('claimed','running')", (thread,)).fetchone()
        return {'pending_cancelled': True, 'running_requires_targeted_stop': bool(live)}


def server(queue, token, port=8765):
    if len(token) < 32:
        raise ValueError('A private token of at least 32 characters is required')

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # Never log prompts, headers, or customer input.

        def do_POST(self):
            status, result = 200, None
            try:
                if not hmac.compare_digest(self.headers.get('Authorization', ''), 'Bearer ' + token):
                    status, result = 401, {'error': 'unauthorized'}
                else:
                    length = int(self.headers.get('Content-Length', '0'))
                    if not 0 < length <= MAX_BYTES:
                        raise ValueError('Invalid request size')
                    data = json.loads(self.rfile.read(length))
                    if self.path == '/register': result = queue.register(data)
                    elif self.path == '/claim': result = queue.claim(data['worker'])
                    elif self.path == '/ack': result = queue.acknowledge(**data)
                    elif self.path == '/result': result = queue.finish(**data)
                    else: status, result = 404, {'error': 'unknown_operation'}
            except (ValueError, KeyError, TypeError):
                status, result = 400, {'error': 'invalid_request_or_state'}
            except Exception:
                status, result = 503, {'error': 'coordinator_unavailable'}
            body = json.dumps(result, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return ThreadingHTTPServer(('127.0.0.1', port), Handler)


def request(base, token, operation, data):
    parsed = urlparse(base)
    if (parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.path not in ('', '/') or parsed.scheme not in ('https', 'http')
            or (parsed.scheme == 'http' and parsed.hostname not in ('127.0.0.1', 'localhost', '::1'))):
        raise ValueError('Use HTTPS or a local endpoint through an authenticated SSH tunnel')
    req = Request(base.rstrip('/') + operation, data=json.dumps(data).encode(),
                  headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
    with urlopen(req, timeout=15) as response:
        raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError('Response too large')
    return json.loads(raw)


def readiness(root=ROOT):
    if platform.system() != 'Linux' or not os.environ.get('WSL_DISTRO_NAME'):
        raise ValueError('This worker must run on the Windows PC inside WSL2')
    if 'wsl2' not in platform.release().lower():
        raise ValueError('WSL2 kernel is required')
    if shutil.disk_usage(root).free < 20 * 1024 ** 3:
        raise ValueError('PC disk free space is below 20 GiB')
    if os.getloadavg()[0] > (os.cpu_count() or 1) * .8:
        raise ValueError('PC CPU load is high')
    binary = shutil.which('codex')
    if not binary:
        raise ValueError('Local Codex CLI is unavailable')
    login = subprocess.run([binary, 'login', 'status'], capture_output=True, timeout=15)
    if login.returncode:
        raise ValueError('Local Codex login is required')
    import workflow_context
    workflow_context.build(root, '원고작성', '원고')
    return {'device': 'pc', 'id': hashlib.sha256(socket.gethostname().encode()).hexdigest()[:16],
            'system': 'Linux', 'wsl': True, 'revision': revision(root),
            'backend': 'codex-exec', 'ready': True}


def worker_once(base, token, root=ROOT):
    """Explicit Codex CLI backend; existing guides/validators, no Mac IDE emulation."""
    info = readiness(root)
    request(base, token, '/register', info)
    job = request(base, token, '/claim', {'worker': info['id']})
    if not job:
        return {'state': 'idle', 'device': 'pc'}
    # Everything below is intentionally at-most-once: any crash preserves ownership.
    local = root / 'device-setup/local/pc-jobs' / job['id']
    local.mkdir(parents=True, exist_ok=False, mode=0o700)
    (local / 'claim.json').write_text(json.dumps(job), encoding='utf-8')
    proof = {'worker': info['id'], 'job_id': job['id'], 'receipt': job['receipt']}
    request(base, token, '/ack', proof)
    payload = job['payload']
    if payload['revision'] != revision(root):
        raise ValueError('PC source changed after claim; execution was not started')
    import workflow_context
    prompt = workflow_context.build(root, '원고작성', payload['instruction']['text'])
    prompt += ('\n이 실행은 원고작성 채널의 PC 전용 Codex CLI 작업입니다. 기존 원고 기능·'
               '고객 가이드·전체 원문 검증·prepare/plan/verify를 사용하세요. '
               '자료와 결과는 device-setup/local/ 아래에 보존하세요. '
               '기존 세부 주제 승인이 없으면 후보와 추천 근거까지만 준비하세요. '
               '브라우징은 최신 WORK_BROWSER.md의 Work 우선·미연결 시 실제 로컬 대체 규칙을 따르세요. '
               'URL 거부·인증·접근 제한을 다른 경로로 우회하지 말고 실제 출처 환경을 구분하세요. '
               '전체 선별 레퍼런스의 음성 원문 추출·coverage 검증을 생략하지 마세요. '
               'Notion 저장은 중앙 담당자에게 검증 자료로 인계하고 직접 Slack 전송·게시·'
               'Drive 전달·업무DB 완료 전환은 하지 마세요. '
               '최종 응답은 state(done/continue/needs_input), summary, verification, question '
               '네 문자열 필드의 JSON입니다. 실제 차단과 미실행을 구분하세요.\n' + json.dumps(payload, ensure_ascii=False))
    (local / 'prompt.md').write_text(prompt, encoding='utf-8')
    session_file = root / 'device-setup/local/pc-sessions' / (hashlib.sha256(
        (CHANNEL + ':' + payload['instruction']['parent']).encode()).hexdigest() + '.json')
    session = json.loads(session_file.read_text())['session'] if session_file.exists() else ''
    cmd = [shutil.which('codex'), 'exec'] + (['resume', session] if session else [])
    # Keep the sandbox. Noninteractive runs must report blocked approvals, not bypass them.
    cmd += ['--json', '-c', 'approval_policy="never"', '-c', 'sandbox_mode="workspace-write"',
            '--output-last-message', str(local / 'final.json'), '-']
    started = time.time()
    with (local / 'prompt.md').open() as inp, (local / 'events.jsonl').open('w') as out:
        proc = subprocess.run(cmd, stdin=inp, stdout=out, stderr=subprocess.STDOUT,
                              cwd=root, timeout=10800,
                              env={k: v for k, v in os.environ.items() if k != 'REELS_PC_TOKEN'})
    for line in (local / 'events.jsonl').read_text().splitlines():
        try: event = json.loads(line)
        except ValueError: continue
        if event.get('type') == 'thread.started' and isinstance(event.get('thread_id'), str):
            session_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            session_file.write_text(json.dumps({'session': event['thread_id']}))
    if proc.returncode:
        raise ValueError('PC Codex exited without verified success; ownership preserved')
    result = result_value(json.loads((local / 'final.json').read_text()))
    usages = []
    for line in (local / 'events.jsonl').read_text().splitlines():
        try: event = json.loads(line)
        except ValueError: continue
        if event.get('type') == 'turn.completed' and isinstance(event.get('usage'), dict):
            usages.append(event['usage'])
    import resource
    (local / 'metrics.json').write_text(json.dumps({'device': 'pc', 'worker': info['id'],
        'revision': info['revision'], 'started_at': started, 'finished_at': time.time(),
        'usage': usages or None,
        'child_process_peak_rss_kib': resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
        'rss_scope': 'maximum over children of this worker; not total PC RAM or summed process tree',
        'source': 'actual_pc_process'}))
    request(base, token, '/result', {**proof, 'result': result})
    return {'state': result['state'], 'device': 'pc', 'job': job['id']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='mode', required=True)
    serve = sub.add_parser('serve')
    serve.add_argument('--state', type=Path, default=ROOT / 'device-setup/local/pc-queue')
    serve.add_argument('--port', type=int, default=8765)
    worker = sub.add_parser('worker')
    worker.add_argument('--url', required=True)
    worker.add_argument('--backend', choices=['codex-exec'], required=True)
    worker.add_argument('--once', action='store_true')
    sub.add_parser('doctor')
    args = parser.parse_args()
    if args.mode == 'doctor':
        print(json.dumps(readiness(), ensure_ascii=False))
        return
    token = os.environ.get('REELS_PC_TOKEN', '')
    if len(token) < 32:
        raise ValueError('REELS_PC_TOKEN must be configured outside chat and Git')
    if args.mode == 'serve':
        server(Queue(args.state, revision()), token, args.port).serve_forever()
    else:
        while True:
            print(json.dumps(worker_once(args.url, token)), flush=True)
            if args.once: break
            time.sleep(10)


if __name__ == '__main__':
    main()
