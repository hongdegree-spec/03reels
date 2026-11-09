"""Count parent reels and render delays and seven calendar days without AI."""
from datetime import timedelta
import re

from planner import MAX_GAPS, parse_date
from state import digest


STAGES = ('원고작성', '촬영', '편집디렉팅', '업로드')
STAGE_LABELS = {'원고작성': '원고', '촬영': '촬영', '편집디렉팅': '편집', '업로드': '업로드 대기'}
KNOWN_STATES = {'대기', '진행 중', '진행중', '검토 요청', '수정 요청', '수정 중', '완료'}


def production_period(properties):
    """Legacy contract dates remain the monthly production window, with optional full contract bounds."""
    start = parse_date(properties.get('계약 시작일'), '이번 제작기간 시작일')
    end = parse_date(properties.get('계약 마감일'), '이번 제작기간 마감일')
    if start > end:
        raise ValueError('이번 제작기간 마감일이 시작일보다 빠릅니다.')
    whole_start, whole_end = properties.get('전체 계약 시작일'), properties.get('전체 계약 마감일')
    if whole_start or whole_end:
        whole_start = parse_date(whole_start, '전체 계약 시작일')
        whole_end = parse_date(whole_end, '전체 계약 마감일')
        if not whole_start <= start <= end <= whole_end:
            raise ValueError('이번 제작기간이 전체 계약기간 밖에 있습니다.')
    return start, end


def reel_numbers(titles):
    numbers = sorted({int(re.search(r'\d+', title)[0]) for title in titles})
    if len(numbers) > 1 and numbers == list(range(numbers[0], numbers[-1] + 1)):
        return f"#{numbers[0]:02d}–{numbers[-1]:02d}"
    return ', '.join(f'#{number:02d}' for number in numbers)


def priority_action(candidates, today):
    if not candidates:
        return None
    # Resolve actual overdue work first; editing is ordered against the parent's upload target.
    chosen = min(candidates, key=lambda c: (c['due'] is None, c['due'] or '9999-12-31',
                                           STAGES.index(c['stage']), c['title']))
    batch = [c for c in candidates if (c['stage'], c['due'], c['due_type'], c['previous_period'], c['action']) ==
             (chosen['stage'], chosen['due'], chosen['due_type'], chosen['previous_period'], chosen['action'])]
    titles = [c['title'] for c in batch]
    text = f"{chosen['action']} {len(titles)}편 · {reel_numbers(titles)}"
    if chosen['previous_period']:
        text = '이전 기간 ' + text
    if chosen['due_type'] == '게시 목표':
        text += ' (게시 목표 기준)'
    days = (today - parse_date(chosen['due'], '우선 기한')).days if chosen['due'] else None
    return {**chosen, 'titles': titles, 'text': text, 'days_overdue': max(0, days or 0)}


def period_id(client_id, start, end):
    return digest([client_id.replace('-', '').lower(), start, end])


