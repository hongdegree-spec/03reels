"""Offline guards for agent-executed final delivery through connected tools.

No network, credentials, queue, database, or implicit authorization. Snapshot
inputs come from current connector reads; external writes remain with the agent.
"""
import argparse
import copy
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'reel-writer'))
from reel_writer import FIELDS, final_section, plain_cell, script_cells, snapshot

FOLDER = 'application/vnd.google-apps.folder'
DOCUMENT = 'application/vnd.google-apps.document'


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def freeze_source(page, heading=None):
    """Remove markup padding only, preserving author spaces and trailing breaks."""
    if 'body' not in page:
        page = snapshot(page)
    section = final_section(page['body'], heading) if heading is not None else final_section(page['body'])
    values = script_cells(section[2])
    script = {}
    for key in FIELDS:
        raw = values[key]
        if raw.startswith('\n') and raw.endswith('\n'):
            raw = raw[1:-1]
        script[key] = plain_cell('\x01' + raw + '\x01')[1:-1]
    if any(not value.strip() for value in script.values()):
        raise ValueError('최종 표 네 칸을 먼저 확인하세요.')
    props = page['properties']
    if not props.get('클라이언트') or not props.get('콘텐츠'):
        raise ValueError('최종 원고의 고객·소재가 없습니다.')
    data = {'page_id': page['id'], 'client': props['클라이언트'],
            'topic': props['콘텐츠'], 'script': script}
    return {**data, 'source_sha256': digest(data)}


def require_authority(source, authority):
    validate_source(source)
    # A keyword in a quote, runbook, page, or a prior bot response is not an action.
    if (authority.get('intent') != 'apply_final_to_drive'
            or authority.get('explicit_action') is not True
            or authority.get('source') != 'slack_participant'
            or authority.get('page_id') != source['page_id']
            or authority.get('source_sha256') != source['source_sha256']
            or any(not authority.get(k) for k in ('sender_id', 'channel_id', 'thread_ts', 'message_ts'))):
        raise ValueError('같은 스레드의 실제 최종 전달 지시와 최신 원고 연결이 필요합니다.')


def validate_source(source):
    value = {k: source[k] for k in ('page_id', 'client', 'topic', 'script')}
    if (set(value['script']) != set(FIELDS)
            or any(not isinstance(x, str) or not x.strip() for x in value['script'].values())
            or digest(value) != source.get('source_sha256')):
        raise ValueError('고정한 최종 원고와 해시가 다릅니다. 최신 원문을 다시 읽으세요.')


def name(item):
    return item.get('name', item.get('title', ''))


def mime(item):
    return item.get('mimeType', item.get('mime_type'))


def choose_client(inventory, client):
    """Only verified descendants of the observed 00숏폼/01..04 branches."""
    if inventory.get('complete') is not True:
        raise ValueError('폴더 조회가 불완전합니다. 다음 페이지까지 확인하세요.')
    root = inventory['root']
    if name(root) != '00숏폼' or mime(root) != FOLDER:
        raise ValueError('실제 00숏폼 루트가 아닙니다.')
    items = inventory['folders']
    by = {x['id']: x for x in [root, *items]}
    if len(by) != len(items) + 1:
        raise ValueError('폴더 ID가 중복입니다.')
    def parents(x):
        return x.get('parents', x.get('parent_ids')) or []
    branches = {x['id'] for x in items if root['id'] in parents(x)
                and mime(x) == FOLDER and re.match(r'^0[1-4](?!\d)', name(x))}
    def within_branch(item):
        seen = set()
        pending = [item['id']]
        while pending:
            pid = pending.pop()
            if pid in branches:
                return True
            if pid in seen:
                continue
            seen.add(pid)
            if len(seen) > 100:
                raise ValueError('폴더 상위 연결 탐색 상한을 초과했습니다.')
            pending.extend(parents(by[pid]) if pid in by else [])
        return False
    identities = [client]
    for identity in inventory.get('client_identities', []):
        if identity.get('client') == client:
            if (identity.get('verified') is not True or not identity.get('evidence')
                    or not isinstance(identity.get('name'), str) or not identity['name'].strip()):
                raise ValueError('고객의 다른 이름은 실제 연결 근거를 확인하세요.')
            identities.append(identity['name'])
    pattern = re.compile(r'^(?:' + '|'.join(re.escape(x) for x in identities)
                         + r')(?:대표님|대표|님)?(?:[_\s·-].*)?$')
    matches = [x for x in items if mime(x) == FOLDER and within_branch(x)
               and pattern.fullmatch(re.sub(r'^\d+[_\s.-]*', '', name(x)))]
    if len(matches) != 1:
        raise ValueError('고객 폴더가 없거나 여러 개입니다. 실제 경로를 확인하세요.')
    return matches[0]


