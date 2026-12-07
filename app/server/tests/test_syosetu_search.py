"""Narou search keeps book/manga adaptations and drops only anime-adapted works."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PROJECT / 'tools'))
import syosetu


def row(ncode, title, story='', keyword=''):
    return {'ncode': ncode, 'title': title, 'writer': 'w', 'genre': 201, 'story': story,
            'keyword': keyword, 'general_all_no': 20, 'length': 1, 'end': 1,
            'global_point': 500000, 'novel_type': 1}


class AnimeExclusionTests(unittest.TestCase):
    def search(self, rows, **kw):
        calls = []
        def api(params):
            calls.append(params)
            return (rows if params['st'] == 1 else []), len(rows)
        with patch.object(syosetu, '_api', api), patch.object(syosetu, '_anime_ncodes', {'n1111aa'}):
            result = syosetu.search(limit=10, exclude_anime=True, **kw)
        return [n['ncode'] for n in result['novels']], calls

    def test_only_anime_adapted_works_are_dropped(self):
        codes, calls = self.search([
            row('n1111aa', '有名作', '動畫化沒寫在簡介'),
            row('n2222bb', '【書籍化・コミカライズ】名作', '書籍第3巻発売中'),
            row('n3333cc', '別作', 'TVアニメ化決定！'),
            row('n4444dd', '漫畫作', 'コミックス1巻発売', 'アニメ好き主人公'),
        ])
        self.assertEqual(codes, ['n2222bb', 'n4444dd'])
        notword = calls[0]['notword']
        self.assertIn('アニメ化', notword)
        self.assertNotIn('書籍', notword)
        self.assertNotIn('コミカライズ', notword)

    def test_bundled_anime_list_covers_big_works_that_never_mention_it(self):
        syosetu._anime_ncodes = None
        codes = syosetu.anime_ncodes()
        for ncode in ('n9669bk', 'n6316bn', 'n4830bu', 'n8356ga'):  # 無職転生, 転スラ, 本好き, サイレント・ウィッチ
            self.assertIn(ncode, codes)
        self.assertNotIn('n8406bm', codes)  # 戦国小町苦労譚: books and manga only

    def test_cli_flag(self):
        with patch.object(syosetu, 'search', return_value={'novels': []}) as search:
            self.assertEqual(syosetu.main(['search', '--exclude-anime']), 0)
        self.assertTrue(search.call_args.kwargs['exclude_anime'])


if __name__ == '__main__':
    unittest.main()