def summarize(customer, rows, today):
    cp = customer['properties']
    name = cp['클라이언트명']
    start, end = production_period(cp)
    if start > end or type(cp['월 진행 수량']) is not int or cp['월 진행 수량'] < 1:
        raise ValueError('고객 계약기간 또는 수량 오류입니다.')
    current_period = period_id(customer['id'], start.isoformat(), end.isoformat())
    by_id = {r['id']: r for r in rows}
    if len(by_id) != len(rows):
        raise ValueError('같은 업무가 중복 조회됐습니다.')
    keys, groups, children, issues = set(), [], {}, []
    for row in rows:
        p = row['properties']
        links = [v.replace('-', '') for v in p.get('클라이언트 연결', [])]
        if links != [customer['id'].replace('-', '')]:
            raise ValueError('업무에 다른 고객 또는 여러 고객이 연결됐습니다.')
        if not p.get('계약기간 ID') or not p.get('일정 생성 키'):
            issues.append(f"{p.get('작업명', row['id'])}: 계약기간/생성 키 미확인")
            continue
        if p['일정 생성 키'] in keys:
            raise ValueError('동일 생성 키의 업무가 중복됐습니다.')
        keys.add(p['일정 생성 키'])
        parents = p.get('상위 항목', [])
        if len(parents) > 1:
            raise ValueError('하위 작업에 부모가 여러 개입니다.')
        if parents:
            parent_id = parents[0]
            parent = next((r for rid, r in by_id.items() if rid.replace('-', '') == parent_id.replace('-', '')), None)
            if not parent or parent['properties'].get('계약기간 ID') != p['계약기간 ID']:
                raise ValueError('하위 작업의 부모 또는 계약기간 연결 오류입니다.')
            children.setdefault(parent['id'], []).append(row)
        else:
            if not re.fullmatch(r'릴스\d+_마감', p.get('작업명', '')):
                raise ValueError('릴스 상위 항목 이름 오류입니다.')
            groups.append(row)

    current = [r for r in groups if r['properties']['계약기간 ID'] == current_period]
    targets = {r['properties'].get('기간 목표 수량') for r in current}
    if len(targets) > 1 or (targets and (type(next(iter(targets))) is not int or next(iter(targets)) < 1)):
        raise ValueError('계약기간 목표 스냅샷이 불일치합니다.')
    target = next(iter(targets)) if targets else cp['월 진행 수량']
    if target != cp['월 진행 수량']:
        issues.append('현재 설정 수량과 등록 당시 기간 목표가 다릅니다. 기존 작업은 보존했습니다.')
    if len(current) != target:
        issues.append(f'해당 기간 등록 {len(current)}편 / 목표 {target}편')
    if not start <= today <= end:
        issues.append('오늘은 등록된 계약기간 밖입니다.')
    delayed, upcoming, details, completed = [], {}, [], 0
    counts = {label: 0 for label in (*STAGE_LABELS.values(), '업로드 완료', '미확인')}
    finished = {stage: 0 for stage in STAGES}
    candidates = []
    actual_dates = []
    for parent in sorted(groups, key=lambda r: int(re.search(r'\d+', r['properties']['작업명'])[0])):
        p = parent['properties']
        title = p['작업명']
        stages = children.get(parent['id'], [])
        states = {r['properties']['작업명']: r for r in stages}
        if len(states) != len(stages) or set(states) != set(STAGES):
            issues.append(title + ': 네 제작 단계가 누락·중복됐습니다.')
            if parent in current:
                counts['미확인'] += 1
            continue
        linked = {x.replace('-', '') for x in p.get('하위 항목', [])}
        if linked != {r['id'].replace('-', '') for r in stages}:
            raise ValueError(title + ': 부모의 하위 관계 재조회 불일치입니다.')
        period_start = parse_date(p['계약 시작일'], '업무 계약 시작일')
        period_end = parse_date(p['계약 마감일'], '업무 계약 마감일')
        if p['계약기간 ID'] != period_id(customer['id'], period_start.isoformat(), period_end.isoformat()):
            raise ValueError(title + ': 업무 계약기간 ID 불일치입니다.')
        if period_start > period_end:
            raise ValueError(title + ': 업무 계약기간 순서 오류입니다.')
        if any(r['properties'].get('계약 시작일') != p['계약 시작일'] or
               r['properties'].get('계약 마감일') != p['계약 마감일'] for r in stages):
            raise ValueError(title + ': 하위 작업 계약기간 스냅샷 불일치입니다.')
        upload_state = states['업로드']['properties'].get('작업 상태')
        posted = p.get('실제 게시일')
        posted_date = parse_date(posted, '실제 게시일') if posted else None
        is_completed = upload_state == '완료' and posted_date is not None and posted_date <= today
        if upload_state == '완료' and not is_completed:
            issues.append(title + ': 업로드 완료 상태의 실제 게시일이 누락됐거나 미래입니다.')
        if is_completed:
            actual_dates.append(posted_date)
            if parent in current:
                completed += 1
                if not period_start <= posted_date <= period_end:
                    issues.append(title + ': 계약기간 밖에 게시됐습니다.')
        if parent in current:
            for stage in STAGES:
                if (is_completed if stage == '업로드' else states[stage]['properties'].get('작업 상태') == '완료'):
                    finished[stage] += 1
            details.append({'title': title, 'url': parent['url'],
                            'states': {k: states[k]['properties'].get('작업 상태') for k in STAGES}})
        unknown = any(states[stage]['properties'].get('작업 상태') not in KNOWN_STATES for stage in STAGES)
        first_open = next((stage for stage in STAGES if states[stage]['properties'].get('작업 상태') != '완료'), None)
        missing_evidence = upload_state == '완료' and not is_completed
        if unknown:
            issues.append(title + ': 제작 단계 상태 미확인')
        if parent in current:
            bucket = '업로드 완료' if is_completed else ('미확인' if unknown or missing_evidence else STAGE_LABELS[first_open])
            counts[bucket] += 1
        if not is_completed and (parent in current or period_start <= today):
            stage = '업로드' if missing_evidence else (first_open or '업로드')
            due = states[stage]['properties'].get('마감일') if stage in ('원고작성', '촬영') else p.get('마감일')
            action = '게시일 기록 확인' if missing_evidence else ('상태 확인' if unknown else
                ('편집' if stage == '편집디렉팅' else stage))
            if not unknown and not missing_evidence and states[stage]['properties'].get('작업 상태') == '검토 요청':
                action += ' 검토'
            candidates.append({'title': title, 'stage': stage, 'action': action, 'due': due,
                               'due_type': '게시 목표' if stage == '편집디렉팅' else '작업 기한',
                               'previous_period': parent not in current})
        for stage in ('원고작성', '촬영', '업로드'):
            task = states[stage]['properties']
            due = p.get('마감일') if stage == '업로드' else task.get('마감일')
            done = is_completed if stage == '업로드' else task.get('작업 상태') == '완료'
            if not due:
                issues.append(f'{title} {stage}: 날짜 미지정')
                continue
            due_date = parse_date(due, stage + ' 예정일')
            if not period_start <= due_date <= period_end:
                issues.append(f'{title} {stage}: 날짜가 계약기간 밖입니다.')
            if due_date < today and not done:
                delayed.append({'title': title, 'stage': stage, 'due': due,
                                'days': (today-due_date).days, 'status': task.get('작업 상태'),
                                'previous_period': parent not in current})
            if today <= due_date <= today + timedelta(days=6) and not done:
                upcoming.setdefault((due, stage), []).append(title)
        for stage in ('편집디렉팅', '업로드'):
            if states[stage]['properties'].get('마감일'):
                issues.append(f'{title} {stage}: 하위 작업에 불필요한 마감일이 있습니다.')
    if actual_dates and start <= today <= end and cp['월 진행 수량'] in MAX_GAPS:
        latest = max(actual_dates)
        if (today-latest).days > MAX_GAPS[cp['월 진행 수량']]:
            issues.append(f'최근 확인된 게시일 {latest}: 업로드 간격 상한 초과 (기간 경계 포함 점검)')
    priority = priority_action(candidates, today)
    health = ('확인 필요' if issues else '지연' if delayed else '월 목표 달성' if completed >= target
              else '진행 중')
    return {'client_id': customer['id'], 'client_url': customer.get('url'), 'client': name,
            'start': start.isoformat(), 'end': end.isoformat(),
            'target': target, 'registered': len(current), 'completed': completed,
            'remaining': max(0, target-completed), 'excess': max(0, completed-target),
            'parent_ids': [r['id'] for r in current], 'details': details,
            'delayed': delayed, 'upcoming': [{'date': day, 'stage': stage, 'titles': titles}
                                           for (day, stage), titles in sorted(upcoming.items())],
            'stage_counts': counts, 'stage_completed': finished, 'priority': priority, 'health': health,
            'delayed_reels': len({(d['title'], d['previous_period']) for d in delayed}), 'issues': issues}


