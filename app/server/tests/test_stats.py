"""Listening time from recordings played to their end, and the room's numbers."""
import datetime
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stats import ListenLog, TOPICS, book_state, compute, split_topics
from voice_file import VOICE_EXT, encode_voice, voice_seconds
import test_characters

TODAY = datetime.date(2026, 11, 25)



class ListenLogTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.log = ListenLog(self.root)

    def test_a_line_counts_once_however_often_it_is_heard(self):
        self.assertTrue(self.log.heard_line('book', '書', 3, 4.0))
        self.assertFalse(self.log.heard_line('book', '書', 3, 4.0))
        self.assertTrue(self.log.heard_line('book', '書', 4, 2.5))
        self.assertTrue(self.log.heard_line('book', '書', 9, 1.0))
        book = self.log.read()['books']['book']
        self.assertEqual(book['lines'], [[3, 4], [9, 9]])
        self.assertEqual(book['seconds'], 7.5)
        self.assertEqual(sum(self.log.read()['days'].values()), 7.5)

    def test_an_unreadable_recording_is_not_counted(self):
        self.assertEqual(voice_seconds(self.root / 'missing.ogg'), 0)
        self.assertFalse(self.log.heard_line('book', '書', 0, 0))
        self.assertEqual(self.log.read()['books'], {})

    def test_chat_voice_counts_once_per_line_and_per_mode(self):
        self.assertTrue(self.log.heard_voice('talk', 'aaaaaaaaaaaa', 3))
        self.assertFalse(self.log.heard_voice('talk', 'aaaaaaaaaaaa', 3))
        self.assertTrue(self.log.heard_voice('discuss', 'bbbbbbbbbbbb', 2))
        self.assertFalse(self.log.heard_voice('nowhere', 'cccccccccccc', 2))
        self.assertEqual(self.log.read()['voice'], {'talk': 3, 'discuss': 2})

    def test_topics_only_from_the_list(self):
        notes, topics = split_topics('## 關於使用者\n喜歡貓。\n\n話題：遊戲、 飲食，亂寫的、遊戲')
        self.assertEqual(notes, '## 關於使用者\n喜歡貓。')
        self.assertEqual(topics, ['遊戲', '飲食'])
        self.assertEqual(split_topics('## 關於使用者\n喜歡貓。'), ('## 關於使用者\n喜歡貓。', []))
        self.log.add_topics(topics + ['亂寫的'])
        self.log.add_topics(['遊戲'])
        self.assertEqual(self.log.read()['topics'], {'遊戲': 2, '飲食': 1})
        self.assertIn('其他', TOPICS)


class BookStateTests(unittest.TestCase):
    def state(self, told=None, progress=None, segments=200, **meta):
        return book_state({'id': 'b', 'segments': segments, 'progress': progress, **meta}, told, TODAY)

    def test_never_opened(self):
        self.assertIsNone(self.state())

    def test_only_the_opening(self):
        self.assertEqual(self.state({'furthest': 10, 'times': 0, 'last': '2026-11-01'})['state'], 'sampled')

    def test_unfinished_recent_or_left(self):
        self.assertEqual(self.state({'furthest': 80, 'times': 0, 'last': '2026-11-20'})['state'], 'listening')
        left = self.state({'furthest': 79, 'times': 0, 'last': '2026-11-01'})
        self.assertEqual((left['state'], left['detail']), ('dropped', '聽到 40%'))

    def test_heard_to_the_end(self):
        told = {'furthest': 199, 'times': 2, 'last': '2026-10-01'}
        self.assertEqual(self.state(told)['state'], 'complete')
        source = {'chapters_covered': [1, 12], 'total_chapters': 12}
        self.assertEqual(self.state(told, kind='syosetu', source=source)['state'], 'complete')

    def test_more_of_the_original_not_told(self):
        source = {'chapters_covered': [1, 12], 'total_chapters': 96}
        old = self.state({'furthest': 199, 'times': 1, 'last': '2026-10-01'}, kind='syosetu', source=source)
        self.assertEqual((old['state'], old['detail']), ('stalled', '聽到第 12 話，原作有 96 話'))
        new = self.state({'furthest': 199, 'times': 1, 'last': '2026-11-24'}, kind='syosetu', source=source)
        self.assertEqual(new['state'], 'following')

    def test_new_parts_not_heard(self):
        state = self.state({'furthest': 99, 'times': 1, 'last': '2026-10-01'})
        self.assertEqual((state['state'], state['detail']), ('stalled', '新寫的後續還沒聽'))


