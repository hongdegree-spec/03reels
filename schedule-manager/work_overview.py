"""Read-only coverage for legacy reels and extra tasks outside monthly plans."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta
import re
from zoneinfo import ZoneInfo

from planner import parse_date
from summary import KNOWN_STATES, STAGES, STAGE_LABELS, reel_numbers


def normalized_id(value):
    return value.replace('-', '').lower()


def day(value):
    if not value:
        return None
    if 'T' in value:
        stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if stamp.tzinfo is None:
            raise ValueError('시간대 없는 마감 시각')
        return stamp.astimezone(ZoneInfo('Asia/Seoul')).date()
    return parse_date(value, '업무 기한')


def stage(title):
    return next((s for s in STAGES if title == s or
                 (s == '편집디렉팅' and title.startswith(s + '('))), None)


def overview(rows, customers, today, include_tests=False):
    """One current action per reel, separate counts for non-reel tasks.

    No monthly targets or completion evidence are inferred from ad hoc counts.
    Monthly-managed rows stay with their existing period-specific report.
    """
    by_id = {normalized_id(r['id']): r for r in rows}
    if len(by_id) != len(rows):
        raise ValueError('업무 중복 조회')
    customer_ids = {normalized_id(c['id']) for c in customers}
    test_ids = {normalized_id(c['id']) for c in customers if c['properties'].get('테스트용')}
    test_names = {c['properties']['클라이언트명'] for c in customers if c['properties'].get('테스트용')}
    eligible, reference_rows = [], 0
    keys = set()
    for row in rows:
        p = row['properties']
        links = {normalized_id(x) for x in p.get('클라이언트 연결', [])}
        if not include_tests and (p.get('스케줄 테스트') or links & test_ids or p.get('클라이언트') in test_names):
            continue
        if p.get('계약기간 ID') and links & customer_ids:
            continue
        if p.get('작업명', '').strip().upper() == 'DATA' and not p.get('작업 상태') and not p.get('마감일'):
            reference_rows += 1
            continue
        key = p.get('일정 생성 키')
        if key:
            if key in keys:
                raise ValueError('기존·추가 업무의 생성 키 중복: 원격 항목 확인 필요')
            keys.add(key)
        eligible.append(row)
    children = defaultdict(list)
    for row in eligible:
        parents = row['properties'].get('상위 항목', [])
        if len(parents) == 1:
            children[normalized_id(parents[0])].append(row)
    clients = {}

    def client_for(row):
        name = row['properties'].get('클라이언트') or '고객 미지정'
        return clients.setdefault(name, {'client': name, 'stage_counts': Counter(),
            'extra_tasks': 0, 'actions': [], 'issues': [], 'recorded_uploads': 0})

    def issue(client, row, text):
        client['issues'].append({'id': row['id'], 'title': row['properties'].get('작업명', ''), 'message': text})

    def action(client, row, label, due, unit='건', due_type='작업 기한'):
        try:
            due = day(due)
        except (ValueError, TypeError):
            issue(client, row, '기한 형식 확인 필요')
            due = None
        client['actions'].append({'id': row['id'], 'url': row['url'],
            'title': row['properties'].get('작업명', ''), 'action': label,
            'due': due.isoformat() if due else None, 'due_type': due_type, 'unit': unit,
            'days_overdue': max(0, (today - due).days) if due else 0})
        if not due:
            issue(client, row, '기한 미지정')

    consumed = set()
    for parent in eligible:
        p = parent['properties']
        pid = normalized_id(parent['id'])
        if p.get('상위 항목') or not re.fullmatch(r'릴스\s*\d*_마감', p.get('작업명', '')):
            continue
        client = client_for(parent)
        number = re.search(r'\d+', p['작업명'])
        invalid_number = number is None or int(number[0]) < 1
        if invalid_number:
            issue(client, parent, '릴스 번호 미지정·형식 확인 필요')
        group = children.get(pid, [])
        consumed.add(pid)
        consumed.update(normalized_id(r['id']) for r in group)
        # Never merge a different client's child into this reel.
        bad_links = any(r['properties'].get('클라이언트') != p.get('클라이언트') for r in group)
        linked = {normalized_id(x) for x in p.get('하위 항목', [])}
        if bad_links or linked != {normalized_id(r['id']) for r in group}:
            issue(client, parent, '상하위 관계·고객 연결 확인 필요')
            client['stage_counts']['미확인'] += 1
            action(client, parent, '제작 관계 확인', p.get('마감일'), '편', '게시 목표')
            continue
        if p.get('작업 상태') == '완료':
            if any(r['properties'].get('작업 상태') != '완료' for r in group):
                issue(client, parent, '상위 완료·하위 미완료 상태 불일치')
            continue
        if invalid_number:
            client['stage_counts']['미확인'] += 1
            action(client, parent, '릴스 번호 확인', p.get('마감일'), '편', '게시 목표')
            continue
        mapped = {stage(r['properties'].get('작업명', '')): r for r in group}
        if len(group) != 4 or set(mapped) != set(STAGES):
            issue(client, parent, '네 제작 단계 누락·중복')
            client['stage_counts']['미확인'] += 1
            action(client, parent, '제작 단계 등록·확인', p.get('마감일'), '편', '게시 목표')
            continue
        unknown = any(r['properties'].get('작업 상태') not in KNOWN_STATES for r in group)
        try:
            posted = day(p.get('실제 게시일'))
        except (ValueError, TypeError):
            posted = None
            issue(client, parent, '실제 게시일 형식 확인 필요')
        upload_done = mapped['업로드']['properties'].get('작업 상태') == '완료'
        if upload_done and posted and posted <= today:
            client['recorded_uploads'] += 1
            continue
        if upload_done:
            client['stage_counts']['미확인'] += 1
            issue(client, parent, '업로드 완료의 게시일 기록 확인 필요')
            action(client, parent, '게시일 기록 확인', p.get('마감일'), '편', '게시 목표')
            continue
        if unknown:
            client['stage_counts']['미확인'] += 1
            issue(client, parent, '제작 상태 미확인')
            action(client, parent, '제작 상태 확인', p.get('마감일'), '편', '게시 목표')
            continue
        current = next(s for s in STAGES if mapped[s]['properties'].get('작업 상태') != '완료')
        task = mapped[current]
        label = '편집' if current == '편집디렉팅' else current
        if task['properties'].get('작업 상태') == '검토 요청':
            label += ' 검토'
        client['stage_counts'][STAGE_LABELS[current]] += 1
        own_due = current in ('원고작성', '촬영')
        due = task['properties'].get('마감일') if own_due else p.get('마감일')
        due_type = '작업 기한' if own_due else '게시 목표'
        if own_due and not due:
            issue(client, parent, label + ' 기한 미지정')
            due, due_type = p.get('마감일'), '게시 목표'
        elif own_due and p.get('마감일'):
            try:
                if day(due) > day(p['마감일']):
                    issue(client, parent, '제작 기한이 게시 목표보다 늦음')
                    due, due_type = p['마감일'], '게시 목표'
            except (ValueError, TypeError):
                issue(client, parent, '제작·게시 기한 형식 확인 필요')
        action(client, parent, label, due, '편', due_type)

    for row in eligible:
        if normalized_id(row['id']) in consumed:
            continue
        p = row['properties']
        if p.get('작업 상태') == '완료':
            continue
        client = client_for(row)
        client['extra_tasks'] += 1
        parents = p.get('상위 항목', [])
        if parents:
            issue(client, row, '릴스 부모·제작 연결 확인 필요')
        if p.get('작업 상태') not in KNOWN_STATES:
            issue(client, row, '작업 상태 미확인')
        label = p.get('작업명') or '업무명 확인'
        if p.get('작업 상태') == '검토 요청':
            label += ' 검토'
        due = p.get('마감일')
        if parents and stage(p.get('작업명', '')) in ('편집디렉팅', '업로드'):
            # No independent editing/upload deadline when the parent is missing.
            due = None
        action(client, row, label, due)

    result = []
    for client in clients.values():
        actions = sorted(client['actions'], key=lambda a: (a['due'] is None, a['due'] or '', a['action'], a['id']))
        client['actions'] = actions
        client['priority'] = actions[0] if actions else None
        client['overdue'] = [a for a in actions if a['days_overdue']]
        client['upcoming'] = [a for a in actions if a['due'] and today.isoformat() <= a['due'] <= (today + timedelta(days=6)).isoformat()]
        client['undated'] = sum(a['due'] is None for a in actions)
        client['stage_counts'] = dict(client['stage_counts'])
        if actions or client['issues']:
            result.append(client)
    result.sort(key=lambda c: (c['priority'] is None, c['priority']['due'] is None if c['priority'] else True,
                               c['priority']['due'] or '' if c['priority'] else '', c['client']))
    return {'clients': result, 'covered_rows': len(eligible), 'reference_rows': reference_rows, 'window_start': today.isoformat(),
            'window_end': (today + timedelta(days=6)).isoformat()}


def render_overview(value):
    if not value['clients']:
        return ''
    lines = ['기존·추가 업무 | 월 계약과 미연결',
             f"지연 {sum(len(c['overdue']) for c in value['clients'])}건 · 7일 일정 {sum(len(c['upcoming']) for c in value['clients'])}건 · 기한 미지정 {sum(c['undated'] for c in value['clients'])}건",
             '월 목표는 계약 등록 후 표시합니다.']
    for c in value['clients']:
        counts = ' · '.join(f"{s} {c['stage_counts'][s]}편"
                            for s in (*STAGE_LABELS.values(), '미확인') if c['stage_counts'].get(s))
        lines += ['', f"*{c['client']}*", counts or f"개별 업무 {c['extra_tasks']}건"]
        if counts and c['extra_tasks']:
            lines.append(f"개별 업무 {c['extra_tasks']}건")
        p = c['priority']
        if p:
            batch = [a for a in c['actions'] if (a['action'], a['due'], a['unit'], a['due_type']) == (p['action'], p['due'], p['unit'], p['due_type'])]
            timing = p['due'] or '기한 미지정'
            if p['days_overdue']:
                timing += f" · {p['days_overdue']}일 지연"
            if p['due_type'] == '게시 목표':
                timing += ' (게시 목표 기준)'
            identity = ''
            if p['unit'] == '편':
                numbered = [a['title'] for a in batch if re.search(r'\d+', a['title']) and int(re.search(r'\d+', a['title'])[0]) > 0]
                identity = ' · ' + reel_numbers(numbered) if numbered else ' · 번호 미지정'
            lines.append(f"→ 먼저: {p['action']} {len(batch)}{p['unit']}{identity} | {timing}")
            lines.append('상세: <' + p['url'] + '>')
        if c['overdue'] or c['undated']:
            lines.append(f"지연 {len(c['overdue'])}건 · 기한 미지정 {c['undated']}건")
        if c['upcoming']:
            groups = Counter((a['due'], a['action'], a['unit']) for a in c['upcoming'])
            lines.append('7일: ' + ' | '.join(f'{d[5:]} {label} {n}{unit}' for (d, label, unit), n in sorted(groups.items())))
        if c['issues']:
            reasons = list(dict.fromkeys(i['message'] for i in c['issues']))
            lines.append('확인: ' + ' / '.join(reasons[:2]) + f" ({len(c['issues'])}건)")
    return '\n'.join(lines)
