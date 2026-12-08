import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from booklist import book_request, booklist, held
from wishlist import Wishlist


class BooklistTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.rooms = []
        for ident in ('claude', 'gpt', 'grok'):
            stories = Path(self.tmp.name) / ident / 'stories'
            stories.mkdir(parents=True)
            self.rooms.append({'id': ident, 'name': ident.upper(), 'stories': stories})

    def book(self, room: int, folder: str, meta: dict, progress: dict | None = None, review: dict | None = None):
        path = self.rooms[room]['stories'] / folder
        path.mkdir()
        (path / 'meta.json').write_text(json.dumps(meta, ensure_ascii=False), encoding='utf-8')
        if progress:
            (path / 'progress.json').write_text(json.dumps(progress), encoding='utf-8')
        if review:
            (path / 'review.json').write_text(json.dumps(review), encoding='utf-8')

    def test_one_row_a_work_with_everyone_who_has_it(self):
        self.book(0, '20261109-n8715mb', {
            'title': 'AI 小說的辨別方法', 'title_ja': 'AI小説のみわけかた', 'kind': 'syosetu', 'category': '隨筆・評論',
            'summary': '辨別方法。', 'created': '2026-11-09',
            'source': {'ncode': 'N8715MB', 'author': 'みね', 'chapters_covered': [1, 3], 'total_chapters': 5}},
            {'index': 9, 'finished': True}, {'stars': 4.5, 'text': ''})
        self.book(1, '20261112-again', {
            'title': '另一個書名', 'kind': 'syosetu', 'created': '2026-11-12',
            'source': {'url': 'https://ncode.syosetu.com/n8715mb/', 'chapters_covered': [1, 5], 'total_chapters': 6}},
            {'index': 3, 'finished': False})
        self.book(1, '20261101-own', {'title': '自己寫的', 'kind': 'original', 'created': '2026-11-20'})
        self.book(2, '20261110-kakuyomu-123', {'title': '沼男', 'kind': 'kakuyomu', 'created': '2026-11-10',
                                              'source': {'work_id': '123'}})
        rows = booklist(self.rooms)
        self.assertEqual([r['key'] for r in rows], ['syosetu:n8715mb', 'kakuyomu:123'])
        first = rows[0]
        self.assertEqual((first['title'], first['title_ja'], first['author'], first['category'], first['total']),
                         ('AI 小說的辨別方法', 'AI小説のみわけかた', 'みね', '隨筆・評論', 6))
        self.assertEqual(first['url'], 'https://ncode.syosetu.com/n8715mb/')
        self.assertEqual(first['holders'], [
            {'id': 'claude', 'name': 'CLAUDE', 'story': '20261109-n8715mb', 'covered': 3, 'heard': 'finished', 'stars': 4.5},
            {'id': 'gpt', 'name': 'GPT', 'story': '20261112-again', 'covered': 5, 'heard': 'started', 'stars': 0}])
        self.assertEqual(rows[1]['holders'][0]['heard'], 'new')
        self.assertEqual(rows[1]['url'], 'https://kakuyomu.jp/works/123')
        self.assertEqual(book_request(first), '我想聽《AI小説のみわけかた》 https://ncode.syosetu.com/n8715mb/')
        self.assertEqual(book_request(rows[1]), '我想聽《沼男》 https://kakuyomu.jp/works/123')

    def test_put_aside_books_join_the_list(self):
        self.book(2, '20261110-kakuyomu-123', {'title': '沼男', 'kind': 'kakuyomu', 'created': '2026-11-10',
                                              'source': {'work_id': '123'}})
        Wishlist(self.rooms[0]['stories']).add('沼男的選擇', 'カクヨム・連載中・122話', '還算本人嗎？', 'https://kakuyomu.jp/works/123')
        Wishlist(self.rooms[1]['stories']).add('骨纏', 'カクヨム・連載中・13話', '怪談報告', 'https://kakuyomu.jp/works/456')
        Wishlist(self.rooms[1]['stories']).add('雨夜的燈塔', '原創・怪談', '只剩一個人守著的燈。')
        # Her own shelf crosses the book off her own list, not off the others'.
        Wishlist(self.rooms[2]['stories']).add('沼男', '', '', 'https://kakuyomu.jp/works/123')
        rows = {r['key']: r for r in booklist(self.rooms)}
        self.assertEqual(sorted(rows), ['kakuyomu:123', 'kakuyomu:456'])
        told = rows['kakuyomu:123']
        self.assertEqual((told['title'], [h['id'] for h in told['holders']], told['wishers']),
                         ('沼男', ['grok'], [{'id': 'claude', 'name': 'CLAUDE'}]))
        new = rows['kakuyomu:456']
        self.assertEqual((new['title'], new['summary'], new['meta'], new['holders'], new['wishers']),
                         ('骨纏', '怪談報告', 'カクヨム・連載中・13話', [], [{'id': 'gpt', 'name': 'GPT'}]))
        self.assertEqual(book_request(new), '我想聽《骨纏》 https://kakuyomu.jp/works/456')

    def test_candidate_cards_learn_who_has_told_a_work(self):
        self.book(2, '20261110-kakuyomu-123', {'title': '沼男', 'kind': 'kakuyomu', 'created': '2026-11-10',
                                              'source': {'work_id': '123', 'chapters_covered': [1, 12]}},
                  {'index': 4, 'finished': False}, {'stars': 4, 'text': ''})
        self.book(0, '20261109-n8715mb', {'title': '辨別方法', 'kind': 'syosetu', 'source': {'ncode': 'N8715MB'}})
        Wishlist(self.rooms[1]['stories']).add('骨纏', '', '', 'https://kakuyomu.jp/works/456')
        # The address as she wrote it on the card: an episode page, capitals, no slash at the end.
        urls = ['https://kakuyomu.jp/works/123/episodes/9', 'https://ncode.syosetu.com/N8715MB',
                'https://kakuyomu.jp/works/456', 'https://kakuyomu.jp/works/789', '', None]
        found = held(self.rooms, urls)
        self.assertEqual(sorted(found), sorted(urls[:3]))
        self.assertEqual(found[urls[0]], {'holders': [
            {'id': 'grok', 'name': 'GROK', 'story': '20261110-kakuyomu-123', 'covered': 12, 'heard': 'started', 'stars': 4}],
            'wishers': []})
        self.assertEqual([h['id'] for h in found[urls[1]]['holders']], ['claude'])
        self.assertEqual(found[urls[2]], {'holders': [], 'wishers': [{'id': 'gpt', 'name': 'GPT'}]})

    def test_a_missing_or_broken_shelf_is_skipped(self):
        self.book(0, 'broken', {})
        (self.rooms[0]['stories'] / 'broken' / 'meta.json').write_text('{', encoding='utf-8')
        self.rooms.append({'id': 'gone', 'name': 'GONE', 'stories': Path(self.tmp.name) / 'gone'})
        self.assertEqual(booklist(self.rooms), [])


if __name__ == '__main__':
    unittest.main()
