"""Host reports queue blockers using inbox metadata, never model conversations."""
import hashlib
import json
import sqlite3
from contextlib import closing

from slack_dev import clean


ACTIVE = ('ide_dispatching', 'ide_running')
BLOCKED = ('ide_result_missing', 'ide_stalled')


def snapshot(routes, directory):
    tasks = []
    for route in routes:
        path = directory / route['slack']['channel_id'] / 'inbox.sqlite3'
        if not path.exists():
            continue
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("""SELECT s.ts,s.parent,s.state,s.acked,
                substr(coalesce(root.text,s.text),1,160) AS title,m.value AS manifest
                FROM messages s LEFT JOIN messages root ON root.ts=s.parent
                LEFT JOIN meta m ON m.key='ide_job:'||s.ts
                WHERE s.state IN ('queued','ide_dispatching','ide_running','ide_result_missing','ide_stalled')
                ORDER BY CAST(s.parent AS REAL),CAST(s.ts AS REAL)""").fetchall()
        for raw in rows:
            row = dict(raw)
            row.update(channel=route['slack']['channel_id'], label=route['label'],
                       runner=json.loads(row.pop('manifest') or '{}').get('runner'),
                       eligible=not route.get('paused') and row['parent'] not in route.get('held_threads', {}) and (route.get('start_thread_allowlist') is None
                           or row['parent'] in route['start_thread_allowlist']))
            tasks.append(row)
    return tasks


def task_link(task):
    # Escape markup from user text so task names cannot trigger Slack mentions.
    title = ' '.join(clean(task['title']).split())[:70] or '작업명 미확인'
    title = title.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('|', '｜')
    url = 'https://app.slack.com/archives/' + task['channel'] + '/p' + task['parent'].replace('.', '')
    return task['label'] + ' · <' + url + '|' + title + '>'


def describe(tasks):
    text = ', '.join(task_link(task) for task in tasks[:3])
    if len(tasks) > 3:
        text += ' 외 ' + str(len(tasks) - 3) + '건'
    return text


def report(store, slack, route, tasks, parallel, resource_reason, post):
    """Notify once per waiting episode/reason; retain the same key on send failure."""
    channel = route['slack']['channel_id']
    local = [t for t in tasks if t['channel'] == channel]
    queued = [t for t in local if t['state'] == 'queued' and t['acked'] and t['eligible']]
    occupied = [t for t in tasks if t['state'] in ACTIVE and t['runner'] == 'codex_headless']
    sent = 0
    # A started/resolved request can later requeue (continue), creating a new episode.
    with store.db:
        for task in local:
            if task not in queued and store.get_meta('queue_wait:' + task['ts']):
                prior = json.loads(store.get_meta('queue_wait:' + task['ts']))
                prior['context'] = ''
                store.set_meta('queue_wait:' + task['ts'], json.dumps(prior))
    for index, task in enumerate(queued):
        same = [t for t in local if t['parent'] == task['parent'] and t['state'] in ACTIVE + BLOCKED]
        if same:
            blockers = same
            reason = ('같은 스레드의 이전 실행 결과 확인이 필요합니다.' if any(t['state'] in BLOCKED for t in same)
                      else '같은 스레드의 선행 작업이 실행 자리를 사용 중입니다.')
        elif len(occupied) >= parallel:
            blockers = occupied
            reason = '전체 실행 자리를 선행 작업이 사용 중입니다.'
        elif resource_reason:
            blockers = []
            reason = '새 실행을 위한 자원 조건을 기다리고 있습니다: ' + clean(resource_reason)
        else:
            # Blocked threads do not hold up independent later threads.
            busy_parents = {t['parent'] for t in local if t['state'] in ACTIVE + BLOCKED}
            blockers = [t for t in queued[:index] if t['parent'] not in busy_parents]
            if parallel == float('inf'):
                blockers = [t for t in blockers if t['parent'] == task['parent']]
            if not blockers:
                continue
            reason = '같은 채널의 먼저 접수된 작업이 배정되기를 기다리고 있습니다.'
        text = '대기 · ' + task_link(task) + '\n' + reason
        if blockers:
            text += '\n선행 작업: ' + describe(blockers)
        text += '\n실행 조건이 충족되면 기존 배정 순서에 따라 이어서 진행합니다.'
        context = hashlib.sha256(text.encode()).hexdigest()
        key = 'queue_wait:' + task['ts']
        prior = json.loads(store.get_meta(key) or '{}')
        if prior.get('context') == context and prior.get('sent'):
            continue
        if prior.get('context') != context:
            prior = dict(context=context, sequence=prior.get('sequence', 0) + 1, sent=False)
            with store.db:
                store.set_meta(key, json.dumps(prior))
        post(slack, 'ide:queue-wait:' + task['ts'] + ':' + str(prior['sequence']), text, task['parent'])
        prior['sent'] = True
        with store.db:
            store.set_meta(key, json.dumps(prior))
        sent += 1
    return sent
