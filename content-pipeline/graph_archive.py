"""Append a durable graph image to the verified client's DATA, once per run."""
from pathlib import Path
from datetime import datetime, timezone
import math
import re
from graph_capture import png_info
from notion_api import text_value


def rich(text, url=None):
    return [{'type': 'text', 'text': {'content': text, **({'link': {'url': url}} if url else {})}}]


def block_text(block):
    kind = block['type']
    return text_value(block[kind].get('rich_text', block[kind].get('caption', [])))


def color_name(value):
    """Keep provider colors in metadata; show their Korean names in DATA."""
    palette = {(0, 199, 60): '초록색', (234, 84, 151): '분홍색',
               (147, 87, 250): '보라색', (252, 176, 45): '주황색',
               (106, 209, 194): '민트색'}
    match = re.fullmatch(r'rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)', value or '')
    return palette.get(tuple(map(int, match.groups())) if match else None, '색상 미확인')


def ranked_legend(graph):
    legends = graph.get('legend', [])
    if not legends:
        return []
    summary = graph.get('summary', [])
    names = [r['query'] for r in legends]
    if (names != graph['queries'] or len(set(names)) != len(names) or
            len(summary) != len(names) or {r['query'] for r in summary} != set(names)):
        raise ValueError('그래프 검색어와 상대지수 요약을 일치시켜야 합니다.')
    colors = {r['query']: color_name(r.get('color')) for r in legends}
    for row in summary:
        value = row['mean_relative_index']
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 100:
            raise ValueError('평균 상대지수 값이 유효하지 않습니다.')
    return [dict(r, color_name=colors[r['query']])
            for r in sorted(summary, key=lambda r: -r['mean_relative_index'])]


def graph_conditions(graph):
    ranked = ranked_legend(graph)
    lines = ['기간: ' + graph['start'] + ' ~ ' + graph['end'],
             '확보 시각: ' + graph['captured_at'], '방식: ' + graph['method'],
             '조건: ' + str(graph.get('conditions', {}))]
    if ranked:
        lines.append('검색어·범례: 조회기간 평균 상대지수 높은 순 (0~100, 같은 값은 공동 순위)')
        previous, rank = None, 0
        for i, row in enumerate(ranked, 1):
            value = row['mean_relative_index']
            if value != previous:
                rank = i
            lines.append(f"{rank}. {row['query']} ({row['color_name']}) · 평균 {value:g}")
            previous = value
    else:
        lines.append('검색어: ' + ', '.join(graph['queries']))
    lines.append(graph['note'])
    groups = {r['label']: r['keyword'] for r in graph.get('keyword_groups', [])}
    if groups:
        names = [r['query'] for r in ranked] if ranked else graph['queries']
        lines.append('실제 네이버 검색어(공백 제거): ' + ', '.join(q + ' → ' + groups[q] for q in names))
    return '\n'.join(lines)


def archive_graph(notion, page_id, client, task_url, run_id, graph, directory, read_json, write_json):
    current = notion.fetch(page_id)
    if current['properties'].get('클라이언트') != client or current['properties'].get('작업명') != 'DATA':
        raise ValueError('그래프 저장 대상이 같은 고객의 DATA 페이지가 아닙니다.')
    if png_info(graph['path'])['sha256'] != graph['sha256']:
        raise ValueError('캡처 그래프 파일이 변경됐습니다.')
    marker = '03reels 네이버 그래프 | ' + run_id
    checksum = 'SHA256 ' + graph['sha256']
    conditions = graph_conditions(graph)
    def stored(rows):
        matches = [i for i, b in enumerate(rows) if block_text(b) == marker]
        if len(matches) > 1: raise ValueError('동일 실행의 DATA 기록이 중복입니다.')
        if not matches: return False
        scope = rows[matches[0]:matches[0] + 4]
        if (len(scope) != 4 or block_text(scope[1]) != conditions or
            scope[3]['type'] != 'image' or block_text(scope[3]) != checksum or
            task_url not in str(scope[2]) or graph['source_url'] not in str(scope[2])):
            raise ValueError('DATA 그래프 기록이 불완전하거나 변경됐습니다.')
        return True
    if stored(notion.children(page_id)):
        return {'verified': True, 'action': 'already_archived', 'page_id': page_id, 'sha256': graph['sha256']}
    receipt_path = Path(directory) / 'graph-upload.json'
    if receipt_path.exists():
        receipt = read_json(receipt_path)
        if receipt['sha256'] != graph['sha256']: raise ValueError('업로드한 그래프 파일이 다릅니다.')
        # Check actual upload expiry/status before attaching a cached upload.
        check = notion.request('GET', 'file_uploads/' + receipt['upload_id'])
        expiry = check.get('expiry_time')
        expired = bool(expiry and datetime.fromisoformat(expiry.replace('Z', '+00:00')) <= datetime.now(timezone.utc))
        upload_id = receipt['upload_id'] if check.get('status') == 'uploaded' and not expired else None
    else:
        upload_id = None
    if not upload_id:
        upload_id = notion.upload_png(graph['path'])
        write_json(receipt_path, {'upload_id': upload_id, 'sha256': graph['sha256']})
    blocks = [
        {'object': 'block', 'type': 'heading_2', 'heading_2': {'rich_text': rich('네이버 소재 검증 · ' + graph['captured_at'][:10])}},
        {'object': 'block', 'type': 'paragraph', 'paragraph': {'rich_text': rich(marker)}},
        {'object': 'block', 'type': 'paragraph', 'paragraph': {'rich_text': rich(conditions)}},
        {'object': 'block', 'type': 'paragraph', 'paragraph': {'rich_text': rich('원고작성 작업', task_url) + rich(' / ') + rich('네이버 원본 조회', graph['source_url'])}},
        {'object': 'block', 'type': 'image', 'image': {'type': 'file_upload', 'file_upload': {'id': upload_id}, 'caption': rich(checksum)}},
    ]
    latest = notion.fetch(page_id)
    if latest['properties'].get('클라이언트') != client or latest['properties'].get('작업명') != 'DATA':
        raise ValueError('업로드 중 DATA 대상 조건이 변경됐습니다.')
    notion.append_blocks(page_id, blocks)
    if not stored(notion.children(page_id)): raise ValueError('DATA 그래프 저장 후 검증 실패')
    return {'verified': True, 'action': 'archived', 'page_id': page_id, 'sha256': graph['sha256']}
