import unittest
from datetime import datetime
from zoneinfo import ZoneInfo
from research_credit_cards import keyword_report

class KeywordTests(unittest.TestCase):
    def test_rank_verified_qualifying_views_not_unknown_or_old(self):
        day = datetime.now(ZoneInfo('Asia/Seoul')).date().isoformat()
        rows = [dict(sources=['keyword:A'],views=620000,published=day),dict(sources=['keyword:B'],views=900000,published='2020-01-01'),dict(sources=['keyword:C'],views=None,published=day)]
        result = keyword_report(rows, ['A', 'B', 'C'])
        self.assertEqual(result[0]['검색어'], 'A')
        self.assertEqual(result[0]['50만 이상 통과'], 1)
        self.assertEqual(result[1]['30만 이상 통과'], 0)
        self.assertEqual(result[2]['평가'], '검증 대기')

if __name__ == '__main__':
    unittest.main()
