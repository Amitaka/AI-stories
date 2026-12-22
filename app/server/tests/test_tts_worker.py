"""What the voice worker does to a line before and after the model: no GPU, no model."""
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tts_worker as w  # noqa: E402

RATE = 48000


def tone(hz: float, seconds: float, amplitude: float):
    return (amplitude * np.sin(2 * np.pi * hz * np.arange(int(RATE * seconds)) / RATE)).astype(np.float32)


class SpokenRequest(unittest.TestCase):
    def test_plain_line_is_sent_as_written(self):
        self.assertEqual(w.spoken_request('うぎゃああああ。'), ('うぎゃああああ。', {}))

    def test_exclamation_is_anchored_and_reduced_to_one_mark(self):
        self.assertEqual(w.spoken_request('待ちなさい！！話は終わっていません！？'),
                         ('待ちなさい！話は終わっていません！？', {'speaker_kv_scale': w.EXCLAIM_SPEAKER_KV_SCALE}))

    def test_drawn_out_exclamation_keeps_its_mark_without_the_anchor(self):
        for line, sent in (('「ほぎゃあああーーーっ！！」', '「ほぎゃあああーーーっ！」'),
                           ('ぎゃああああ！多すぎい！', 'ぎゃああああ！多すぎい！'),
                           ('うわあぁぁ！', 'うわあぁぁ！'),
                           ('キャアアア！', 'キャアアア！')):
            self.assertEqual(w.spoken_request(line), (sent, {}), line)

    def test_one_long_mark_is_not_drawn_out(self):
        self.assertTrue(w.spoken_request('コーヒーをください！')[1])


class Rumble(unittest.TestCase):
    def test_share_counts_only_what_is_under_the_voice_band(self):
        voice, swing = tone(250, 1.0, 0.3), tone(6, 1.0, 0.3)
        self.assertLess(w.rumble_share(voice, RATE), 0.001)
        self.assertAlmostEqual(w.rumble_share(voice + swing, RATE), 0.5, delta=0.02)
        self.assertEqual(w.rumble_share(np.zeros(RATE, dtype=np.float32), RATE), 0.0)

    def test_removed_rumble_leaves_the_voice(self):
        voice = tone(250, 1.0, 0.3)
        cleaned = w.remove_rumble(voice + tone(6, 1.0, 0.6), RATE)
        self.assertEqual(cleaned.shape, voice.shape)
        self.assertLess(w.rumble_share(cleaned, RATE), 0.001)
        middle = slice(RATE // 4, -RATE // 4)
        self.assertLess(np.abs(cleaned[middle] - voice[middle]).max(), 0.01)

    def test_a_scrap_too_short_to_filter_is_left_alone(self):
        scrap = tone(250, 0.01, 0.3)
        self.assertIs(w.remove_rumble(scrap, RATE), scrap)

    def test_finish_levels_the_voice_not_the_rumble(self):
        voice = tone(250, 1.0, 0.3)
        usual = w.speech_level(voice, RATE)
        stored = w.finish(voice + tone(6, 1.0, 0.6), RATE, usual)
        self.assertLessEqual(float(np.abs(stored).max()), w.PEAK_LIMIT + 1e-6)
        self.assertAlmostEqual(w.speech_level(stored, RATE), usual, delta=0.3)

    def test_broken_take(self):
        voice = tone(250, 1.0, 0.3)
        self.assertFalse(w.broke_up(voice, RATE))
        self.assertTrue(w.broke_up(voice + tone(6, 1.0, 0.3), RATE))
        self.assertFalse(w.broke_up(voice + tone(6, 1.0, 0.066), RATE))
        self.assertTrue(w.broke_up(np.clip(3 * (voice + tone(6, 1.0, 0.066)), -1, 1), RATE))
        self.assertFalse(w.broke_up(np.clip(3 * voice, -1, 1), RATE))


if __name__ == '__main__':
    unittest.main()
