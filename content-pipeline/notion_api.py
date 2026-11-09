"""Notion REST adapter for unattended execution. Tokens stay in env/Keychain."""
import getpass
import json
import os
import ssl
import subprocess
import uuid
from graph_capture import png_info
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener
from https_transport import Handler

VERSION = '2026-03-11'


def token():
    value = os.environ.get('NOTION_TOKEN', '').strip()
    if value:
        return value
    for service in ('com.cindy.03reels.content-pipeline.notion', 'com.cindy.03reels.auto-dev.notion'):
        result = subprocess.run(['/usr/bin/security', 'find-generic-password', '-a', getpass.getuser(), '-s', service, '-w'], capture_output=True, text=True, timeout=10)
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    raise RuntimeError('Notion 인증이 없습니다. README의 Keychain 설정을 완료하세요.')


def tls_context():
    # The framework Python on macOS may have no CA bundle. Keep verification on.
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def text_value(value):
    return ''.join(x.get('plain_text', x.get('text', {}).get('content', '')) for x in value)


def flatten(properties):
    out = {}
    for key, prop in properties.items():
        typ = prop['type']
        if typ in ('rich_text', 'title'):
            out[key] = text_value(prop[typ])
        elif typ in ('select', 'status'):
            out[key] = (prop.get(typ) or {}).get('name')
        elif typ == 'relation':
            if prop.get('has_more'):
                raise ValueError('관계 속성을 완전히 읽지 못했습니다.')
            out[key] = ['https://app.notion.com/p/' + x['id'].replace('-', '') for x in prop[typ]]
        elif typ == 'multi_select':
            out[key] = [x['name'] for x in prop[typ]]
        elif typ in ('url', 'number', 'checkbox'):
            out[key] = prop.get(typ)
        # Computed and system properties are never written by this adapter.
    return out


