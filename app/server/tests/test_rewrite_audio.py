import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from story import Library, audio_folder, audio_path, tidy_audio
from tts_engine import TTSEngine, _Job

PART_ONE = '# 一 | 一\n\nこんばんは。\n晚安。\n\nお話をしよう。\n來說故事吧。\n'
PART_TWO = '# 二 | 二\n\nそれから。\n然後。\n\nおしまい。\n講完了。\n'


class Shelf(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name) / 'example'
        self.modified = time.time() - 1000
        (self.folder / 'parts').mkdir(parents=True)
        (self.folder / 'meta.json').write_text(json.dumps({'title': 'Test', 'kind': 'original'}), encoding='utf-8')
        os.utime(self.folder / 'meta.json', (self.modified, self.modified))
        self.write(1, PART_ONE)
        self.write(2, PART_TWO)
        self.library = Library(Path(self.temp.name), audio_profile='irodori-test')

    def write(self, part: int, text: str):
        path = self.folder / f'parts/{part:02d}.txt'
        path.write_text(text, encoding='utf-8')
        # A rewrite must have a distinct stamp even on filesystems with coarse timestamps.
        self.modified += 1
        os.utime(path, (self.modified, self.modified))
        if hasattr(self, 'library'):
            self.library._cache.clear()

    def record(self):
        story = self.library.get('example')
        audio_folder(story).mkdir(parents=True, exist_ok=True)
        for seg in story.segments:
            audio_path(story, seg).write_bytes(seg.ja.encode('utf-8'))
        return story

    def names(self, story):
        return {p.name for p in audio_folder(story).glob('*.ogg')}


class TidyAudioTest(Shelf):
    def test_unchanged_lines_keep_their_recording_when_a_rewrite_moves_them(self):
        self.record()
        self.write(1, '# 一 | 一\n\nやあ。\n嗨。\n\nこんばんは。\n晚安。\n\n新しい話だよ。\n是新的故事喔。\n')
        story = self.library.get('example')
        in_use = tidy_audio(story)
        self.assertEqual(in_use, {audio_path(story, s).name for s in story.segments})
        have = self.names(story)
        by_text = {s.ja: audio_path(story, s) for s in story.segments}
        # Moved from line 0 to 1, and part two moved from lines 2-3 to 3-4: same words, same audio.
        for ja in ('こんばんは。', 'それから。', 'おしまい。'):
            self.assertEqual(by_text[ja].read_bytes(), ja.encode('utf-8'))
        # New lines wait for the recorder; the line that was cut is gone.
        self.assertNotIn(by_text['やあ。'].name, have)
        self.assertNotIn(by_text['新しい話だよ。'].name, have)
        self.assertEqual(len(have), 3)

    def test_a_repeated_line_shares_one_recording(self):
        self.record()
        self.write(2, PART_TWO + '\nおしまい。\n真的講完了。\n')
        story = self.library.get('example')
        tidy_audio(story)
        self.assertEqual(self.names(story), {audio_path(story, s).name for s in story.segments})

    def test_a_book_without_audio_is_left_alone(self):
        story = self.library.get('example')
        self.assertEqual(len(tidy_audio(story)), 4)
        self.assertFalse(audio_folder(story).exists())


class KeepTest(unittest.TestCase):
    def test_queued_lines_that_left_the_script_are_forgotten(self):
        engine = TTSEngine.__new__(TTSEngine)
        import threading
        engine._cv = threading.Condition()
        folder = Path(tempfile.gettempdir()) / 'keep-test'
        stay, gone, busy, other = (_Job(folder / 'a.ogg', '', '', 2), _Job(folder / 'b.ogg', '', '', 2),
                                   _Job(folder / 'c.ogg', '', '', 2), _Job(folder.parent / 'x' / 'b.ogg', '', '', 2))
        busy.running = True
        engine._jobs = {job.path: job for job in (stay, gone, busy, other)}
        engine.keep(folder, {'a.ogg'})
        self.assertEqual(set(engine._jobs), {stay.path, busy.path, other.path})
        self.assertTrue(gone.done.is_set())
        self.assertEqual(busy.dropped, folder.resolve())


