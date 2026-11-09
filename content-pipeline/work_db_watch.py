"""Cheap DB metadata discovery; content work runs independently of the minute poll."""
import json
import re
import time
from datetime import datetime, timedelta, timezone

from notion_api import flatten

FIELDS = {'작업명', '클라이언트', '콘텐츠', '작업 상태', '상위 항목', '자동화 상태', '실행 ID'}


def metadata(raw, source):
    if raw.get('parent', {}).get('data_source_id') != source:
        raise ValueError('업무DB 밖의 페이지가 발견됐습니다.')
    props = {k: v for k, v in raw['properties'].items() if k in FIELDS}
    relation = props.get('상위 항목', {})
    incomplete = bool(relation.get('has_more'))
    if incomplete:
        props = {k: v for k, v in props.items() if k != '상위 항목'}
    return {'id': raw['id'], 'url': raw.get('url', ''), 'data_source_id': source,
            'properties': flatten(props), 'page_last_edited_at': raw['last_edited_time'],
            'parent_ids': [r['id'] for r in relation.get('relation', [])],
            'relation_incomplete': incomplete,
            'archived': bool(raw.get('archived') or raw.get('in_trash'))}


def target(page, catalog):
    props = page['properties']
    if (page['archived'] or page['relation_incomplete'] or
            props.get('작업명') != '원고작성' or len(page['parent_ids']) != 1):
        return None
    parent = catalog.get(page['parent_ids'][0])
    if not parent or parent['archived'] or parent['relation_incomplete'] or parent['parent_ids']:
        return None
    match = re.fullmatch(r'릴스(\d+)_마감', parent['properties'].get('작업명', ''))
    client = props.get('클라이언트')
    if not match or not client or parent['properties'].get('클라이언트') != client:
        return None
    return dict(page, reel_number=int(match[1]), reel_parent_id=parent['id'])


def setup(db):
    db.executescript('''
        CREATE TABLE IF NOT EXISTS watch_pages(source TEXT, page_id TEXT, data TEXT,
            PRIMARY KEY(source,page_id));
        CREATE TABLE IF NOT EXISTS watch_sync(source TEXT PRIMARY KEY, checked_at TEXT, full_at TEXT);
        CREATE TABLE IF NOT EXISTS watch_targets(source TEXT, page_id TEXT, data TEXT,
            PRIMARY KEY(source,page_id));
    ''')


def refresh(notion, jobs, source, *, clock=None, pause=time.sleep):
    """Commit only complete pagination; overlap edits and periodically reconcile deletions."""
    setup(jobs.db)
    stamp = (clock or datetime.now(timezone.utc)).astimezone(timezone.utc)
    old = jobs.db.execute('SELECT * FROM watch_sync WHERE source=?', (source,)).fetchone()
    first = old is None
    full = first or stamp - datetime.fromisoformat(old['full_at']) >= timedelta(hours=1)
    query = {'page_size': 100}
    if not full:
        since = datetime.fromisoformat(old['checked_at']) - timedelta(minutes=5)
        query['filter'] = {'timestamp': 'last_edited_time',
                           'last_edited_time': {'on_or_after': since.isoformat()}}
    rows, cursor, seen = {}, None, set()
    for _ in range(100):
        payload = dict(query, **({'start_cursor': cursor} if cursor else {}))
        response = notion.request('POST', 'data_sources/' + source + '/query', payload)
        if response.get('request_status', {}).get('incomplete_reason'):
            raise ValueError('업무DB 감시 조회가 불완전합니다. 기존 체크포인트를 유지합니다.')
        for raw in response['results']:
            page = metadata(raw, source)
            rows[page['id']] = page
        if not response.get('has_more'):
            break
        cursor = response.get('next_cursor')
        if not cursor or cursor in seen:
            raise ValueError('업무DB 감시 조회 커서 오류')
        seen.add(cursor)
        pause(.4)
    else:
        raise ValueError('업무DB 감시 조회 상한 초과')
    catalog = {} if full else {r['page_id']: json.loads(r['data']) for r in
                               jobs.db.execute('SELECT * FROM watch_pages WHERE source=?', (source,))}
    catalog.update(rows)
    targets = [value for page in catalog.values() if (value := target(page, catalog))]
    with jobs.db:
        if full:
            jobs.db.execute('DELETE FROM watch_pages WHERE source=?', (source,))
        for page in rows.values():
            jobs.db.execute('INSERT OR REPLACE INTO watch_pages VALUES(?,?,?)',
                            (source, page['id'], json.dumps(page, ensure_ascii=False)))
        jobs.db.execute('DELETE FROM watch_targets WHERE source=?', (source,))
        for page in targets:
            jobs.db.execute('INSERT INTO watch_targets VALUES(?,?,?)',
                            (source, page['id'], json.dumps(page, ensure_ascii=False)))
            if first:
                jobs.db.execute('INSERT OR IGNORE INTO observed VALUES(?,?,?)',
                                (page['id'], page['properties'].get('작업 상태'), page['page_last_edited_at']))
        jobs.db.execute('INSERT OR REPLACE INTO watch_sync VALUES(?,?,?)',
                        (source, stamp.isoformat(), stamp.isoformat() if full else old['full_at']))
    return targets, {'first_scan': first, 'full_scan': full, 'queried': len(rows),
                     'catalog_pages': len(catalog), 'watched_scripts': len(targets)}


