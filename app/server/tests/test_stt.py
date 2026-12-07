import io
import json
import queue
import sys
import unittest
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi import FastAPI
from fastapi.testclient import TestClient

from stt_engine import MAX_SECONDS, BadAudio, EngineError, STTEngine, TooLong, add_stt_routes, tidy


def wav(seconds=1.0, rate=16000):
    out = io.BytesIO()
    with wave.open(out, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b'\x01\x00' * int(seconds * rate))
    return out.getvalue()


class FakeWorker:
    """Stands in for stt_worker.py: answers each job with `answer(job)`, or dies when it is None."""

    def __init__(self, answer, ready=True):
        self.answer = answer
        self.lines = queue.Queue()
        self.jobs = []
        self.dead = False
        self.stdin = self
        self.stdout = self
        self.lines.put('loading noise\n')
        self.lines.put('@@READY {"model": "fake"}\n' if ready else None)

    def write(self, line):
        if self.dead:
            raise OSError('pipe closed')
        job = json.loads(line)
        self.jobs.append(job)
        self.heard = Path(job['path']).read_bytes()
        data = self.answer(job)
        self.lines.put(None if data is None else '@@DONE ' + json.dumps({'id': job['id'], **data}) + '\n')

    def flush(self):
        pass

    def close(self):
        self.dead = True

    def __iter__(self):
        while (line := self.lines.get()) is not None:
            yield line
        self.dead = True

    def poll(self):
        return 0 if self.dead else None

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.dead = True


def engine(answer=lambda job: {'ok': True, 'text': '你好'}, workers=None, **kw):
    made = workers if workers is not None else []

    def spawn():
        made.append(FakeWorker(answer, **kw))
        return made[-1]
    return STTEngine({'irodori_root': '.', 'stt_idle_minutes': 0}, spawn=spawn), made


class TidyTests(unittest.TestCase):
    def test_simplified_becomes_traditional_with_wide_punctuation(self):
        self.assertEqual(tidy('今天想听一个图书馆的故事,主角是一只猫?', 'zh'), '今天想聽一個圖書館的故事，主角是一隻貓？')

    def test_japanese_keeps_its_own_characters(self):
        self.assertEqual(tidy('図書館で会いましょう,いい?', 'ja'), '図書館で会いましょう，いい？')
        self.assertEqual(tidy('図書館で会いましょう', 'auto'), '図書館で会いましょう')

    def test_spaces_between_characters_go_but_latin_words_keep_theirs(self):
        self.assertEqual(tidy(' 我想 聽 hello world 的故事 ', 'zh'), '我想聽 hello world 的故事')

    def test_nothing_heard(self):
        self.assertEqual(tidy('  ', 'zh'), '')


class EngineTests(unittest.TestCase):
    def test_starts_idle_and_loads_on_first_recording(self):
        stt, made = engine()
        self.assertEqual(stt.status()['state'], 'idle')
        self.assertEqual(stt.transcribe(wav(), 'zh'), '你好')
        self.assertEqual(stt.status()['state'], 'ready')
        self.assertEqual(len(made), 1)
        self.assertEqual(made[0].jobs[0]['language'], 'zh')
        self.assertEqual(made[0].heard, wav())

    def test_recording_file_is_removed_afterwards(self):
        stt, made = engine()
        stt.transcribe(wav(), 'ja')
        self.assertFalse(Path(made[0].jobs[0]['path']).exists())

    def test_worker_is_reused(self):
        stt, made = engine()
        stt.transcribe(wav())
        stt.transcribe(wav())
        self.assertEqual(len(made), 1)

    def test_dead_worker_gets_one_fresh_start(self):
        answers = iter([None, {'ok': True, 'text': '再說一次'}])
        stt, made = engine(lambda job: next(answers))
        self.assertEqual(stt.transcribe(wav()), '再說一次')
        self.assertEqual(len(made), 2)

    def test_worker_that_keeps_dying_is_an_engine_error(self):
        stt, made = engine(lambda job: None)
        with self.assertRaises(EngineError):
            stt.transcribe(wav())
        self.assertEqual(stt.status()['state'], 'error')

    def test_worker_that_cannot_load(self):
        stt, _ = engine(ready=False)
        with self.assertRaises(EngineError):
            stt.transcribe(wav())
        self.assertEqual(stt.status()['state'], 'error')
        self.assertIn('stt_worker.log', stt.status()['error'])

    def test_recognition_failure_is_reported(self):
        stt, _ = engine(lambda job: {'ok': False, 'error': 'CUDA out of memory'})
        with self.assertRaisesRegex(EngineError, 'CUDA'):
            stt.transcribe(wav())

    def test_rejects_what_is_not_a_wav(self):
        stt, made = engine()
        for audio in (b'', b'webm bytes', wav(0)):
            with self.assertRaises(BadAudio):
                stt.transcribe(audio)
        with self.assertRaises(BadAudio):
            stt.transcribe(wav(), 'en')
        self.assertEqual(made, [])

    def test_rejects_long_recordings_without_loading(self):
        stt, made = engine()
        with self.assertRaises(TooLong):
            stt.transcribe(wav(MAX_SECONDS + 5))
        with self.assertRaises(TooLong):
            stt.transcribe(wav(MAX_SECONDS + 5, rate=8000))
        self.assertEqual(made, [])

    def test_stop_releases_the_worker_and_the_next_recording_loads_again(self):
        stt, made = engine()
        stt.transcribe(wav())
        stt.stop()
        self.assertEqual(stt.status()['state'], 'idle')
        stt.transcribe(wav())
        self.assertEqual(len(made), 2)


class RouteTests(unittest.TestCase):
    def client(self, **kw):
        stt, made = engine(**kw)
        app = FastAPI()
        add_stt_routes(app, stt)
        return TestClient(app), made

    def test_transcribes_a_posted_wav(self):
        client, made = self.client(answer=lambda job: {'ok': True, 'text': '我想听图书馆的故事'})
        self.assertEqual(client.get('/api/stt').json()['state'], 'idle')
        r = client.post('/api/stt?language=auto', content=wav(), headers={'Content-Type': 'audio/wav'})
        self.assertEqual((r.status_code, r.json()), (200, {'text': '我想聽圖書館的故事'}))
        self.assertEqual(made[0].jobs[0]['language'], 'auto')
        self.assertEqual(client.get('/api/stt').json()['state'], 'ready')

    def test_error_codes(self):
        client, _ = self.client(answer=lambda job: None)
        post = lambda body: client.post('/api/stt', content=body, headers={'Content-Type': 'audio/wav'}).status_code
        self.assertEqual(post(b'nope'), 400)
        self.assertEqual(post(wav(MAX_SECONDS + 5)), 413)
        self.assertEqual(post(wav()), 503)

    def test_warm_loads_in_the_background(self):
        client, made = self.client()
        self.assertIn(client.post('/api/stt/warm').json()['state'], ('loading', 'ready'))
        for _ in range(200):
            if client.get('/api/stt').json()['state'] == 'ready':
                break
            import time
            time.sleep(0.01)
        self.assertEqual(client.get('/api/stt').json()['state'], 'ready')
        self.assertEqual(len(made), 1)


if __name__ == '__main__':
    unittest.main()
