"""Minimal Notion edits for pipeline-owned research and script + Instagram caption."""
import copy
import json
import re
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'reel-writer'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'script-extractor'))
from reference_text import encode_original, original_text, speech_sections
from reel_writer import (DEFAULT_HEADING, FIELDS, caption_block, canonical_markup, encode_cell,
                         final_section, plan, plain_cell, script_cells)


def canonical_content(body):
    # Observed Notion serialization removes empty lines after a column/table block.
    body = re.sub(r'(</columns>|</table>)\n(?:[ \t]*\n)+(?=## )', r'\1\n', body)
    # Markdown serializers may add/remove underscore escapes without changing text.
    body = body.replace('\\_', '_')
    # Literal caption list markers may be escaped on write and unescaped on read.
    body = re.sub(r'(?<!\\)\\([-+])', r'\1', body)
    # Native text imports serialize a literal ampersand without its HTML entity.
    body = body.replace('&amp;', '&')
    body = body.replace('&lt;', r'\<').replace('&gt;', r'\>')
    # Observed Notion serializer converts a bare notion.so page UUID to the
    # app.notion.com/p alias. Preserve the page identity, label and other URLs.
    body = re.sub(r'https://(?:www\.)?notion\.so/([0-9a-f]{32})(?=[)\s?#]|$)',
                  r'https://app.notion.com/p/\1', body)
    body = re.sub(r'(\n\t- \*\*[^\n]+\n)(?:[ \t]*\n)+(?=### 인스타 본문(?:\n|$))', r'\1', body)
    return canonical_markup(body)


def caption_section(body):
    found = list(re.finditer(r'^### 인스타 본문\s*$', body, re.M))
    if len(found) != 1:
        raise ValueError('인스타 본문 영역이 없거나 중복입니다.')
    start, content = found[0].start(), found[0].end()
    # Native child pages appended below the task are navigation blocks, not
    # Instagram caption text. Stop at their boundary without deleting them.
    end = re.search(r'^(?:#{1,3} |<page(?:\s|>))', body[content:], re.M)
    return start, content + end.start() if end else len(body)


def validate_draft(draft):
    if set(draft.get('script', {})) != set(FIELDS) or any(not isinstance(x, str) or not x.strip() for x in draft['script'].values()):
        raise ValueError('대본 네 칸이 필요합니다.')
    if not isinstance(draft.get('instagram_caption'), str) or not draft['instagram_caption'].strip():
        raise ValueError('인스타 본문이 필요합니다.')
    if not isinstance(draft.get('analysis'), dict):
        raise ValueError('작성 근거가 필요합니다.')


def plan_delivery(base, current, draft, run_id):
    validate_draft(draft)
    if draft.get('hook_policy_version') == 1:
        _, _, existing_hook_table = final_section(current['body'], draft.get('heading', DEFAULT_HEADING))
        if plain_cell(script_cells(existing_hook_table)['후킹']) != draft['script']['후킹'].strip():
            from hook_library import validate_selection as validate_hook_selection
            hook_context = draft.get('analysis', {}).get('hook_context')
            if not hook_context:
                raise ValueError('후킹 선택에 사용한 자료집 기록이 없습니다.')
            validate_hook_selection(draft, hook_context)
    if base['id'] != current['id'] or draft['page_id'] != current['id']:
        raise ValueError('페이지 ID가 다릅니다.')
    for key in ('클라이언트', '콘텐츠'):
        if base['properties'].get(key) != current['properties'].get(key):
            raise ValueError('작성 조건이 변경됐습니다.')
    heading = draft.get('heading', DEFAULT_HEADING)
    _, _, target = final_section(current['body'], heading)
    bstart, bend = caption_section(base['body'])
    cstart, cend = caption_section(current['body'])
    old_caption = current['body'][cstart:cend]
    # Appending a child adds a separating newline to an otherwise empty last
    # caption. Compare content, keeping the exact current span for replacement.
    if base['body'][bstart:bend].rstrip('\n') != old_caption.rstrip('\n'):
        raise ValueError('작성 중 인스타 본문이 변경됐습니다.')
    # Existing scripts/captions are preserved. A rerun creates a uniquely named version.
    if any(plain_cell(x) for x in script_cells(target).values()) or old_caption.partition('\n')[2].strip():
        if final_section(base['body'], heading)[2] != target:
            raise ValueError('작성 중 최종 표가 변경됐습니다.')
        new_heading = '## 자동 작성본 (' + run_id[:12] + ')'
        if new_heading in current['body']:
            raise ValueError('동일 실행의 작성본이 이미 있습니다. 저장 결과를 재조회하세요.')
        rows = '\n'.join('<tr><td>' + k + '</td><td>' + encode_cell(draft['script'][k].strip()) + '</td></tr>' for k in FIELDS)
        block = new_heading + ' {toggle="true"}\n\t<table header-row="true">\n<tr><td>항목</td><td>내용</td></tr>\n' + rows + '\n\t</table>\n\t### 인스타 본문\n\t' + encode_cell(draft['instagram_caption'].strip())
        screens = caption_block(draft.get('screen_captions', []))
        if screens:
            block += '\n' + screens.rstrip('\n')
        anchor = current['body'][cstart:cstart + len('### 인스타 본문')]
        return {'page_id': current['id'], 'command': 'update_content', 'properties': {},
                'content_updates': [{'old_str': anchor, 'new_str': block + '\n' + anchor}],
                '_delivery': {'mode': 'version', 'heading': new_heading, 'caption': draft['instagram_caption'].strip()}}
    payload = plan(base, current, draft, [])
    new_caption = '### 인스타 본문\n' + encode_cell(draft['instagram_caption'].strip()) + '\n'
    payload['content_updates'].append({'old_str': old_caption, 'new_str': new_caption})
    payload['_delivery'] = {'mode': 'initial', 'heading': heading, 'caption': draft['instagram_caption'].strip()}
    return payload