class RoomStatsTests(unittest.TestCase):
    # The two-room player of the character tests, without running those tests again.
    setUp = test_characters.CharacterTests.setUp

    def base(self):
        return '/c/claude/api'

    def record(self):
        """Play line 0, then store it the way the worker does: the test engine only copies the WAV."""
        response = self.client.get(f'{self.base()}/stories/example/audio/0')
        claude = self.root / 'characters/claude'
        for path in (claude / 'output/stories/example').rglob('*' + VOICE_EXT):
            encode_voice(claude / 'voice_reference/voice.wav', path)
        return response

    def test_heard_lines_become_listening_time(self):
        base = self.base()
        self.assertEqual(self.record().status_code, 200)
        first = self.client.post(f'{base}/stats/heard', json={'story_id': 'example', 'index': 0})
        self.assertEqual(first.json(), {'counted': True})
        again = self.client.post(f'{base}/stats/heard', json={'story_id': 'example', 'index': 0})
        self.assertEqual(again.json(), {'counted': False})
        self.assertEqual(self.client.post(f'{base}/stats/heard', json={'story_id': 'example', 'index': 5}).status_code, 400)
        self.client.post(f'{base}/stories/example/progress', json={'index': 0, 'total': 1, 'finished': False, 'seq': 1})
        data = self.client.get(f'{base}/stats').json()
        # The test voice is 4800 frames at 48 kHz.
        log = json.loads((self.root / 'characters/claude/stories/_talk/listening.json').read_text(encoding='utf-8'))
        self.assertEqual(log['books']['example']['seconds'], 0.1)
        self.assertEqual(log['books']['example']['lines'], [[0, 0]])
        self.assertEqual(data['books']['listening'], 1)
        self.assertEqual(data['books']['heard'], 1)
        self.assertEqual(data['categories'][0]['name'], '其他')
        # Another room keeps its own numbers.
        other = self.client.get('/c/gpt/api/stats').json()
        self.assertEqual(other['books']['heard'], 0)
        self.assertEqual(other['time']['total'], 0)

    def test_what_was_heard_before_the_log_is_seeded_once(self):
        base = self.base()
        self.record()
        self.client.post(f'{base}/stories/example/progress', json={'index': 0, 'total': 1, 'finished': False, 'seq': 1})
        path = self.root / 'characters/claude/stories/_talk/listening.json'
        self.assertFalse(path.exists())
        self.client.get(f'{base}/stats')
        log = json.loads(path.read_text(encoding='utf-8'))
        self.assertTrue(log['seeded'])
        self.assertEqual(log['books']['example'], {'title': 'Example', 'lines': [[0, 0]], 'seconds': 0.1})
        self.assertEqual(log['days'], {})
        # Hearing the seeded line again adds nothing.
        self.assertEqual(self.client.post(f'{base}/stats/heard', json={'story_id': 'example', 'index': 0}).json(),
                         {'counted': False})

    def test_clearing_empties_the_numbers_and_the_place_in_each_book(self):
        base = self.base()
        self.record()
        self.client.post(f'{base}/stories/example/progress', json={'index': 0, 'total': 1, 'finished': False, 'seq': 1})
        self.client.get(f'{base}/stats')
        path = self.root / 'characters/claude/stories/_talk/listening.json'
        self.assertTrue(json.loads(path.read_text(encoding='utf-8'))['books'])
        self.assertEqual(self.client.delete(f'{base}/stats').json(), {'ok': True})
        # Where he stood with the book goes too, and nothing is counted back in from it.
        data = self.client.get(f'{base}/stats').json()
        self.assertEqual(data['time']['total'], 0)
        self.assertEqual((data['books']['heard'], data['books']['listening'], data['categories']), (0, 0, []))
        self.assertFalse((self.root / 'characters/claude/stories/example/progress.json').exists())
        self.assertEqual(self.client.get(f'{base}/reading').json()['told'], [])
        log = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual((log['books'], log['days'], log['topics'], log['seeded']), ({}, {}, {}, True))
        # A line heard after that counts again.
        self.assertEqual(self.client.post(f'{base}/stats/heard', json={'story_id': 'example', 'index': 0}).json(),
                         {'counted': True})


class ComputeTests(unittest.TestCase):
    def test_kinds_are_judged_by_what_was_heard_to_the_end(self):
        root = Path(tempfile.mkdtemp())
        books = [
            {'id': 'a', 'title': 'A', 'segments': 100, 'category': '奇幻', 'genres': ['異世界'], 'created': '2026-11-02'},
            {'id': 'b', 'title': 'B', 'segments': 100, 'category': '奇幻', 'created': '2026-11-01'},
            {'id': 'c', 'title': 'C', 'segments': 100, 'category': '沒有這類'},
        ]
        told = {'a': {'furthest': 99, 'times': 1, 'last': '2026-11-20'},
                'b': {'furthest': 70, 'times': 0, 'last': '2026-10-01'}}
        listen = {'books': {'a': {'seconds': 3700.4, 'lines': [[0, 99]]}}, 'voice': {'talk': 60, 'story': 30},
                  'days': {'2026-11-25': 100, '2026-11-20': 50, '2026-11-01': 999}, 'topics': {'遊戲': 3, '飲食': 1}}
        data = compute('X', root, books, told, [{'finished': 1}, {'finished': 0}], listen, TODAY)
        self.assertEqual(data['books'], {'heard': 3, 'complete': 2, 'following': 0, 'stalled': 0, 'listening': 0,
                                         'dropped': 1, 'sampled': 0, 'removed': 1})
        self.assertEqual(data['categories'], [{'name': '奇幻', 'heard': 2, 'complete': 1, 'dropped': 1,
                                               'seconds': 3700, 'stars': None}])
        self.assertEqual(data['genres'], [{'name': '異世界', 'count': 1}])
        self.assertEqual([r['id'] for r in data['shelved']], ['b'])
        self.assertEqual(data['time'], {'story': 3700, 'talk': 90, 'discuss': 0, 'trpg': 0, 'total': 3790,
                                        'today': 100, 'week': 150, 'tracked_since': '2026-11-01'})
        self.assertEqual(data['since'], '2026-11-01')
        self.assertEqual(data['topics'][0], {'name': '遊戲', 'count': 3})


if __name__ == '__main__':
    unittest.main()
