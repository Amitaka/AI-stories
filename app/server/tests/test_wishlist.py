import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from wishlist import Wishlist, wish_memory, wish_note, wish_request


class WishlistTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.stories = Path(self.tmp.name)
        self.wishes = Wishlist(self.stories)

    def book(self, folder: str, meta: dict):
        (self.stories / folder).mkdir()
        (self.stories / folder / 'meta.json').write_text(json.dumps(meta, ensure_ascii=False), encoding='utf-8')

    def test_put_aside_newest_first_and_once(self):
        self.wishes.add('沼男的選擇', 'カクヨム・連載中・122話', '還算本人嗎？', 'https://kakuyomu.jp/works/123')
        self.wishes.add('雨夜的燈塔', '原創・怪談', '只剩一個人守著的燈。')
        again = self.wishes.add('沼男（改名）', '', '', 'https://kakuyomu.jp/works/123/episodes/9')
        self.assertEqual(again['id'], 'kakuyomu:123')
        self.assertEqual([r['id'] for r in self.wishes.items()], ['kakuyomu:123', 'title:雨夜的燈塔'])
        self.assertEqual(Wishlist(self.stories).items()[0]['title'], '沼男（改名）')

    def test_only_the_two_sites_keep_an_address(self):
        entry = self.wishes.add('甲', '', '', 'https://example.com/n1234ab/')
        self.assertEqual((entry['url'], entry['id']), ('', 'title:甲'))
        with self.assertRaises(ValueError):
            self.wishes.add('  ')

    def test_remove(self):
        self.wishes.add('甲')
        self.assertTrue(self.wishes.remove('title:甲'))
        self.assertFalse(self.wishes.remove('title:甲'))
        self.assertEqual(self.wishes.items(), [])

    def test_a_book_on_the_shelf_is_crossed_off(self):
        self.wishes.add('康德醒來', 'なろう・已完結・25話', '', 'https://ncode.syosetu.com/N1234AB/')
        self.wishes.add('雨夜的燈塔', '原創')
        self.wishes.add('還沒寫的')
        self.book('20261121-kant', {'title': '康德在現代日本醒來', 'kind': 'syosetu', 'source': {'ncode': 'n1234ab'}})
        self.book('20261121-light', {'title': '雨夜的燈塔', 'kind': 'original'})
        self.assertEqual([r['title'] for r in self.wishes.items()], ['還沒寫的'])
        self.assertEqual(len(json.loads(self.wishes.path.read_text(encoding='utf-8'))['items']), 1)

    def test_note_and_request(self):
        self.assertEqual(wish_note([]), '')
        novel = self.wishes.add('沼男的選擇', 'カクヨム・連載中・122話', '還算本人嗎？', 'https://kakuyomu.jp/works/123')
        idea = self.wishes.add('雨夜的燈塔', '原創・怪談', '只剩一個人守著的燈。')
        note = wish_note(self.wishes.items())
        self.assertIn('## 使用者記下想聽的書', note)
        self.assertIn('《沼男的選擇》（カクヨム・連載中・122話）：還算本人嗎？ https://kakuyomu.jp/works/123', note)
        self.assertEqual(wish_request(novel), '我想聽之前記下的《沼男的選擇》 https://kakuyomu.jp/works/123')
        self.assertEqual(wish_request(idea), '我想聽之前記下的原創《雨夜的燈塔》：只剩一個人守著的燈。')

    def test_memory_for_small_talk_has_no_links(self):
        self.assertEqual(wish_memory([]), '')
        self.wishes.add('沼男的選擇', 'カクヨム・連載中・122話', '還算本人嗎？', 'https://kakuyomu.jp/works/123')
        note = wish_memory(self.wishes.items())
        self.assertIn('## 使用者記下想聽的書', note)
        self.assertIn('- 《沼男的選擇》（カクヨム・連載中・122話）：還算本人嗎？；', note)
        self.assertIn('「想聽的書」可以直接點', note)
        self.assertNotIn('kakuyomu.jp', note)
        self.assertNotIn('<books>', note)


if __name__ == '__main__':
    unittest.main()