def next_folder(listing, topic, scheme=None):
    if listing.get('complete') is not True:
        raise ValueError('회차 폴더 전체 조회가 필요합니다.')
    found = []
    for row in listing['items']:
        if mime(row) != FOLDER:
            continue
        m = re.match(r'^(릴스)?(\d+)(?!\d)(.*)$', name(row))
        if m:
            found.append((m[1] or '', m[2], m[3]))
    kinds = {x[0] for x in found}
    if scheme is None:
        if len(kinds) != 1:
            raise ValueError('회차 번호 방식이 없거나 혼재합니다. 적용할 방식을 확인하세요.')
        scheme = next(iter(kinds))
    if scheme not in kinds:
        raise ValueError('확인된 기존 회차 번호 방식만 사용할 수 있습니다.')
    rows = [x for x in found if x[0] == scheme]
    numbers = [int(x[1]) for x in rows]
    if len(numbers) != len(set(numbers)):
        raise ValueError('기존 회차 번호가 중복입니다.')
    latest = max(rows, key=lambda x: int(x[1]))
    sep = re.match(r'^([_ .-]*)', latest[2])[1]
    safe_topic = topic.replace('/', '·').replace('\\', '·').replace('\n', ' ').strip()
    if not safe_topic:
        raise ValueError('폴더 소재 이름이 없습니다.')
    number = max(numbers) + 1
    return scheme + str(number).zfill(len(latest[1])) + sep + safe_topic


def production_references(references):
    result, seen = [], set()
    for row in references:
        if not set(row.get('purposes', [])) & {'filming', 'editing', 'layout', 'framing'}:
            continue
        if not row.get('reason', '').strip() or not row.get('url', '').startswith('https://'):
            raise ValueError('촬영·편집에 참고할 이유와 실제 링크가 필요합니다.')
        if row['url'] not in seen:
            seen.add(row['url'])
            result.append(copy.deepcopy(row))
    return result


def plan_handoff(source, authority, inventory, listing, references, receipt=None, scheme=None):
    require_authority(source, authority)
    client = choose_client(inventory, source['client'])
    if listing.get('parent_id') != client['id']:
        raise ValueError('다른 고객의 회차 목록입니다.')
    marker = '03reels-final:' + source['page_id']
    if receipt:
        if any(receipt.get(k) != v for k, v in {'marker': marker, 'client_folder_id': client['id'],
                'source_sha256': source['source_sha256']}.items()):
            raise ValueError('전달 기록의 고객·원고 버전이 다릅니다. 저장 상태를 재조회하세요.')
        if not receipt.get('folder_id'):
            raise ValueError('부분 저장 기록입니다. 생성 결과를 조회한 뒤 이어가세요.')
        if (listing.get('complete') is not True or not any(
                x['id'] == receipt['folder_id'] and mime(x) == FOLDER for x in listing['items'])):
            raise ValueError('기존 전달 폴더의 고객 소속을 재조회하세요.')
        if not receipt.get('document_id'):
            return {'mode': 'copy_in_existing_folder', **receipt,
                    'steps': ['inspect_existing_folder_for_uncertain_copy', 'copy_only_if_absent', 'readback_and_verify']}
        return {'mode': 'verify_existing', **receipt}
    if any(marker in str(x.get('description', '')) for x in listing['items']):
        raise ValueError('이미 생성된 전달 폴더가 있습니다. 사본·저장 결과를 먼저 확인하세요.')
    return {'mode': 'prepare_copy', 'page_id': source['page_id'], 'source_sha256': source['source_sha256'],
            'client_folder_id': client['id'], 'folder_name': next_folder(listing, source['topic'], scheme),
            'marker': marker, 'script': source['script'], 'references': production_references(references),
            'steps': ['recheck_number_and_source', 'prepare_material_child_if_promised',
                      'create_folder_once', 'copy_used_document', 'read_copy_all_tabs',
                      'replace_final_table_exactly', 'replace_old_production_references',
                      'write_instagram_caption_and_material_link', 'readback_and_verify']}


def tabs(document):
    if document.get('tabs'):
        def walk(rows):
            for tab in rows:
                data = tab.get('documentTab', tab)
                yield tab.get('tabProperties', tab).get('tabId'), data.get('body', {})
                yield from walk(tab.get('childTabs', []))
        yield from walk(document['tabs'])
    else:
        yield None, document.get('body', {})


