"""Check native table text after Markdown import; repair only our own fresh write."""
from graph_archive import rich, block_text
from reference_text import display_original, speech_sections


def cell_rich(text):
    # Notion limits each text.content to 2000 characters. 1000 code points
    # also stay within that limit when supplementary characters use UTF-16.
    parts = [text[i:i + 1000] for i in range(0, len(text), 1000)] or ['']
    if len(parts) > 100:
        raise ValueError('원문 셀 rich_text 항목 상한 초과')
    return [entry for part in parts for entry in rich(part)]


def ensure_reference_originals(notion, page_id, selection, extractions, repair=False):
    refs=selection['references']
    if not 1 <= len(refs) <= 3:raise ValueError('대표 원문 검증 범위 초과')
    roots=notion.children(page_id);checked=0;repaired=0
    for ref in refs:
        title='레퍼런스분석('+ref['label']+')'
        matches=[b for b in roots if b['type'].startswith('heading_') and block_text(b)==title]
        if len(matches)!=1:raise ValueError('대표 원문 토글 중복/누락')
        tables=[];pending=[matches[0]['id']];visits=0
        while pending:
            visits+=1
            if visits>24:raise ValueError('원문 표 탐색 범위 초과')
            for b in notion.children(pending.pop()):
                if b['type']=='table':tables.append(notion.children(b['id']))
                elif b['type'] in ('column_list','column'):pending.append(b['id'])
        def cells(row):
            return [''.join(v.get('text',{}).get('content',v.get('plain_text','')) for v in cell)
                    for cell in row['table_row']['cells']]
        left=[rows for rows in tables if any(cells(r)[0]=='릴스 본문(원문)' for r in rows)]
        right=[rows for rows in tables if {'대제목','후킹','본문','CTA'} <= {cells(r)[0] for r in rows}]
        if len(left)!=1 or len(right)!=1:raise ValueError('원문 좌우 표 식별 실패')
        value=extractions[ref['code']]
        if not any(cells(r)==['링크',value['url']] for r in left[0]):raise ValueError('원문 URL 귀속 불일치')
        targets=[(left[0],{'릴스 본문(원문)':display_original(value['caption'])}),
                 (right[0],{k:display_original(v) for k,v in speech_sections(dict(value,**(
                     {'speech_sections':ref['speech_sections']} if 'speech_sections' in ref else {}))).items()})]
        for rows,expected in targets:
            for label,text in expected.items():
                candidates=[r for r in rows if cells(r)[0]==label]
                if len(candidates)!=1:raise ValueError('원문 셀 중복/누락')
                row=candidates[0];parts=cells(row)
                if len(parts)!=2:raise ValueError('원문 표 열 수 변경')
                if parts[1]!=text:
                    if not repair:raise ValueError('원문 셀 문자 불일치: '+ref['code']+'/'+label)
                    notion.request('PATCH','blocks/'+row['id'],{'table_row':{'cells':[rich(label),cell_rich(text)]}})
                    if cells(notion.request('GET','blocks/'+row['id']))!=[label,text]:
                        raise ValueError('원문 셀 복원 재조회 실패')
                    repaired+=1
                checked+=1
    return {'verified':True,'checked_cells':checked,'repaired_cells':repaired,
            'note':'신규 저장 직후에만 문자 복원. 재사용/사용자 편집은 자동 덮어쓰기하지 않음.'}
