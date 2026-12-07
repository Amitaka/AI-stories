import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import kakuyomu_tags

KEY = '<a href="/tags/x" itemprop="keywords"><span>{}</span></a>'
PAGE = ('<h2 id="tagTitle">現代ホラー</h2>\n    <p id="tagCount">1,604作品</p>\n'
        + ''.join(KEY.format(t) for t in ['ホラー', '現代ホラー', '怪異', 'カクヨムオンリー', '怪異', '円城塔賞', 'AI本文利用',
                                           'カクヨムコン11', 'お題フェス11', 'ネット怪談', '怪異', 'ホラー', 'R&amp;B']))


class TagPage(unittest.TestCase):
    def setUp(self):
        kakuyomu_tags._kept.clear()
        self.addCleanup(kakuyomu_tags._kept.clear)
        pause = patch('kakuyomu_tags.PAUSE', 0)
        pause.start(); self.addCleanup(pause.stop)

    def test_a_page_gives_the_count_and_what_its_works_carry_besides(self):
        row = kakuyomu_tags.parse('現代ホラー', PAGE)
        self.assertEqual(row['works'], 1604)
        # The tag itself, where it is posted, contests, events and the AI tags say nothing of a story.
        self.assertEqual(row['near'], [['怪異', 3], ['ホラー', 2], ['ネット怪談', 1], ['R&B', 1]])
        self.assertEqual(kakuyomu_tags.parse('誰も使わない', None), {'tag': '誰も使わない', 'works': 0, 'near': []})
        with self.assertRaises(RuntimeError):
            kakuyomu_tags.parse('現代ホラー', '<html>別的頁面</html>')

    def test_a_survey_asks_once_a_tag_and_says_what_could_not_be_read(self):
        asked = []

        def fetch(tag):
            asked.append(tag)
            if tag == '壊れた':
                raise RuntimeError('連不上カクヨム')
            return None if tag == '誰も使わない' else PAGE

        with patch('kakuyomu_tags.fetch', fetch):
            self.assertIsNone(kakuyomu_tags.known('現代ホラー'))
            rows = kakuyomu_tags.survey([' 現代ホラー ', '誰も使わない', '壊れた', '現代ホラー', '', 'あ' * 41])
            self.assertEqual([(r['tag'], r['works']) for r in rows], [('現代ホラー', 1604), ('誰も使わない', 0), ('壊れた', None)])
            self.assertEqual(rows[2]['problem'], '連不上カクヨム')
            self.assertEqual(kakuyomu_tags.known('現代ホラー')['works'], 1604)
            # What was read is kept; what failed is asked again.
            kakuyomu_tags.survey(['現代ホラー', '誰も使わない', '壊れた'])
        self.assertEqual(asked, ['現代ホラー', '誰も使わない', '壊れた', '壊れた'])


if __name__ == '__main__':
    unittest.main()
