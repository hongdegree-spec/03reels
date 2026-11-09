import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import writing_guides
from reel_writer import DEFAULT_HEADING, prepare, snapshot
from test_reel_writer import fetched
from creative_plan import prompt as creative_prompt


class WritingGuideTests(unittest.TestCase):
    def test_new_reels_feed_message_bridge_and_verified_persuasion_rules(self):
        prompt, draft = prepare(snapshot(fetched()), [], DEFAULT_HEADING, '새 대본')
        self.assertIn('viewer_utility.takeaway', prompt)
        self.assertIn('핵심 메시지 하나', prompt)
        self.assertIn('같은 주제와 근거로 연결', prompt)
        self.assertIn('확인된 고객 경력·사례·시연', prompt)
        self.assertIn('실제 후속 콘텐츠와 그 이익이 확인된 경우', prompt)
        self.assertIn('takeaway', draft['analysis']['viewer_utility'])
        planning = creative_prompt({'selection': {'topic': '확정 소재'}, 'originals': {}})
        self.assertIn('문제→확인된 신뢰 근거 한 줄→해결→시청자 이익', planning)

    def test_source_examples_reach_their_actual_stage_inputs(self):
        prompt, _ = prepare(snapshot(fetched()), [], DEFAULT_HEADING, '새 대본')
        guides = writing_guides.read_guides()
        self.assertIn('M1 유행을 보는 관점', guides['material'])
        self.assertIn('S1 사건 나열', guides['structure'])
        self.assertIn('H1 감탄을 주제와 화면', guides['hook'])
        self.assertIn('C1 같은 평가의 반복', guides['sentence'])
        for ident in ('M1 유행', 'S2 예상', 'H3 시간', 'C3 전문용어'):
            self.assertIn(ident, prompt)
        self.assertIn('고객의 실제 사건·성과·첫 발화 인용이 아니다', prompt)
        self.assertIn('전환가치를 매출로 설정한 가상 예시', prompt)
        planned = creative_prompt({'selection': {'topic': '소재'}, 'originals': {}})
        self.assertIn('S3 답을 주면서', planned)
        self.assertIn('H2 막연한 사건', planned)

    def test_existing_writer_and_planner_get_structure_then_hook_and_client_tone(self):
        client = snapshot(fetched(ident='fa489b60-350b-48a3-a827-7af69918f391'))
        client['body'] += '\n고객의 실제 말투 예시: 이 기준부터 확인해보세요.'
        prompt, _ = prepare(snapshot(fetched()), [client], DEFAULT_HEADING, '원래 말투 유지')
        self.assertLess(prompt.index('콘텐츠 구조 선정 단계의 추가 고려사항'),
                        prompt.index('후킹 작성 단계의 추가 고려사항'))
        self.assertIn('대본 작성 단계의 추가 고려사항', prompt)
        self.assertIn('이 기준부터 확인해보세요.', prompt)
        self.assertIn('voice_evidence에는 실제 고객 문장과 출처', prompt)
        plan = creative_prompt({'selection': {'topic': '확정 소재'}, 'originals': {'a': {'transcript': '실제 원문'}}})
        self.assertIn('structures의 선택 이유와 scenes를 먼저', plan)
        self.assertIn('확정 소재', plan)
        self.assertIn('실제 원문', plan)

    def test_normal_drafting_gets_all_four_stages_without_creative_option(self):
        prompt, draft = prepare(snapshot(fetched()), [], DEFAULT_HEADING, '새 대본')
        markers = ['# 소재와 관점 선택 가이드', '# 큰 콘텐츠 구조 선택 가이드',
                   '후킹', '# 본문의 작은 문장 작성 가이드']
        material = prompt.index(markers[0])
        structure = prompt.index(markers[1])
        sentence = prompt.index(markers[3])
        self.assertLess(material, structure)
        self.assertLess(structure, prompt.index('"patterns"', structure))
        self.assertLess(prompt.index('"patterns"', structure), sentence)
        for form in ('BAD/GOOD', '비포애프터', '상황극과 해설', '비용·시간 계산'):
            self.assertIn(form, prompt[structure:sentence])
        self.assertIn('고객의 실제 말투', prompt[sentence:])
        self.assertIn('기계적으로 교체하지', prompt[sentence:])
        self.assertEqual(draft['writing_guide_version'], 1)
        self.assertNotIn('instagram_caption', draft)

    def test_missing_or_unreadable_guides_stop_preparation(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(writing_guides, 'HERE', Path(tmp)):
            for filename in writing_guides.GUIDE_FILES.values():
                (Path(tmp) / filename).write_text('가이드', encoding='utf-8')
            target = Path(tmp) / 'SENTENCE_GUIDE.md'
            target.unlink()
            with self.assertRaisesRegex(ValueError, '읽을 수 없습니다: SENTENCE_GUIDE'):
                prepare(snapshot(fetched()), [], DEFAULT_HEADING, '새 대본')
            target.write_bytes(b'\xff')
            with self.assertRaisesRegex(ValueError, '읽을 수 없습니다: SENTENCE_GUIDE'):
                writing_guides.read_guides()

    def test_empty_guide_is_not_silently_omitted(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(writing_guides, 'HERE', Path(tmp)):
            for filename in writing_guides.GUIDE_FILES.values():
                (Path(tmp) / filename).write_text('가이드', encoding='utf-8')
            (Path(tmp) / 'STRUCTURE_GUIDE.md').write_text('  \n', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, '비어 있습니다: STRUCTURE_GUIDE'):
                writing_guides.read_guides()


if __name__ == '__main__':
    unittest.main()
