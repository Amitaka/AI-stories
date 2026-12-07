import shutil
import sys
import tempfile
import unittest
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from voice_file import VOICE_EXT, encode_voice, find_encoder, voice_seconds


@unittest.skipUnless(shutil.which('ffmpeg'), 'ffmpeg is not installed')
class VoiceFileTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def wav(self, seconds: float, rate: int = 48000) -> Path:
        path = self.root / 'line.wav'
        with wave.open(str(path), 'wb') as out:
            out.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
            out.writeframes(b''.join((i * 37 % 20000).to_bytes(2, 'little') for i in range(int(seconds * rate))))
        return path

    def test_an_encoded_line_keeps_its_length_and_is_far_smaller(self):
        for seconds in (0.4, 3.0, 61.5):
            source = self.wav(seconds)
            target = self.root / f'line{VOICE_EXT}'
            encode_voice(source, target, find_encoder())
            self.assertAlmostEqual(voice_seconds(target), seconds, places=2)
            self.assertLess(target.stat().st_size, source.stat().st_size / 4)

    def test_what_is_not_an_opus_file_has_no_length(self):
        self.assertEqual(voice_seconds(self.root / 'missing.ogg'), 0)
        self.assertEqual(voice_seconds(self.wav(1.0)), 0)
        (self.root / 'cut.ogg').write_bytes(b'OggS')
        self.assertEqual(voice_seconds(self.root / 'cut.ogg'), 0)

    def test_a_failed_encode_raises_and_leaves_nothing_usable(self):
        (self.root / 'broken.wav').write_bytes(b'not audio')
        with self.assertRaises(RuntimeError):
            encode_voice(self.root / 'broken.wav', self.root / f'broken{VOICE_EXT}', find_encoder())


if __name__ == '__main__':
    unittest.main()