def cell_text(cell):
    value = ''
    paragraphs = cell.get('content', [])
    if not paragraphs or any('paragraph' not in x for x in paragraphs):
        raise ValueError('복잡한 표 셀은 직접 범위를 확인하세요.')
    for p in paragraphs:
        for element in p['paragraph'].get('elements', []):
            if 'textRun' not in element:
                raise ValueError('셀의 이미지·칩·제어 요소를 텍스트로 덮어쓸 수 없습니다.')
            value += element['textRun']['content']
    if not value.endswith('\n'):
        raise ValueError('표 셀의 마지막 구조 개행을 확인할 수 없습니다.')
    return value[:-1]


def find_script_table(document):
    found = []
    for tab_id, body in tabs(document):
        for element in body.get('content', []):
            table = element.get('table')
            if not table:
                continue
            rows = table.get('tableRows', [])
            labels = [cell_text(r['tableCells'][0]) for r in rows]
            headers = [cell_text(c) for c in rows[0]['tableCells']] if rows else []
            if (labels == ['항목', *FIELDS] and headers in (['항목', '내용'], ['항목', '내용', '장면'])
                    and all(len(r['tableCells']) == len(headers) for r in rows)):
                found.append((tab_id, table))
    if len(found) != 1:
        raise ValueError('최종 내용 표가 없거나 중복입니다. 모든 탭에서 표를 지정하세요.')
    return found[0]


def document_plan(document, source, copy_receipt, current_source):
    validate_source(source)
    validate_source(current_source)
    if source['source_sha256'] != current_source['source_sha256']:
        raise ValueError('전달 중 Notion 최종 원고가 변경됐습니다. 새 수정본을 먼저 확인하세요.')
    if (not copy_receipt.get('copy_verified') or not copy_receipt.get('template_id')
            or document['documentId'] != copy_receipt.get('document_id')
            or document['documentId'] == copy_receipt['template_id']):
        raise ValueError('검증된 사본만 수정할 수 있습니다. 기존 대본은 보존하세요.')
    if not document.get('revisionId'):
        raise ValueError('동시 수정 보호를 위한 문서 revisionId가 필요합니다.')
    if set(source['script']) != set(FIELDS):
        raise ValueError('최종 원고 네 칸이 필요합니다.')
    tab_id, table = find_script_table(document)
    edits = []
    for key, row in zip(FIELDS, table['tableRows'][1:]):
        for col, cell in enumerate(row['tableCells'][1:], 1):
            wanted = source['script'][key] if col == 1 else ''
            old = cell_text(cell)
            if old == wanted:
                continue
            start = cell['content'][0]['startIndex']
            end = cell['content'][-1]['endIndex'] - 1
            if end - start != len(old.encode('utf-16-le')) // 2:
                raise ValueError('표 셀의 UTF-16 범위와 실제 문자열이 다릅니다.')
            edits.append((start, end, wanted))
    requests = []
    for start, end, wanted in sorted(edits, reverse=True):
        target = {'startIndex': start, 'endIndex': end, **({'tabId': tab_id} if tab_id else {})}
        if end > start:
            requests.append({'deleteContentRange': {'range': target}})
        if wanted:
            requests.append({'insertText': {'location': {'index': start, **({'tabId': tab_id} if tab_id else {})}, 'text': wanted}})
    return {'document_id': document['documentId'], 'requests': requests,
            'write_control': {'requiredRevisionId': document['revisionId']}}


def verify_script_document(document, source):
    validate_source(source)
    _, table = find_script_table(document)
    checks = {k: cell_text(r['tableCells'][1]) == source['script'][k]
              for k, r in zip(FIELDS, table['tableRows'][1:])}
    return {'verified': all(checks.values()), 'checks': checks,
            'scope': '촬영 원고 네 칸 문자 일치. 레퍼런스·본문·자료 링크·모든 탭의 과거 내용은 별도 검증.'}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode', choices=['source', 'plan', 'document', 'verify'])
    p.add_argument('--input', required=True)
    p.add_argument('--out', required=True)
    p.add_argument('--heading', help='source 모드에서 명시적으로 선택한 최종 토글 제목')
    a = p.parse_args()
    value = json.loads(Path(a.input).read_text())
    if a.heading is not None and a.mode != 'source':
        p.error('--heading은 source 모드에서만 사용할 수 있습니다.')
    functions = {'source': lambda: freeze_source(value, a.heading), 'plan': lambda: plan_handoff(**value),
                 'document': lambda: document_plan(**value), 'verify': lambda: verify_script_document(**value)}
    result = functions[a.mode]()
    output = Path(a.out)
    if output.exists():
        raise ValueError('기존 전달 기록을 덮어쓰지 않습니다. 현재 상태를 확인하고 새 파일명을 쓰세요.')
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    print(output)
    return 0 if result.get('verified', True) else 1


if __name__ == '__main__':
    sys.exit(main())