def expected_body(before, payload):
    body = before['body']
    for update in payload['content_updates']:
        if body.count(update['old_str']) != 1:
            raise ValueError('변경 대상이 유일하지 않습니다.')
        body = body.replace(update['old_str'], update['new_str'], 1)
    return body


def verify_delivery(before, after, draft, payload):
    spec = payload['_delivery']
    if not re.search(r'^' + re.escape(spec['heading']) + r'\s+\{toggle="true"', after['body'], re.M):
        return {'verified': False, 'checks': {'target_present': False}, 'status': 'pending'}
    _, _, section = final_section(after['body'], spec['heading'])
    cells = script_cells(section)
    checks = {'page_id': before['id'] == after['id'] == draft['page_id'],
              'script': all(plain_cell(cells[k]) == draft['script'][k].strip() for k in FIELDS),
              'caption': encode_cell(spec['caption']) in after['body'],
              'screen_captions': not draft.get('screen_captions') or canonical_markup(caption_block(draft['screen_captions'])) in canonical_markup(section),
              'preserved': canonical_content(expected_body(before, payload)) == canonical_content(after['body']),
              'conditions': all(before['properties'].get(k) == after['properties'].get(k) for k in ('콘텐츠', '클라이언트'))}
    return {'verified': all(checks.values()), 'checks': checks, 'status': 'written_unapproved'}


