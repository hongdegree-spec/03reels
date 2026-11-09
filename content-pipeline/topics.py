"""Validate blank-topic hypotheses against client sources and collected evidence."""
from jobs import fingerprint


def validate_materials(candidates, contexts):
    proposals = candidates.get('materials')
    queries = {r['query'].strip() for r in candidates['queries']}
    source_ids = {p['id'] for p in contexts}
    if not isinstance(proposals, list) or not 1 <= len(proposals) <= 4:
        raise ValueError('빈 소재는 최대 4개의 고객 근거가 있는 소재 후보가 필요합니다.')
    names = set()
    for p in proposals:
        if not isinstance(p, dict):
            raise ValueError('소재 후보는 JSON 객체여야 합니다.')
        if not isinstance(p.get('topic'), str) or not p['topic'].strip() or len(p['topic']) > 60 or p['topic'] in names:
            raise ValueError('소재 후보 이름이 잘못됐습니다.')
        names.add(p['topic'])
        if not p.get('client_fit') or not isinstance(p.get('queries'), list) or not p['queries'] or set(p['queries']) - queries:
            raise ValueError('소재 후보의 고객 적합성과 실제 검색어 연결이 필요합니다.')
        if not isinstance(p.get('context_ids'), list) or not p['context_ids'] or set(p['context_ids']) - source_ids:
            raise ValueError('소재 후보가 실제 고객 분야·기본 원고 근거와 연결되지 않았습니다.')
    return proposals


def topic_assignment(page, candidates, selection, collection, pool, contexts, run):
    if run['page_id'] != page['id'] or run['stage'] != 'collection':
        raise ValueError('해당 원고의 수집 검증 단계에서만 소재를 설정할 수 있습니다.')
    if (page['properties'].get('콘텐츠') or '').strip():
        raise ValueError('이미 입력한 소재를 자동 설정으로 변경할 수 없습니다.')
    materials = validate_materials(candidates, contexts)
    material = selection.get('material')
    proposal = next((p for p in materials if p['topic'] == material), None)
    if not proposal:
        raise ValueError('실제 검증한 소재 후보 중에서 선택해야 합니다.')
    passed = {s['query'] for s in collection['searches'] if s['verdict'] == 'passed'} & set(proposal['queries'])
    if not passed:
        raise ValueError('선택한 소재의 검색어가 인스타 표본 기준을 통과하지 못했습니다.')
    ranked = {r['code']: r for r in collection['ranked']}
    evidence = [r['code'] for r in selection['references'] if r['code'] in ranked
                and set(ranked[r['code']]['queries']) & passed and pool.get(r['code'], {}).get('caption')]
    if not evidence:
        raise ValueError('선택한 소재의 원본 내용 확인을 마친 대표 레퍼런스가 없습니다.')
    topic = selection.get('topic')
    if not isinstance(topic, str) or not topic.strip() or len(topic) > 60:
        raise ValueError('검증한 소재의 최종 콘텐츠 주제는 60자 이내여야 합니다.')
    return {'page_id': page['id'], 'client': page['properties']['클라이언트'], 'topic': topic, 'material': material,
            'previous_fingerprint': fingerprint(page), 'validated': True,
            'source_context_ids': proposal['context_ids'], 'client_fit': proposal['client_fit'],
            'passed_queries': sorted(passed), 'reference_codes': evidence, 'reason': selection['reason']}
