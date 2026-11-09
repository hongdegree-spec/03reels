"""Read the user's existing Chrome Instagram search tab; preserve source metrics."""
import argparse
import json
import subprocess
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

KST = ZoneInfo('Asia/Seoul')


def chrome_js(code):
    script = '''tell application "Google Chrome"
activate
repeat with w in windows
set tabIndex to 1
repeat with t in tabs of w
if URL of t contains "instagram.com" then
set active tab index of w to tabIndex
return execute t javascript %s
end if
set tabIndex to tabIndex + 1
end repeat
end repeat
error "Instagram tab not found"
end tell''' % json.dumps(code, ensure_ascii=False)
    result = subprocess.run(['osascript', '-e', script], capture_output=True, text=True, timeout=30)
    if result.returncode:
        raise RuntimeError(result.stderr.strip())
    return result.stdout.strip()


SNAPSHOT = r'''JSON.stringify({url:location.href,text:document.body.innerText.slice(0,1200),viewport:{top:scrollY,height:innerHeight,total:document.documentElement.scrollHeight},items:Array.from(document.querySelectorAll('[data-sortfeed-shortcode]')).map(e=>{let d=e.dataset;let number=k=>d[k]===undefined||d[k]===''?null:Number(d[k]);return{code:d.sortfeedShortcode,url:'https://www.instagram.com/reel/'+d.sortfeedShortcode+'/',account:d.sortfeedUsername,published_timestamp:number('sortfeedCreateTime'),views:number('sortfeedViews'),likes:number('sortfeedLikes'),comments:number('sortfeedComments'),media_type:d.sortfeedMediaType}})})'''


def eligible(item, now, minimum):
    if item.get('media_type') != 'video' or item.get('views') is None or item.get('published_timestamp') is None:
        return False
    stamp = datetime.fromtimestamp(item['published_timestamp'], KST)
    try:
        cutoff = now.replace(year=now.year-1, hour=0, minute=0, second=0, microsecond=0)
    except ValueError:
        cutoff = now.replace(year=now.year-1, day=28, hour=0, minute=0, second=0, microsecond=0)
    return cutoff <= stamp <= now and item['views'] >= minimum


def evaluate(items, now):
    seen = set()
    reels = []
    for item in items:
        if item['code'] in seen or item.get('media_type') != 'video':
            continue
        seen.add(item['code'])
        reels.append(item)
    ten = reels[:10]
    count300 = sum(eligible(r, now, 300000) for r in ten)
    count500 = sum(eligible(r, now, 500000) for r in ten)
    complete_sample = len(ten) == 10
    passed = complete_sample and count300 >= 3
    return {'sample_count': len(ten), 'count_300k': count300, 'count_500k': count500,
            'verdict': 'pending' if not complete_sample else ('passed' if passed else 'failed'),
            'passed': passed, 'strong_pass': complete_sample and count500 >= 3,
            'stage1_links': [r['url'] for r in ten if eligible(r, now, 300000)],
            'stage2': [r for r in reels[:20] if eligible(r, now, 200000)] if passed else []}


def aggregate(searches, now):
    unique = {}
    for search in searches:
        for item in search.get('stage2', []):
            code = item['code']
            if code not in unique:
                unique[code] = dict(item, queries=[])
            unique[code]['queries'].append(search['query'])
    for item in unique.values():
        stamp = datetime.fromtimestamp(item['published_timestamp'], KST)
        age = (now-stamp).total_seconds()/86400
        item.update(published_at=stamp.isoformat(), age_days=round(age, 3),
                    views_per_day=round(item['views']/max(age, 1)), over_500k=item['views'] >= 500000)
    return sorted(unique.values(), key=lambda r: r['views_per_day'], reverse=True)


def content_manifest(collection):
    """All unique eligible references, never a top-N content inspection sample."""
    if collection.get('status') != 'complete':
        raise ValueError('Complete collection is required before content extraction')
    rows = collection.get('ranked', [])
    codes = [r['code'] for r in rows]
    if not 1 <= len(codes) <= 160 or len(codes) != len(set(codes)):
        raise ValueError('Invalid unique reference inventory')
    for r in rows:
        if r['url'] != 'https://www.instagram.com/reel/' + r['code'] + '/':
            raise ValueError('Reference identity and URL differ')
    return rows


def hook_manifest(collection):
    """One query's observed top twenty, independently of metric eligibility."""
    searches = collection.get('searches', [])
    if collection.get('status') != 'complete' or collection.get('hook_sample') is not True or len(searches) != 1:
        raise ValueError('후킹 표본 검색 한 개가 완료되어야 합니다.')
    rows = searches[0].get('items', [])
    if len(rows) != 20 or len({r['code'] for r in rows}) != 20:
        raise ValueError('후킹 표본 상위 20개 미확보. 검토가 필요합니다.')
    for rank, row in enumerate(rows, 1):
        if row.get('search_rank') != rank or row.get('url') != 'https://www.instagram.com/reel/' + row['code'] + '/':
            raise ValueError('후킹 표본 순서/원본 링크가 불일치합니다.')
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--delay', type=float, default=30)
    parser.add_argument('--resume', action='store_true')
    args = parser.parse_args()
    if args.delay < 30:
        parser.error('delay must be at least 30 seconds')
    config = json.loads(args.config.read_text())
    result = collect(config, args.output, args.delay, args.resume)
    if result['status'] != 'complete':
        raise SystemExit(1)


