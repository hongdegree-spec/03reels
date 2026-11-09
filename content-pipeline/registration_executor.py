"""Recoverable registration core. Host provides persistence and remote operations.

The host must hold a client-numbering lock from inventory query through execution.
This module never starts research or changes task status.
"""
import copy
import hashlib
import json


def execute_registration(plan, checkpoint, persist, find, create, verify):
    """Create missing stages, recovering lost responses by unique remote marker.

    find(key) returns all matching remote IDs after a complete query; errors must
    propagate. verify(id, payload) checks source, properties, marker and content.
    persist(snapshot) must commit durably before returning, before every write.
    A pending operation with no confirmed remote match is never blindly retried.
    """
    digest = hashlib.sha256(json.dumps(plan, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    if checkpoint and checkpoint.get('plan_sha256') != digest:
        raise ValueError('등록 중 입력 또는 번호 계획이 변경됐습니다.')
    state = copy.deepcopy(checkpoint) if checkpoint else {'plan_sha256': digest, 'items': {}, 'state': 'registering'}
    persist(copy.deepcopy(state))
    result = []
    for video in plan['videos']:
        parent_id = None
        children = []
        for position, original in enumerate([video['parent'], *video['children']]):
            key = video['registration_key'] + ':' + str(position)
            payload = copy.deepcopy(original)
            if position:
                payload['properties']['상위 항목']['relation'] = [{'id': parent_id}]
            # A marker per item distinguishes four stages and the parent even
            # when their creation responses were lost.
            payload['children'].append({'object': 'block', 'type': 'paragraph',
                'paragraph': {'rich_text': [{'type': 'text', 'text': {'content': '03reels 생성 항목: ' + key}}]}})
            operation = state['items'].get(key)
            matches = find(key)
            if not isinstance(matches, list) or len(matches) > 1:
                raise ValueError('등록 항목의 원격 중복 또는 불완전 조회입니다.')
            if operation and operation.get('id'):
                pid = operation['id']
                if matches != [pid]:
                    raise ValueError('기존 생성 항목이 삭제·이동·변경됐습니다.')
            elif matches:
                pid = matches[0]
            elif operation:
                raise RuntimeError('이전 생성 응답이 미확인입니다. 재생성하지 않고 확인 대기합니다.')
            else:
                state['items'][key] = {'state': 'pending'}
                persist(copy.deepcopy(state))
                pid = create(payload)
                if not isinstance(pid, str) or not pid:
                    raise RuntimeError('생성 응답에 페이지 ID가 없습니다. 확인이 필요합니다.')
                state['items'][key] = {'state': 'created', 'id': pid}
                persist(copy.deepcopy(state))
            if verify(pid, payload) is not True:
                raise ValueError('생성된 작업의 관계·초기 정보·원문을 확인하지 못했습니다.')
            state['items'][key] = {'state': 'verified', 'id': pid}
            persist(copy.deepcopy(state))
            if position:
                children.append(pid)
            else:
                parent_id = pid
        result.append({'parent_id': parent_id, 'script_id': children[0], 'children': children,
                       'collaboration': copy.deepcopy(plan['collaboration'])})
    state['state'] = 'registered'
    persist(copy.deepcopy(state))
    return {'state': 'registered', 'videos': result, 'checkpoint': state}
