import copy
import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from jobs import Jobs
from delivery import canonical_content, plan_delivery, verify_delivery, expected_body
from pipeline import Pipeline, save
from reel_writer import DEFAULT_HEADING, FIELDS, encode_cell, prepare

PID = 'e945fe85-ea4d-8307-a179-018694646b0d'
FINAL = DEFAULT_HEADING + ' {toggle="true"}\n\t<table header-row="true">\n<tr><td>항목</td><td>내용</td></tr>\n' + '\n'.join('<tr><td>' + k + '</td><td></td></tr>' for k in FIELDS) + '\n\t</table>\n'
BODY = '수집된 관련 소재 키워드 : \n그 외 레퍼런스 : \n## 레퍼런스분석(템플릿) {toggle="true"}\n\t빈 참고 표\n' + FINAL + '<empty-block/>\n### 인스타 본문'


def page(status='대기'):
    return {'id': PID, 'url': 'https://app.notion.com/p/' + PID.replace('-', ''), 'title': '원고작성',
            'properties': {'작업명': '원고작성', '작업 상태': status, '콘텐츠': '일반 테스트 소재', '클라이언트': '테스트 고객'},
            'body': BODY, 'page_last_edited_at': '2026-10-03T00:00:00Z'}


class FakeNotion:
    def __init__(self, p):
        self.page = copy.deepcopy(p); self.writes = 0; self.content_writes = 0
    def fetch(self, pid):
        return copy.deepcopy(self.page)
    def update(self, payload):
        self.writes += 1
        if payload['command'] == 'update_properties':
            self.page['properties'].update(payload['properties'])
        else:
            self.content_writes += 1
            self.page['body'] = expected_body(self.page, payload)
        return {'ok': True}


