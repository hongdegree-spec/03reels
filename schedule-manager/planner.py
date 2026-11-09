"""Local schedule preview. No API calls, state changes, or file writes."""
from datetime import date, timedelta


MAX_GAPS = {3: 15, 4: 16}
FIELDS = {
    'client', 'count', 'start', 'end', 'writing', 'filming',
    'first_upload', 'first_number',
}
DATE_LABELS = {
    'start': '계약 시작일', 'end': '계약 마감일',
    'writing': '원고작성일', 'filming': '촬영일',
    'first_upload': '첫 업로드 가능일',
}


def parse_date(value, label):
    if not isinstance(value, str):
        raise ValueError(f'{label}은 YYYY-MM-DD 형식으로 입력해주세요.')
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise ValueError(f'{label}은 유효한 YYYY-MM-DD 날짜여야 합니다.') from None
    if parsed.isoformat() != value:
        raise ValueError(f'{label}은 YYYY-MM-DD 형식으로 입력해주세요.')
    return parsed


def build_plan(request):
    if not isinstance(request, dict):
        raise ValueError('입력은 JSON 객체여야 합니다.')
    missing = FIELDS - request.keys()
    unknown = request.keys() - FIELDS
    if missing:
        raise ValueError('필수 입력 누락: ' + ', '.join(sorted(missing)))
    if unknown:
        raise ValueError('지원하지 않는 입력: ' + ', '.join(sorted(unknown)))
    client = request['client']
    if not isinstance(client, str) or not client.strip():
        raise ValueError('클라이언트명을 입력해주세요.')
    count = request['count']
    if type(count) is not int or count not in MAX_GAPS:
        raise ValueError('현재는 간격 규칙이 확정된 월 3편·4편만 지원합니다.')
    first_number = request['first_number']
    if type(first_number) is not int or first_number < 1:
        raise ValueError('첫 릴스 번호는 1 이상의 정수로 직접 지정해주세요.')
    dates = {key: parse_date(request[key], label) for key, label in DATE_LABELS.items()}
    start, end = dates['start'], dates['end']
    if start > end:
        raise ValueError('계약 마감일은 계약 시작일보다 빠를 수 없습니다.')
    for key in ('writing', 'filming', 'first_upload'):
        if not start <= dates[key] <= end:
            raise ValueError(f'{DATE_LABELS[key]}이 계약기간 밖에 있습니다.')
    if not dates['writing'] <= dates['filming'] <= dates['first_upload']:
        raise ValueError('원고작성일 ≤ 촬영일 ≤ 첫 업로드 가능일 순서여야 합니다.')

    # The contract end is a deadline, not a mandatory final posting date.
    # If spreading all the way to it exceeds the gap cap, finish earlier.
    first = dates['first_upload']
    span = min((end - first).days, MAX_GAPS[count] * (count - 1))
    uploads = [first + timedelta(days=span * i // (count - 1)) for i in range(count)]
    warnings = []
    if len(set(uploads)) < count:
        warnings.append('남은 게시 가능일이 편수보다 적어 같은 날짜에 여러 편이 배정됐습니다.')
    reels = []
    for index, upload in enumerate(uploads):
        number = first_number + index
        reels.append({
            'number': number,
            'title': f'릴스{number:02d}_마감',
            'deadline': upload.isoformat(),
            'status': '대기',
            'tasks': [
                {'title': '원고작성', 'deadline': dates['writing'].isoformat(), 'status': '대기'},
                {'title': '촬영', 'deadline': dates['filming'].isoformat(), 'status': '대기'},
                {'title': '편집디렉팅', 'deadline': None, 'status': '대기'},
                {'title': '업로드', 'deadline': None, 'status': '대기'},
            ],
        })
    return {
        'mode': 'preview', 'client': client.strip(), 'count': count,
        'start': start.isoformat(), 'end': end.isoformat(),
        'max_gap_days': MAX_GAPS[count], 'warnings': warnings, 'reels': reels,
    }


def format_plan(plan):
    lines = [
        f"[로컬 미리보기] {plan['client']} | {plan['start']}~{plan['end']}",
        f"월 {plan['count']}편 | 업로드 간격 최대 {plan['max_gap_days']}일",
        '릴스 | 원고작성일 | 촬영일 | 상위 마감일(업로드)',
    ]
    for reel in plan['reels']:
        tasks = {task['title']: task for task in reel['tasks']}
        lines.append(f"{reel['title']} | {tasks['원고작성']['deadline']} | "
                     f"{tasks['촬영']['deadline']} | {reel['deadline']}")
    lines.append('편집·업로드 하위 작업: 마감일 없음 / 모든 작업: 대기')
    lines.extend('확인: ' + warning for warning in plan['warnings'])
    return '\n'.join(lines)