def client_text(summary):
    counts = summary['stage_counts']
    parts = [f'{stage} {counts[stage]}' for stage in STAGE_LABELS.values()]
    if counts['미확인']:
        parts.append(f"미확인 {counts['미확인']}")
    return ' · '.join(parts)


def summary_values(summary, updated_at):
    priority = summary['priority']
    counts = summary['stage_counts']
    return {'해당 기간 목표': summary['target'], '완료 편수': summary['completed'],
            '이번 제작기간': f"{summary['start']}~{summary['end']}",
            '업로드 현황': f"{summary['completed']}/{summary['target']}편 · 남은 {summary['remaining']}",
            '원고 단계': counts['원고'], '촬영 단계': counts['촬영'], '편집 단계': counts['편집'],
            '업로드 대기': counts['업로드 대기'], '편집 완료': summary['stage_completed']['편집디렉팅'],
            '미확인 편수': counts['미확인'], '진행 요약': client_text(summary),
            '우선 할 일': priority['text'] if priority else ('월 목표 달성' if summary['health'] == '월 목표 달성' else '등록·상태 확인'),
            '우선 기한': priority['due'] if priority else None, '확인 상태': summary['health'],
            '지연 요약': delay_text(summary), '요약 갱신 시각': updated_at, '업무 연결': summary['parent_ids']}


