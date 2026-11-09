import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

import test_pipeline as fixture
from pipeline import Pipeline, load, save
from knowledge import validate_analysis, validate_topics, validate_grounding
from research import corpus_coverage
from corpus_archive import archive_corpus, original_blocks, signature
from search_two_stage import content_manifest
from delivery import plan_delivery, verify_delivery, expected_body


def originals():
    return {c: {'url': 'https://www.instagram.com/reel/' + c + '/', 'caption': '원문 행동 ' + c + '\n#키워드🧺', 'transcript': '말하는 원문 ' + c,
                'caption_state': 'full_description', 'status': 'speech_extracted', 'source': 'fixture'} for c in ('a', 'b')}


def analysis():
    return {'references': [{'code': c, 'relevant': True, 'kind': 'knowhow', 'caption_summary': '본문 요약',
                            'transcript_summary': '음성 요약', 'facts': [{'id': c + ':1', 'claim': '행동',
                            'action': '행동', 'evidence': [{'field': 'caption', 'quote': '원문 행동 ' + c}]}]} for c in ('a', 'b')]}


def selection():
    return {'topic': '실행 가능한 정보 조합', 'reason': '둘을 연결해서 도움', 'requires_topic_change': False,
            'subtopics': [{'title': t, 'viewer_question': '질문', 'viewer_benefit': '도움', 'fact_ids': ['a:1', 'b:1'],
                          'scores': {k: 5 - i for k in ('utility', 'actionability', 'evidence', 'distinctiveness', 'client_fit')},
                          'risks': '촬영 미확인', 'selected': i == 0} for i, t in enumerate(('실행 가능한 정보 조합', '제품 선택', '원인 점검'))],
            'synthesis': {'fact_ids': ['a:1', 'b:1'], 'logic': '행동 순서로 연결', 'added_value': '판단 도움'},
            'references': [{'code': c, 'label': c, 'reason': '정보', 'caption_summary': '요약', 'transcript_summary': '요약'} for c in ('a', 'b')]}