def collect(config, output, delay=30, resume=False, browser=chrome_js):
    """Reusable two-stage search. Caller owns credentials, context and output path."""
    if delay < 30:
        raise ValueError('delay must be at least 30 seconds')
    output = Path(output)
    now = datetime.now(KST)
    hook_sample = config.get('hook_sample', False)
    data = json.loads(output.read_text()) if resume and output.exists() else {
        'topic': config['topic'], 'notion_page': config['notion_page'], 'queries_planned': config['queries'],
        'started_at': now.isoformat(), 'searches': [], 'status': 'running', 'hook_sample': hook_sample,
        'source': 'Logged-in Chrome Instagram DOM; metrics from installed Sort Feed',
        'order_note': 'Observed screen order, original Instagram order not independently verified',
        'metric': 'lifetime views / max(age in days, 1), not recent growth'}
    if data['topic'] != config['topic'] or data['notion_page'] != config['notion_page'] or data['queries_planned'] != config['queries'] or data.get('hook_sample', False) != hook_sample:
        raise ValueError('Resume config differs from the original run')
    data['status'] = 'running'
    data['hook_sample'] = hook_sample
    data.pop('stop_reason', None)
    if 'keyword_selection' in config:
        data['keyword_selection'] = config['keyword_selection']
    def save():
        data['updated_at'] = datetime.now(KST).isoformat()
        data['ranked'] = aggregate(data['searches'], datetime.now(KST))
        output.parent.mkdir(parents=True, exist_ok=True)
        tmp = output.with_suffix('.tmp')
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2))
        tmp.replace(output)
    completed = {s['query'] for s in data['searches'] if s['status'] in ('complete', 'no_results')}
    data['searches'] = [s for s in data['searches'] if s['query'] in completed]
    try:
        for query in config['queries']:
            if query in completed:
                continue
            url = 'https://www.instagram.com/explore/search/keyword/?q=' + quote(query)
            browser('location.href=' + json.dumps(url))
            time.sleep(3)
            browser('window.scrollTo(0,0); "reset"')
            time.sleep(delay-3)
            records = {}
            status = 'partial'
            for page in range(8):
                snapshot = json.loads(browser(SNAPSHOT))
                if any(s in snapshot['url'] for s in ['/accounts/login', '/challenge', '/checkpoint']) or any(s in snapshot['text'] for s in ['나중에 다시 시도', '활동을 제한']):
                    raise RuntimeError('Login/access restriction: stopped')
                if snapshot['url'] != url:
                    raise RuntimeError('Active Instagram page changed: stopped to preserve search attribution')
                if '결과 없음' in snapshot['text'] or '검색 결과를 찾을 수 없습니다' in snapshot['text']:
                    status = 'no_results'
                    break
                before = len(records)
                for item in snapshot['items']:
                    if item['code'] not in records and item['media_type'] == 'video' and len(records) < 20:
                        records[item['code']] = dict(item, search_rank=len(records)+1, observed_at=datetime.now(KST).isoformat())
                check = evaluate(list(records.values()), datetime.now(KST))
                needed = 20 if hook_sample or check['passed'] else 10
                if len(records) >= needed:
                    status = 'complete'
                    break
                viewport = snapshot.get('viewport', {})
                at_bottom = (all(type(viewport.get(k)) in (int, float) for k in ('top', 'height', 'total'))
                             and viewport['top'] + viewport['height'] >= viewport['total'] - 5)
                if page and len(records) == before and at_bottom:
                    status = 'insufficient_results'
                    break
                browser('window.scrollBy(0, Math.max(400, innerHeight*0.8)); "scrolled"')
                time.sleep(delay)
            result = evaluate(list(records.values()), datetime.now(KST))
            retained = list(records.values())[:20 if hook_sample or result['passed'] else 10]
            result.update(query=query, status=status, items=retained, checked_at=datetime.now(KST).isoformat())
            data['searches'].append(result)
            save()
            print(json.dumps({'query':query,'n':result['sample_count'],'300k':result['count_300k'],'500k':result['count_500k'],'pass':result['passed'],'stage2':len(result['stage2']),'status':status},ensure_ascii=False), flush=True)
        data['status'] = 'complete'
    except (KeyboardInterrupt, Exception) as error:
        data['status'] = 'stopped'
        data['stop_reason'] = str(error)[:300]
        print('STOP:', str(error), flush=True)
    finally:
        save()
    return data


if __name__ == '__main__':
    main()
