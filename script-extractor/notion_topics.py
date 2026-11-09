"""One Notion page per editorial topic, containing multiple reference tables."""
import hashlib
import json
import re
import unicodedata
from notion_export import properties
from reference_text import encode_original, original_text, speech_sections


def escape(value):
    return encode_original(str(value if value is not None else '확인 불가'))


def topic_key(topic, sample=False):
    normalized = ' '.join(unicodedata.normalize('NFKC', topic).split())
    if not normalized:
        raise ValueError('주제를 입력하세요.')
    digest = hashlib.sha256(normalized.encode()).hexdigest()[:24]
    return ('sample-topic:' if sample else 'topic:') + digest


def table(rows):
    return '<table header-row="true">\n' + '\n'.join('<tr><td>' + escape(name) + '</td><td>' + value + '</td></tr>' for name, value in [('항목', '내용'), *rows]) + '\n</table>'


def reference_section(item, index):
    flat = properties(item)
    link = flat['릴스 링크']
    views = flat['조회수']
    label = f'{views:,}' if views is not None else '확인 불가'
    if flat['50만 이상'] == '__YES__':
        label += ' ★ 50만 이상'
    info = table([
        ('링크', f'[릴스 보기]({link})' if link else '가상 샘플 · 링크 없음'),
        ('조회수', escape(label)), ('날짜', escape(flat['date:게시일:start'])),
        ('타켓', escape(item.get('target') or '확인 불가')),
        ('계정명', escape(flat['계정명'])), ('좋아요', escape(flat['좋아요'])),
        ('댓글', escape(flat['댓글'])),
        ('게시물 제목', escape(item.get('title') or '확인 불가')),
        ('릴스 본문(원문)', escape(original_text(item, 'caption'))),
        ('본문 확보 상태', '원문 확보' if original_text(item, 'caption') else '미확보'),
        ('수집 출처', escape(flat['수집 출처'])),
        ('오디오 경로', escape(item.get('audio') or '추출 안 됨')),
        ('자막 경로', escape(item.get('subtitle') or '추출 안 됨')),
    ])
    structure = table([(name, escape(text)) for name, text in speech_sections(item).items()])
    analysis = table([(name, escape(item.get(field) or '미분석')) for name, field in [
        ('릴스 본문 요약', 'caption_summary'), ('음성 대본 요약', 'transcript_summary'),
        ('후킹 분석', 'hook'), ('대본 구조', 'structure'), ('CTA 분석', 'cta'), ('분석 주제', 'topic')]])
    state = '추출됨 · 자동 인식 원문, 교정하지 않음' if original_text(item, 'transcript') else '미추출'
    inner = '<columns>\n\t<column ratio="40">\n\t\t레퍼런스 정보·본문 원문\n' + '\n'.join('\t\t'+line for line in info.splitlines()) + '\n\t</column>\n\t<column ratio="60">\n\t\t컨텐츠 구조 — 음성 대본 원문\n' + '\n'.join('\t\t'+line for line in structure.splitlines()) + '\n\t</column>\n</columns>\n음성 추출 상태: ' + state + '\n### 요약·분석\n' + analysis
    short = item.get('short_topic') or item.get('collection_topic') or item.get('topic') or '내용'
    short = str(short).replace('[분석 예시] ', '').strip()[:18]
    return f'## 레퍼런스분석({escape(short)}) {{toggle="true"}}\n' + '\n'.join('\t'+line for line in inner.splitlines())