def research_summary(collection, selection, trends):
    lines = ['수집된 관련 소재 키워드 :', '검색 기준: 최근 1년 / 1차 상위10개 중 30만 이상 3개 / 2차 상위20개 중 20만 이상.']
    for s in collection['searches']:
        samples = ' '.join('[샘플](' + u + ')' for u in s['stage1_links'][:3])
        lines.append('- ' + encode_cell(s['query']) + f": 표본 {s['sample_count']}개, 30만 이상 {s['count_300k']}개, 50만 이상 {s['count_500k']}개, {s['verdict']}. " + samples)
    lines += ['출처: ' + encode_cell(collection['source']), '순서: ' + encode_cell(collection['order_note']),
              '네이버: ' + encode_cell(trends.get('note', '상대 검색 추이. 인스타 유입량과 구분.')),
              ('추천 세부 주제: ' if selection.get('approval_required') else '확정 주제: ') + encode_cell(selection['topic']), '작성 포인트: ' + encode_cell(selection['reason'])]
    if selection.get('subtopics'):
        coverage = selection['coverage']
        lines += ['원문 수집: 중복 제거 후보 ' + str(coverage['total']) + '개 / 전체 확인 ' + str(coverage['attempted']) + '개 / 캡션 원문 ' + str(coverage['caption_full']) + '개 / 음성 ASR ' + str(coverage['speech_full_asr']) + '개.',
                  '[전체 캡션·음성 원문 보관](' + selection['corpus_archive']['url'] + ')',
                  '세부 주제 비교 — 아래 점수는 편집 판단, 실제 게시 성과/확률이 아님. 유용함35·실행25·근거20·차별10·고객적합10.']
        for t in selection['subtopics']:
            lines.append('- ' + (('추천: ' if selection.get('approval_required') else '선정: ') if t['selected'] else '후보: ') + encode_cell(t['title']) + ' / ' + str(t['editorial_score']) + '점 / 시청자 질문: ' + encode_cell(t['viewer_question']) + ' / 도움: ' + encode_cell(t['viewer_benefit']) + ' / 제약: ' + encode_cell(t['risks']) + ' / 정보 출처: ' + ', '.join(t['fact_ids']))
        lines += ['정보 조합: ' + encode_cell(selection['synthesis']['logic']),
                  '추가 유용함: ' + encode_cell(selection['synthesis']['added_value'])]
    for row in trends.get('summary', []):
        lines.append('- 네이버 ' + encode_cell(row['query']) + ': 조회기간 상대지수 평균 ' + str(row['mean_relative_index']) + ', 마지막 관측값 ' + str(row['last_relative_index']) + ' (월간 검색수 아님).')
    lines += ['그 외 레퍼런스 :', '누적 조회수 / max(게시 후 경과일, 1) 순. 최근 증가율 아님.']
    lines += ['- [릴스 ' + r['code'] + '](' + r['url'] + ') / 계정: `' + (r['account'] or '미확인') + '`' + f" / {r['views']:,}회 / {r['published_at'][:10]} / {r['views_per_day']:,}회/일" for r in collection['ranked']]
    return '\n'.join(lines) + '\n'


def reference_block(item, extraction, selected, *, xml_toggle=False):
    name = encode_cell(selected['label'])
    rows = [('링크', '[' + item['url'] + '](' + item['url'] + ')'), ('조회수', str(item['views'])),
            ('날짜', item['published_at'][:10]), ('계정', item.get('account') or '미확인'),
            ('좋아요', str(item['likes']) if item.get('likes') is not None else '미확인'),
            ('댓글', str(item['comments']) if item.get('comments') is not None else '미확인'),
            ('출처', 'Instagram 화면·Sort Feed 지표 / ' + item.get('observed_at', '')),
            ('릴스 본문(원문)', original_text(extraction, 'caption')),
            ('본문 확보 상태', '원문 확보' if original_text(extraction, 'caption') else '미확보'),
            ('추출 상태', extraction.get('status', 'unknown'))]
    def table(data):
        return '<table>\n' + '\n'.join('<tr><td>' + encode_cell(k) + '</td><td>' + (v if k == '링크' else ('`' + v.replace('`','') + '`') if k == '계정' and v != '미확인' else encode_original(v) if k in FIELDS or k == '릴스 본문(원문)' else encode_cell(v)) + '</td></tr>' for k, v in data) + '\n</table>'
    right = list(speech_sections(dict(extraction, **({'speech_sections': selected['speech_sections']} if 'speech_sections' in selected else {}))).items())
    analysis = [('릴스 본문 요약', selected.get('caption_summary') or '미분석'),
                ('음성 대본 요약', selected.get('transcript_summary') or '미분석'), ('활용 이유', selected['reason'])]
    analysis += [(k + ' 분석', selected.get('structure', {}).get(k) or '미분석') for k in FIELDS]
    if xml_toggle:
        # Connected Notion Markdown now requires explicit containers. Legacy
        # indented heading attributes are imported as literal text by that tool.
        return ('<toggle heading="h2">\n레퍼런스분석(' + name + ')\n\n'
                '<columns>\n<column>\n레퍼런스 정보·본문 원문\n\n' + table(rows) +
                '\n</column>\n<column>\n콘텐츠 구조 — 음성 대본 원문\n\n' + table(right) +
                '\n</column>\n</columns>\n\n### 요약·분석\n\n' + table(analysis) +
                '\n\n### 원문 복원용 ASCII JSON\n\n```json\n' +
                json.dumps({field: original_text(extraction, field)
                            for field in ('caption', 'transcript')}, ensure_ascii=True, indent=2) +
                '\n```\n' +
                '\n</toggle>\n')
    return '## 레퍼런스분석(' + name + ') {toggle="true"}\n\t<columns>\n\t\t<column>\n\t\t\t레퍼런스 정보·본문 원문\n\t\t\t' + table(rows).replace('\n', '\n\t\t\t') + '\n\t\t</column>\n\t\t<column>\n\t\t\t콘텐츠 구조 — 음성 대본 원문\n\t\t\t' + table(right).replace('\n', '\n\t\t\t') + '\n\t\t</column>\n\t</columns>\n\t### 요약·분석\n\t' + table(analysis).replace('\n', '\n\t') + '\n'


