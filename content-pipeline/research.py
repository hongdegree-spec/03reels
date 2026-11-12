"""Bounded content inspection and reusable local speech extraction."""
import json
import subprocess
import time
import sys
from pathlib import Path
from urllib.parse import urlparse
from browser import ChromeTab
from jobs import now

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'script-extractor'))
from reference_text import extraction_complete


def extract_corpus(items, output, delay=30, settings=None):
    """Extract every unique collected candidate before any topic selection."""
    output = Path(output)
    settings = settings or {}
    codes = [r['code'] for r in items]
    if not 1 <= len(codes) <= 160 or len(codes) != len(set(codes)):
        raise ValueError('전체 수집 후보의 중복·탐색 범위를 확인하세요.')
    output.parent.mkdir(parents=True, exist_ok=True)
    manifest = output.with_name('corpus-manifest.json')
    manifest.write_text(json.dumps({'items': items, 'delay': delay,
                                    'model': settings.get('model', 'base'),
                                    'language': settings.get('language'), 'item_timeout': 300}, ensure_ascii=False))
    existing = json.loads(output.read_text()) if output.exists() else {}
    if set(existing) != set(codes):
        result = subprocess.run([str(ROOT / 'script-extractor/.venv/bin/python'),
                                 str(ROOT / 'script-extractor/batch_extract.py'), str(manifest.resolve()), str(output.resolve())],
                                timeout=len(items) * (300 + delay) + 60)
        if result.returncode:
            raise RuntimeError('전체 원문 추출 중단. 저장된 항목을 유지하고 확인 대기로 남깁니다.')
    records = json.loads(output.read_text())
    coverage = corpus_coverage(items, records)
    output.with_name('corpus-coverage.json').write_text(json.dumps(coverage, ensure_ascii=False, indent=2))
    if not coverage['complete']:
        raise ValueError('전체 원문 수집 미완료: ' + ', '.join(coverage['failed_codes']))
    return records


def corpus_coverage(items, records):
    codes = {r['code'] for r in items}
    urls = {r['code']: r.get('url') for r in items}
    if set(records) - codes:
        raise ValueError('다른 수집 회차의 원문이 섞였습니다.')
    failed = [c for c in sorted(codes) if c not in records or
              (urls[c] and records[c].get('url') != urls[c]) or
              not extraction_complete(records[c])]
    return {'total': len(codes), 'attempted': len(records),
            'caption_full': sum(bool(r.get('caption')) for r in records.values()),
            'speech_full_asr': sum(bool(r.get('transcript')) for r in records.values()),
            'no_speech_detected': sum(r.get('status') == 'no_speech_detected' for r in records.values()),
            'failed_codes': failed, 'complete': not failed,
            'note': '2차 조건 통과 중복 제거 전체. ASR은 음성 자동 인식이며 사람 검증·화면 OCR이 아님.'}


def inspect_references(items, output, delay=30, maximum=8):
    if delay < 30 or maximum > 8:
        raise ValueError('Reference inspection limits exceeded')
    output = Path(output)
    records = json.loads(output.read_text()) if output.exists() else {}
    browser = ChromeTab('instagram.com')
    for item in items[:maximum]:
        code = item['code']
        if code in records:
            continue
        url = item['url']
        if urlparse(url).hostname != 'www.instagram.com' or urlparse(url).path != '/reel/' + code + '/':
            raise ValueError('Noncanonical Reel URL')
        browser.execute('location.href=' + json.dumps(url))
        time.sleep(delay)
        data = browser.read("({title:document.title,caption:document.querySelector('meta[property=\"og:description\"]')?.content||document.querySelector('meta[name=\"description\"]')?.content||'',text:document.body.innerText.slice(0,2500)})")
        if '/accounts/login' in data['url'] or '/challenge' in data['url'] or any(s in data['data']['text'] for s in ('나중에 다시 시도', '활동을 제한')):
            raise RuntimeError('Instagram 접근 제한. 자동 재시도하지 않습니다.')
        if urlparse(data['url']).path.rstrip('/') not in ('/reel/' + code, '/reels/' + code):
            raise RuntimeError('Reference tab changed; content attribution stopped')
        records[code] = {'url': url, 'caption': data['data']['caption'], 'page_text': data['data']['text'],
                         'status': 'caption_observed' if data['data']['caption'] else 'caption_unavailable',
                         'observed_at': now(), 'source': '로그인 Chrome 원본 게시물 메타/화면 본문. 음성 대본 아님.'}
        output.parent.mkdir(parents=True, exist_ok=True)
        tmp = output.with_suffix('.tmp'); tmp.write_text(json.dumps(records, ensure_ascii=False, indent=2)); tmp.replace(output)
        print(json.dumps({'reference': code, 'caption_chars': len(records[code]['caption']), 'status': records[code]['status']}), flush=True)
    return records