def topic_payload(items, topic, data_source_id, sample=False):
    key = topic_key(topic, sample)
    topic = ' '.join(unicodedata.normalize('NFKC', topic).split())
    unique = {}
    for item in items:
        if (item.get('sample') is True) != sample:
            raise ValueError('실제 결과와 가상 샘플은 한 페이지에 혼합하지 않습니다.')
        flat = properties(item)
        unique[flat['수집 키']] = item
    ordered = sorted(unique.values(), key=lambda r: r.get('views') or 0, reverse=True)
    if not ordered:
        return {'parent': {'data_source_id': data_source_id}, 'pages': []}
    top = f'수집 주제: {escape(topic)}\n조건: 최근 1년 이내 · 조회수 30만 이상 · 50만 이상 별도 표시\n'
    if sample:
        top += '**가상 샘플입니다. 수치·본문·대본·분석은 저장 형식 예시이며 실제 수집·추론 결과가 아닙니다.**\n'
    top += f'레퍼런스 {len(ordered)}개\n수집된 관련 소재 키워드 / 링크 목록:\n'
    for i, item in enumerate(ordered, 1):
        link = properties(item)['릴스 링크']
        text = escape(item.get('source') or topic)
        top += f'- 레퍼런스 {i}: {text} · {item["views"]:,}회' + (f' · [릴스 보기]({link})' if link else ' · 가상 샘플') + '\n'
    body = top + '\n'.join(reference_section(item, i) for i, item in enumerate(ordered, 1))
    # A dedicated toggle is the only section the exporter updates. Manual notes outside it stay intact.
    marker = '릴스 수집 결과 ' + key
    content = '<details>\n<summary>' + marker + '</summary>\n' + '\n'.join('\t'+line for line in body.splitlines()) + '\n</details>'
    return {'parent': {'data_source_id': data_source_id}, 'pages': [{'properties': {'주제': ('[샘플] ' if sample else '') + topic, '주제 키': key, '레퍼런스 수': len(ordered), '50만 이상 수': sum((r.get('views') or 0) >= 500000 for r in ordered), '샘플': '__YES__' if sample else '__NO__'}, 'content': content}]}


def managed_section(markdown, key):
    # Find precisely one native toggle by its stable summary; handle nested details safely.
    marker = '릴스 수집 결과 ' + key
    start_pattern = re.compile(r'<details[^>]*>\s*<summary>\s*' + re.escape(marker) + r'\s*</summary>')
    matches = list(start_pattern.finditer(markdown))
    if len(matches) != 1:
        raise ValueError('자동 수집 영역을 고유하게 찾을 수 없습니다. 사용자 내용을 보호하기 위해 중단합니다.')
    start = matches[0].start()
    depth = 0
    for tag in re.finditer(r'</?details\b[^>]*>', markdown[start:]):
        depth += -1 if tag.group().startswith('</') else 1
        if depth == 0:
            return markdown[start:start + tag.end()]
    raise ValueError('자동 수집 영역의 종료를 찾을 수 없습니다.')


def sync_topics(prepared, client):
    ds = prepared['parent']['data_source_id']
    counts = {'created': 0, 'updated': 0}
    for page in prepared['pages']:
        flat = page['properties']
        found = client.request('POST', f'data_sources/{ds}/query', {'filter': {'property': '주제 키', 'rich_text': {'equals': flat['주제 키']}}, 'page_size': 2})
        if found.get('has_more') or len(found['results']) > 1 or found.get('request_status', {}).get('type') == 'incomplete':
            raise ValueError('노션 주제 키 중복 또는 불완전 조회입니다.')
        from notion_export import rich_text
        props = {'주제': {'title': rich_text(flat['주제'])}, '주제 키': {'rich_text': rich_text(flat['주제 키'])}, '레퍼런스 수': {'number': flat['레퍼런스 수']}, '50만 이상 수': {'number': flat['50만 이상 수']}, '샘플': {'checkbox': flat['샘플'] == '__YES__'}}
        if found['results']:
            page_id = found['results'][0]['id']
            current = client.request('GET', f'pages/{page_id}/markdown', None)
            if current.get('truncated') or current.get('unknown_block_ids'):
                raise ValueError('페이지를 완전히 읽지 못하여 갱신을 중단합니다.')
            old = managed_section(current['markdown'], flat['주제 키'])
            client.request('PATCH', f'pages/{page_id}/markdown', {'type': 'update_content', 'update_content': {'content_updates': [{'old_str': old, 'new_str': page['content']}]}})
            client.request('PATCH', f'pages/{page_id}', {'properties': props})
            counts['updated'] += 1
        else:
            client.request('POST', 'pages', {'parent': {'type': 'data_source_id', 'data_source_id': ds}, 'properties': props, 'markdown': page['content']})
            counts['created'] += 1
    return counts
