"""A character whose folder has no reference audio is shown in subtitles only."""
import json
import shutil
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from characters import CharacterEngine, spoken_names
from main import create_app, load_config
from tts_config import SILENT_PROFILE, audio_profile, voice_references
from tts_engine import BACKGROUND, LATER, NOW, SOON, TTSEngine
from voice_file import VOICE_EXT, silent_seconds, voice_seconds, write_silence

PROJECT = Path(__file__).resolve().parents[3]


def write_wav(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), 'wb') as wav:
        wav.setparams((1, 2, 48000, 0, 'NONE', 'not compressed'))
        wav.writeframes(b'\x01\x00' * 4800)


class SilenceTests(unittest.TestCase):
    def test_missing_or_empty_voice_has_no_references_and_its_own_profile(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(voice_references(root / 'missing.wav'), [])
            self.assertEqual(voice_references(root), [])
            self.assertEqual(audio_profile({}, []), SILENT_PROFILE)
            write_wav(root / 'voice.wav')
            found = voice_references(root / 'voice.wav')
            self.assertEqual([p.name for p in found], ['voice.wav'])
            self.assertNotEqual(audio_profile({}, found), SILENT_PROFILE)

    def test_longer_lines_stay_longer_within_limits(self):
        short, long = silent_seconds('はい。'), silent_seconds('今日はいい天気ですね、散歩に行きましょう。')
        self.assertGreater(long, short)
        self.assertGreaterEqual(silent_seconds(''), 0.8)
        self.assertLessEqual(silent_seconds('あ' * 2000), 20.0)

    def test_silence_is_a_readable_recording_of_the_asked_length(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'deep/line.ogg'
            write_silence(path, 2.4)
            self.assertAlmostEqual(voice_seconds(path), 2.4, delta=0.05)
            self.assertEqual([p.name for p in path.parent.iterdir()], ['line.ogg'])


class SilentEngineTests(unittest.TestCase):
    def engine(self, root: Path):
        broker = Mock()
        broker.status.return_value = {'state': 'off'}
        return CharacterEngine(broker, {'character_id': 'claude', 'voice': str(root / 'voice_reference/voice.wav')}), broker

    def test_lines_about_to_play_get_silence_without_the_model(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            engine, broker = self.engine(root)
            self.assertTrue(engine.silent)
            self.assertTrue(engine.status()['silent'])
            for name, priority in (('now', NOW), ('soon', SOON)):
                path = root / f'out/{name}{VOICE_EXT}'
                job = engine.request(path, 'こんにちは。', 'neutral', priority)
                self.assertTrue(job.done.is_set())
                self.assertIsNone(job.error)
                self.assertGreater(voice_seconds(path), 0)
                self.assertIsNone(engine.request(path, 'こんにちは。', 'neutral', priority))
            broker.request.assert_not_called()

    def test_lines_far_ahead_are_left_until_asked_for(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            engine, _ = self.engine(root)
            for priority in (LATER, BACKGROUND):
                path = root / f'out/{priority}{VOICE_EXT}'
                self.assertTrue(engine.request(path, 'こんにちは。', 'neutral', priority).done.is_set())
                self.assertFalse(path.exists())

    def test_missing_encoder_is_reported_on_the_line(self):
        with tempfile.TemporaryDirectory() as directory:
            engine, _ = self.engine(Path(directory))
            with patch('characters.write_silence', side_effect=RuntimeError('ffmpeg is not on PATH')):
                job = engine.request(Path(directory) / 'line.ogg', 'こんにちは。', 'neutral', NOW)
            self.assertTrue(job.done.is_set())
            self.assertIn('ffmpeg', job.error)

    def test_a_voice_put_in_the_folder_goes_to_the_model(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_wav(root / 'voice_reference/voice.wav')
            engine, broker = self.engine(root)
            self.assertFalse(engine.silent)
            engine.request(root / 'line.ogg', 'こんにちは。', 'neutral', NOW)
            broker.request.assert_called_once()

    def test_a_room_with_a_fixed_reading_is_said_by_it(self):
        names = spoken_names([{'room': '橙花書房', 'room_ja': '橘の書斎'}, {'room': '白龍雲居'},
                              {'room': '星貓觀測室', 'room_ja': '星貓觀測室'}])
        self.assertEqual(names, [('橙花書房', '橘の書斎')])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_wav(root / 'voice_reference/voice.wav')
            broker = Mock()
            # A guest's engine too: the table is every character's rooms.
            engine = CharacterEngine(broker, {'character_id': 'deepseek', 'voice': str(root / 'voice_reference/voice.wav'),
                                              'spoken_names': names})
            path = root / 'line.ogg'
            engine.request(path, 'ようこそ、橙花書房へ。', 'neutral', NOW)
            engine.request(path, '白龍雲居の話ですわ。', 'neutral', NOW)
            self.assertEqual([call.args[:2] for call in broker.request.call_args_list],
                             [(path, 'ようこそ、橘の書斎へ。'), (path, '白龍雲居の話ですわ。')])

    def test_the_model_is_not_loaded_when_nobody_has_a_voice(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch('tts_engine.threading.Thread') as thread:
                engine = TTSEngine({'irodori_root': str(root), 'voice': str(root / 'none.wav'), 'tts_enabled': False})
            thread.assert_not_called()
            self.assertEqual(engine.state, 'off')
            self.assertEqual(engine.status()['state'], 'off')
            job = engine.request(root / 'line.ogg', 'こんにちは。', 'neutral', NOW)
            self.assertTrue(job.done.is_set())
            self.assertTrue(job.error)


class SilentRoomTests(unittest.TestCase):
    """The whole server with no voice anywhere: it starts, and a book plays in silence."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        shutil.copytree(PROJECT / '.claude', self.root / '.claude')
        (self.root / 'music').mkdir()
        (self.root / 'app/web/dist').mkdir(parents=True)
        for ident in ('claude', 'gpt'):
            folder = self.root / 'characters' / ident
            for sub in ('voice_reference', 'spine_rig/export', 'background', 'stories/example/parts', 'output'):
                (folder / sub).mkdir(parents=True)
            manifest = {'id': ident, 'name': ident.upper(), 'accent': '#abcdef', 'room': ident,
                        'voice': 'voice_reference/voice.wav', 'persona': 'persona.md', 'portrait': 'generated/portrait.png',
                        'rig': 'spine_rig/export', 'psd': 'spine_fixes/template.psd',
                        'background_day': 'background/room_day.png', 'background_night': 'background/room_night.png'}
            (folder / 'character.json').write_text(json.dumps(manifest), encoding='utf-8')
            (folder / 'persona.md').write_text(f'{ident} role book', encoding='utf-8')
            (folder / 'stories/example/meta.json').write_text(json.dumps({'title': 'Example', 'kind': 'original'}), encoding='utf-8')
            (folder / 'stories/example/parts/01.txt').write_text('[smile]\nこんにちは。\n你好。\n', encoding='utf-8')
        cfg = load_config(self.root)
        cfg['pregen_on_start'] = False
        with patch('chat.find_claude', return_value='claude.exe'), patch('tts_engine.threading.Thread') as thread:
            self.app = create_app(self.root, None, cfg)
        thread.assert_not_called()
        self.client = TestClient(self.app)

    def test_status_says_there_is_no_voice(self):
        self.assertEqual(self.client.get('/api/status').json()['tts']['state'], 'off')
        self.assertTrue(self.client.get('/c/claude/api/status').json()['tts']['silent'])

    def test_a_line_of_a_book_is_served_as_silence(self):
        reply = self.client.get('/c/claude/api/stories/example/audio/0')
        self.assertEqual(reply.status_code, 200, reply.text)
        self.assertEqual(reply.content[:4], b'OggS')
        recorded = list((self.root / 'characters/claude/output').rglob('*' + VOICE_EXT))
        self.assertEqual(len(recorded), 1)
        self.assertIn(SILENT_PROFILE, recorded[0].parts)


if __name__ == '__main__':
    unittest.main()
