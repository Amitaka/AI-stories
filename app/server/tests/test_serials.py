import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from serials import CHECK_SECONDS, SerialWatch
from story import Library


class SerialWatchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.stories = Path(self.tmp.name)
        self.library = Library(self.stories)
        self.asked = []
        self.chapters = 33
        self.watch = SerialWatch(self.stories, lookup=self.lookup)

    def lookup(self, kind, code):
        self.asked.append((kind, code))
        if isinstance(self.chapters, Exception):
            raise self.chapters
        return self.chapters

    def book(self, folder='serial', kind='kakuyomu', status='ongoing', covered=32, total=32, written=1000):
        path = self.stories / folder
        (path / 'parts').mkdir(parents=True, exist_ok=True)
        source = {'work_id': '123'} if kind == 'kakuyomu' else {'ncode': 'n1234ab'}
        meta = {'title': folder, 'kind': kind, 'status': status,
                'source': {**source, 'chapters_covered': [1, covered], 'total_chapters': total}}
        if kind == 'original':
            del meta['source']
        (path / 'meta.json').write_text(json.dumps(meta, ensure_ascii=False), encoding='utf-8')
        (path / 'parts' / '01.txt').write_text('[calm]\nはい。\n好。\n', encoding='utf-8')
        os.utime(path / 'meta.json', (written, written))
        os.utime(path / 'parts' / '01.txt', (written, written))

    def total(self, folder='serial'):
        book = {**self.library.get(folder).meta, 'id': folder}
        return self.watch.apply([book])[0]['source']['total_chapters']

    def test_caught_up_serial_gets_the_new_episode_count(self):
        self.book()
        self.assertEqual(self.total(), 32)
        self.assertEqual(self.watch.check(self.library, now=2000), ['serial'])
        self.assertEqual(self.asked, [('kakuyomu', '123')])
        self.assertEqual(self.total(), 33)
        # The book's own meta is left as she wrote it.
        self.assertEqual(self.library.get('serial').meta['source']['total_chapters'], 32)
        self.assertEqual(SerialWatch(self.stories).apply([{**self.library.get('serial').meta, 'id': 'serial'}])[0]
                         ['source']['total_chapters'], 33)

    def test_only_caught_up_serials_are_asked_about(self):
        self.book('behind', covered=10, total=32)
        self.book('over', status='complete')
        self.book('own', kind='original')
        self.book('narou', kind='syosetu')
        self.assertEqual(self.watch.check(self.library, now=2000), ['narou'])
        self.assertEqual(self.asked, [('syosetu', 'n1234ab')])

    def test_asked_again_only_after_a_while(self):
        self.book()
        self.chapters = 32
        self.assertEqual(self.watch.check(self.library, now=2000), [])
        self.watch.check(self.library, now=2000 + CHECK_SECONDS - 1)
        self.assertEqual(len(self.asked), 1)
        self.chapters = 34
        self.assertEqual(self.watch.check(self.library, now=2000 + CHECK_SECONDS), ['serial'])
        self.assertEqual(self.total(), 34)
        # New episodes are waiting: nothing to ask until she has told them.
        self.watch.check(self.library, now=2000 + 3 * CHECK_SECONDS)
        self.assertEqual(len(self.asked), 2)

    def test_a_failed_request_keeps_the_last_count_and_waits(self):
        self.book()
        self.chapters = RuntimeError('HTTP 503')
        self.assertEqual(self.watch.check(self.library, now=2000), [])
        self.assertEqual(self.total(), 32)
        self.watch.check(self.library, now=2100)
        self.assertEqual(len(self.asked), 1)

    def test_meta_written_after_the_check_wins(self):
        self.book()
        self.watch.check(self.library, now=2000)
        self.book(covered=33, total=33, written=3000)
        self.assertEqual(self.total(), 33)
        self.chapters = 35
        self.assertEqual(self.watch.check(self.library, now=2000 + CHECK_SECONDS), ['serial'])
        self.assertEqual(self.total(), 35)


if __name__ == '__main__':
    unittest.main()
