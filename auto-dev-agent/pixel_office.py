"""Local Pixel ingress into the existing queue; caller owns access control."""
import hashlib
import json
import re
import time

CHANNEL = 'C0C69UN1N31'
CHANNELS = ('C0C69UN1N31','C0C6JKKBCHH','C0CDRTGJU1K','C0C7XMEUVNU','C0C73JAMFU2')
ORIGIN = 'pixel_owner'
RECEIPT = re.compile(r'[a-f0-9]{32}')


def enqueue(store, request_id, instruction, parent=None, sender_id="", kind="instruction"):
    import channel_ownership
    if channel_ownership.intake_role()=='dot':
        raise ValueError('DOT_CANONICAL_QUEUE_REQUIRED; legacy Pixel admission disabled')
    if not isinstance(request_id, str) or not RECEIPT.fullmatch(request_id):
        raise ValueError('잘못된 접수 ID')
    if not isinstance(instruction, str) or not instruction.strip() or len(instruction) > 6000:
        raise ValueError('지시를 1~6000자로 입력해 주세요.')
    instruction = instruction.strip()
    if not isinstance(kind,str) or kind not in {'instruction', 'feedback', 'answer', 'stop'}:
        raise ValueError('지원하지 않는 지시 종류입니다.')
    if kind == 'stop' and (not parent or instruction != '중지'):
        raise ValueError('중지할 업무를 선택해 주세요.')
    key = 'pixel_request:' + request_id
    with store.db:
        store.db.execute('BEGIN IMMEDIATE')
        existing = store.get_meta(key)
        if existing:
            row = store.message(existing)
            prior_kind = store.get_meta('pixel_kind:' + existing) or 'instruction'
            if row['text'] != instruction or row['parent'] != (parent or existing) or prior_kind != kind:
                raise ValueError('같은 접수 ID에 다른 지시를 사용할 수 없습니다.')
            return existing
        if parent and not store.db.execute('SELECT 1 FROM messages WHERE parent=?', (parent,)).fetchone():
            raise ValueError('같은 담당자의 기존 업무를 선택해 주세요.')
        # Internal queue ID sortable with Slack timestamps, but not a Slack ID.
        stamp = time.time_ns()
        while True:
            ts = f'{stamp//10**9}.{stamp%10**9:09d}'
            if not store.db.execute('SELECT 1 FROM messages WHERE ts=?', (ts,)).fetchone():
                break
            stamp += 1
        # No threads row: Slack polling must never query this synthetic parent.
        state = 'control' if instruction == '중지' else 'queued'
        store.db.execute('INSERT INTO messages(ts,parent,text,state,acked) VALUES(?,?,?,?,1)',
                         (ts,parent or ts,instruction,state))
        if state == 'control':
            store.stop_pending(parent or ts)
        store.set_meta(key, ts)
        store.set_meta('pixel_receipt:' + ts, request_id)
        store.set_meta('ide_origin:' + ts, ORIGIN)
        store.set_meta('pixel_kind:' + ts, kind)
        if sender_id:
            store.set_meta('instruction_sender:' + ts, sender_id)
        return ts


def receipt(store, request_id):
    if not isinstance(request_id, str) or not RECEIPT.fullmatch(request_id):
        return None
    ts = store.get_meta('pixel_request:' + request_id)
    if not ts or store.get_meta('ide_origin:' + ts) != ORIGIN:
        return None
    row = store.message(ts)
    prefix = 'pixel_report:' + row['parent'] + ':'
    replies = [r[0] for r in store.db.execute(
        "SELECT value FROM meta WHERE key>=? AND key<? ORDER BY rowid DESC LIMIT 30",
        (prefix, prefix + '\uffff'))][::-1]
    return {'receipt':request_id, 'queue_id':ts, 'state':row['state'],
            'instruction':row['text'], 'parent':row['parent'], 'error':row['error'],
            'result':json.loads(row['result']) if row['result'] else None,
            'reports':[json.loads(r)['text'] for r in replies if json.loads(r).get('instruction', ts) == ts]}


def requests(store, limit=30):
    rows = store.db.execute("""SELECT m.value FROM meta m JOIN messages s
        ON m.key='pixel_receipt:'||s.ts ORDER BY s.ts DESC LIMIT ?""", (limit,)).fetchall()
    return [receipt(store, row[0]) for row in rows]


class Reports:
    """Wrap only report paths; preserve all existing Slack behavior."""
    def __init__(self, store, slack):
        self._store, self._slack = store, slack

    def __getattr__(self, key):
        return getattr(self._slack, key)

    def post(self, event_key, text, parent):
        # All host report event keys carry the instruction timestamp as a colon token.
        # Resolve that instruction before falling back to legacy parent-only events.
        instruction = parent
        for token in event_key.split(':'):
            if re.fullmatch(r'[0-9]+\.[0-9]+', token):
                found = self._store.db.execute('SELECT ts FROM messages WHERE ts=? AND parent=?', (token,parent)).fetchone()
                if found:
                    instruction = token
                    break
        if self._store.get_meta('ide_origin:' + instruction) != ORIGIN:
            return self._slack.post(event_key, text, parent)
        key = 'pixel_report:' + parent + ':' + hashlib.sha256(event_key.encode()).hexdigest()
        with self._store.db:
            prior = self._store.get_meta(key)
            if prior and json.loads(prior)['text'] != text:
                raise ValueError('같은 픽셀 보고 ID에 다른 결과를 사용할 수 없습니다.')
            self._store.db.execute('INSERT OR IGNORE INTO meta VALUES(?,?)',
                (key, json.dumps({'text':text, 'instruction':instruction, 'at':time.time()}, ensure_ascii=False)))
        return {'ok': True}
