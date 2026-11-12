import copy
import json
import unittest

from reel_writer import (DEFAULT_HEADING, FIELDS, encode_cell, final_section,
                         page_id, plan, plain_cell, prepare as prepare_writer, snapshot, verify)


def prepare(*args, **kwargs):
    """Complete the sample hook contract for these storage/scope fixtures."""
    prompt, draft = prepare_writer(*args, **kwargs)
    draft['analysis']['hook_selection'] = {
        'pattern_id': 'challenge',
        'reference_id': draft['analysis']['hook_context']['preferred_ids'][0],
        'reason': '모의 자료의 도전 구조', 'adaptation': '모의 본문에 연결',
        'opening_text': '새 후킹', 'resolution': '새 본문'}
    return prompt, draft

ID = "3ec5fe85-ea4d-8136-a2a3-f87e3c49276d"
REF = '## 레퍼런스 {toggle="true"}\n\t<table>\n<tr><td>본문</td><td>참고 원문 유지</td></tr>\n\t</table>\n'
FINAL = '## 최종 (A+B+C) {toggle="true"}\n\t<table header-row="true">\n\t<colgroup><col width="200"><col width="200"></colgroup>\n<tr><td>**항목**</td><td>**내용**</td></tr>\n' + "\n".join(f"<tr><td>{f}</td><td></td></tr>" for f in FIELDS) + '\n\t</table>\n'

# Minimal page-before.json structure, with shortened existing script/captions.
XML_HEADING = "## 최종 (아침 붓기 10분 루틴)"
XML_REF = '<toggle heading="h2">\n레퍼런스분석(템플릿)\n\n참고 원문 유지\n</toggle>\n\n'
XML_CAPTIONS = '### 화면 자막\n\n\\- 0초: 기존 대제목<br />- 마지막: 기존 자막\n\n'
XML_MEMO = '### 촬영 메모\n\n\\- 비포애프터: 삼각대·조명·거리 고정.\n'
XML_FINAL = '<toggle heading="h2">\n최종 (아침 붓기 10분 루틴)\n\n<table header-row="true">\n<colgroup>\n<col width="326.5" />\n<col width="326.5" />\n</colgroup>\n<tr>\n<td>\n<b>항목</b>\n</td>\n<td>\n<b>내용</b>\n</td>\n</tr>\n' + ''.join(
    '<tr>\n<td>\n' + label + '\n</td>\n<td>\n' + value + '\n</td>\n</tr>\n'
    for label, value in (
        ('대제목', '한의사의 아침 붓기 10분 루틴'),
        ('<b>후킹</b>', '지금 오른쪽만 했어요.<br />일단 저장해두세요.'),
        ('<strong>본문</strong>', '일어나면 물부터 올려요.<br />이건 마지막에 쓸 거예요.'),
        ('CTA', '놓치지 않게 팔로우해두세요.'),
    )
) + '</table>\n\n' + XML_CAPTIONS + XML_MEMO + '</toggle>'


def fetched(body=None, client="전행운", ident=ID, props=None):
    properties = {"클라이언트": client, "콘텐츠": "테스트 주제"} if props is None else props
    return {"metadata": {"type": "page"}, "title": "테스트", "url": "https://app.notion.com/p/" + ident.replace("-", ""),
            "text": "<page>\n<properties>\n" + json.dumps(properties, ensure_ascii=False) + "\n</properties>\n<content>\n" + (body if body is not None else REF + FINAL + "### 인스타 본문\n사용자 메모") + "\n</content>\n</page>"}


