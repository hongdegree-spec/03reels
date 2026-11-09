"""Run an explicit keyword plan slowly, then compare verified Reel views."""
import argparse
import csv
import json
import subprocess
import sys
from pathlib import Path
from reference_collector import ROOT, Store, eligible

TOPIC = '사업자 신용카드 추천'


def keyword_report(rows, keywords):
    report = []
    for keyword in keywords:
        items = [r for r in rows if 'keyword:' + keyword in r.get('sources', [r.get('source')])]
        checked = [r for r in items if r.get('views') is not None and r.get('published')]
        accepted = [r for r in checked if eligible(r)[0] == 'accepted']
        report.append({'검색어': keyword, '발견 링크': len(items), '조건 확인': len(checked), '30만 이상 통과': len(accepted), '50만 이상 통과': sum(r['views'] >= 500000 for r in accepted), '통과 최대 조회수': max((r['views'] for r in accepted), default=None), '평가': '검증 결과 있음' if checked else '검증 대기'})
    return sorted(report, key=lambda r: (r['30만 이상 통과'], r['50만 이상 통과'], r['통과 최대 조회수'] or 0), reverse=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--search', action='store_true', help='직접 로그인 후 키워드 검색 시작')
    parser.add_argument('--pages', type=int, default=2)
    parser.add_argument('--limit', type=int, default=10)
    args = parser.parse_args()
    keywords = json.loads((ROOT / 'credit_card_keywords.json').read_text())
    if args.search:
        if not (ROOT / 'collector-data/cookies.txt').exists():
            parser.exit(1, '직접 로그인 먼저: .venv/bin/python reference_collector.py login\n')
        for keyword in keywords:
            result = subprocess.run([sys.executable, str(ROOT / 'reference_collector.py'), 'search', 'keyword', keyword, '--topic', TOPIC, '--pages', str(args.pages)], cwd=ROOT)
            if result.returncode:
                return result.returncode
        result = subprocess.run([sys.executable, str(ROOT / 'reference_collector.py'), 'run', '--metadata-only', '--limit', str(args.limit)], cwd=ROOT)
        if result.returncode:
            return result.returncode
    store = Store(ROOT / 'collector-data')
    try:
        rows = [r for r in store.rows() if TOPIC in r.get('collection_topics', [r.get('collection_topic')])]
        report = keyword_report(rows, keywords)
        with (store.root / 'credit-card-keywords.csv').open('w', encoding='utf-8-sig', newline='') as handle:
            writer = csv.DictWriter(handle, fieldnames=list(report[0]))
            writer.writeheader()
            writer.writerows(report)
        (store.root / 'credit-card-references.json').write_text(json.dumps(rows, ensure_ascii=False, indent=2))
        print(json.dumps(report, ensure_ascii=False, indent=2))
    finally:
        store.db.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
