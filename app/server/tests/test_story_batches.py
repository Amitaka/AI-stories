import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import story
from story import BATCHES_FILE, load_story

MINUTE = 60


class FetchBatchesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'book'
        (self.path / 'parts').mkdir(parents=True)
        (self.path / 'meta.json').write_text(json.dumps({'title': '書', 'kind': 'syosetu'}), encoding='utf-8')
        self.times: dict[str, float] = {}

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, minute: float):
        number = len(self.times) + 1
        name = f'{number:02d}.txt'
        (self.path / 'parts' / name).write_text(f'# 第{number}段 | 第{number}段\n\nこんにちは。\n你好。\n', encoding='utf-8')
        self.times[name] = minute * MINUTE

    def load(self):
        with patch.object(story, '_created', lambda f: self.times[f.name]):
            return load_story(self.path)

    def test_continuations_after_a_long_pause_start_new_batches(self):
        for minute in (0, 2, 4, 3, 5, 130, 131, 133, 134, 135, 400):
            self.add(minute)
        book = self.load()
        self.assertEqual(book.batches, [1, 6, 11])
        self.assertEqual(book.summary()['batches'], [1, 6, 11])
        saved = json.loads((self.path / BATCHES_FILE).read_text(encoding='utf-8'))
        self.assertEqual(saved, {'starts': [1, 6, 11], 'parts': 11, 'at': 400 * MINUTE})

    def test_short_continuations_pile_up_in_one_batch_until_it_is_full(self):
        # A serial caught up with its source: one part per session after the first book.
        for minute in (0, 1, 2, 3, 4, 200, 400, 600, 800, 1000, 1200, 1400):
            self.add(minute)
            self.load()
        self.assertEqual(self.load().batches, [1, 6, 11])

    def test_a_short_first_book_takes_the_continuation_in(self):
        for minute in (0, 1, 200, 201, 202, 203, 400):
            self.add(minute)
        self.assertEqual(self.load().batches, [1, 7])

    def test_recorded_batches_survive_lost_creation_times(self):
        for minute in (0, 1, 2, 3, 4, 200):
            self.add(minute)
        self.assertEqual(self.load().batches, [1, 6])
        # A fresh checkout gives every file the same creation time; the record keeps the grouping.
        self.times = {name: 1000 * MINUTE for name in self.times}
        for _ in range(4):
            self.add(1000)
        self.assertEqual(self.load().batches, [1, 6])
        self.add(1090)
        self.assertEqual(self.load().batches, [1, 6, 11])

    def test_a_rewritten_part_does_not_pull_the_next_continuation_into_its_batch(self):
        for minute in (0, 1, 2, 3, 4, 200, 201, 202, 203, 204):
            self.add(minute)
        self.assertEqual(self.load().batches, [1, 6])
        # Part 7 is rewritten long after: a new file, created minutes before the continuation.
        self.times['07.txt'] = 500 * MINUTE
        self.assertEqual(self.load().batches, [1, 6])
        self.add(506)
        self.add(508)
        self.assertEqual(self.load().batches, [1, 6, 11])
        # And the continuation's own parts still count for the one after it.
        self.add(515)
        self.assertEqual(self.load().batches, [1, 6, 11])

    def test_a_record_without_its_time_gets_one_before_the_next_rewrite(self):
        for minute in (0, 1, 2, 3, 4, 200, 201, 202, 203, 204):
            self.add(minute)
        (self.path / BATCHES_FILE).write_text('{"starts": [1, 6], "parts": 10}', encoding='utf-8')
        self.load()
        self.assertEqual(json.loads((self.path / BATCHES_FILE).read_text(encoding='utf-8'))['at'], 204 * MINUTE)
        self.times['07.txt'] = 500 * MINUTE
        self.add(506)
        self.assertEqual(self.load().batches, [1, 6, 11])

    def test_parts_written_one_by_one_join_the_current_batch(self):
        for minute in (0, 1, 2, 3):
            self.add(minute)
        self.assertEqual(self.load().batches, [1])
        self.add(5)
        self.assertEqual(self.load().batches, [1])
        self.add(300)
        self.add(306)
        self.assertEqual(self.load().batches, [1, 6])

    def test_the_hundredth_part_follows_the_ninety_ninth(self):
        for _ in range(99):
            self.add(0)
        for number in (100, 101):
            name = f'{number}.txt'
            (self.path / 'parts' / name).write_text(f'# 第{number}段 | 第{number}段\n\nこんにちは。\n你好。\n', encoding='utf-8')
            self.times[name] = 200 * MINUTE
        book = self.load()
        self.assertEqual([s.heading['zh'] for s in book.segments][-3:], ['第99段', '第100段', '第101段'])
        self.assertEqual(book.batches, [1, 100])

    def test_removed_parts_drop_their_batches_and_bad_records_are_rebuilt(self):
        for minute in (0, 100, 200):
            self.add(minute)
        (self.path / BATCHES_FILE).write_text('{"starts": [1, 2, 3], "parts": 3}', encoding='utf-8')
        self.assertEqual(self.load().batches, [1, 2, 3])
        (self.path / 'parts' / '03.txt').unlink()
        del self.times['03.txt']
        self.assertEqual(self.load().batches, [1, 2])
        with patch.object(story, 'BATCH_MIN_PARTS', 1):
            (self.path / BATCHES_FILE).write_text('{"starts": [2], "parts": 1}', encoding='utf-8')
            self.assertEqual(self.load().batches, [1, 2])


if __name__ == '__main__':
    unittest.main()
