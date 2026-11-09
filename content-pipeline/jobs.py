"""Durable status-transition intake. One active run per page; no content-based keys."""
import hashlib
import json
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

STAGES = ('queued', 'keywords', 'collection', 'selection', 'extraction', 'writing', 'saving', 'verified')


def now():
    return datetime.now(ZoneInfo('Asia/Seoul')).isoformat()


def fingerprint(page):
    props = page['properties']
    return hashlib.sha256(json.dumps([props.get('콘텐츠'), props.get('클라이언트')], ensure_ascii=False).encode()).hexdigest()


class Jobs:
    def __init__(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS observed(page_id TEXT PRIMARY KEY, status TEXT, edited_at TEXT);
            CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, page_id TEXT, fingerprint TEXT,
                stage TEXT, state TEXT, error TEXT, created_at TEXT, updated_at TEXT);
            CREATE UNIQUE INDEX IF NOT EXISTS one_active ON runs(page_id) WHERE state IN ('active', 'waiting');
            CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, page_id TEXT, received_at TEXT);
            CREATE TABLE IF NOT EXISTS history(run_id TEXT, stage TEXT, state TEXT, note TEXT, at TEXT);
            CREATE TABLE IF NOT EXISTS script_links(page_id TEXT PRIMARY KEY, client TEXT, source TEXT, collaboration TEXT, brief TEXT);
        ''')

    def link_script(self, pid, client, source, collaboration, brief):
        values = (pid, client, source, json.dumps(collaboration, sort_keys=True, ensure_ascii=False), json.dumps(brief, sort_keys=True, ensure_ascii=False))
        previous = self.db.execute('SELECT * FROM script_links WHERE page_id=?', (pid,)).fetchone()
        if previous and tuple(previous) != values:
            raise ValueError('원고와 원래 협업 스레드/입력의 연결이 변경됐습니다.')
        with self.db: self.db.execute('INSERT OR IGNORE INTO script_links VALUES(?,?,?,?,?)', values)

    def script_link(self, pid):
        row = self.db.execute('SELECT * FROM script_links WHERE page_id=?', (pid,)).fetchone()
        return {**dict(row), 'collaboration': json.loads(row['collaboration']), 'brief': json.loads(row['brief'])} if row else None

    def linked_pages(self, source, clients):
        return [r['page_id'] for r in self.db.execute('SELECT page_id,client FROM script_links WHERE source=?', (source,)) if r['client'] in clients]

    def observe(self, page, allowed, event_id=None):
        """First poll establishes a baseline; event intake can enqueue an already-progressing page."""
        pid = page['id']
        if pid not in allowed or page['properties'].get('작업명') != '원고작성':
            return {'action': 'ignored'}
        status = page['properties'].get('작업 상태')
        with self.db:
            if event_id:
                if self.db.execute('SELECT 1 FROM events WHERE id=?', (event_id,)).fetchone():
                    return {'action': 'duplicate_event'}
                self.db.execute('INSERT INTO events VALUES(?,?,?)', (event_id, pid, now()))
            previous = self.db.execute('SELECT status FROM observed WHERE page_id=?', (pid,)).fetchone()
            self.db.execute('INSERT INTO observed VALUES(?,?,?) ON CONFLICT(page_id) DO UPDATE SET status=excluded.status, edited_at=excluded.edited_at',
                            (pid, status, page.get('page_last_edited_at')))
            if status != '진행 중':
                return {'action': 'observed', 'status': status}
            active = self.db.execute("SELECT * FROM runs WHERE page_id=? AND state IN ('active','waiting')", (pid,)).fetchone()
            if active:
                return {'action': 'already_active', 'run_id': active['id']}
            if not event_id and (previous is None or previous['status'] == '진행 중'):
                return {'action': 'baseline' if previous is None else 'unchanged'}
            rid = uuid.uuid4().hex
            stamp = now()
            self.db.execute('INSERT INTO runs VALUES(?,?,?,?,?,?,?,?)',
                            (rid, pid, fingerprint(page), 'queued', 'active', '', stamp, stamp))
            self.db.execute('INSERT INTO history VALUES(?,?,?,?,?)', (rid, 'queued', 'active', 'status transition', stamp))
            return {'action': 'enqueued', 'run_id': rid}

    def get(self, rid):
        row = self.db.execute('SELECT * FROM runs WHERE id=?', (rid,)).fetchone()
        if not row:
            raise ValueError('Unknown run')
        return dict(row)

    def advance(self, rid, stage, note=''):
        row = self.get(rid)
        if row['state'] not in ('active', 'waiting'):
            raise ValueError('Run is terminal')
        if stage not in STAGES or STAGES.index(stage) != STAGES.index(row['stage']) + 1:
            raise ValueError('Stages must run in order')
        self._write(rid, stage, 'complete' if stage == 'verified' else 'active', note)

    def wait(self, rid, reason):
        self._write(rid, self.get(rid)['stage'], 'waiting', reason)

    def resume(self, rid, note):
        row = self.get(rid)
        if row['state'] != 'waiting' or not note:
            raise ValueError('확인 대기 작업만 근거를 기록하여 재개할 수 있습니다.')
        self._write(rid, row['stage'], 'active', note)

    def cancel(self, rid, reason):
        row = self.get(rid)
        if row['state'] not in ('active', 'waiting'):
            raise ValueError('종료된 실행을 취소할 수 없습니다.')
        self._write(rid, row['stage'], 'cancelled', reason)

    def _write(self, rid, stage, state, note):
        with self.db:
            self.db.execute('UPDATE runs SET stage=?,state=?,error=?,updated_at=? WHERE id=?',
                            (stage, state, note if state == 'waiting' else '', now(), rid))
            self.db.execute('INSERT INTO history VALUES(?,?,?,?,?)', (rid, stage, state, note, now()))

    def check_input(self, rid, page):
        run = self.get(rid)
        if run['page_id'] != page['id'] or run['fingerprint'] != fingerprint(page):
            raise ValueError('콘텐츠 또는 클라이언트가 변경됐습니다.')
        if page['properties'].get('작업명') != '원고작성' or page['properties'].get('작업 상태') != '진행 중':
            raise ValueError('원고작성 진행 중 상태가 아닙니다.')

    def accept_auto_topic(self, rid, page, assignment):
        run = self.get(rid)
        props = page['properties']
        if (run['stage'] != 'collection' or run['state'] not in ('active', 'waiting') or
            not assignment.get('validated') or assignment['page_id'] != run['page_id'] or page['id'] != run['page_id'] or
            props.get('클라이언트') != assignment['client'] or props.get('콘텐츠') != assignment['topic'] or
            props.get('작업 상태') != '진행 중' or props.get('작업명') != '원고작성' or
            run['fingerprint'] not in (assignment['previous_fingerprint'], fingerprint(page))):
            raise ValueError('검증된 빈 소재 자동 설정만 입력 기준에 반영할 수 있습니다.')
        with self.db:
            self.db.execute('UPDATE runs SET fingerprint=?,updated_at=? WHERE id=?', (fingerprint(page), now(), rid))
            self.db.execute('INSERT INTO history VALUES(?,?,?,?,?)', (rid, run['stage'], run['state'], 'validated auto topic: ' + assignment['topic'], now()))