def poll(config, jobs, notion):
    targets, stats = refresh(notion, jobs, config['data_source_id'])
    allowed = [p['id'] for p in targets]
    actions = []
    # Bootstrap is a baseline, not a request to rerun every old in-progress task.
    # Subsequently, newly discovered progressing tasks also receive a durable event.
    for page in targets:
        pid = page['id']
        previous = jobs.db.execute('SELECT status FROM observed WHERE page_id=?', (pid,)).fetchone()
        event = None
        if not stats['first_scan'] and not previous and page['properties'].get('작업 상태') == '진행 중':
            event = 'discovery:' + config['data_source_id'] + ':' + pid + ':' + page['page_last_edited_at']
        if config.get('use_make_queue') and page['properties'].get('자동화 상태') == '대기열':
            if not page['properties'].get('실행 ID'):
                raise ValueError('Make 대기열 요청 ID가 없습니다.')
            event = 'make:' + page['properties']['실행 ID']
        actions.append(jobs.observe(page, allowed, event))
    states = {r['state']: r['count'] for r in jobs.db.execute('''
        SELECT runs.state,COUNT(*) AS count FROM runs
        JOIN watch_targets ON runs.page_id=watch_targets.page_id
        WHERE watch_targets.source=? AND runs.state IN ('active','waiting') GROUP BY runs.state
    ''', (config['data_source_id'],))}
    return dict(stats, enqueued=sum(a['action'] == 'enqueued' for a in actions),
                active=states.get('active', 0), waiting=states.get('waiting', 0))


def current_target(notion, pid, source):
    page = metadata(notion.request('GET', 'pages/' + pid), source)
    catalog = {pid: page}
    for parent in page['parent_ids']:
        catalog[parent] = metadata(notion.request('GET', 'pages/' + parent), source)
    valid = target(page, catalog)
    if not valid:
        raise ValueError('현재 원고의 릴스 부모·고객·업무DB 연결을 확인할 수 없습니다.')
    return valid


def start_thread(jobs, run, page, config_path, outbox):
    if jobs.script_link(page['id']):
        return
    from slack_api import Slack
    cfg = json.loads(config_path.read_text())['slack']
    client = page['properties']['클라이언트']
    slack = Slack(cfg, outbox)
    try:
        receipt = slack.post('notion-start:' + run['id'],
            f"[{client}] 릴스{page['reel_number']} 원고 진행하겠습니다.\n"
            + str(page['properties'].get('콘텐츠') or '소재 확인부터 진행') + '\n' + page['url'])
        jobs.link_script(page['id'], client, page['data_source_id'],
                         {'channel_id': cfg['channel_id'], 'user_id': cfg['approver_id'],
                          'thread_id': receipt['ts']}, {'intake': 'Notion 업무DB 상태 전환'})
    finally:
        slack.close()