class KnowledgeTests(unittest.TestCase):
    def test_ninth_candidate_is_not_silently_dropped(self):
        rows = [{'code': str(i), 'url': 'https://www.instagram.com/reel/' + str(i) + '/'} for i in range(9)]
        self.assertEqual(len(content_manifest({'status': 'complete', 'ranked': rows})), 9)
        with self.assertRaises(ValueError): content_manifest({'status': 'complete', 'ranked': rows + rows[:1]})
        with self.assertRaises(ValueError): content_manifest({'status': 'stopped', 'ranked': rows})

    def test_partial_caption_or_failed_speech_blocks_full_coverage(self):
        rows = [{'code': 'a'}, {'code': 'b'}]; corpus = originals()
        self.assertTrue(corpus_coverage(rows, corpus)['complete'])
        for field, value in [('caption_state', 'og_excerpt'), ('status', 'speech_failed')]:
            broken = copy.deepcopy(corpus); broken['b'][field] = value
            self.assertFalse(corpus_coverage(rows, broken)['complete'])
        self.assertFalse(corpus_coverage(rows, {'a': corpus['a']})['complete'])
        linked = [{'code': c, 'url': corpus[c]['url']} for c in corpus]
        corpus['a']['url'] = corpus['b']['url']
        self.assertFalse(corpus_coverage(linked, corpus)['complete'])

    def test_fabricated_quotes_missing_analysis_and_uncertain_audio_rejected(self):
        corpus = originals(); value = analysis()
        validate_analysis(value, corpus, ['a', 'b'])
        broken = copy.deepcopy(value); broken['references'][0]['facts'][0]['evidence'][0]['quote'] = '없는 정보'
        with self.assertRaisesRegex(ValueError, '없는 정보 근거'): validate_analysis(broken, corpus, ['a', 'b'])
        with self.assertRaises(ValueError): validate_analysis({'references': value['references'][:1]}, corpus, ['a', 'b'])
        broken = copy.deepcopy(value); broken['references'][0]['facts'][0]['evidence'] = [{'field': 'transcript', 'quote': '말하는 원문 a'}]
        corpus['a']['speech_quality'] = {'warnings': ['low_confidence_segments']}
        with self.assertRaisesRegex(ValueError, '독립 캡션'): validate_analysis(broken, corpus, ['a', 'b'])

    def test_subtopics_need_real_multiple_sources_and_consistent_winner(self):
        validate_topics(selection(), analysis())
        phrased = selection(); phrased['topic'] = '같은 주제를 설명한 긴 표제'
        validate_topics(phrased, analysis())
        self.assertEqual(phrased['topic'], '실행 가능한 정보 조합')
        self.assertEqual(phrased['proposed_heading'], '같은 주제를 설명한 긴 표제')
        for mutate in (lambda s: s['synthesis'].update(fact_ids=['a:1']),
                       lambda s: s['subtopics'][0]['scores'].update(utility=0),
                       lambda s: s['subtopics'][0].update(fact_ids=['fake:1'])):
            s = selection(); mutate(s)
            with self.assertRaises(ValueError): validate_topics(s, analysis())

    def test_final_information_mapping_must_match_actual_sentence_and_sources(self):
        d = {'script': {'본문': '실제로 해보세요'}, 'grounding': [{'section': '본문', 'text': '실제로 해보세요', 'fact_ids': ['a:1', 'b:1']}]}
        validate_grounding(d, analysis(), selection())
        d['grounding'][0]['text'] = '초안에만 있던 문장'
        with self.assertRaises(ValueError): validate_grounding(d, analysis(), selection())

    def test_cached_content_review_cannot_approve_an_edited_draft_or_sources(self):
        with tempfile.TemporaryDirectory() as temp:
            d = Path(temp); a = analysis(); s = selection()
            draft = {'script': {'본문': '정보를 연결해 실행하세요'}, 'grounding': [{'section': '본문', 'text': '정보를 연결해 실행하세요', 'fact_ids': ['a:1', 'b:1']}]}
            save(d / 'content-analysis.json', a); save(d / 'selection.json', s); save(d / 'extractions.json', originals())
            save(d / 'draft-review-1.json', {'passed': True, 'checks': [{'passed': True, 'reason': '근거', 'criterion': str(i)} for i in range(8)], 'issues': []})
            pipe = Pipeline({}, None, None)
            pipe.review_draft(d, draft)
            pipe.review_draft(d, draft)
            changed = copy.deepcopy(draft); changed['script']['본문'] += ' 추가 주장'
            with self.assertRaisesRegex(ValueError, '검수 후 작성본'): pipe.review_draft(d, changed)
            a['references'][0]['facts'][0]['action'] = '다른 행동'; save(d / 'content-analysis.json', a)
            with self.assertRaisesRegex(ValueError, '검수 후 작성본'): pipe.review_draft(d, draft)

    def test_native_archive_preserves_long_originals_with_newlines_and_emojis(self):
        value = originals()['a']; value['caption'] *= 1000
        blocks = original_blocks({'url': 'url', 'views': 1, 'published_at': 'date'}, value)
        end = next(i for i,b in enumerate(blocks) if b['type'] == 'heading_3' and 'ASR' in b['heading_3']['rich_text'][0]['text']['content'])
        recovered = ''.join(t for k,t in signature(blocks[2:end]))
        self.assertEqual(recovered, value['caption'])
        value['caption'] = '원문\u2028줄바꿈'
        blocks = original_blocks({'url': 'url', 'views': 1, 'published_at': 'date'}, value)
        raw_json = signature(blocks)[-1][1]
        self.assertNotIn('\u2028', raw_json)
        self.assertEqual(json.loads(raw_json)['caption'], value['caption'])

    def test_archive_readback_dedup_and_edited_original_conflict(self):
        class Native:
            def __init__(self): self.rows = {'task': []}; self.writes = 0
            def children(self, pid): return copy.deepcopy(self.rows[pid])
            def request(self, method, path, body):
                self.writes += 1
                self.rows['task'].append({'id': 'archive', 'type': 'child_page', 'child_page': {'title': body['properties']['title']['title'][0]['text']['content']}})
                self.rows['archive'] = []
                return {'id': 'archive'}
            def append_blocks(self, pid, blocks):
                self.writes += 1
                for b in copy.deepcopy(blocks):
                    b['id'] = 'toggle' + str(len(self.rows[pid]))
                    self.rows[b['id']] = b['toggle'].pop('children')
                    self.rows[pid].append(b)
        n = Native(); corpus = originals()
        rows = [dict(code=c, url='https://www.instagram.com/reel/' + c + '/', views=1, published_at='2026-10-05') for c in corpus]
        with tempfile.TemporaryDirectory() as temp:
            d = Path(temp)
            first = archive_corpus(n, 'task', 'run', {'ranked': rows}, corpus, {}, d, load, save)
            writes = n.writes
            second = archive_corpus(n, 'task', 'run', {'ranked': rows}, corpus, {}, d, load, save)
            self.assertEqual(first, second); self.assertEqual(writes, n.writes)
            n.rows['toggle0'][2]['paragraph']['rich_text'][0]['text']['content'] = '사용자 변경'
            with self.assertRaisesRegex(ValueError, '재조회 불일치'):
                archive_corpus(n, 'task', 'run', {'ranked': rows}, corpus, {}, d, load, save)

    def test_native_archive_crlf_display_and_exact_json_backup(self):
        value = originals()['a']; value['caption'] = '첫줄\r\n\r\n다음줄\r끝'
        blocks = original_blocks({'url': 'url', 'views': 1, 'published_at': 'date'}, value)
        self.assertEqual(signature(blocks)[2], ('paragraph', '첫줄\n\n다음줄\n끝'))
        self.assertEqual(blocks[-1]['type'], 'code')
        self.assertEqual(json.loads(signature(blocks)[-1][1])['caption'], value['caption'])

    def test_native_archive_zero_width_space_backup_keeps_emoji_joiners(self):
        value = originals()['a']; value['caption'] = '\u200b비염약 👩\u200d⚕️\n\u200b졸림'
        blocks = original_blocks({'url': 'url', 'views': 1, 'published_at': 'date'}, value)
        self.assertEqual(signature(blocks)[2], ('paragraph', '비염약 👩\u200d⚕️\n졸림'))
        self.assertEqual(blocks[-1]['type'], 'code')
        raw = signature(blocks)[-1][1]
        self.assertNotIn('\u200b', raw)
        self.assertEqual(json.loads(raw)['caption'], value['caption'])

    def test_versioned_delivery_saves_and_checks_screen_captions(self):
        f = fixture.PipelineTests(); f.setUp()
        try:
            p = f.current; p['body'] = p['body'].replace('<td>본문</td><td></td>', '<td>본문</td><td>보존 원고</td>')
            d = f.draft(p); d['screen_captions'] = [{'scene': '시연', 'text': '원문 정보 시연'}]
            payload = plan_delivery(p, p, d, f.rid)
            after = copy.deepcopy(p); after['body'] = expected_body(p, payload)
            self.assertTrue(verify_delivery(p, after, d, payload)['verified'])
            after['body'] = after['body'].replace('\n### 인스타 본문', '\n\n### 인스타 본문')
            self.assertTrue(verify_delivery(p, after, d, payload)['verified'])
            after['body'] = after['body'].replace('원문 정보 시연', '누락')
            self.assertFalse(verify_delivery(p, after, d, payload)['verified'])
        finally: f.tearDown()

    def test_content_first_entire_flow_and_review_failure_stops_before_script_save(self):
        for passed in (True, False):
            f = fixture.PipelineTests(); f.setUp()
            try:
                f.seed(); col = load(f.d / 'collection.json')
                base = col['ranked'][0]
                col['ranked'] = [dict(base, code=c, url='https://www.instagram.com/reel/' + c + '/') for c in ('a', 'b')]
                save(f.d / 'collection.json', col)
                save(f.d / 'selection.json', selection())
                save(f.d / 'content-analysis-1.json', analysis())
                draft = f.draft(); draft['grounding'] = [{'section': '본문', 'text': draft['script']['본문'], 'fact_ids': ['a:1', 'b:1']}]
                save(f.d / 'draft.json', draft)
                review = {'passed': passed, 'checks': [{'criterion': str(i), 'passed': passed, 'reason': '모의 근거'} for i in range(8)], 'issues': [] if passed else ['문제']}
                save(f.d / 'draft-review-1.json', review)
                if not passed:
                    save(f.d / 'draft-revised.json', draft); save(f.d / 'draft-review-2.json', review)
                def archive(*args):
                    save(f.d / 'corpus-archive-receipt.json', {'verified': True, 'page_id': 'archive', 'url': 'https://example.com'})
                n = fixture.FakeNotion(f.current)
                with patch('pipeline.extract_corpus', return_value=originals()), patch('pipeline.archive_corpus', side_effect=archive):
                    r = Pipeline(dict(f.config, content_first=True), f.jobs, n).process(f.rid, f.d)
                self.assertEqual(r['state'], 'complete' if passed else 'waiting', r)
                self.assertEqual(n.page['properties']['작업 상태'], '검토 요청' if passed else '진행 중')
                if not passed: self.assertFalse((f.d / 'delivery-payload.json').exists())
            finally: f.tearDown()


if __name__ == '__main__': unittest.main()
