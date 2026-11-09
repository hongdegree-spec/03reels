import html
import re
import unittest

from reference_text import SPEECH_FIELDS, display_original, encode_original, original_text, speech_sections


class ReferenceTextTests(unittest.TestCase):
    def test_unsegmented_speech_is_complete_and_analysis_is_not_copied(self):
        text = '  어색한 오인식도 그대로.\n후킹! 끝?  '
        result = speech_sections({'transcript': text, 'title': '메타 제목', 'hook': 'AI 분석', 'cta': 'AI CTA'})
        self.assertEqual(result['본문'], text)
        self.assertEqual(''.join(result.values()), text)
        self.assertEqual([result[k] for k in ('대제목', '후킹', 'CTA')], ['', '', ''])

    def test_partition_must_keep_every_character_in_order(self):
        parts = dict(zip(SPEECH_FIELDS, ['', '후킹? ', '몸통 그대로.\n', '댓글 남겨주세요.']))
        text = ''.join(parts.values())
        self.assertEqual(speech_sections({'transcript': text, 'speech_sections': parts}), parts)
        for altered in [dict(parts, 본문='몸통 요약'), dict(parts, 후킹=''), dict(parts, CTA=parts['본문'] + parts['CTA']), dict(parts, 후킹=parts['본문'], 본문=parts['후킹'])]:
            with self.subTest(altered=altered), self.assertRaises(ValueError):
                speech_sections({'transcript': text, 'speech_sections': altered})

    def test_caption_escaping_roundtrips_keywords_and_literal_markup(self):
        text = '키워드_원문 #세탁실 🧺\n\n<tag> &amp; [링크] *강조* \\그대로\n'
        encoded = encode_original(text)
        decoded = encoded.replace('<br>', '\n')
        decoded = re.sub(r'\\([\\*_~`$\[\]{}|^])', r'\1', decoded)
        self.assertEqual(html.unescape(decoded), text)
        self.assertNotIn('<tag>', encoded)

    def test_missing_speech_never_uses_caption_as_speech(self):
        self.assertEqual(speech_sections({'caption': '본문만 있음'})['본문'], '')
        self.assertEqual(original_text({}, 'caption'), '')
        with self.assertRaises(ValueError): original_text({'caption': ['요약']}, 'caption')

    def test_unicode_separators_remain_visible_without_mutating_original(self):
        text = '첫줄\u2028다음줄\u2029새문단'
        self.assertEqual(original_text({'caption': text}, 'caption'), text)
        self.assertEqual(display_original(text), '첫줄\n다음줄\n\n새문단')
        self.assertEqual(encode_original(text), '첫줄<br>다음줄<br><br>새문단')

    def test_crlf_and_cr_use_stable_display_while_source_is_retained(self):
        text = '캡션\r\n\r\n다음줄\r끝'
        self.assertEqual(original_text({'caption': text}, 'caption'), text)
        self.assertEqual(display_original(text), '캡션\n\n다음줄\n끝')
        self.assertEqual(encode_original(text), '캡션<br><br>다음줄<br>끝')

    def test_caption_list_markers_are_explicit_in_markdown_encoding(self):
        text = '- 첫 정보\n\n- 둘째 정보\n  + 추가 정보'
        self.assertEqual(encode_original(text), r'\- 첫 정보<br><br>\- 둘째 정보<br>  \+ 추가 정보')
        self.assertEqual(original_text({'caption': text}, 'caption'), text)

    def test_notion_zero_width_space_display_keeps_source_and_emoji_joiners(self):
        text = '\u200b비염약\n\u200b졸림 👩\u200d⚕️ 단어\u200c연결'
        visible = '비염약\n졸림 👩\u200d⚕️ 단어\u200c연결'
        self.assertEqual(display_original(text), visible)
        self.assertEqual(original_text({'caption': text}, 'caption'), text)
        self.assertEqual(encode_original(text), visible.replace('\n', '<br>'))


if __name__ == '__main__': unittest.main()
