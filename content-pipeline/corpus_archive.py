"""Archive full originals below the task, with native blocks and exact readback."""
import hashlib
import json
import sys
from pathlib import Path
from graph_archive import rich, block_text
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'script-extractor'))
from reference_text import display_original


def text_block(kind, text):
    return {'object': 'block', 'type': kind, kind: {'rich_text': rich(text)}}


def chunks(text):
    # Chunk boundaries are a storage detail: concatenate to recover every character.
    return [text_block('paragraph', text[i:i + 1000]) for i in range(0, len(text), 1000)]


def original_blocks(item, value):
    metadata = {'url': item['url'], 'queries': item.get('queries', []), 'views': item['views'],
                'published_at': item['published_at'], 'status': value['status'],
                'speech_quality': value.get('speech_quality', {})}
    blocks = [text_block('paragraph', json.dumps(metadata, ensure_ascii=False)),
              text_block('heading_3', '게시물 본문 원문')]
    blocks += chunks(display_original(value.get('caption', '')))
    blocks += [text_block('heading_3', '음성 ASR 원문 — 미교정')]
    blocks += chunks(display_original(value.get('transcript', '')))
    raw = {k: value.get(k, '') for k in ('caption', 'transcript')}
    if any(display_original(t) != t for t in raw.values()):
        encoded = json.dumps(raw, ensure_ascii=True)
        pieces = [r for i in range(0, len(encoded), 1000) for r in rich(encoded[i:i + 1000])]
        if len(pieces) > 100:
            raise ValueError('문자 보존 원본 제한 초과. 자르지 않습니다.')
        blocks.append({'object': 'block', 'type': 'code', 'code': {'language': 'json', 'rich_text': pieces}})
    if len(blocks) > 100:
        raise ValueError('원문 저장 블록 제한 초과. 텍스트를 자르지 않고 중단합니다.')
    return blocks


def signature(blocks):
    return [(b['type'], block_text(b)) for b in blocks]


def archive_corpus(notion, task_id, run_id, collection, corpus, coverage, directory, load, save):
    title = '전체 레퍼런스 원문 · ' + run_id
    matches = [b for b in notion.children(task_id) if b['type'] == 'child_page' and b['child_page']['title'] == title]
    if len(matches) > 1:
        raise ValueError('전체 원문 보관 페이지가 중복입니다.')
    if matches:
        pid = matches[0]['id']
    else:
        page = notion.request('POST', 'pages', {'parent': {'page_id': task_id},
                             'properties': {'title': {'title': rich(title)}}})
        pid = page['id']
    current = notion.children(pid)
    existing = {block_text(b): b for b in current if b['type'] == 'toggle'}
    if len(existing) != sum(b['type'] == 'toggle' for b in current):
        raise ValueError('원문 보관 항목이 중복입니다.')
    for item in collection['ranked']:
        code = item['code']
        name = '원문 ' + code
        expected = original_blocks(item, corpus[code])
        if name not in existing:
            notion.append_blocks(pid, [{'object': 'block', 'type': 'toggle',
                                'toggle': {'rich_text': rich(name), 'children': expected}}])
            found = [b for b in notion.children(pid) if b['type'] == 'toggle' and block_text(b) == name]
            if len(found) != 1:
                raise ValueError('원문 저장 중복/미확인')
            existing[name] = found[0]
        actual = notion.children(existing[name]['id'])
        if signature(expected) != signature(actual):
            raise ValueError('전체 원문 재조회 불일치: ' + code)
    if set(existing) != {'원문 ' + r['code'] for r in collection['ranked']}:
        raise ValueError('수집 후보와 보관 원문 목록이 다릅니다.')
    checksum = hashlib.sha256(json.dumps(corpus, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    receipt = {'verified': True, 'page_id': pid, 'url': 'https://app.notion.com/p/' + pid.replace('-', ''),
               'count': len(existing), 'sha256': checksum, 'coverage': coverage,
               'line_separator_display_converted': [c for c,v in corpus.items() if any(display_original(v.get(k,'')) != v.get(k,'') for k in ('caption','transcript'))],
               'note': '원문 문자 보존 검증. 특수 줄바꿈은 표시용 줄바꿈 + 복원 가능한 원문 JSON을 함께 보관.'}
    save(directory / 'corpus-archive-receipt.json', receipt)
    return receipt