class WriterTests(unittest.TestCase):
    def setUp(self):
        self.before = snapshot(fetched())
        _, self.draft = prepare(self.before, [], DEFAULT_HEADING, "네 칸 작성")
        self.draft["script"] = {f: "새 " + f for f in FIELDS}

    def test_titled_url(self):
        self.assertEqual(page_id("https://app.notion.com/p/14_-3ec5fe85ea4d8136a2a3f87e3c49276d"), ID)

    def test_existing_xml_captions_preserve_normalized_markup_but_reject_text_changes(self):
        table = FINAL[FINAL.index('<table'):]
        script = {field: '새 ' + field for field in FIELDS}
        for field, value in script.items():
            table = table.replace('<td>' + field + '</td><td></td>',
                                  '<td>' + field + '</td><td>' + value + '</td>')
        body = (XML_REF + '<toggle heading="h2">\n최종 (A+B+C)\n\n' + table +
                '\n### 화면 자막\n\n- 처음: 기존 자막<br />둘째\n\n</toggle>')
        before = snapshot(fetched(body))
        _, draft = prepare(before, [], DEFAULT_HEADING, '기존 원고 보존 확인')
        draft['script'] = script
        draft['screen_captions'] = [{'scene': '처음', 'text': '기존 자막\n둘째'}]
        payload = plan(before, before, draft, [])
        self.assertEqual(payload['content_updates'], [])
        self.assertTrue(verify(before, before, draft, payload)['verified'])
        draft['screen_captions'][0]['text'] = '실제 문장 변경'
        with self.assertRaisesRegex(ValueError, '기존 화면 자막'):
            plan(before, before, draft, [])

    def test_foreign_host_rejected(self):
        with self.assertRaises(ValueError):
            page_id("https://example.com/" + ID)

    def test_mcp_wrapper(self):
        self.assertEqual(snapshot({"content": [{"type": "text", "text": json.dumps(fetched())}]})["id"], ID)

    def test_incomplete_or_error_rejected(self):
        for change in ({"truncated": True}, {"unknown_block_count": 1}, {"unknown_block_ids": [ID]}, {"isError": True}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                snapshot(fetched() | change)

    def test_no_or_duplicate_toggle_rejected(self):
        for body in (REF, REF + FINAL + FINAL):
            with self.subTest(body=body), self.assertRaises(ValueError):
                final_section(body)

    def test_multiple_or_malformed_tables_rejected(self):
        for body in (FINAL.replace("</table>", "</table><table></table>"), FINAL.replace("<td>CTA</td>", "<td>행동</td>")):
            with self.subTest(body=body), self.assertRaises(ValueError):
                final_section(body)

    def test_reference_table_remains_unchanged(self):
        payload = plan(self.before, self.before, self.draft, [])
        update = payload["content_updates"][0]
        body = self.before["body"].replace(update["old_str"], update["new_str"], 1)
        self.assertTrue(body.startswith(REF))
        self.assertIn('<col width="200">', body)
        self.assertTrue(verify(self.before, snapshot(fetched(body)), self.draft, payload)["verified"])

    def test_changed_user_script_rejected(self):
        current = snapshot(fetched(self.before["body"].replace("<td>후킹</td><td></td>", "<td>후킹</td><td>사용자 수정</td>")))
        with self.assertRaisesRegex(ValueError, "작성 중 최종 표"):
            plan(self.before, current, self.draft, [])

    def test_unrelated_concurrent_note_preserved(self):
        current = snapshot(fetched(self.before["body"] + "\n추가된 사용자 메모"))
        payload = plan(self.before, current, self.draft, [])
        update = payload["content_updates"][0]
        body = current["body"].replace(update["old_str"], update["new_str"], 1)
        self.assertTrue(verify(current, snapshot(fetched(body)), self.draft, payload)["verified"])

    def test_client_and_topic_conflicts_rejected(self):
        for current in (snapshot(fetched(client="다른 고객")), snapshot(fetched(props={"클라이언트": "전행운", "콘텐츠": "다른 주제"}))):
            with self.subTest(current=current), self.assertRaises(ValueError):
                plan(self.before, current, self.draft, [])

    def test_foreign_context_rejected(self):
        ctx = snapshot(fetched(client="다른 고객", ident="19b5fe85-ea4d-82b3-b3dc-018e28faa105"))
        with self.assertRaisesRegex(ValueError, "다른 클라이언트"):
            prepare(self.before, [ctx], DEFAULT_HEADING, "작성")

    def test_context_parent_relation(self):
        parent_id = "0cf5fe85-ea4d-8230-b77b-0122fffb6656"
        parent = snapshot(fetched(ident=parent_id))
        child = snapshot(fetched(ident="19b5fe85-ea4d-82b3-b3dc-018e28faa105", props={"상위 항목": [parent["url"]]}))
        _, draft = prepare(self.before, [parent, child], DEFAULT_HEADING, "작성")
        self.assertEqual(draft["analysis"]["context_scope"][1]["client"], "전행운")

    def test_existing_field_requires_explicit_scope(self):
        before = snapshot(fetched(self.before["body"].replace("<td>후킹</td><td></td>", "<td>후킹</td><td>사용자 원고</td>")))
        _, draft = prepare(before, [], DEFAULT_HEADING, "후킹 수정")
        draft["script"] = self.draft["script"]
        with self.assertRaisesRegex(ValueError, "기존 후킹"):
            plan(before, before, draft, [])
        self.assertTrue(plan(before, before, draft, ["후킹"])["content_updates"])

    def test_unchanged_rich_text_preserved(self):
        before = snapshot(fetched(self.before["body"].replace("<td>후킹</td><td></td>", "<td>후킹</td><td>**사용자 원고**</td>")))
        _, draft = prepare(before, [], DEFAULT_HEADING, "본문 추가")
        draft["script"] = self.draft["script"] | {"후킹": "사용자 원고"}
        payload = plan(before, before, draft, [])
        self.assertIn("<td>**사용자 원고**</td>", payload["content_updates"][0]["new_str"])

    def test_plain_text_escaping_and_newlines(self):
        for value in ("제목\n\n두 번째", "<td>표가 아닌 말</td>", "*강조* [화자] $100", "경로\\파일", "A&B 비교"):
            with self.subTest(value=value):
                self.assertEqual(plain_cell(encode_cell(value)), value)

    def test_missing_script_rejected(self):
        self.draft["script"]["CTA"] = ""
        with self.assertRaises(ValueError):
            plan(self.before, self.before, self.draft, [])

    def test_scoped_body_edit_preserves_existing_empty_hook(self):
        body = self.before['body'].replace('<td>본문</td><td></td>',
                                           '<td>본문</td><td>사용자 본문</td>')
        before = snapshot(fetched(body))
        _, draft = prepare(before, [], DEFAULT_HEADING, '본문만 추가')
        draft['script'] = {'대제목': '', '후킹': '', '본문': '추가 본문', 'CTA': ''}
        # Only the hook has an exception; other missing fields remain invalid.
        with self.assertRaises(ValueError):
            plan(before, before, draft, ['본문'])
        draft['script'].update({'대제목': '새 대제목', 'CTA': '새 CTA'})
        payload = plan(before, before, draft, ['본문'])
        update = payload['content_updates'][0]
        after = snapshot(fetched(body.replace(update['old_str'], update['new_str'], 1)))
        self.assertTrue(verify(before, after, draft, payload)['verified'])
        self.assertIn('<td>후킹</td><td></td>', update['new_str'])

    def test_empty_hook_cannot_clear_or_replace_a_hook(self):
        for hook in ('', '사용자 후킹'):
            body = self.before['body'].replace('<td>본문</td><td></td>',
                                               '<td>본문</td><td>사용자 본문</td>')
            body = body.replace('<td>후킹</td><td></td>',
                                '<td>후킹</td><td>' + hook + '</td>')
            before = snapshot(fetched(body))
            _, draft = prepare(before, [], DEFAULT_HEADING, '본문 수정')
            draft['script'] = self.draft['script'] | {'후킹': ''}
            with self.subTest(hook=hook), self.assertRaises(ValueError):
                plan(before, before, draft, ['본문', '후킹'] if not hook else ['본문'])

    def test_new_empty_page_still_requires_hook(self):
        self.draft['script']['후킹'] = ''
        with self.assertRaises(ValueError):
            plan(self.before, self.before, self.draft, ['본문'])

    def test_verify_detects_unrelated_edit(self):
        payload = plan(self.before, self.before, self.draft, [])
        update = payload["content_updates"][0]
        body = self.before["body"].replace(update["old_str"], update["new_str"], 1).replace("참고 원문 유지", "원문 삭제")
        result = verify(self.before, snapshot(fetched(body)), self.draft, payload)
        self.assertFalse(result["verified"])
        self.assertFalse(result["checks"]["outside_content_preserved"])

    def test_verify_accepts_notion_br_and_blank_line_formatting(self):
        self.draft["script"]["CTA"] = self.draft["script"]["CTA"] + "\n팔로우해 주세요"
        payload = plan(self.before, self.before, self.draft, [])
        update = payload["content_updates"][0]
        self.assertIn("<br>", update["new_str"])
        body = self.before["body"].replace(update["old_str"], update["new_str"], 1).replace("<br>", "<br />") + "\n\n"
        result = verify(self.before, snapshot(fetched(body)), self.draft, payload)
        self.assertTrue(result["verified"], result["checks"])

    def test_new_empty_xml_cells_match_native_envelope_without_hiding_edits(self):
        body = XML_REF + FINAL.replace(DEFAULT_HEADING + ' {toggle="true"}',
                                      '<toggle heading="h2">\n최종 (A+B+C)').replace('\t<table', '<table') + '</toggle>'
        before = snapshot(fetched(body))
        _, draft = prepare(before, [], DEFAULT_HEADING, '빈 XML 표 작성')
        draft['script'] = {f: '새 ' + f for f in FIELDS}
        payload = plan(before, before, draft, [])
        update = payload['content_updates'][0]
        self.assertIn('<td>\n새 본문\n</td>', update['new_str'])
        saved = before['body'].replace(update['old_str'], update['new_str'], 1)
        self.assertTrue(verify(before, snapshot(fetched(saved)), draft, payload)['verified'])
        changed = saved.replace('새 본문', '사용자 변경 본문', 1)
        self.assertFalse(verify(before, snapshot(fetched(changed)), draft, payload)['verified'])

    def test_noop_after_written(self):
        payload = plan(self.before, self.before, self.draft, [])
        update = payload["content_updates"][0]
        after = snapshot(fetched(self.before["body"].replace(update["old_str"], update["new_str"], 1)))
        _, draft = prepare(after, [], DEFAULT_HEADING, "같은 결과")
        draft["script"] = self.draft["script"]
        self.assertEqual(plan(after, after, draft, [])["content_updates"], [])

    def test_voice_guide_is_in_prompt(self):
        prompt, draft = prepare(self.before, [], DEFAULT_HEADING, "사용자 수정 우선")
        self.assertIn("말투·문장·구조·호흡 가이드", prompt)
        self.assertIn("기계적으로 반복하지 않는다", prompt)
        self.assertEqual(draft["screen_captions"], [])

    def test_captions_are_separate_inside_final_toggle(self):
        self.draft["screen_captions"] = [{"scene": "제도 설명 시", "text": "최대 금액\n핵심 조건"}]
        payload = plan(self.before, self.before, self.draft, [])
        update = payload["content_updates"][0]
        body = self.before["body"].replace(update["old_str"], update["new_str"], 1)
        after = snapshot(fetched(body))
        result = verify(self.before, after, self.draft, payload)
        self.assertTrue(result["verified"])
        self.assertIn("\t### 화면 자막·인서트", body)
        _, _, final = final_section(body)
        self.assertIn("최대 금액<br>핵심 조건", final)
        self.assertNotIn("화면 자막", final.split("</table>")[0])

    def test_caption_user_edit_protected(self):
        self.draft["screen_captions"] = [{"scene": "설명", "text": "사용자 자막"}]
        update = plan(self.before, self.before, self.draft, [])["content_updates"][0]
        after = snapshot(fetched(self.before["body"].replace(update["old_str"], update["new_str"], 1)))
        _, draft = prepare(after, [], DEFAULT_HEADING, "자막 수정")
        draft["script"] = self.draft["script"]
        draft["screen_captions"] = [{"scene": "설명", "text": "변경 자막"}]
        with self.assertRaisesRegex(ValueError, "기존 화면 자막"):
            plan(after, after, draft, [])
        self.assertTrue(plan(after, after, draft, [], True)["content_updates"])

    def test_invalid_caption_rejected(self):
        for captions in ("자막", [{"scene": "설명"}], [{"scene": "설명", "text": ""}]):
            self.draft["screen_captions"] = captions
            with self.subTest(captions=captions), self.assertRaises(ValueError):
                plan(self.before, self.before, self.draft, [])

    def test_notion_empty_line_normalization(self):
        self.draft["screen_captions"] = [{"scene": "설명", "text": "조건"}]
        before = snapshot(fetched(self.before["body"].replace("### 인스타 본문", "<empty-block/>\n### 인스타 본문")))
        _, draft = prepare(before, [], DEFAULT_HEADING, "작성")
        draft["script"] = self.draft["script"]
        draft["screen_captions"] = self.draft["screen_captions"]
        payload = plan(before, before, draft, [])
        update = payload["content_updates"][0]
        body = before["body"].replace(update["old_str"], update["new_str"], 1)
        # A saved older payload contained one extra blank before the explicit marker.
        payload["content_updates"][0]["new_str"] = update["new_str"].replace("<empty-block/>", "\n<empty-block/>")
        self.assertTrue(verify(before, snapshot(fetched(body)), draft, payload)["verified"])


class XmlWriterTests(unittest.TestCase):
    def setUp(self):
        self.before = snapshot(fetched(XML_REF + XML_FINAL + '\n\n### 인스타 본문\n사용자 메모', client="한의사꽃나음"))
        _, self.draft = prepare(self.before, [], XML_HEADING, "시험용 교체")
        self.draft["script"] = {field: "새 " + field for field in FIELDS}
        self.draft["script"]["본문"] += "\n두 번째 줄"
        self.draft["screen_captions"] = [{"scene": "설명", "text": "새 자막"}]

    def after_plan(self, captions=True):
        payload = plan(self.before, self.before, self.draft, list(FIELDS), captions)
        body = self.before["body"]
        for update in payload["content_updates"]:
            body = body.replace(update["old_str"], update["new_str"], 1)
        return payload, snapshot(fetched(body, client="한의사꽃나음"))

    def test_prepare_plan_verify_preserves_wrappers_and_other_regions(self):
        payload, after = self.after_plan()
        self.assertTrue(verify(self.before, after, self.draft, payload)["verified"])
        self.assertTrue(after["body"].startswith(XML_REF))
        self.assertTrue(after["body"].endswith('### 인스타 본문\n사용자 메모'))
        self.assertIn(XML_MEMO + '</toggle>', after["body"])
        self.assertIn('<col width="326.5" />', after["body"])
        self.assertIn('<td>\n<strong>본문</strong>\n</td>\n<td>\n새 본문<br>두 번째 줄\n</td>', after["body"])
        self.assertIn('### 화면 자막\n- 설명: 새 자막\n\n### 촬영 메모', after["body"])
        self.assertNotIn('기존 자막', after["body"])

    def test_existing_fields_require_explicit_scope(self):
        with self.assertRaisesRegex(ValueError, '기존 대제목'):
            plan(self.before, self.before, self.draft, [], True)

    def test_existing_captions_require_explicit_scope(self):
        with self.assertRaisesRegex(ValueError, '--replace-screen-captions'):
            self.after_plan(captions=False)

    def test_duplicate_toggles_rejected_including_mixed_formats(self):
        markdown = FINAL.replace(DEFAULT_HEADING, XML_HEADING)
        for body in (XML_FINAL + '\n' + XML_FINAL, XML_FINAL + '\n' + markdown):
            with self.subTest(body=body), self.assertRaisesRegex(ValueError, '중복'):
                final_section(body, XML_HEADING)

    def test_nested_toggle_closes_at_matching_tag(self):
        nested = '<toggle heading="h3">\n촬영 준비\n메모\n</toggle>\n'
        section = XML_FINAL.replace(XML_MEMO, XML_MEMO + nested)
        body = '앞 메모\n' + section + '\n뒤 메모'
        start, end, result = final_section(body, XML_HEADING)
        self.assertEqual(result, section)
        self.assertEqual(body[:start], '앞 메모\n')
        self.assertEqual(body[end:], '\n뒤 메모')
        with self.assertRaisesRegex(ValueError, '닫는 태그'):
            final_section(section.removesuffix('</toggle>'), XML_HEADING)

    def test_xml_heading_levels(self):
        for level in range(1, 5):
            with self.subTest(level=level):
                section = XML_FINAL.replace('heading="h2"', f'heading="h{level}"', 1)
                self.assertEqual(final_section(section, '#' * level + XML_HEADING[2:])[2], section)

    def test_reference_heading_variants(self):
        for reference in ('## 추가 레퍼런스\n자료\n', XML_REF, REF):
            with self.subTest(reference=reference):
                page = snapshot(fetched(reference + XML_FINAL))
                self.assertEqual(prepare(page, [], XML_HEADING, '시험')[1]['heading'], XML_HEADING)
        with self.assertRaisesRegex(ValueError, '레퍼런스 영역'):
            prepare(snapshot(fetched(XML_FINAL)), [], XML_HEADING, '시험')

    def test_empty_caption_request_preserves_existing_block(self):
        self.draft['screen_captions'] = []
        payload, after = self.after_plan(captions=False)
        self.assertIn(XML_CAPTIONS + XML_MEMO, after['body'])
        self.assertTrue(verify(self.before, after, self.draft, payload)['verified'])

    def test_unchanged_cells_and_captions_are_noop(self):
        _, after = self.after_plan()
        for caption_end in ('\n\n', '\n'):
            with self.subTest(caption_end=caption_end):
                current = copy.deepcopy(after)
                current['body'] = current['body'].replace('새 자막\n\n', '새 자막' + caption_end)
                _, draft = prepare(current, [], XML_HEADING, '같은 결과')
                draft['script'] = self.draft['script']
                draft['screen_captions'] = self.draft['screen_captions']
                self.assertEqual(plan(current, current, draft, [])['content_updates'], [])

    def test_captions_at_toggle_end_and_new_caption_block(self):
        for section in (XML_FINAL.replace(XML_MEMO, ''), XML_FINAL.replace(XML_CAPTIONS, '')):
            with self.subTest(section=section):
                self.before = snapshot(fetched(XML_REF + section, client="한의사꽃나음"))
                _, draft = prepare(self.before, [], XML_HEADING, '시험')
                self.draft['source_section_sha256'] = draft['source_section_sha256']
                payload, after = self.after_plan()
                self.assertTrue(verify(self.before, after, self.draft, payload)['verified'])
                self.assertIn('- 설명: 새 자막', after['body'])

    def test_verify_detects_changed_caption_and_memo(self):
        payload, after = self.after_plan()
        for old, new, check in (('새 자막', '다른 자막', 'screen_captions_match'),
                                ('삼각대·조명·거리 고정.', '삭제', 'planned_content_matches')):
            with self.subTest(check=check):
                changed = copy.deepcopy(after)
                changed['body'] = changed['body'].replace(old, new)
                result = verify(self.before, changed, self.draft, payload)
                self.assertFalse(result['verified'])
                self.assertFalse(result['checks'][check])

    def test_bold_labels_and_escaped_literal_tags(self):
        self.assertEqual(plain_cell('\n <b>항목</b> \n'), '항목')
        self.assertEqual(plain_cell('\n<strong>후킹</strong>\n'), '후킹')
        self.assertEqual(plain_cell('첫 줄<br />다음 줄'), '첫 줄\n다음 줄')
        for text in ('<b>문자 그대로</b>', '<strong>문자 그대로</strong>'):
            with self.subTest(text=text):
                self.assertEqual(plain_cell(encode_cell(text)), text)


if __name__ == "__main__":
    unittest.main()
