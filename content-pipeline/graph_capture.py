"""Capture the actual, visible Naver graph, with query attribution checks."""
import hashlib
import base64
import json
import math
import struct
import subprocess
import time
import re
from pathlib import Path
from jobs import now


def query_groups(queries):
    # Naver preserves labels but removes whitespace and lowercases search terms.
    return '__OUML__'.join(q + '__SZLIG__' + re.sub(r'\s+', '', q).lower() for q in queries)


def png_info(path):
    raw = Path(path).read_bytes()
    if raw[:8] != b'\x89PNG\r\n\x1a\n' or len(raw) < 24:
        raise ValueError('유효한 PNG 캡처가 아닙니다.')
    width, height = struct.unpack('>II', raw[16:24])
    if min(width, height) < 100:
        raise ValueError('그래프 캡처 크기가 너무 작습니다.')
    return {'sha256': hashlib.sha256(raw).hexdigest(), 'width': width, 'height': height}


def capture_graph(browser, path, queries, mode='screen'):
    expected = query_groups(queries)
    browser.read("(()=>{const s=document.querySelector('svg');if(!s)throw Error('missing graph');s.scrollIntoView({block:'center'});return true})()")
    info = browser.read("(()=>{const s=document.querySelector('svg');const r=s.getBoundingClientRect();return {groups:document.getElementById('queryGroups')?.value,start:document.getElementById('startDate')?.value,end:document.getElementById('endDate')?.value,legend:[...document.querySelectorAll('.cate_list .list_title')].map(e=>({query:e.querySelector('label')?.innerText,color:getComputedStyle(e.querySelector('.cate_default')).backgroundColor,checked:e.querySelector('input')?.checked})),conditions:{device:document.getElementById('device')?.value,gender:document.getElementById('gender')?.value,age:document.getElementById('age')?.value,timeDimension:document.getElementById('vTimeDimension')?.value},rect:{x:screenX+r.x,y:screenY+outerHeight-innerHeight+r.y,w:r.width,h:r.height},visible:r.top>=0&&r.bottom<=innerHeight&&r.left>=0&&r.right<=innerWidth}})()")
    data = info['data']
    if (data['groups'] != expected or not data['visible'] or not data['start'] or not data['end'] or
        [r['query'] for r in data.get('legend', [])] != queries or not all(r['checked'] for r in data['legend'])):
        raise ValueError('조회한 검색어의 그래프를 화면에서 확인하지 못했습니다.')
    rect = data['rect']
    coords = ','.join(str(math.floor(rect[k])) for k in ('x', 'y', 'w', 'h'))
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.stem + '.capturing.png')
    if mode == 'screen':
        result = subprocess.run(['/usr/sbin/screencapture', '-x', '-R' + coords, str(temporary)], capture_output=True, timeout=15)
        if result.returncode or not temporary.exists():
            raise RuntimeError('그래프 화면 캡처 실패. 화면 기록 권한·Mac 로그인 화면을 확인하세요.')
        method = 'macOS screencapture: visible Naver graph'
    elif mode == 'svg':
        # Rasterize the actual rendered graph, never draw curves from exported numbers.
        browser.read("""(()=>{const s=document.querySelector('svg'),c=s.cloneNode(true),a=[s,...s.querySelectorAll('*')],b=[c,...c.querySelectorAll('*')];for(let i=0;i<a.length;i++){const css=getComputedStyle(a[i]);for(const k of ['fill','stroke','stroke-width','stroke-dasharray','opacity','font-family','font-size','font-weight','text-anchor','visibility','display'])b[i].style.setProperty(k,css.getPropertyValue(k));}const r=s.getBoundingClientRect();c.setAttribute('xmlns','http://www.w3.org/2000/svg');c.setAttribute('width',r.width);c.setAttribute('height',r.height);const box=s.getBBox();const left=Math.min(0,box.x)-12,top=Math.min(0,box.y)-12,w=Math.max(r.width,box.x+box.width)-left+12,h=Math.max(r.height,box.y+box.height)-top+12;c.setAttribute('viewBox',[left,top,w,h].join(' '));c.setAttribute('width',w);c.setAttribute('height',h);let e=document.getElementById('reels-graph-export')||document.body.appendChild(document.createElement('div'));e.id='reels-graph-export';e.hidden=true;e.textContent='pending';const u=URL.createObjectURL(new Blob([new XMLSerializer().serializeToString(c)],{type:'image/svg+xml;charset=utf-8'})),im=new Image();im.onload=()=>{const cv=document.createElement('canvas');cv.width=Math.ceil(w*2);cv.height=Math.ceil(h*2);const ctx=cv.getContext('2d');ctx.fillStyle='white';ctx.fillRect(0,0,cv.width,cv.height);ctx.scale(2,2);ctx.drawImage(im,0,0,w,h);try{e.textContent=cv.toDataURL('image/png')}catch(err){e.textContent='error'}URL.revokeObjectURL(u)};im.onerror=()=>{e.textContent='error';URL.revokeObjectURL(u)};im.src=u;return true})()""")
        for _ in range(8):
            time.sleep(0.5)
            value = browser.read("document.getElementById('reels-graph-export')?.textContent")['data']
            if value and value.startswith('data:image/png;base64,'):
                temporary.write_bytes(base64.b64decode(value.split(',', 1)[1], validate=True)); break
            if value == 'error': raise RuntimeError('네이버 원본 그래프 PNG 변환 실패')
        else:
            raise RuntimeError('네이버 원본 그래프 PNG 변환 시간 초과')
        browser.read("(()=>{document.getElementById('reels-graph-export')?.remove();return true})()")
        method = 'Naver original rendered SVG rasterized to PNG; not a screen screenshot or reconstructed chart'
    else:
        raise ValueError('지원하지 않는 그래프 캡처 방식')
    latest = browser.read("({groups:document.getElementById('queryGroups')?.value,start:document.getElementById('startDate')?.value,end:document.getElementById('endDate')?.value,legend:[...document.querySelectorAll('.cate_list .list_title')].map(e=>({query:e.querySelector('label')?.innerText,color:getComputedStyle(e.querySelector('.cate_default')).backgroundColor,checked:e.querySelector('input')?.checked})),conditions:{device:document.getElementById('device')?.value,gender:document.getElementById('gender')?.value,age:document.getElementById('age')?.value,timeDimension:document.getElementById('vTimeDimension')?.value}})")
    if latest['url'] != info['url'] or any(latest['data'][k] != data[k] for k in ('groups', 'start', 'end', 'conditions', 'legend')):
        temporary.unlink(missing_ok=True)
        raise ValueError('캡처 중 네이버 조회 조건이 변경됐습니다.')
    metadata = png_info(temporary) | {'path': str(path.resolve()), 'source_url': info['url'],
        'queries': queries, 'keyword_groups': [{'label': q, 'keyword': re.sub(r'\s+', '', q).lower()} for q in queries], 'legend': data['legend'], 'conditions': data['conditions'], 'start': data['start'], 'end': data['end'], 'captured_at': now(),
        'method': method,
        'note': '네이버 상대 검색 추이. 월간 검색수·인스타 유입량 아님.'}
    temporary.replace(path)
    path.with_suffix('.json').write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + '\n')
    return metadata
