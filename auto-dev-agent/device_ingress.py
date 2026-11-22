"""Authenticated host entry points. No HTTP server or new access-control surface.

Use the existing office authentication result as principal, never a body field.
The queue metadata matches the installed Pixel enqueue/Reports contract. UI files
and unrelated Mac changes are deliberately not imported into this main snapshot.
"""
import json
import re
import time


def enqueue_pixel(store, principal, allowed_principals, request_id, instruction, parent=None, kind='instruction'):
    import channel_ownership
    if channel_ownership.intake_role()=='dot':
        raise ValueError('DOT_CANONICAL_QUEUE_REQUIRED; legacy Pixel admission disabled')
    if not principal or principal not in allowed_principals:
        raise ValueError('Existing authenticated Pixel principal required')
    if not isinstance(request_id, str) or not re.fullmatch('[a-f0-9]{32}', request_id):
        raise ValueError('Invalid Pixel receipt')
    if not isinstance(instruction, str) or not instruction.strip() or len(instruction) > 6000:
        raise ValueError('Pixel instruction must be 1..6000 characters')
    text = instruction.strip()
    if kind not in ('instruction','feedback','answer','stop') or (kind=='stop' and (not parent or text!='중지')):
        raise ValueError('Invalid Pixel instruction kind')
    with store.db:
        store.db.execute('BEGIN IMMEDIATE')
        key = 'pixel_request:' + request_id
        old = store.get_meta(key)
        if old:
            row = store.db.execute('SELECT * FROM messages WHERE ts=?', (old,)).fetchone()
            if (not row or row['text'] != text or row['parent'] != (parent or old)
                    or store.get_meta('instruction_sender:' + old) != principal
                    or (store.get_meta('pixel_kind:' + old) or 'instruction') != kind):
                raise ValueError('Conflicting Pixel receipt')
            return old
        if parent and not store.db.execute('SELECT 1 FROM messages WHERE parent=?', (parent,)).fetchone():
            raise ValueError('Unknown original task')
        stamp = time.time_ns()
        while True:
            ts = f'{stamp//10**9}.{stamp%10**9:09d}'
            if not store.db.execute('SELECT 1 FROM messages WHERE ts=?', (ts,)).fetchone():
                break
            stamp += 1
        state = 'control' if text == '중지' else 'queued'
        if state == 'control' and not parent:
            raise ValueError('Stop must select original task')
        store.db.execute('INSERT INTO messages(ts,parent,text,state,acked) VALUES(?,?,?,?,1)', (ts,parent or ts,text,state))
        if state == 'control':
            store.db.execute("UPDATE messages SET state='cancel_requested' WHERE parent=? AND state='running'", (parent,))
            store.db.execute("UPDATE messages SET state='cancelled' WHERE parent=? AND state='queued'", (parent,))
        store.set_meta(key, ts)
        store.set_meta('pixel_receipt:' + ts, request_id)
        store.set_meta('ide_origin:' + ts, 'pixel_owner')
        store.set_meta('pixel_kind:' + ts, kind)
        store.set_meta('instruction_sender:' + ts, principal)
        store.set_meta('instruction_received_at:' + ts, str(time.time()))
        return ts
