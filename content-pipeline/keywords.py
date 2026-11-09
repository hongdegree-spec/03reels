"""Naver relative trends via official API or authenticated Chrome UI/download."""
import base64
import io
import json
import os
import time
import zipfile
from datetime import timedelta
from datetime import date
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET
from browser import ChromeTab
from notion_api import tls_context
from jobs import now
from graph_capture import query_groups

NS = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}


def workbook_rows(raw):
    """Read the provider's XLSX export without altering its numbers or workbook."""
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        strings = []
        if 'xl/sharedStrings.xml' in archive.namelist():
            strings = [''.join(e.itertext()) for e in ET.fromstring(archive.read('xl/sharedStrings.xml')).findall('s:si', NS)]
        sheet = ET.fromstring(archive.read('xl/worksheets/sheet1.xml'))
        rows = []
        for row in sheet.findall('.//s:row', NS):
            vals = []
            for cell in row.findall('s:c', NS):
                value = cell.find('s:v', NS)
                text = value.text if value is not None else ''.join(cell.find('s:is', NS).itertext()) if cell.find('s:is', NS) is not None else ''
                if cell.get('t') == 's':
                    text = strings[int(text)]
                vals.append(text)
            rows.append(vals)
        return rows


def validate_candidates(candidates, maximum=8):
    queries = candidates.get('queries')
    if not isinstance(queries, list) or not 1 <= len(queries) <= maximum:
        raise ValueError('검색어 후보 개수 범위를 벗어났습니다.')
    names = []
    for row in queries:
        if not isinstance(row, dict) or not isinstance(row.get('query'), str) or not row.get('reason'):
            raise ValueError('검색어와 제안 이유가 필요합니다.')
        q = row['query'].strip()
        if not q or len(q.split()) > 2 or q in names or len(q) > 24:
            raise ValueError('검색어는 중복 없이 최대 두 단어여야 합니다.')
        names.append(q)
    return names


def summarize_workbook(rows, names):
    expected = [value for name in names for value in ('날짜', name)]
    header = next((i for i, row in enumerate(rows) if row == expected), None)
    if header is None:
        raise ValueError('네이버 다운로드 검색어 열을 확인하지 못했습니다.')
    values = [[] for _ in names]
    for row in rows[header + 1:]:
        if len(row) != len(expected):
            raise ValueError('네이버 다운로드 열 수가 다릅니다.')
        for i in range(len(names)):
            date.fromisoformat(row[i * 2])
            ratio = float(row[i * 2 + 1])
            if not 0 <= ratio <= 100:
                raise ValueError('네이버 상대 지수 범위를 벗어났습니다.')
            values[i].append(ratio)
    if not all(values):
        raise ValueError('네이버 추이 값이 없습니다.')
    return [{'query': name, 'mean_relative_index': round(sum(vals) / len(vals), 3),
             'last_relative_index': vals[-1]} for name, vals in zip(names, values)]


def trend_evidence(trends):
    # Raw exports remain on disk; prompts need the actual conditions and summary.
    return {key: value for key, value in trends.items() if key != 'rows'}


def browser_trends(queries, graph_path=None, capture_mode='screen'):
    b = ChromeTab('datalab.naver.com')
    names = queries[:5]
    code = '''(()=>{let qs=%s;for(let i=1;i<=5;i++){for(let id of ['item_keyword'+i,'item_sub_keyword'+i+'_1']){let e=document.getElementById(id);if(!e)throw Error('missing field');e.value=qs[i-1]||'';e.dispatchEvent(new Event('change',{bubbles:true}));}}document.querySelector('._trend_search_detail_query').click();return 'submitted'})()''' % json.dumps(names, ensure_ascii=False)
    b.read(code)
    for _ in range(6):
        time.sleep(2)
        info = b.read("({groups:document.getElementById('queryGroups')?.value,start:document.getElementById('startDate')?.value,end:document.getElementById('endDate')?.value})")
        # Repeating an identical query can legitimately keep the same result URL.
        expected = query_groups(names)
        if info['data'].get('groups') == expected and info['data'].get('start') and info['data'].get('end'):
            break
    else:
        raise RuntimeError('네이버 조회 결과를 확인하지 못했습니다.')
    export = read_browser_export(b)
    export['period'] = info['data']
    export['queries'] = names
    export['unqueried'] = queries[5:]
    export['summary'] = summarize_workbook(export['rows'], names)
    if graph_path:
        from graph_capture import capture_graph
        export['graph'] = capture_graph(b, graph_path, names, capture_mode)
        if export['graph']['start'] != info['data']['start'] or export['graph']['end'] != info['data']['end']:
            raise ValueError('자료와 그래프의 조회 기간이 다릅니다.')
        # Match exported values to the original graph before presenting its legend.
        from graph_archive import ranked_legend
        from pathlib import Path
        export['graph']['summary'] = export['summary']
        ranked_legend(export['graph'])
        Path(graph_path).with_suffix('.json').write_text(json.dumps(export['graph'], ensure_ascii=False, indent=2) + '\n')
    return export


def read_browser_export(b):
    b.read("(()=>{let a=document.querySelector('.sp_btn_file_down');if(!a)throw Error('missing download');let e=document.getElementById('codex-naver-export')||document.body.appendChild(document.createElement('div'));e.id='codex-naver-export';e.hidden=true;e.textContent='pending';fetch(a.href).then(async r=>{let bytes=new Uint8Array(await r.arrayBuffer());let s='';for(let byte of bytes)s+=String.fromCharCode(byte);return {status:r.status,base64:btoa(s),url:a.href};}).then(r=>e.textContent=JSON.stringify(r)).catch(()=>e.textContent='error');return 'requested'})()")
    for _ in range(8):
        time.sleep(1)
        result = b.read("document.getElementById('codex-naver-export')?.textContent")['data']
        if result and result not in ('pending', 'error'):
            result = json.loads(result)
            if result['status'] != 200:
                raise RuntimeError('네이버 내려받기 실패')
            rows = workbook_rows(base64.b64decode(result['base64']))
            b.read("(()=>{document.getElementById('codex-naver-export')?.remove();return 'removed'})()")
            return {'source': result['url'], 'observed_at': now(), 'rows': rows,
                    'note': '동일 조회기간·조건의 네이버 상대 검색 추이. 월간 검색수·인스타 유입량 아님.'}
    raise RuntimeError('네이버 내려받기 시간 초과')


def api_trends(queries, start, end):
    payload = {'startDate': start, 'endDate': end, 'timeUnit': 'month',
               'keywordGroups': [{'groupName': q, 'keywords': [q]} for q in queries[:5]]}
    headers = {'X-Naver-Client-Id': os.environ['NAVER_CLIENT_ID'], 'X-Naver-Client-Secret': os.environ['NAVER_CLIENT_SECRET'], 'Content-Type': 'application/json'}
    req = Request('https://openapi.naver.com/v1/datalab/search', data=json.dumps(payload).encode(), headers=headers)
    with urlopen(req, timeout=30, context=tls_context()) as response:
        data = json.load(response)
    return {'source': 'Naver DataLab API', 'data': data, 'queries': queries[:5], 'unqueried': queries[5:],
            'observed_at': now(), 'note': '네이버 상대 검색 추이. 월간 검색수·인스타 유입량 아님.'}