class PregenRouteTest(Shelf):
    @classmethod
    def setUpClass(cls):
        from main import load_config, character_config
        from characters import load_characters
        from player_api import create_player
        base = load_config()
        base['pregen_on_start'] = False
        cfg = character_config(base, load_characters()[0])
        with patch('player_api.ChatHub'):
            app = create_player(cfg, Mock())
        cls.api = app.state.runtime

    def setUp(self):
        super().setUp()
        self.engine = Mock()
        self.engine.status.return_value = {'backend': 'irodori', 'state': 'ready'}
        self.client = TestClient(self.api.app)
        for p in (patch.object(self.api, 'library', self.library), patch.object(self.api, 'engine', self.engine),
                  patch.object(self.api, '_playing', {'story': None})):
            p.start()
            self.addCleanup(p.stop)

    def test_pregen_after_a_rewrite_drops_old_recordings(self):
        self.record()
        self.write(2, '# 二 | 二\n\nちがう話。\n不一樣的故事。\n')
        self.assertEqual(self.client.post('/api/stories/example/pregen').status_code, 200)
        story = self.library.get('example')
        self.assertEqual(self.names(story), {audio_path(story, s).name for s in story.segments if s.part == 1})
        self.engine.keep.assert_called_once_with(audio_folder(story), {audio_path(story, s).name for s in story.segments})
        self.assertEqual(self.engine.request.call_count, 3)

    def watch(self, settle=0):
        with patch.object(self.api, '_script_stamps', self.stamps):
            self.api.check_scripts(settle)
            self.stamps = self.api._script_stamps

    def test_a_script_changed_on_disk_is_recorded_without_being_asked(self):
        self.stamps = None
        self.record()
        self.watch()  # the first look only notes what is there
        self.engine.request.assert_not_called()
        self.watch()
        self.engine.request.assert_not_called()
        self.write(2, '# 二 | 二\n\nちがう話。\n不一樣的故事。\n')
        self.watch(settle=3600)  # saved a moment ago: she may still be writing
        self.engine.request.assert_not_called()
        self.watch()
        story = self.library.get('example')
        queued = [call.args[0] for call in self.engine.request.call_args_list]
        self.assertEqual(queued, [audio_path(story, s) for s in story.segments])
        self.assertEqual(self.names(story), {audio_path(story, s).name for s in story.segments if s.part == 1})
        self.watch()
        self.assertEqual(self.engine.request.call_count, 3)

    def test_it_records_behind_the_book_being_played(self):
        from tts_engine import BACKGROUND, LATER
        self.stamps = None
        self.record()
        self.watch()
        self.write(1, PART_ONE + '\nもうひとつ。\n再一句。\n')
        with patch.object(self.api, '_playing', {'story': 'another'}):
            self.watch()
        self.assertEqual({call.args[3] for call in self.engine.request.call_args_list}, {BACKGROUND})
        self.engine.request.reset_mock()
        self.write(1, PART_ONE)
        with patch.object(self.api, '_playing', {'story': 'example'}):
            self.watch()
        self.assertEqual({call.args[3] for call in self.engine.request.call_args_list}, {LATER})

    def test_books_never_recorded_and_broken_scripts_are_left_alone(self):
        self.stamps = None
        self.watch()
        self.write(2, PART_TWO + '\nまだ録っていない。\n還沒錄過。\n')
        self.watch()  # no recordings yet: the check that shelves a new book queues it
        self.engine.request.assert_not_called()
        self.record()
        self.write(2, PART_TWO + '\n一行だけ。\n')
        self.watch()
        self.engine.request.assert_not_called()


if __name__ == '__main__':
    unittest.main()
