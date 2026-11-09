import copy
import unittest
from creative_plan import validate_plan, validate_application


def fixture():
    corpus = {'a': {'caption': '실제 원문'}}
    sources = [{'code': 'a', 'field': 'caption', 'quote': '실제 원문'}]
    plan = {'hooks': [{'id': 'h'+str(i), 'text': '후킹'+str(i), 'approach': '접근'+str(i),
                       'screen': '제안 화면', 'promise': '약속', 'sources': sources} for i in range(10)],
            'recommended_hooks': ['h0', 'h1', 'h2'], 'selected_hook': 'h0',
            'structures': [{'id': 's'+str(i), 'name': '구조', 'explanatory': False, 'reason': '이유',
                            'requirements': ['1인'], 'scenes': [{'beat': '비교', 'fact_ids': ['a:1']}]} for i in range(3)],
            'selected_structure': 's0', 'structure_scan': {'status': 'unverified', 'reason': '화면 미확인', 'notion_status': 'unavailable'},
            'reference_roles': [{'code': 'a', 'role': 'information', 'application': '본문'}],
            'cta': {'kind': 'save', 'text': '저장하세요', 'reason': '다음 실행'}}
    draft = {'script': {'후킹': '후킹0', '본문': '선택 기준을 비교하세요', 'CTA': '저장하세요'},
             'analysis': {'creative_application': {'structure_id': 's0', 'promise_resolution': '선택 기준',
                         'scenes': [{'index': 0, 'text': '선택 기준을 비교하세요'}]}}}
    return corpus, plan, draft


class CreativeTests(unittest.TestCase):
    def test_follow_cta_requires_real_future_content_evidence(self):
        corpus, plan, _ = fixture()
        plan['cta'].update(kind='follow', text='다음 비교도 확인하려면 팔로우하세요',
                           readiness_evidence='실제 후속 비교 기획')
        with self.assertRaisesRegex(ValueError, '준비 근거'):
            validate_plan(plan, corpus, ['a:1'])
        with self.assertRaisesRegex(ValueError, '준비 근거'):
            validate_plan(plan, corpus, ['a:1'], {'follow': '다른 기획'})
        validate_plan(plan, corpus, ['a:1'], {'follow': '실제 후속 비교 기획'})

    def test_valid_plan_and_application(self):
        corpus, plan, draft = fixture()
        validate_plan(plan, corpus, ['a:1'])
        validate_application(draft, plan)

    def test_missing_duplicate_hooks_and_invented_source(self):
        for mutate in [lambda p: p['hooks'].pop(),
                       lambda p: p['hooks'][1].update(text='후킹0'),
                       lambda p: p['hooks'][0].update(sources=[{'code': 'a', 'field': 'caption', 'quote': '없는 원문'}]),
                       lambda p: p['structures'][0]['scenes'][0].update(fact_ids=['없는ID'])]:
            corpus, plan, _ = fixture(); mutate(plan)
            with self.assertRaises(ValueError): validate_plan(plan, corpus, ['a:1'])

    def test_unprepared_resource_and_false_notion_claim(self):
        corpus, plan, _ = fixture()
        plan['cta']['kind'] = 'resource'
        with self.assertRaises(ValueError): validate_plan(plan, corpus, ['a:1'])
        plan['cta']['readiness_evidence'] = '자료링크'
        validate_plan(plan, corpus, ['a:1'], {'resource': '자료링크'})
        plan['structure_scan']['notion_status'] = 'reviewed'
        with self.assertRaises(ValueError): validate_plan(plan, corpus, ['a:1'], {'resource': '자료링크'})

    def test_draft_drift_and_missing_scene(self):
        for mutate in [lambda d: d['script'].update(후킹='다른 후킹'),
                       lambda d: d['analysis']['creative_application'].update(scenes=[]),
                       lambda d: d['analysis']['creative_application'].update(promise_resolution='없는 문장')]:
            _, plan, draft = fixture(); mutate(draft)
            with self.assertRaises(ValueError): validate_application(draft, plan)