def plan_research(page, collection, selection, extractions, trends):
    body = page['body']
    first = re.search(r'^## 레퍼런스', body, re.M)
    if not first:
        raise ValueError('원고작성 템플릿이 필요합니다.')
    updates = []
    # Only an empty template header is editable; user research stays intact.
    header = re.search(r'^수집된 관련 소재 키워드 :[ \t]*\n그 외 레퍼런스 :[ \t]*\n', body[:first.start()], re.M)
    if header:
        updates.append({'old_str': header.group(), 'new_str': research_summary(collection, selection, trends)})
    elif selection.get('subtopics'):
        # A rerun keeps earlier research intact and adds this run's comparison.
        anchor = DEFAULT_HEADING + ' {toggle="true"}'
        if body.count(anchor) != 1:
            raise ValueError('새 소재 분석 위치가 유일하지 않습니다.')
        title = '## 소재 검증·세부 주제 비교 (' + selection['corpus_archive']['page_id'][:12] + ') {toggle="true"}'
        updates.append({'old_str': anchor, 'new_str': title + '\n\t' + research_summary(collection, selection, trends).rstrip('\n').replace('\n', '\n\t') + '\n' + anchor})
    selected_by_code = {r['code']: r for r in collection['ranked']}
    generated = [reference_block(selected_by_code[r['code']], extractions[r['code']], r) for r in selection['references']]
    # Populate only wholly empty template slots; preserve their original column widths.
    slots = list(re.finditer(r'^## 레퍼런스분석\(템플릿\) \{toggle="true"\}\n.*?(?=^## |\Z)', body, re.M | re.S))
    empty_slots = []
    for slot in slots:
        tables = re.findall(r'<table\b[^>]*>.*?</table>', slot.group(), re.S)
        cells = [re.findall(r'<td\b[^>]*>(.*?)</td>', row, re.S) for row in re.findall(r'<tr\b[^>]*>.*?</tr>', slot.group(), re.S)]
        if len(tables) == 2 and cells and all(len(c) == 2 and (not plain_cell(c[1]) or plain_cell(c[0]) == '항목') for c in cells):
            empty_slots.append(slot)
    if len(empty_slots) >= len(generated):
        start, end = empty_slots[0].start(), empty_slots[len(generated)-1].end()
        if len(re.findall(r'^## ', body[start:end], re.M)) == len(generated):
            replacements = []
            for slot, block in zip(empty_slots, generated):
                groups = re.findall(r'<colgroup>.*?</colgroup>', slot.group(), re.S)
                i = iter(groups)
                block = re.sub(r'<table>', lambda _: '<table>\n' + next(i, ''), block)
                replacements.append(block)
            filled_end = end
            # Identical empty slots need enough neighbouring context to be unique.
            # Keep every unfilled slot in that context byte for byte.
            for extra in empty_slots[len(generated):]:
                if body.count(body[start:end]) == 1:
                    break
                end = extra.end()
            if body.count(body[start:end]) == 1:
                updates.append({'old_str': body[start:end], 'new_str': '\n'.join(replacements) + '\n' + body[filled_end:end]})
                return {'page_id': page['id'], 'command': 'update_content', 'properties': {}, 'content_updates': updates}
    refs = '\n'.join(generated)
    anchor = DEFAULT_HEADING + ' {toggle="true"}'
    if body.count(anchor) != 1:
        raise ValueError('최종 위치를 식별할 수 없습니다.')
    # Merge edits targeting the same anchor to keep exact replacement unambiguous.
    same = next((u for u in updates if u['old_str'] == anchor), None)
    if same:
        same['new_str'] = same['new_str'].replace(anchor, refs + '\n' + anchor, 1)
    else:
        updates.append({'old_str': anchor, 'new_str': refs + '\n' + anchor})
    return {'page_id': page['id'], 'command': 'update_content', 'properties': {}, 'content_updates': updates}
