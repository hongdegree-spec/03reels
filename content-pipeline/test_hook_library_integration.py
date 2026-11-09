import copy
import json
import unittest
from unittest.mock import Mock, patch

from pipeline import Pipeline, save, load
from hook_library import context, read_collected
from knowledge import selection_prompt, review_prompt
from writing_guides import read_guides
from test_knowledge import originals, analysis, selection
import test_pipeline as fixture


class HookIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.PipelineTests()
        self.f.setUp()
        self.f.config.update(content_first=True, hook_library_path=self.f.d / 'hooks.json')

    def tearDown(self):
        self.f.tearDown()

    def setup_run(self):
        f = self.f
        f.seed()
        (f.d / 'draft.json').unlink()
        col = load(f.d / 'collection.json')
        base = col['ranked'][0]
        col['ranked'] = [dict(base, code=c, url='https://www.instagram.com/reel/' + c + '/',
                              observed_at='2026-10-28T10:00:00+09:00') for c in ('a', 'b')]
        save(f.d / 'collection.json', col)
        save(f.d / 'selection.json', selection())
        a = analysis()
        for row in a['references']:
            row['hook_analysis'] = {'field': 'transcript', 'quote': '말하는 원문 ' + row['code'],
                                    'pattern_id': 'problem', 'mechanism': '문제에 바로 진입', 'promise': '행동 기준 제공'}
        save(f.d / 'content-analysis-1.json', a)
        save(f.d / 'draft-review-1.json', {'passed': True,
             'checks': [{'criterion': str(i), 'passed': True, 'reason': '모의 근거'} for i in range(8)], 'issues': []})
        return col

    def run_generated(self, wrong_reference=False):
        f = self.f
        self.setup_run()
        calls = []
        def generate(prompt):
            calls.append(prompt)
            seed = json.loads(prompt.split('반환 JSON의 기본 형식:\n')[-1])
            seed['script'] = {k: '검증용 ' + k for k in fixture.FIELDS}
            seed['instagram_caption'] = '검증용 본문'
            seed['grounding'] = [{'section': '본문', 'text': seed['script']['본문'], 'fact_ids': ['a:1', 'b:1']}]
            seed['analysis']['selected_format'] = 'A/B 조건별 선택'
            seed['analysis']['reference_analysis'] = [{'code': 'a', 'flow': '선택지→비교→판정',
                                                      'application': '두 정보의 공통 기준을 비교'}]
            seed['analysis']['revision_reasons'] = ['핵심 이유를 구체적인 행동으로 정리']
            ctx = seed['analysis']['hook_context']
            self.assertEqual(ctx['priority'], 'current_topic')
            chosen = next(r['id'] for r in ctx['references'] if r['tier'] == 'cross_field_library') if wrong_reference else ctx['preferred_ids'][0]
            seed['analysis']['hook_selection'] = {
                'pattern_id': 'problem', 'reference_id': chosen,
                'reason': '같은 분야의 원문 장치 분석', 'adaptation': '질문 장치를 새 정보에 적용',
                'opening_text': seed['script']['후킹'], 'resolution': seed['script']['본문']}
            return seed
        def archive(*args):
            save(f.d / 'corpus-archive-receipt.json', {'verified': True, 'page_id': 'archive', 'url': 'https://example.com'})
        n = fixture.FakeNotion(f.current)
        pipe = Pipeline(f.config, f.jobs, n, Mock(generate=generate))
        def extract(items, output, *args):
            value = originals()
            save(output, value)
            return value
        with patch('pipeline.extract_corpus', side_effect=extract), patch('pipeline.archive_corpus', side_effect=archive):
            result = pipe.process(f.rid, f.d)
        return pipe, n, result, calls

    def test_fresh_generation_collects_references_selects_and_saves_without_extra_ai_call(self):
        pipe, n, result, calls = self.run_generated()
        self.assertEqual(result['state'], 'complete', result)
        self.assertEqual(len(calls), 1)  # Existing analysis/review fixtures reused; only writing call.
        self.assertIn('# 큰 콘텐츠 구조 선택 가이드', calls[0])
        self.assertIn('# 본문의 작은 문장 작성 가이드', calls[0])
        self.assertIn('콘텐츠 구조 선정 단계의 추가 고려사항', calls[0])
        self.assertIn('후킹 작성 단계의 추가 고려사항', calls[0])
        self.assertIn('대본 작성 단계의 추가 고려사항', calls[0])
        for example in ('M1 유행', 'S1 사건', 'H1 감탄', 'C3 전문용어'):
            self.assertIn(example, calls[0])
        draft = load(self.f.d / 'draft.json')
        self.assertEqual(draft['analysis']['selected_format'], 'A/B 조건별 선택')
        self.assertEqual(draft['analysis']['reference_analysis'][0]['code'], 'a')
        self.assertEqual(draft['analysis']['hook_context']['selection_basis'], 'final_selected_references')
        saved = read_collected(self.f.config['hook_library_path'])
        self.assertEqual(len(saved), 2)
        self.assertTrue(all(r['status'] == 'analyzed' for r in saved))
        self.assertTrue(self.f.config['hook_library_path'].with_suffix('.md').exists())
        self.assertTrue(load(self.f.d / 'verification.json')['verified'])
        before = n.writes
        self.assertEqual(pipe.process(self.f.rid, self.f.d)['state'], 'complete')
        self.assertEqual(n.writes, before)

    def test_cross_field_choice_is_rejected_before_script_delivery(self):
        _, _, result, _ = self.run_generated(wrong_reference=True)
        self.assertEqual(result['state'], 'waiting', result)
        self.assertIn('우선', result['reason'])
        self.assertFalse((self.f.d / 'delivery-payload.json').exists())

    def test_review_receipt_cannot_be_reused_after_hook_context_change(self):
        pipe, _, result, _ = self.run_generated()
        self.assertEqual(result['state'], 'complete', result)
        ctx = load(self.f.d / 'hook-selection-context.json')
        ctx['limits'] += ' 새 관찰'
        save(self.f.d / 'hook-selection-context.json', ctx)
        draft = load(self.f.d / 'draft.json')
        draft['analysis']['hook_context'] = ctx
        with self.assertRaisesRegex(ValueError, '검수 후 작성본'):
            pipe.review_draft(self.f.d, draft)

    def test_model_cannot_swap_authoritative_context_for_common_examples(self):
        pipe, _, result, _ = self.run_generated()
        self.assertEqual(result['state'], 'complete', result)
        draft = load(self.f.d / 'draft.json')
        draft['analysis']['hook_context'] = context(path=self.f.d / 'empty.json')
        with self.assertRaisesRegex(ValueError, '이번 실행'):
            pipe.review_draft(self.f.d, draft)

    def test_versioned_delivery_also_requires_hook_selection(self):
        from delivery import plan_delivery
        p = copy.deepcopy(self.f.current)
        p['body'] = p['body'].replace('<td>본문</td><td></td>', '<td>본문</td><td>사용자 원고</td>')
        draft = self.f.draft(p)
        draft['analysis']['hook_selection'] = {}
        with self.assertRaisesRegex(ValueError, '구조 선택'):
            plan_delivery(p, p, draft, self.f.rid)

    def test_topic_selection_and_review_receive_stage_guides_and_actual_sources(self):
        self.assertIn('# 소재와 관점 선택 가이드', selection_prompt())
        self.assertIn('M1 유행', selection_prompt())
        for field in ('"angle"', '"relevance"', '"takeaway"'):
            self.assertIn(field, selection_prompt())
        p = review_prompt({'script': {'본문': '실제 검수 문장'}}, analysis(), selection(), originals())
        self.assertIn('# 본문의 작은 문장 작성 가이드', p)
        self.assertIn('최종 선정 레퍼런스', p)
        self.assertIn('실제 검수 문장', p)
        self.assertIn('원문 행동 a', p)
        self.assertIn('강제하거나', p)
        self.assertIn('voice_evidence', p)
        self.assertIn('selected_format·reference_analysis', p)
        self.assertIn('H3 시간', p)
        self.assertIn('C3 전문용어', p)

    def test_review_receipt_is_invalid_after_stage_guide_change(self):
        pipe, _, result, _ = self.run_generated()
        self.assertEqual(result['state'], 'complete', result)
        updated = read_guides()
        updated['sentence'] += '\n새 문장 기준'
        with patch('pipeline.read_guides', return_value=updated):
            with self.assertRaisesRegex(ValueError, '검수 후 작성본'):
                pipe.review_draft(self.f.d, load(self.f.d / 'draft.json'))

    def test_review_and_revision_get_original_client_and_future_value_evidence(self):
        pipe, _, result, _ = self.run_generated()
        self.assertEqual(result['state'], 'complete', result)
        (self.f.d / 'draft-quality-receipt.json').unlink()
        client = [{'id': 'client', 'properties': {'클라이언트': '테스트 고객'},
                   'body': '확인된 경력 자료와 후속 비교 시리즈 계획'}]
        save(self.f.d / 'contexts.json', client)
        pipe.config['cta_readiness'] = {'follow': '실제 후속 비교 기획'}
        draft = load(self.f.d / 'draft.json')
        passed = {'passed': True, 'checks': [{'criterion': str(i), 'passed': True,
                  'reason': '모의 원문 대조'} for i in range(8)], 'issues': []}
        failed = copy.deepcopy(passed)
        failed.update(passed=False, issues=['고객 근거와 대조해 문장을 수정'])
        failed['checks'][0]['passed'] = False
        pipe.ask = Mock(side_effect=[failed, copy.deepcopy(draft), passed])
        pipe.review_draft(self.f.d, draft)
        for call in pipe.ask.call_args_list:
            self.assertIn('확인된 경력 자료와 후속 비교 시리즈 계획', call.args[2])
            self.assertIn('실제 후속 비교 기획', call.args[2])

    def test_changed_credential_or_future_content_source_invalidates_review(self):
        pipe, _, result, _ = self.run_generated()
        self.assertEqual(result['state'], 'complete', result)
        ctx = load(self.f.d / 'contexts.json')
        ctx.append({'id': 'new-evidence', 'body': '고객 경력 또는 후속 계획 변경'})
        save(self.f.d / 'contexts.json', ctx)
        with self.assertRaisesRegex(ValueError, '검수 후 작성본'):
            pipe.review_draft(self.f.d, load(self.f.d / 'draft.json'))

    def test_changed_follow_readiness_invalidates_review(self):
        pipe, _, result, _ = self.run_generated()
        self.assertEqual(result['state'], 'complete', result)
        pipe.config['cta_readiness'] = {'follow': '추가된 후속 콘텐츠 계획'}
        with self.assertRaisesRegex(ValueError, '검수 후 작성본'):
            pipe.review_draft(self.f.d, load(self.f.d / 'draft.json'))

    def test_new_draft_cannot_drop_stage_policy(self):
        pipe, _, result, _ = self.run_generated()
        self.assertEqual(result['state'], 'complete', result)
        draft = load(self.f.d / 'draft.json')
        draft.pop('writing_guide_version')
        with self.assertRaisesRegex(ValueError, '작성 가이드 버전'):
            pipe.review_draft(self.f.d, draft)

    def test_revision_and_second_review_keep_stage_guides(self):
        pipe, _, result, _ = self.run_generated()
        self.assertEqual(result['state'], 'complete', result)
        (self.f.d / 'draft-quality-receipt.json').unlink()
        draft = load(self.f.d / 'draft.json')
        passed = {'passed': True, 'checks': [{'criterion': str(i), 'passed': True,
                  'reason': '수정 문장 모의 확인'} for i in range(8)], 'issues': []}
        failed = copy.deepcopy(passed)
        failed.update(passed=False, issues=['같은 내용을 반복한 문장을 고치세요'])
        failed['checks'][0]['passed'] = False
        pipe.ask = Mock(side_effect=[failed, copy.deepcopy(draft), passed])
        self.assertEqual(pipe.review_draft(self.f.d, draft), draft)
        self.assertEqual(pipe.ask.call_count, 3)
        for call in pipe.ask.call_args_list:
            self.assertIn('# 본문의 작은 문장 작성 가이드', call.args[2])
        self.assertEqual(load(self.f.d / 'draft-quality-receipt.json')['revisions'], 1)

    def test_revision_cannot_remove_stage_policy(self):
        pipe, _, result, _ = self.run_generated()
        self.assertEqual(result['state'], 'complete', result)
        (self.f.d / 'draft-quality-receipt.json').unlink()
        draft = load(self.f.d / 'draft.json')
        revised = copy.deepcopy(draft)
        revised.pop('writing_guide_version')
        failed = {'passed': False, 'checks': [{'criterion': str(i), 'passed': False,
                  'reason': '모의 수정 요청'} for i in range(8)], 'issues': ['문장 수정']}
        pipe.ask = Mock(side_effect=[failed, revised])
        with self.assertRaisesRegex(ValueError, '2차 검수 수정'):
            pipe.review_draft(self.f.d, draft)
        self.assertEqual(pipe.ask.call_count, 2)
        self.assertFalse((self.f.d / 'draft-quality-receipt.json').exists())


if __name__ == '__main__':
    unittest.main()