def extract_selected(selection, pool, output, maximum=3):
    output = Path(output)
    results = json.loads(output.read_text()) if output.exists() else {}
    if not 1 <= len(selection['references']) <= maximum:
        raise ValueError('Too many selected references')
    python = ROOT / 'script-extractor/.venv/bin/python'
    for ref in selection['references']:
        code = ref['code']
        if code in results:
            continue
        source = pool[code]
        artifact = output.parent / ('speech-' + code + '.json')
        extractor = 'import json,sys; from extract_reel import extract_reel; result=extract_reel(sys.argv[1]); json.dump(result,open(sys.argv[2],"w"),ensure_ascii=False)'
        result = subprocess.run([str(python), '-c', extractor, source['url'], str(artifact.resolve())],
                                capture_output=True, text=True, timeout=180, cwd=ROOT / 'script-extractor')
        if result.returncode == 0:
            value = json.loads(artifact.read_text())
            value['status'] = ('speech_extracted' if value.get('transcript', '').strip() else
                               value.get('speech_quality', {}).get('state', 'speech_failed'))
            value['source'] = 'yt-dlp / faster-whisper base; raw ASR requires review'
        else:
            # OpenGraph descriptions may include UI prefixes and truncated captions.
            # Preserve that evidence separately; never label it a full original caption.
            value = {'url': source['url'], 'caption': '', 'caption_excerpt': source.get('caption', ''), 'transcript': '',
                     'status': 'speech_failed_caption_unverified', 'source': source['source'],
                     'error': '다운로드/음성 추출 실패. 실행 로그를 확인하세요.'}
            # Raw downloader stderr can contain signed URLs; keep it out of logs.
        results[code] = value | {'observed_at': now()}
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(results, ensure_ascii=False, indent=2))
        print(json.dumps({'code': code, 'status': value['status'], 'speech_chars': len(value.get('transcript', ''))}), flush=True)
        if result.returncode and any(s in result.stderr.lower() for s in ('429', '403', '401', 'rate-limit', 'login required', 'too many requests', 'rate limit')):
            raise RuntimeError('Instagram 다운로드 접근 제한. 자동 재시도하지 않습니다.')
    items = [{'code': r['code'], 'url': pool[r['code']]['url']} for r in selection['references']]
    if not corpus_coverage(items, results)['complete']:
        raise ValueError('대표 레퍼런스 음성·캡션 추출 미완료. 캡션만으로 작성하지 않습니다.')
    return results


def validate_selection(selection, collection, pool, maximum=3):
    if not isinstance(selection.get('topic'), str) or not selection['topic'].strip() or not selection.get('reason'):
        raise ValueError('최종 주제와 선정 이유가 필요합니다.')
    if selection.get('requires_topic_change'):
        raise ValueError('입력 소재 변경은 확인 대기로 남깁니다.')
    refs = selection.get('references')
    if not isinstance(refs, list) or not 1 <= len(refs) <= maximum:
        raise ValueError('대표 레퍼런스 수가 잘못됐습니다.')
    accepted = {r['code'] for r in collection['ranked']}
    codes = [r['code'] for r in refs]
    if len(codes) != len(set(codes)) or any(c not in accepted or c not in pool for c in codes):
        raise ValueError('검증된 후보 안에서 중복 없이 선정해야 합니다.')
    if any(not r.get('label') or not r.get('reason') for r in refs):
        raise ValueError('자료별 짧은 주제·활용 이유가 필요합니다.')