class PipelineTests(unittest.TestCase):
    def test_caption_marker_escapes_are_equivalent_but_changed_bullets_are_not(self):
        expected = '<td>첫줄<br>\\- 원문 정보<br>\\+ 추가 정보</td>'
        literal = '<td>첫줄<br>- 원문 정보<br>+ 추가 정보</td>'
        changed = '<td>첫줄<br>  • 원문 정보<br>+ 추가 정보</td>'
        self.assertEqual(canonical_content(expected), canonical_content(literal))
        self.assertNotEqual(canonical_content(expected), canonical_content(changed))

    def test_ampersand_serialization_preserves_words(self):
        self.assertEqual(canonical_content('<td>목록 &amp; 방법</td>'),canonical_content('<td>목록 & 방법</td>'))
        self.assertNotEqual(canonical_content('<td>목록 &amp; 방법</td>'),canonical_content('<td>목록 & 상품</td>'))
        self.assertEqual(canonical_content('<td>&lt;속건조&gt;</td>'),canonical_content(r'<td>\<속건조\></td>'))
        self.assertNotEqual(canonical_content('<td>&lt;속건조&gt;</td>'),canonical_content(r'<td>\<모공\></td>'))

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.d = Path(self.temp.name)
        self.jobs = Jobs(self.d / 'jobs.sqlite3')
        self.jobs.observe(page(), [PID])
        self.current = page('진행 중')
        self.rid = self.jobs.observe(self.current, [PID])['run_id']
        self.config = {'max_queries': 8, 'max_references': 3, 'search_delay': 30, 'clients': {}}
    def tearDown(self):
        self.jobs.db.close(); self.temp.cleanup()

    def draft(self, p=None):
        _, d = prepare(p or self.current, [], DEFAULT_HEADING, '작성', True)
        d['script'] = {k: '검증용 ' + k for k in FIELDS}
        d['instagram_caption'] = '검증용 본문\n추가 설명'
        d['analysis']['hook_selection'] = {
            'pattern_id': 'challenge',
            'reference_id': d['analysis']['hook_context']['preferred_ids'][0],
            'reason': '모의 도전 구조', 'adaptation': '모의 본문에 적용',
            'opening_text': d['script']['후킹'], 'resolution': d['script']['본문']}
        return d

    def test_transition_and_page_dedup(self):
        self.assertEqual(self.jobs.observe(self.current, [PID])['action'], 'already_active')
        self.assertEqual(self.jobs.observe(self.current, [PID], 'event1')['action'], 'already_active')
        self.assertEqual(self.jobs.observe(self.current, [PID], 'event1')['action'], 'duplicate_event')
        self.assertEqual(self.jobs.db.execute('SELECT COUNT(*) FROM runs').fetchone()[0], 1)

    def test_first_progress_poll_is_baseline(self):
        db = Jobs(self.d / 'other.sqlite3')
        self.assertEqual(db.observe(self.current, [PID])['action'], 'baseline')
        self.assertEqual(db.observe(self.current, [PID], 'new-status-event')['action'], 'enqueued')
        db.db.close()

    def test_explicit_resume_keeps_checkpoint_and_rejects_terminal_run(self):
        self.jobs.advance(self.rid, 'keywords')
        self.jobs.wait(self.rid, 'browser timeout')
        with self.assertRaises(ValueError): self.jobs.resume(self.rid, '')
        self.jobs.resume(self.rid, 'browser permission verified')
        self.assertEqual(self.jobs.get(self.rid)['stage'], 'keywords')
        self.assertEqual(self.jobs.get(self.rid)['state'], 'active')
        self.jobs.cancel(self.rid, 'test finished')
        with self.assertRaises(ValueError): self.jobs.resume(self.rid, 'cannot revive cancelled run')

    def test_other_page_and_task_ignored(self):
        p = page('진행 중'); p['properties']['작업명'] = '촬영'
        self.assertEqual(self.jobs.observe(p, [PID])['action'], 'ignored')
        self.assertEqual(self.jobs.observe(self.current, [])['action'], 'ignored')

    def test_input_and_status_changes_stop(self):
        for key, value in [('콘텐츠', '다른 소재'), ('클라이언트', '다른 고객'), ('작업 상태', '대기')]:
            p = copy.deepcopy(self.current); p['properties'][key] = value
            with self.assertRaises(ValueError): self.jobs.check_input(self.rid, p)

    def test_user_caption_edit_conflict(self):
        current = copy.deepcopy(self.current); current['body'] += '\n사용자 입력'
        with self.assertRaisesRegex(ValueError, '인스타 본문이 변경'):
            plan_delivery(self.current, current, self.draft(), self.rid)

    def test_child_archive_after_empty_caption_is_preserved_and_not_a_version(self):
        current = copy.deepcopy(self.current)
        child = '<page url="https://app.notion.com/p/child">전체 원문 보관</page>'
        current['body'] += '\n' + child + '\n하위페이지 뒤 사용자 메모'
        d = self.draft()
        payload = plan_delivery(self.current, current, d, self.rid)
        after = copy.deepcopy(current); after['body'] = expected_body(current, payload)
        self.assertEqual(payload['_delivery']['mode'], 'initial')
        self.assertIn(child + '\n하위페이지 뒤 사용자 메모', after['body'])
        self.assertTrue(verify_delivery(current, after, d, payload)['verified'])
        self.assertEqual(sum(child in u['old_str'] for u in payload['content_updates']), 0)

    def test_child_archive_does_not_hide_real_caption_edit(self):
        current = copy.deepcopy(self.current)
        current['body'] += '\n사용자 새 본문\n<page url="child">전체 원문</page>'
        with self.assertRaisesRegex(ValueError, '인스타 본문이 변경'):
            plan_delivery(self.current, current, self.draft(), self.rid)

    def test_existing_caption_with_child_still_gets_preserved_version(self):
        p = copy.deepcopy(self.current)
        child = '<page url="child">전체 원문</page>'
        p['body'] += '\n사용자 기존 인스타 본문\n' + child
        d = self.draft(p)
        payload = plan_delivery(p, p, d, self.rid)
        after = copy.deepcopy(p); after['body'] = expected_body(p, payload)
        self.assertEqual(payload['_delivery']['mode'], 'version')
        self.assertIn('사용자 기존 인스타 본문\n' + child, after['body'])
        self.assertTrue(verify_delivery(p, after, d, payload)['verified'])

    def test_initial_delivery_preserves_other_notes(self):
        current = copy.deepcopy(self.current); current['body'] = '새 사용자 메모\n' + current['body']
        d = self.draft(); payload = plan_delivery(self.current, current, d, self.rid)
        after = copy.deepcopy(current); after['body'] = expected_body(current, payload)
        self.assertTrue(verify_delivery(current, after, d, payload)['verified'])
        self.assertTrue(after['body'].startswith('새 사용자 메모'))
        after['body'] = after['body'].replace('새 사용자 메모', '삭제')
        self.assertFalse(verify_delivery(current, after, d, payload)['verified'])

    def test_nonempty_script_gets_version(self):
        p = copy.deepcopy(self.current); p['body'] = p['body'].replace('<td>본문</td><td></td>', '<td>본문</td><td>사용자 기존 원고</td>')
        d = self.draft(p); payload = plan_delivery(p, p, d, self.rid)
        after = copy.deepcopy(p); after['body'] = expected_body(p, payload)
        self.assertIn('사용자 기존 원고', after['body'])
        self.assertEqual(payload['_delivery']['mode'], 'version')
        self.assertTrue(verify_delivery(p, after, d, payload)['verified'])

    def seed(self):
        row = {'code': 'test123', 'url': 'https://www.instagram.com/reel/test123/', 'account': 'fixture',
               'views': 400000, 'published_at': '2026-09-01', 'views_per_day': 12000, 'queries': ['테스트'], 'observed_at': '2026-10-03'}
        save(self.d / 'contexts.json', [])
        save(self.d / 'candidates.json', {'queries': [{'query': '테스트', 'reason': 'fixture'}]})
        save(self.d / 'trends.json', {'note': '모의 데이터'})
        save(self.d / 'collection.json', {'status': 'complete', 'topic': '일반 테스트 소재', 'notion_page': self.current['url'], 'queries_planned': ['테스트'],
             'source': 'fixture', 'order_note': 'fixture', 'searches': [{'query': '테스트', 'sample_count': 10, 'count_300k': 3, 'count_500k': 0, 'verdict': 'passed', 'stage1_links': [row['url']]}], 'ranked': [row]})
        save(self.d / 'pool.json', {'test123': {'caption': '모의 원문', 'url': row['url']}})
        save(self.d / 'selection.json', {'topic': '일반 테스트 소재', 'reason': 'fixture', 'references': [{'code': 'test123', 'label': 'fixture', 'reason': 'fixture'}]})
        originals = {'test123': {'url': row['url'], 'caption': '모의 원문', 'caption_state': 'full_description',
                                'transcript': '모의 음성', 'status': 'speech_extracted'}}
        save(self.d / 'extractions.json', originals)
        save(self.d / 'corpus.json', originals)
        save(self.d / 'draft.json', self.draft())

    def test_entire_pipeline_and_terminal_dedup(self):
        self.seed(); n = FakeNotion(self.current)
        result = Pipeline(self.config, self.jobs, n).process(self.rid, self.d)
        self.assertEqual(result['state'], 'complete', result)
        self.assertEqual(n.page['properties']['작업 상태'], '검토 요청')
        self.assertTrue(json.loads((self.d / 'verification.json').read_text())['verified'])
        writes = n.writes
        self.assertEqual(Pipeline(self.config, self.jobs, n).process(self.rid, self.d)['state'], 'complete')
        self.assertEqual(n.writes, writes)
        next_page = n.fetch(PID); next_page['properties']['작업 상태'] = '진행 중'
        self.assertEqual(self.jobs.observe(next_page, [PID])['action'], 'enqueued')

    def test_new_task_stops_after_research_before_writing_without_topic_approval(self):
        self.seed()
        self.config['topic_approval_page_ids'] = [PID]
        (self.d / 'draft.json').unlink()
        n = FakeNotion(self.current)
        with patch('pipeline.prepare') as writer:
            result = Pipeline(self.config, self.jobs, n).process(self.rid, self.d)
        self.assertEqual(result['state'], 'waiting')
        self.assertIn('세부 주제 승인 필요', result['reason'])
        writer.assert_not_called()
        self.assertTrue((self.d / 'research-after.json').exists())
        self.assertFalse((self.d / 'draft.json').exists())
        self.assertEqual(self.jobs.get(self.rid)['stage'], 'extraction')
        self.assertEqual(n.page['properties']['마지막 오류'], '')
        request = json.loads((self.d / 'topic-approval-request.json').read_text())
        save(self.d / 'topic-approval.json', dict(request, source='user', decision='approved', message='이 주제로 진행'))
        self.jobs.resume(self.rid, '명시적인 같은 주제 승인')
        ai = type('AI', (), {'generate': lambda _, prompt: self.draft()})()
        result = Pipeline(self.config, self.jobs, n, ai).process(self.rid, self.d)
        self.assertEqual(result['state'], 'complete', result)
        self.assertEqual(n.page['properties']['작업 상태'], '검토 요청')

    def test_progress_reporting_failure_does_not_stop_pipeline(self):
        self.seed(); n = FakeNotion(self.current)
        with patch('pipeline.report_collaboration', side_effect=RuntimeError('Slack unavailable')):
            result = Pipeline(self.config, self.jobs, n).process(self.rid, self.d)
        self.assertEqual(result['state'], 'complete', result)
        self.assertEqual(self.jobs.get(self.rid)['state'], 'complete')
        self.assertEqual(n.page['properties']['작업 상태'], '검토 요청')

    def test_completion_status_write_failure_preserves_saving_checkpoint(self):
        self.seed(); n = FakeNotion(self.current)
        original = n.update
        def update(payload):
            if payload.get('properties', {}).get('자동화 상태') == '작성 완료':
                raise RuntimeError('Notion unavailable')
            return original(payload)
        with patch.object(n, 'update', side_effect=update):
            result = Pipeline(self.config, self.jobs, n).process(self.rid, self.d)
        self.assertEqual(result['state'], 'waiting')
        self.assertEqual(self.jobs.get(self.rid)['stage'], 'saving')

    def test_cached_final_cannot_bypass_topic_gate(self):
        self.seed()
        self.config['topic_approval_page_ids'] = [PID]
        for stage in ('keywords', 'collection', 'selection', 'extraction', 'writing'):
            self.jobs.advance(self.rid, stage)
        n = FakeNotion(self.current)
        result = Pipeline(self.config, self.jobs, n).process(self.rid, self.d)
        self.assertEqual(result['state'], 'waiting')
        self.assertEqual(n.content_writes, 0)
        self.assertIn('세부 주제 승인 필요', result['reason'])

    def test_forged_reference_rejected(self):
        self.seed(); value = json.loads((self.d / 'selection.json').read_text()); value['references'][0]['code'] = 'fake'; save(self.d / 'selection.json', value)
        n = FakeNotion(self.current); r = Pipeline(self.config, self.jobs, n).process(self.rid, self.d)
        self.assertEqual(r['state'], 'waiting'); self.assertEqual(n.content_writes, 0)

    def test_collection_from_other_page_is_rejected(self):
        self.seed()
        value = json.loads((self.d / 'collection.json').read_text())
        value['notion_page'] = 'https://app.notion.com/p/other'
        save(self.d / 'collection.json', value)
        n = FakeNotion(self.current)
        result = Pipeline(self.config, self.jobs, n).process(self.rid, self.d)
        self.assertEqual(result['state'], 'waiting')
        self.assertEqual(n.content_writes, 0)

    def test_writer_receives_actual_speech_and_caption_separately(self):
        self.seed()
        (self.d / 'draft.json').unlink()
        ai = unittest.mock.Mock()
        ai.generate.return_value = self.draft()
        n = FakeNotion(self.current)
        result = Pipeline(self.config, self.jobs, n, ai).process(self.rid, self.d)
        self.assertEqual(result['state'], 'complete', result)
        ai.generate.assert_called_once()
        prompt = ai.generate.call_args.args[0]
        self.assertIn('모의 음성', prompt)
        self.assertIn('모의 원문', prompt)
        self.assertIn('음성 자동 인식', prompt)

    def test_naver_summary_rejects_mislabelled_export(self):
        from keywords import summarize_workbook
        with self.assertRaises(ValueError):
            summarize_workbook([['날짜', '다른 주제'], ['2026-10-01', '90']], ['세탁실'])

    def test_poll_recovers_active_but_does_not_retry_waiting(self):
        from pipeline import poll_once
        self.current['data_source_id'] = 'source'
        config = dict(self.config, allowed_page_ids=[PID], data_source_id='source')
        n = FakeNotion(self.current)
        with patch('pipeline.Pipeline.process', return_value={'state': 'fixture'}) as process:
            poll_once(config, self.jobs, n, None)
            process.assert_called_once()
        self.jobs.wait(self.rid, '수동 확인 필요')
        with patch('pipeline.Pipeline.process') as process:
            poll_once(config, self.jobs, n, None)
            process.assert_not_called()

    def test_idle_poll_does_not_apply_template(self):
        from pipeline import poll_once
        p = page(); p['body'] = ''; p['data_source_id'] = 'source'
        n = FakeNotion(p)
        config = dict(self.config, allowed_page_ids=[PID], data_source_id='source')
        with patch('pipeline.Pipeline.process') as process:
            poll_once(config, self.jobs, n, None)
            process.assert_not_called()
        self.assertEqual(n.writes, 0)

    def test_identical_naver_query_can_keep_same_url(self):
        from keywords import browser_trends
        browser = unittest.mock.Mock()
        browser.read.side_effect = [{'url': 'same', 'data': 'submitted'},
                                   {'url': 'same', 'data': {'groups': '세탁실__SZLIG__세탁실', 'start': '2025-10-01', 'end': '2026-10-01'}}]
        with patch('keywords.ChromeTab', return_value=browser), patch('keywords.time.sleep'), patch('keywords.read_browser_export', return_value={'rows': [['날짜', '세탁실'], ['2026-10-01', '50']]}) as export:
            result = browser_trends(['세탁실'])
            export.assert_called_once()
        self.assertEqual(result['queries'], ['세탁실'])
        self.assertEqual(result['summary'][0]['mean_relative_index'], 50)

    def test_different_naver_groups_cannot_be_used(self):
        from keywords import browser_trends
        browser = unittest.mock.Mock()
        browser.read.return_value = {'url': 'same', 'data': {'groups': '세탁실 정리__SZLIG__세탁실 정리', 'start': '2025-10-01', 'end': '2026-10-01'}}
        with patch('keywords.ChromeTab', return_value=browser), patch('keywords.time.sleep'), patch('keywords.read_browser_export') as export:
            with self.assertRaises(RuntimeError): browser_trends(['세탁실'])
            export.assert_not_called()

    def test_waiting_job_keeps_stage(self):
        self.jobs.advance(self.rid, 'keywords'); self.jobs.wait(self.rid, '일시 중단')
        self.assertEqual(self.jobs.get(self.rid)['stage'], 'keywords')
        self.assertEqual(self.jobs.observe(self.current, [PID])['action'], 'already_active')

    def test_model_prompt_has_instagram_only_when_requested(self):
        ordinary, seed = prepare(self.current, [], DEFAULT_HEADING, '대본만')
        extended, expanded = prepare(self.current, [], DEFAULT_HEADING, '함께', True)
        self.assertNotIn('instagram_caption', seed)
        self.assertIn('이번 범위가 아니다', ordinary)
        self.assertIn('instagram_caption', expanded)
        self.assertIn('대본의 주장·수치·CTA와 일치', extended)
        self.assertIn('조건·예외의 긴 설명은 발화문에 붙이지 않고', extended)
        self.assertIn('미확인 숫자는 만들지 않는다', ordinary)
        self.assertIn('본문 제작을 임의 추가하지 않는다', ordinary)

    def test_serialization_normalization_does_not_hide_content_loss(self):
        self.assertEqual(canonical_content('</columns>\n\n## 다음'), canonical_content('</columns>\n## 다음'))
        self.assertNotEqual(canonical_content('[_____account](url)'), canonical_content('[_account](url)'))
        pid = '3f05fe85ea4d815eb703caee3fb546bb'
        self.assertEqual(canonical_content('[원문](https://www.notion.so/' + pid + ')'), canonical_content('[원문](https://app.notion.com/p/' + pid + ')'))
        self.assertNotEqual(canonical_content('[원문](https://www.notion.so/' + pid + ')'), canonical_content('[원문](https://app.notion.com/p/' + 'a' * 32 + ')'))

    def test_status_write_failure_resumes_without_rewriting_content(self):
        self.seed()
        class FailStatus(FakeNotion):
            def __init__(self, p): super().__init__(p); self.once = True
            def update(self, payload):
                if payload.get('properties', {}).get('작업 상태') == '검토 요청' and self.once:
                    self.once = False; raise RuntimeError('일시적인 상태 저장 실패')
                return super().update(payload)
        n = FailStatus(self.current); pipe = Pipeline(self.config, self.jobs, n)
        first = pipe.process(self.rid, self.d)
        self.assertEqual(first['state'], 'waiting')
        count = n.content_writes
        second = pipe.process(self.rid, self.d)
        self.assertEqual(second['state'], 'complete', second)
        self.assertEqual(n.content_writes, count)

    def test_reentry_after_cancel_creates_new_run(self):
        self.jobs.cancel(self.rid, '검사 취소')
        n = FakeNotion(self.current)
        result = Pipeline(self.config, self.jobs, n).process(self.rid, self.d)
        self.assertEqual(result['state'], 'cancelled')
        self.assertEqual(self.jobs.get(self.rid)['state'], 'cancelled')
        self.assertEqual(n.writes, 0)
        self.jobs.observe(page(), [PID])
        second = self.jobs.observe(self.current, [PID])
        self.assertEqual(second['action'], 'enqueued')
        self.assertNotEqual(second['run_id'], self.rid)

    def test_unattended_rest_adapter_preserves_select_and_credential_scope(self):
        from notion_api import flatten, Notion
        self.assertEqual(flatten({'작업 상태': {'type': 'select', 'select': {'name': '진행 중'}},
                                  '콘텐츠': {'type': 'rich_text', 'rich_text': [{'plain_text': '원본'}]}}),
                         {'작업 상태': '진행 중', '콘텐츠': '원본'})
        with self.assertRaises(ValueError):
            flatten({'상위 항목': {'type': 'relation', 'relation': [], 'has_more': True}})
        with self.assertRaises(ValueError):
            Notion().update({'page_id': PID, 'command': 'update_properties', 'properties': {'담당자': 'other'}})

    def test_empty_template_references_keep_column_widths(self):
        from delivery import plan_research
        self.seed()
        p = copy.deepcopy(self.current)
        original = '<table><colgroup><col width="218"></colgroup><tr><td>링크</td><td></td></tr></table><table><colgroup><col width="86"></colgroup><tr><td>본문</td><td></td></tr></table>'
        p['body'] = p['body'].replace('빈 참고 표', original)
        payload = plan_research(p, json.loads((self.d/'collection.json').read_text()), json.loads((self.d/'selection.json').read_text()), json.loads((self.d/'extractions.json').read_text()), {'note': '모의'})
        new = expected_body(p, payload)
        self.assertIn('<col width="218">', new)
        self.assertIn('<col width="86">', new)
        self.assertEqual(new.count('## 레퍼런스분석('), 1)

    def test_reference_tables_keep_raw_text_and_separate_analysis(self):
        from delivery import reference_block
        self.seed()
        row = json.loads((self.d / 'collection.json').read_text())['ranked'][0]
        caption = '캡션_키워드 #세탁실\n\n원문 🧺'
        transcript = '오인식 도 그대로. 첫 문장! 다음 문장. 댓글 남겨주세요.'
        selected = {'label': '주제', 'reason': '활용 분석', 'caption_summary': '캡션 요약', 'transcript_summary': '음성 요약', 'structure': {'본문': '구조 분석'}}
        block = reference_block(row, {'caption': caption, 'transcript': transcript, 'status': 'speech_extracted'}, selected)
        left, right = block.split('<column>')[1:3]
        right, analysis = right.split('### 요약·분석')
        self.assertIn(encode_cell(caption), left)
        self.assertIn(transcript, right)
        for text in ('캡션 요약', '음성 요약', '구조 분석', '활용 분석'):
            self.assertNotIn(text, left + right)
            self.assertIn(text, analysis)

    def test_one_reference_in_identical_empty_slots_preserves_other_slots(self):
        from delivery import plan_research
        self.seed()
        p = copy.deepcopy(self.current)
        slot = '## 레퍼런스분석(템플릿) {toggle="true"}\n\t<table><colgroup><col width="218"></colgroup><tr><td>링크</td><td></td></tr></table>\n\t<table><colgroup><col width="86"></colgroup><tr><td>본문</td><td></td></tr></table>\n'
        p['body'] = '수집된 관련 소재 키워드 : \n그 외 레퍼런스 : \n' + slot * 3 + FINAL + '<empty-block/>\n### 인스타 본문'
        payload = plan_research(p, json.loads((self.d / 'collection.json').read_text()),
                                json.loads((self.d / 'selection.json').read_text()),
                                json.loads((self.d / 'extractions.json').read_text()), {'note': '모의'})
        for update in payload['content_updates']:
            self.assertEqual(p['body'].count(update['old_str']), 1)
        new = expected_body(p, payload)
        self.assertEqual(new.count(slot), 2)
        self.assertIn(FINAL, new)
        self.assertEqual(new.count('<col width="218">'), 3)

    def test_failed_extraction_does_not_pass_metadata_excerpt_as_caption(self):
        from research import extract_selected
        selection = {'references': [{'code': 'test123'}]}
        pool = {'test123': {'url': 'https://www.instagram.com/reel/test123/', 'caption': '메타 발췌...', 'source': '브라우저 메타'}}
        failure = unittest.mock.Mock(returncode=1, stderr='failed', stdout='')
        with patch('research.subprocess.run', return_value=failure) as downloader:
            with self.assertRaisesRegex(ValueError, '추출 미완료'):
                extract_selected(selection, pool, self.d / 'extract-test.json')
            downloader.assert_called_once()
        result = json.loads((self.d / 'extract-test.json').read_text())
        self.assertEqual(result['test123']['caption'], '')
        self.assertEqual(result['test123']['transcript'], '')
        self.assertEqual(result['test123']['caption_excerpt'], '메타 발췌...')
        self.assertEqual(result['test123']['status'], 'speech_failed_caption_unverified')

    def test_legacy_selection_cannot_skip_asr_for_an_unselected_candidate(self):
        self.seed()
        collection = json.loads((self.d / 'collection.json').read_text())
        collection['ranked'].append(dict(collection['ranked'][0], code='missing',
                                        url='https://www.instagram.com/reel/missing/'))
        save(self.d / 'collection.json', collection)
        for stage in ('keywords', 'collection'):
            self.jobs.advance(self.rid, stage)
        n = FakeNotion(self.current)
        with patch('research.subprocess.run', return_value=unittest.mock.Mock(returncode=2)) as extract:
            result = Pipeline(self.config, self.jobs, n).process(self.rid, self.d)
        extract.assert_called_once()
        self.assertEqual(result['state'], 'waiting')
        self.assertIn('전체 원문 추출 중단', result['reason'])
        self.assertEqual(n.content_writes, 0)
        self.assertEqual(self.jobs.get(self.rid)['stage'], 'collection')

    def test_cached_draft_and_saving_stage_cannot_skip_missing_speech(self):
        for stage in ('selection', 'extraction', 'writing', 'saving'):
            with self.subTest(stage=stage):
                self.seed()
                self.jobs.db.execute('UPDATE runs SET stage=?, state=? WHERE id=?',
                                     (stage, 'active', self.rid))
                self.jobs.db.commit()
                corpus = json.loads((self.d / 'corpus.json').read_text())
                corpus['test123']['transcript'] = ''
                save(self.d / 'corpus.json', corpus)
                n = FakeNotion(self.current)
                with patch('research.subprocess.run') as extract:
                    result = Pipeline(self.config, self.jobs, n).process(self.rid, self.d)
                extract.assert_not_called()
                self.assertEqual(result['state'], 'waiting', result)
                self.assertIn('전체 원문 수집 미완료', result['reason'])
                self.assertEqual(n.content_writes, 0)


if __name__ == '__main__': unittest.main()
