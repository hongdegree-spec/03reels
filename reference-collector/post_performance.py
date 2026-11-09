"""Offline, evidence-preserving post insight analysis. No login or network writes.

Each metrics object is one scope/window snapshot; account totals must be separate.
Run: python3 post_performance.py snapshot.json [--peers cohort.json]
"""
import argparse
import json
import math
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

COUNTS = ('views', 'reach', 'likes', 'comments', 'saves', 'shares',
          'profile_visits', 'follows', 'link_clicks', 'followers_at_publish')
TIMES = ('average_watch_seconds', 'total_watch_seconds', 'video_seconds')
PRIMARY = ('views', 'shares', 'follows', 'link_clicks')
COHORT = ('account', 'platform', 'media_type', 'window', 'distribution',
          'views_definition', 'attribution_definition')


def validate(snapshot):
    if not isinstance(snapshot, dict):
        raise ValueError('snapshot must be an object')
    for key in ('post_url', 'account', 'captured_at', 'scope', 'window', 'source'):
        if not isinstance(snapshot.get(key), str) or not snapshot[key].strip():
            raise ValueError('missing metadata: ' + key)
    url = urlparse(snapshot['post_url'])
    if url.scheme != 'https' or url.hostname not in ('instagram.com', 'www.instagram.com') or not url.path.startswith(('/reel/', '/p/')):
        raise ValueError('post_url must identify an Instagram post')
    if snapshot['scope'] not in ('post', 'account'):
        raise ValueError('scope must be post or account')
    if datetime.fromisoformat(snapshot['captured_at']).utcoffset() is None:
        raise ValueError('captured_at needs timezone')
    metrics = snapshot.get('metrics', {})
    if not isinstance(metrics, dict):
        raise ValueError('metrics must be an object')
    unknown = set(metrics) - set(COUNTS + TIMES + ('skip_rate_percent',))
    if unknown:
        raise ValueError('unknown metrics: ' + ', '.join(sorted(unknown)))
    for key, value in metrics.items():
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or value < 0:
            raise ValueError('invalid metric: ' + key)
        if key in COUNTS and value != int(value):
            raise ValueError('count must be integer: ' + key)
        if key == 'skip_rate_percent' and value > 100:
            raise ValueError('skip_rate_percent must be 0..100')
    return metrics


def ratio(numerator, denominator, scale=100):
    if numerator is None or denominator in (None, 0):
        return None
    return round(numerator / denominator * scale, 4)


def analyze(snapshot):
    metrics = validate(snapshot)
    # All values in metrics must refer to the declared scope and observation window.
    rates = {key + '_per_view_percent': ratio(metrics.get(key), metrics.get('views'))
             for key in ('likes', 'comments', 'saves', 'shares', 'profile_visits', 'follows', 'link_clicks')}
    rates.update({
        'follows_per_profile_visit_percent': ratio(metrics.get('follows'), metrics.get('profile_visits')),
        'links_per_profile_visit_percent': ratio(metrics.get('link_clicks'), metrics.get('profile_visits')),
        'views_per_reached_account': ratio(metrics.get('views'), metrics.get('reach'), 1),
        'watch_length_ratio_percent': ratio(metrics.get('average_watch_seconds'), metrics.get('video_seconds')),
    })
    if snapshot['scope'] != 'post':
        # Period account follows/clicks are never attributed to one post.
        return {'scope': 'account', 'rates': rates, 'grade': None,
                'note': '계정 기간비율이며 개별 게시글 귀속 성과가 아닙니다.'}
    return {'scope': 'post', 'rates': rates, 'grade': None,
            'note': '동일 범위 비율입니다. 프로필 방문 후 팔로우한 동일인 전환을 증명하지 않습니다. 평균 시청/길이는 완주율이 아닙니다.'}


def canonical(snapshot):
    path = urlparse(snapshot['post_url']).path.rstrip('/')
    return path.split('/')[-1]


def grade(snapshot, peers):
    """v1 operating policy: four equally weighted midrank percentiles.

    Require >=10 other comparable posts with all four real post-attributed values.
    Never reweight missing fields or substitute account totals for media metrics.
    """
    metrics = validate(snapshot)
    pending = {'grade': None, 'score': None, 'policy': 'relative-v1', 'peer_count': 0}
    if snapshot['scope'] != 'post' or any(not snapshot.get(k) for k in COHORT):
        return dict(pending, reason='게시글 범위·비교 조건 확인 필요')
    if any(metrics.get(k) is None for k in PRIMARY) or metrics['views'] == 0:
        return dict(pending, reason='필수 실측 지표 미확보 또는 조회수 0')
    selected = []
    seen = {canonical(snapshot)}
    for peer in peers:
        pm = validate(peer)
        if peer['scope'] != 'post' or any(peer.get(k) != snapshot.get(k) for k in COHORT):
            continue
        identity = canonical(peer)
        if identity in seen:
            raise ValueError('duplicate post in cohort: ' + identity)
        seen.add(identity)
        if all(pm.get(k) is not None for k in PRIMARY) and pm['views'] > 0:
            selected.append(pm)
    pending['peer_count'] = len(selected)
    if len(selected) < 10:
        return dict(pending, reason='동일 조건의 다른 게시글 10개 미만')
    percentiles = {}
    for key in PRIMARY:
        lower = sum(p[key] < metrics[key] for p in selected)
        equal = sum(p[key] == metrics[key] for p in selected)
        percentiles[key] = (lower + 0.5 * equal) / len(selected) * 100
    score = sum(percentiles.values()) / len(PRIMARY)
    return dict(pending, grade='상' if score >= 200/3 else '중' if score >= 100/3 else '하',
                score=round(score, 4), percentiles=percentiles, reason='동일 조건 상대평가')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('--peers', type=Path)
    args = parser.parse_args()
    snapshot = json.loads(args.snapshot.read_text())
    peers = json.loads(args.peers.read_text()) if args.peers else []
    if not isinstance(peers, list):
        raise ValueError('peers must be a list')
    result = analyze(snapshot)
    result['evaluation'] = grade(snapshot, peers)
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