def delay_text(summary):
    lines = [f"{d['title']} {d['stage']}: {d['days']}일 지연 ({d['due']})" for d in summary['delayed']]
    return '\n'.join(lines + summary['issues']) or '지연·미확인 없음'


def render_report(summaries, today, failures=None, test=False):
    lines = [f"[{'테스트 ' if test else ''}스케줄관리] {today} | 7일 일정: {today}~{today+timedelta(days=6)}"]
    if not summaries and not failures:
        lines.append('등록된 운영 클라이언트 없음')
    ordered = sorted(summaries, key=lambda s: (s['priority'] is None,
                     s['priority']['due'] or '9999-12-31' if s['priority'] else '9999-12-31', s['client']))
    for s in ordered:
        lines += ['', f"*{s['client']}* | 이번 기간 {s['start']}~{s['end']}",
                  f"업로드 *{s['completed']}/{s['target']}편* · 남은 {s['remaining']} · 편집 완료 {s['stage_completed']['편집디렉팅']}",
                  client_text(s)]
        p = s['priority']
        if p:
            timing = p['due'] or '기한 미지정'
            if p['days_overdue']: timing += f" · {p['days_overdue']}일 지연"
            lines.append(f"→ 먼저: {p['text']} | {timing}")
        else:
            lines.append('→ ' + ('이번 기간 목표 달성' if s['health'] == '월 목표 달성' else '작업 등록·상태 확인'))
        if s['delayed_reels']:
            previous = len({d['title'] for d in s['delayed'] if d['previous_period']})
            lines.append(f":warning: 지연 릴스 {s['delayed_reels']}편" + (f' (이전 기간 {previous}편 포함)' if previous else ''))
        if s['issues']:
            lines.append(':warning: 확인: ' + ' / '.join(s['issues'][:2]) + (f" 외 {len(s['issues'])-2}건" if len(s['issues']) > 2 else ''))
        if s['upcoming']:
            lines.append('7일: ' + ' | '.join(f"{r['date'][5:]} {('업로드' if r['stage'] == '업로드' else STAGE_LABELS[r['stage']])} {len(r['titles'])}편"
                                            for r in s['upcoming']))
        # One customer link replaces a repeated link for every reel.
        if s.get('client_url'):
            lines.append('상세: <' + s['client_url'] + '>')
    for failure in failures or []:
        lines += ['', failure['client'] + ': 조회·집계 확인 실패', failure['error']]
    return '\n'.join(lines)


def split_report(text, limit=2600):
    # Retain every character; long names/URLs may split across message parts.
    chunks = []
    while len(text) > limit:
        point = text.rfind('\n', 0, limit)
        point = point + 1 if point >= 0 else limit
        chunks.append(text[:point])
        text = text[point:]
    if text: chunks.append(text)
    return chunks
