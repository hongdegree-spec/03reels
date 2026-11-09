import re
import json
import unittest

from delivery import reference_block
from reference_text import display_original
from reel_writer import plain_cell


class ReferenceXmlTests(unittest.TestCase):
    def setUp(self):
        self.item = {'url': 'https://www.instagram.com/reel/example/',
                     'views': '미확인', 'published_at': '미확인'}
        self.selected = {'label': '비교', 'reason': '별도 분석',
                         'caption_summary': '요약', 'structure': {}}

    def test_current_containers_preserve_caption_and_speech(self):
        caption = '본문 & 조건\n\n- #태그_원문 🍔'
        speech = '첫 문장. 다음 문장.'
        block = reference_block(self.item, {'caption': caption, 'transcript': speech},
                                self.selected, xml_toggle=True)
        self.assertTrue(block.startswith('<toggle heading="h2">\n'))
        self.assertNotIn('{toggle=', block)
        self.assertNotIn('\n\t', block)
        tables = re.findall(r'<table>.*?</table>', block, re.S)
        self.assertEqual(len(tables), 3)
        cell = re.search(r'<td>릴스 본문\(원문\)</td><td>(.*?)</td>', tables[0], re.S)[1]
        self.assertEqual(plain_cell(cell).replace('\\-', '-'), display_original(caption))
        self.assertIn(speech, tables[1])
        self.assertNotIn('별도 분석', tables[0] + tables[1])
        self.assertIn('별도 분석', tables[2])
        backup = re.search(r'```json\n(.*?)\n```', block, re.S)[1]
        self.assertEqual(json.loads(backup), {'caption': caption, 'transcript': speech})

    def test_invalid_speech_partition_still_fails(self):
        extraction = {'caption': '원문', 'transcript': '실제 음성',
                      'speech_sections': {'대제목': '', '후킹': '', '본문': '변경된 음성', 'CTA': ''}}
        with self.assertRaises(ValueError):
            reference_block(self.item, extraction, self.selected, xml_toggle=True)

    def test_legacy_output_remains_available(self):
        block = reference_block(self.item, {'caption': '', 'transcript': ''}, self.selected)
        self.assertTrue(block.startswith('## 레퍼런스분석(비교) {toggle="true"}'))

    def test_long_native_caption_keeps_every_character_within_api_limit(self):
        from reference_originals import cell_rich
        original = '🍔' * 1500 + '\n* 원문 목록\n' + '가' * 800
        parts = cell_rich(original)
        self.assertEqual(''.join(p['text']['content'] for p in parts), original)
        self.assertTrue(all(len(p['text']['content'].encode('utf-16-le')) // 2 <= 2000
                            for p in parts))
        with self.assertRaises(ValueError):
            cell_rich('가' * 100001)


if __name__ == '__main__':
    unittest.main()
