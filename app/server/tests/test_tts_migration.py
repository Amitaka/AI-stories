"""CPU regressions for Irodori migration. Run with unittest discover -s app/server/tests."""
import importlib
import io
import json
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
from story import Library, audio_folder, audio_path, count_ready, load_story
from tts_config import audio_profile, reference_files
from tts_worker import (EMOTION_CAPTIONS, LEVEL_ABOVE, PEAK_LIMIT, finish, limit_peak, match_level,
                        speech_level, spoken_request)
from story import EMOTIONS


def wav_bytes():
    out = io.BytesIO()
    with wave.open(out, 'wb') as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(48000)
        wav.writeframes(b'\x00\x01' * 4800)
    return out.getvalue()


class ReferenceTests(unittest.TestCase):
    def test_all_reference_clips_are_discovered_recursively_in_order(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'extra').mkdir()
            for name in ['02.WAV', '01.wav', 'extra/03.flac', 'notes.txt']:
                (root / name).write_bytes(b'audio')
            self.assertEqual([p.name for p in reference_files(root)], ['01.wav', '02.WAV', '03.flac'])

    def test_missing_or_empty_references_fail_explicitly(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                reference_files(Path(directory))
            with self.assertRaises(FileNotFoundError):
                reference_files(Path(directory) / 'missing')

    def test_model_settings_and_every_reference_change_cache_profile(self):
        with tempfile.TemporaryDirectory() as directory:
            refs = [Path(directory) / '01.wav', Path(directory) / '02.wav']
            for p in refs:
                p.write_bytes(b'voice')
            original = audio_profile({}, refs)
            self.assertEqual(original, audio_profile({}, refs))
            refs[-1].write_bytes(b'new voice')
            self.assertNotEqual(original, audio_profile({}, refs))
            self.assertNotEqual(audio_profile({}, refs), audio_profile({'duration_scale': 1.1}, refs))
            self.assertNotEqual(audio_profile({}, refs), audio_profile({'irodori_model': 'another/model'}, refs))

    def test_all_story_emotions_have_delivery_captions(self):
        self.assertEqual(EMOTIONS, set(EMOTION_CAPTIONS))

    def test_exclamations_are_collapsed_and_anchor_the_speaker(self):
        self.assertEqual(spoken_request('こんな作物、下手に売れないじゃん！！！'),
                         ('こんな作物、下手に売れないじゃん！', {'speaker_kv_scale': 1.5}))
        self.assertEqual(spoken_request('ごひゃくまん！？！'), ('ごひゃくまん！？', {'speaker_kv_scale': 1.5}))
        self.assertEqual(spoken_request('「ひぃぃ!!」'), ('「ひぃぃ！」', {'speaker_kv_scale': 1.5}))
        for calm in ('理由は、ひとつしかない。', 'ほんとう？？'):
            self.assertEqual(spoken_request(calm), (calm, {}))

    def test_peaks_above_the_limit_are_scaled_not_clipped(self):
        import numpy as np
        loud = np.array([0.2, -1.6, 0.8], dtype=np.float32)
        limited = limit_peak(loud)
        self.assertAlmostEqual(float(abs(limited).max()), PEAK_LIMIT, places=6)
        self.assertAlmostEqual(float(limited[0] / limited[2]), 0.25, places=6)
        quiet = np.array([0.1, -0.5], dtype=np.float32)
        self.assertIs(limit_peak(quiet), quiet)

    def test_lines_that_stray_from_the_voice_level_are_brought_back(self):
        import numpy as np
        rate = 48000
        tone = np.sin(np.arange(rate) * 2 * np.pi * 220 / rate).astype(np.float32)
        spoken = np.concatenate([tone * 0.2, np.zeros(rate, dtype=np.float32)])
        reference = speech_level(spoken, rate)
        self.assertAlmostEqual(reference, speech_level(tone * 0.2, rate), places=3)   # pauses are not counted
        self.assertIs(match_level(spoken, rate, reference), spoken)
        near = spoken * 10 ** (-0.9 / 20)
        self.assertIs(match_level(near, rate, reference), near)
        quiet = spoken * 10 ** (-3 / 20)
        self.assertAlmostEqual(speech_level(match_level(quiet, rate, reference), rate), reference, places=3)
        loud = spoken * 10 ** (7 / 20)
        self.assertAlmostEqual(speech_level(match_level(loud, rate, reference), rate),
                               reference + LEVEL_ABOVE, places=3)
        silent = np.zeros(rate, dtype=np.float32)
        self.assertIs(match_level(silent, rate, reference), silent)

    def test_a_spike_is_squeezed_instead_of_quieting_the_whole_line(self):
        import numpy as np
        rate = 48000
        tone = (np.sin(np.arange(rate) * 2 * np.pi * 220 / rate) * 0.3).astype(np.float32)
        usual = speech_level(tone, rate)
        kept = finish(tone, rate, usual)     # nothing to level or limit; only the rumble filter ran
        self.assertLess(float(abs(kept[4800:-4800] - tone[4800:-4800]).max()), 0.005)
        mild = tone.copy()
        mild[1000] = 1.0                      # scaling for this peak costs under LEVEL_BELOW
        stored = finish(mild, rate, usual)
        self.assertAlmostEqual(float(abs(stored).max()), PEAK_LIMIT, places=6)
        self.assertAlmostEqual(float(stored[5000] / mild[5000]), PEAK_LIMIT, delta=0.01)
        spiky = tone * 10 ** (-3 / 20)        # a quiet take with one spike far over full scale
        spiky[24000] = 3.0
        stored = finish(spiky, rate, usual)
        self.assertLessEqual(float(abs(stored).max()), PEAK_LIMIT + 1e-6)
        self.assertAlmostEqual(speech_level(stored, rate), usual, delta=0.3)
        self.assertAlmostEqual(float(stored[5000] / tone[5000]), 1.0, delta=0.05)


class PlayerMigrationTests(unittest.TestCase):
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
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        folder = root / 'example'
        (folder / 'parts').mkdir(parents=True)
        (folder / 'meta.json').write_text(json.dumps({'title': 'Test', 'kind': 'original'}), encoding='utf-8')
        (folder / 'parts/01.txt').write_text('[smile]\nこんばんは。\n晚安。\n\nお話をしよう。\n來說故事吧。\n', encoding='utf-8')
        self.library = Library(root, audio_profile='irodori-test')
        self.story = self.library.get('example')
        self.seg = self.story.segments[0]
        # Seed the legacy location with bytes that must never be served.
        legacy = folder / 'audio' / f'{self.seg.index:04d}-{self.seg.key}.wav'
        legacy.parent.mkdir()
        legacy.write_bytes(b'OLD INDEXTTS AUDIO')
        self.engine = Mock()
        self.engine.status.return_value = {'backend': 'irodori', 'state': 'ready'}
        self.client = TestClient(self.api.app)
        self.patches = [patch.object(self.api, 'library', self.library),
                        patch.object(self.api, 'engine', self.engine),
                        patch.object(self.api, '_playing', {'story': None})]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def test_legacy_audio_is_not_ready_or_counted(self):
        self.assertEqual(count_ready(self.story), 0)
        self.assertEqual(self.library.list()[0]['audio_ready'], 0)
        data = self.client.get('/api/stories/example').json()
        self.assertFalse(any(item['ready'] for item in data['items']))

    def test_playback_generates_current_voice_and_bypasses_legacy_audio(self):
        audio = wav_bytes()
        def synthesize(path, text, emotion, priority):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(audio)
            return None
        self.engine.request.side_effect = synthesize
        response = self.client.get('/api/stories/example/audio/0')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, audio)
        self.assertEqual(response.headers['cache-control'], 'no-cache')
        self.engine.focus.assert_called_once_with(audio_folder(self.story))
        self.assertEqual(self.engine.request.call_args_list[0].args,
                         (audio_path(self.story, self.seg), self.seg.ja, 'smile', self.api.NOW))
        self.assertEqual(count_ready(self.story), 2)

    def test_startup_queues_unplayed_stories_even_with_legacy_audio(self):
        self.api._resume_recording()
        self.assertEqual(self.engine.request.call_count, 2)
        for call in self.engine.request.call_args_list:
            self.assertEqual(call.args[0].parent, audio_folder(self.story))
            self.assertEqual(call.args[3], self.api.BACKGROUND)

    def test_profile_change_invalidates_completed_audio_and_ready_flags(self):
        path = audio_path(self.story, self.seg)
        path.parent.mkdir(parents=True)
        path.write_bytes(wav_bytes())
        self.assertEqual(count_ready(self.story), 1)
        data = self.client.get('/api/stories/example').json()
        self.assertTrue(data['items'][0]['ready'])
        self.assertFalse(data['items'][1]['ready'])
        other = load_story(self.story.path, audio_profile='irodori-different-voice')
        self.assertEqual(count_ready(other), 0)


if __name__ == '__main__':
    unittest.main()
