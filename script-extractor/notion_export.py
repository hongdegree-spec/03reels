"""Prepare Notion MCP payloads or sync records with a user-configured Notion API token."""
from __future__ import annotations
import argparse
import json
import os
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from reference_collector import ROOT, Store, canonical, eligible

TEXT_FIELDS = {'account': '계정명', 'caption': '본문', 'transcript': '대본', 'hook': '후킹', 'topic': '주제', 'structure': '대본 구조', 'cta': 'CTA', 'source': '수집 출처', 'audio': '오디오 경로', 'subtitle': '자막 경로'}
STATES = {'accepted': '조건 통과', 'media_done': '추출 완료', 'done': '분석 완료', 'sample': '샘플'}


def properties(item):
    sample = item.get('sample') is True
    if sample:
        key = item['sample_id']
        if not key.startswith('sample:'):
            raise ValueError('샘플 수집 키는 sample:으로 시작해야 합니다.')
        link = None
    else:
        link = key = canonical(item['url'])
        if item.get('status') not in ('accepted', 'media_done', 'done') or eligible(item)[0] != 'accepted':
            raise ValueError('현재 날짜/조회수 조건을 통과한 실제 결과만 노션에 저장합니다.')
    result = {'이름': item.get('title') or f'{item.get("account") or "릴스"} · {key.rstrip("/").split("/")[-1]}', '수집 키': key, '릴스 링크': link, '샘플': '__YES__' if sample else '__NO__', '50만 이상': '__YES__' if (item.get('views') or 0) >= 500000 else '__NO__', '처리 상태': STATES[item['status']]}
    if sample and not result['이름'].startswith('[샘플]'):
        result['이름'] = '[샘플] ' + result['이름']
    for field, name in TEXT_FIELDS.items():
        result[name] = item.get(field) or ''
    for field, name in [('views', '조회수'), ('likes', '좋아요'), ('comments', '댓글')]:
        result[name] = item.get(field)
    result['date:게시일:start'] = item.get('published')
    result['date:게시일:is_datetime'] = 0
    return result


def payload(items, data_source_id):
    return {'parent': {'data_source_id': data_source_id}, 'pages': [{'properties': properties(item)} for item in items]}


def rich_text(text):
    text = str(text or '')
    chunks = [text[i:i + 1000] for i in range(0, len(text), 1000)]
    if len(chunks) > 100:
        raise ValueError('노션 텍스트 크기 제한 초과; 원문을 로컬에서 확인하세요.')
    return [{'type': 'text', 'text': {'content': chunk}} for chunk in chunks]


def api_properties(flat):
    result = {}
    for name, value in flat.items():
        if name.startswith('date:'):
            continue
        if name == '이름':
            result[name] = {'title': rich_text(value)}
        elif name == '릴스 링크':
            result[name] = {'url': value}
        elif name in ('조회수', '좋아요', '댓글'):
            result[name] = {'number': value}
        elif name in ('샘플', '50만 이상'):
            result[name] = {'checkbox': value == '__YES__'}
        elif name == '처리 상태':
            result[name] = {'select': {'name': value}}
        else:
            result[name] = {'rich_text': rich_text(value)}
    start = flat.get('date:게시일:start')
    result['게시일'] = {'date': {'start': start} if start else None}
    return result


class NotionClient:
    def __init__(self, token):
        self.token = token

    def request(self, method, path, body):
        request = Request('https://api.notion.com/v1/' + path, (json.dumps(body, ensure_ascii=False).encode() if body is not None else None), {'Authorization': 'Bearer ' + self.token, 'Notion-Version': '2025-09-03', 'Content-Type': 'application/json'}, method=method)
        time.sleep(0.5)
        try:
            with urlopen(request, timeout=60) as response:
                return json.loads(response.read())
        except HTTPError as error:
            # Do not repeat uncertain writes; next invocation checks the remote key first.
            retry = error.headers.get('Retry-After')
            suffix = f' 최소 {retry}초 후 재실행하세요.' if retry else ''
            raise RuntimeError(f'Notion HTTP {error.code}. 권한/연결 상태를 확인하세요.{suffix}') from None
        except OSError:
            raise RuntimeError('Notion 연결 실패. 저장 여부가 불확실하므로 즉시 재전송하지 않습니다.') from None


def sync(prepared, client):
    data_source_id = prepared['parent']['data_source_id']
    counts = {'created': 0, 'updated': 0}
    for page in prepared['pages']:
        flat = page['properties']
        found = client.request('POST', f'data_sources/{data_source_id}/query', {'filter': {'property': '수집 키', 'rich_text': {'equals': flat['수집 키']}}, 'page_size': 2})
        if found.get('request_status', {}).get('type') == 'incomplete':
            raise ValueError('노션 조회가 불완전하여 중복 여부를 확인할 수 없습니다.')
        rows = found['results']
        if len(rows) > 1 or found.get('has_more'):
            raise ValueError('노션에 같은 수집 키가 여러 개 있습니다. 중복 확인 후 재실행하세요.')
        props = api_properties(flat)
        if rows:
            client.request('PATCH', f'pages/{rows[0]["id"]}', {'properties': props})
            counts['updated'] += 1
        else:
            client.request('POST', 'pages', {'parent': {'type': 'data_source_id', 'data_source_id': data_source_id}, 'properties': props})
            counts['created'] += 1
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sample', action='store_true', help='가상 샘플 2개 사용; 실제 큐에 추가하지 않음')
    parser.add_argument('--topic', help='여러 레퍼런스를 모을 제작 주제 (AI 분석 주제와 별개)')
    parser.add_argument('--sync', action='store_true', help='NOTION_TOKEN으로 실제 노션 DB에 upsert')
    parser.add_argument('--data-dir', type=Path, default=ROOT / 'collector-data')
    args = parser.parse_args()
    config = json.loads((ROOT / 'notion_config.json').read_text(encoding='utf-8'))
    if not args.topic and not args.sample:
        parser.error('--topic으로 제작 주제를 지정하세요.')
    topic = args.topic or '옷장 정리'
    if args.sample:
        items = json.loads((ROOT / 'notion_topic_samples.json').read_text(encoding='utf-8'))
    else:
        store = Store(args.data_dir)
        try:
            items = [item for item in store.rows(('accepted', 'media_done', 'done')) if eligible(item)[0] == 'accepted' and (item.get('collection_topic') == topic or topic in item.get('collection_topics', []))]
        finally:
            store.db.close()
    from notion_topics import topic_payload, sync_topics
    prepared = topic_payload(items, topic, config['topic_data_source_id'], sample=args.sample)
    args.data_dir.mkdir(parents=True, exist_ok=True)
    output = args.data_dir / ('notion-samples.json' if args.sample else 'notion-payload.json')
    output.write_text(json.dumps(prepared, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'주제 {topic}: 레퍼런스 {len(items)}개 → 페이지 {len(prepared["pages"])}개: {output}')
    if args.sync:
        token = os.environ.get('NOTION_TOKEN')
        if not token:
            parser.exit(1, 'NOTION_TOKEN 환경변수가 필요합니다. 채팅 연결은 Python API 인증과 별개입니다.\n')
        import fcntl
        with (args.data_dir / '.notion-sync.lock').open('w') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                parser.exit(1, '다른 노션 동기화가 실행 중입니다.\n')
            try:
                print(json.dumps(sync_topics(prepared, NotionClient(token)), ensure_ascii=False))
            except (RuntimeError, ValueError) as error:
                parser.exit(1, str(error) + '\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