class Notion:
    def client_inventory(self, source, client):
        pages, cursor, cursors = [], None, set()
        for _ in range(100):
            payload = {'filter': {'property': '클라이언트', 'select': {'equals': client}}, 'page_size': 100}
            if cursor: payload['start_cursor'] = cursor
            rows = self.request('POST', 'data_sources/' + source + '/query', payload)
            if rows.get('request_status', {}).get('incomplete_reason'):
                raise ValueError('고객 작업 조회가 불완전합니다.')
            pages.extend(rows['results'])
            if not rows.get('has_more'): return pages
            cursor = rows.get('next_cursor')
            if not cursor or cursor in cursors: raise ValueError('고객 작업 조회 커서 오류')
            cursors.add(cursor)
        raise ValueError('고객 작업 조회 상한 초과')

    def registration_find(self, source, client, key):
        marker = '03reels 생성 항목: ' + key
        found = []
        for page in self.client_inventory(source, client):
            if page.get('parent', {}).get('data_source_id') != source:
                raise ValueError('등록 조회 대상 업무DB 불일치')
            if flatten(page['properties']).get('클라이언트') != client:
                raise ValueError('등록 조회 대상 고객 불일치')
            # Only newly registered pages have this marker; never infer matches
            # from titles or overwrite earlier customer work.
            blocks = self.children(page['id'])
            if any(b.get('type') == 'paragraph' and text_value(b['paragraph'].get('rich_text', [])) == marker for b in blocks):
                found.append(page['id'])
        return found

    def registration_create(self, payload):
        if any(r['id'] == '$parent_id' for r in payload['properties'].get('상위 항목', {}).get('relation', [])):
            raise ValueError('부모 ID가 아직 확정되지 않았습니다.')
        result = self.request('POST', 'pages', payload)
        return result.get('id')

    def registration_verify(self, pid, payload):
        current = self.request('GET', 'pages/' + pid)
        if current.get('in_trash') or current.get('archived') or current.get('parent', {}).get('data_source_id') != payload['parent']['data_source_id']:
            return False
        for name, expected in payload['properties'].items():
            actual = current['properties'].get(name, {})
            kind = next(iter(expected))
            if kind in ('title', 'rich_text'):
                if text_value(actual.get(kind, [])) != text_value(expected[kind]): return False
            elif kind == 'relation':
                if actual.get('has_more') or {r['id'] for r in actual.get(kind, [])} != {r['id'] for r in expected[kind]}: return False
            elif kind == 'select':
                if (actual.get(kind) or {}).get('name') != expected[kind]['name']: return False
            elif kind == 'multi_select':
                if {r['name'] for r in actual.get(kind, [])} != {r['name'] for r in expected[kind]}: return False
            elif kind == 'date':
                if (actual.get(kind) or {}).get('start') != expected[kind]['start']: return False
            else: return False
        blocks = self.children(pid)
        expected = payload.get('children', [])
        if len(blocks) != len(expected): return False
        for actual, wanted in zip(blocks, expected):
            kind = wanted['type']
            if actual.get('type') != kind or text_value(actual[kind].get('rich_text', [])) != text_value(wanted[kind].get('rich_text', [])):
                return False
        return True

    def prepare_reel_registration(self, request, source, maximum=6):
        """Read complete client inventory and prepare creates without executing them."""
        from task_registration import registration_plan
        if request.get('intent') != 'create' or request.get('existing_page_id'):
            raise ValueError('기존 작업·설명·상태 질문은 신규 등록하지 않습니다.')
        client = request.get('client')
        if not isinstance(client, str) or not client.strip():
            raise ValueError('클라이언트 확인이 필요합니다.')
        pages, cursor, seen = [], None, set()
        for _ in range(100):
            payload = {'filter': {'property': '클라이언트', 'select': {'equals': client}}, 'page_size': 100}
            if cursor:
                payload['start_cursor'] = cursor
            rows = self.request('POST', 'data_sources/' + source + '/query', payload)
            if rows.get('request_status', {}).get('incomplete_reason'):
                raise ValueError('고객 작업 조회가 불완전합니다.')
            for page in rows['results']:
                if page['id'] in seen or page.get('parent', {}).get('data_source_id') != source:
                    raise ValueError('고객 작업 조회가 중복되거나 다른 업무DB입니다.')
                seen.add(page['id'])
                pages.append({'id': page['id'], 'properties': flatten(page['properties'])})
            if not rows.get('has_more'):
                return registration_plan(request, pages, source, complete=True, maximum=maximum)
            following = rows.get('next_cursor')
            if not following or following == cursor:
                raise ValueError('고객 작업 조회 커서가 유효하지 않습니다.')
            cursor = following
        raise ValueError('고객 작업 조회 상한을 초과했습니다. 번호를 배정하지 않습니다.')

    def request(self, method, path, payload=None, content_type='application/json'):
        headers = {'Authorization': 'Bearer ' + token(), 'Notion-Version': VERSION, 'Content-Type': content_type}
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode() if payload is not None else None
        req = Request('https://api.notion.com/v1/' + path, data=data, method=method, headers=headers)
        try:
            with build_opener(Handler(context=tls_context())).open(req, timeout=60) as response:
                result = json.load(response)
        except HTTPError as exc:
            # Never expose request headers or raw server responses.
            raise RuntimeError('Notion HTTP ' + str(exc.code) + ': ' + method + ' ' + path) from None
        except URLError:
            raise RuntimeError('Notion 연결/TLS 실패. 인증서와 네트워크를 확인하세요.') from None
        except TimeoutError:
            raise RuntimeError('Notion 응답 시간 초과. 확인 후 명시적으로 재개하세요.') from None
        if result.get('object') == 'async_task':
            raise RuntimeError('비동기 작업 반환. 결과를 확인한 뒤 재개해야 합니다.')
        return result

    def fetch(self, pid):
        page = self.request('GET', 'pages/' + pid)
        md = self.request('GET', 'pages/' + pid + '/markdown')
        if md.get('truncated') or md.get('unknown_block_ids') or '<unknown ' in md['markdown'] or '<synced_block' in md['markdown']:
            raise ValueError('불완전/미지원/동기화 페이지를 자동 변경할 수 없습니다.')
        latest = self.request('GET', 'pages/' + pid)
        if latest['last_edited_time'] != page['last_edited_time']:
            raise ValueError('읽기 도중 페이지가 변경됐습니다.')
        props = flatten(page['properties'])
        title = next((text_value(p['title']) for p in page['properties'].values() if p['type'] == 'title'), '')
        parent = page['parent']
        return {'id': page['id'], 'url': page['url'], 'title': title, 'properties': props,
                'body': md['markdown'].rstrip('\n'), 'raw': '', 'page_last_edited_at': page['last_edited_time'],
                'data_source_id': parent.get('data_source_id')}

    def update(self, payload):
        pid = payload['page_id']
        if payload['command'] == 'update_properties':
            allowed = {'작업 상태', '자동화 상태', '실행 ID', '마지막 오류', 'date:최종 실행 시각:start', 'date:최종 실행 시각:is_datetime'}
            if set(payload['properties']) - allowed:
                raise ValueError('자동화 전용 속성만 변경할 수 있습니다.')
            properties = {}
            for key, value in payload['properties'].items():
                if key in ('작업 상태', '자동화 상태'):
                    properties[key] = {'select': {'name': value}}
                elif key in ('실행 ID', '마지막 오류'):
                    properties[key] = {'rich_text': [{'type': 'text', 'text': {'content': value}}]} if value else {'rich_text': []}
                elif key == 'date:최종 실행 시각:start':
                    properties['최종 실행 시각'] = {'date': {'start': value}}
            return self.request('PATCH', 'pages/' + pid, {'properties': properties})
        if payload['command'] != 'update_content' or payload['properties']:
            raise ValueError('정확한 부분 변경만 지원합니다.')
        return self.request('PATCH', 'pages/' + pid + '/markdown', {'type': 'update_content', 'update_content': {'content_updates': payload['content_updates']}, 'allow_async': False})

    def ensure_template(self, pid, template_id):
        page = self.fetch(pid)
        if page['body'].strip() and page['body'].strip() != '<empty-block/>':
            return page
        self.request('PATCH', 'pages/' + pid, {'template': {'type': 'template_id', 'template_id': template_id}})
        # Template application is asynchronous. The worker waits for a later poll.
        raise RuntimeError('템플릿 적용 요청됨. 본문 반영 후 재개하세요.')

    def assign_topic(self, pid, topic, client):
        if not isinstance(topic, str) or not topic.strip() or len(topic) > 60:
            raise ValueError('자동 소재가 잘못됐습니다.')
        current = self.fetch(pid)
        p = current['properties']
        if p.get('클라이언트') != client or p.get('작업명') != '원고작성' or p.get('작업 상태') != '진행 중':
            raise ValueError('자동 소재 설정 중 대상 조건이 변경됐습니다.')
        if (p.get('콘텐츠') or '').strip():
            if p['콘텐츠'] == topic: return current
            raise ValueError('사용자가 입력한 소재를 보존하기 위해 중단합니다.')
        self.request('PATCH', 'pages/' + pid, {'properties': {'콘텐츠': {'rich_text': [{'type': 'text', 'text': {'content': topic}}]}}})
        after = self.fetch(pid)
        if after['properties'].get('콘텐츠') != topic or after['properties'].get('클라이언트') != client:
            raise ValueError('자동 소재 저장을 확인하지 못했습니다.')
        return after

    def upload_png(self, path):
        path = Path(path); png_info(path)
        raw = path.read_bytes()
        if len(raw) > 5 * 1024 * 1024: raise ValueError('그래프 파일 크기 제한 초과')
        upload = self.request('POST', 'file_uploads', {'mode': 'single_part', 'filename': path.name, 'content_type': 'image/png'})
        boundary = '03reels-' + uuid.uuid4().hex
        # Fixed field and safe basename; no token in subprocess arguments or uploaded data.
        if any(c in path.name for c in ('"', '\r', '\n')): raise ValueError('파일명 오류')
        form = ('--' + boundary + '\r\nContent-Disposition: form-data; name="file"; filename="' + path.name + '"\r\nContent-Type: image/png\r\n\r\n').encode() + raw + ('\r\n--' + boundary + '--\r\n').encode()
        sent = self.request('POST', 'file_uploads/' + upload['id'] + '/send', form, 'multipart/form-data; boundary=' + boundary)
        if sent.get('status') != 'uploaded': raise RuntimeError('그래프 업로드 미완료')
        return sent['id']

    def children(self, pid):
        rows, cursor = [], None
        for _ in range(10):
            result = self.request('GET', 'blocks/' + pid + '/children?page_size=100' + ('&start_cursor=' + cursor if cursor else ''))
            rows += result['results']
            if not result.get('has_more'): return rows
            cursor = result['next_cursor']
        raise ValueError('DATA 블록을 완전히 읽지 못했습니다.')

    def append_blocks(self, pid, blocks):
        return self.request('PATCH', 'blocks/' + pid + '/children', {'children': blocks})

    def prior_scripts(self, source, client, exclude):
        rows = self.request('POST', 'data_sources/' + source + '/query', {'filter': {'and': [
            {'property': '클라이언트', 'select': {'equals': client}},
            {'property': '작업명', 'title': {'equals': '원고작성'}}]}, 'page_size': 10})
        return [self.fetch(p['id']) for p in rows['results'] if p['id'] != exclude][:3]
