"""The listener's microphone: recordings from the page are turned into text by one Whisper worker
process (stt_worker.py), started the first time it is needed and let go after a quiet while.

The page records, sends a 16 kHz mono WAV, and puts the text into the box being typed in; nothing
here knows which mode or character it is for.
"""
from __future__ import annotations

import io
import itertools
import json
import logging
import os
import re
import subprocess
import tempfile
import threading
import time
import wave
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from hant import KANA, to_hant

log = logging.getLogger('stt')

WORKER = Path(__file__).with_name('stt_worker.py')
MODEL = 'openai/whisper-large-v3-turbo'
LANGUAGES = ('zh', 'ja', 'auto')
MAX_SECONDS = 60
# One second of slack: the page stops at MAX_SECONDS by its own clock.
MAX_BYTES = (MAX_SECONDS + 1) * 16000 * 2 + 4096
IDLE_MINUTES = 15

CJK = r'[぀-ヿ㐀-鿿]'
WIDE = {',': '，', '?': '？', '!': '！', ':': '：', ';': '；'}
HALF_AFTER_CJK = re.compile(rf'(?<={CJK})\s*([,?!:;])\s*')
SPACE_BETWEEN_CJK = re.compile(rf'(?<={CJK})\s+(?={CJK})')


class BadAudio(ValueError):
    pass


class TooLong(ValueError):
    pass


class EngineError(RuntimeError):
    pass


def wav_seconds(data: bytes) -> float:
    try:
        with wave.open(io.BytesIO(data)) as wav:
            if not wav.getnframes():
                raise BadAudio('the recording is empty')
            return wav.getnframes() / wav.getframerate()
    except (wave.Error, EOFError, ZeroDivisionError):
        raise BadAudio('not a PCM WAV recording') from None


def tidy(text: str, language: str) -> str:
    """Whisper's text as the listener would have typed it: traditional Chinese, full-width
    punctuation after Chinese or Japanese, no stray spaces between characters."""
    text = ' '.join(text.split())
    if not text:
        return ''
    if language != 'ja' and not KANA.search(text):
        text = to_hant(text)
    text = HALF_AFTER_CJK.sub(lambda m: WIDE[m.group(1)], text)
    return SPACE_BETWEEN_CJK.sub('', text)


class STTEngine:
    def __init__(self, config: dict, spawn=None):
        self.root = Path(config['irodori_root']).resolve()
        self.model = str(config.get('stt_model', MODEL))
        self.device = str(config.get('stt_device', 'cuda'))
        self.idle_seconds = float(config.get('stt_idle_minutes', IDLE_MINUTES)) * 60
        self._spawn = spawn or self._start_worker
        self._lock = threading.Lock()  # one recording at a time through the worker's pipe
        self._proc = None
        self._ids = itertools.count(1)
        self._loading = False
        self._timer: threading.Timer | None = None
        self.error: str | None = None

    @property
    def state(self) -> str:
        if self._proc is not None and self._proc.poll() is None:
            return 'ready'
        if self._loading:
            return 'loading'
        return 'error' if self.error else 'idle'

    def status(self) -> dict:
        state = self.state
        return {'state': state, 'error': self.error if state == 'error' else None, 'model': self.model}

    # ---- worker process ----------------------------------------------------------------------
    def _start_worker(self):
        python = self.root / '.venv' / 'Scripts' / 'python.exe'
        if not python.exists():
            raise FileNotFoundError(f'Irodori Python environment not found: {python}')
        cmd = [str(python), '-u', str(WORKER), '--root', str(self.root), '--model', self.model,
               '--device', self.device]
        env = dict(os.environ, PYTHONUTF8='1', PYTHONIOENCODING='utf-8')
        with open(Path(__file__).parent / 'stt_worker.log', 'w', encoding='utf-8', errors='replace') as err:
            return subprocess.Popen(
                cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, env=env,
                encoding='utf-8', errors='replace', bufsize=1,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )

    @staticmethod
    def _read_reply(proc) -> tuple[str, dict] | None:
        """Next "@@TAG {json}" line. None when the worker died."""
        for line in proc.stdout:
            if line.startswith('@@'):
                tag, _, payload = line[2:].strip().partition(' ')
                return tag, (json.loads(payload) if payload else {})
        return None

    def _ensure(self):
        """Called with the lock held: a live worker, loading the model if there is none."""
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        self._proc = None
        self._loading = True
        started = time.perf_counter()
        try:
            proc = self._spawn()
            ready = self._read_reply(proc)
            if ready is None or ready[0] != 'READY':
                proc.kill()
                raise RuntimeError('worker exited before @@READY')
        except (OSError, RuntimeError) as exc:
            self.error = f'speech recognition failed to load: {exc} (see app/server/stt_worker.log)'
            log.error(self.error)
            raise EngineError(self.error) from None
        finally:
            self._loading = False
        log.info('worker loaded %s in %.1fs (%s)', self.model, time.perf_counter() - started, ready[1])
        self.error = None
        self._proc = proc
        return proc

    def _ask(self, request: dict) -> dict | None:
        proc = self._ensure()
        try:
            proc.stdin.write(json.dumps(request, ensure_ascii=False) + '\n')
            proc.stdin.flush()
            reply = self._read_reply(proc)
        except OSError:
            reply = None
        if reply is None:
            proc.kill()
            self._proc = None
            return None
        return reply[1]

    def _rest(self):
        """Start the quiet-time clock again; when it runs out the worker gives its VRAM back."""
        if self._timer is not None:
            self._timer.cancel()
        if self.idle_seconds <= 0:
            return
        self._timer = threading.Timer(self.idle_seconds, self.stop)
        self._timer.daemon = True
        self._timer.start()

    # ---- public --------------------------------------------------------------------------------
    def warm(self):
        """Load the model now, while the listener is still speaking."""
        if self.state in ('ready', 'loading'):
            return

        def load():
            with self._lock:
                try:
                    self._ensure()
                    self._rest()
                except EngineError:
                    pass
        self._loading = True
        threading.Thread(target=load, name='stt-warm', daemon=True).start()

    def transcribe(self, audio: bytes, language: str = 'zh') -> str:
        if language not in LANGUAGES:
            raise BadAudio(f'language must be one of {", ".join(LANGUAGES)}')
        if len(audio) > MAX_BYTES or wav_seconds(audio) > MAX_SECONDS + 1:
            raise TooLong(f'a recording can be at most {MAX_SECONDS} seconds')
        fd, name = tempfile.mkstemp(prefix='ai-storys-mic-', suffix='.wav')
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(audio)
            request = {'id': next(self._ids), 'path': name, 'language': language}
            with self._lock:
                # A worker that died (idle stop racing a request, a driver hiccup) gets one fresh start.
                data = self._ask(request) or self._ask(request)
                self._rest()
            if data is None:
                self.error = 'speech recognition stopped while listening (see app/server/stt_worker.log)'
                raise EngineError(self.error)
            if not data.get('ok'):
                log.error('recording not recognised: %s', data.get('error'))
                raise EngineError(data.get('error') or 'recognition failed')
            log.info('heard %d characters in %.2fs', len(data.get('text', '')), data.get('elapsed', 0))
            return tidy(data.get('text', ''), language)
        finally:
            Path(name).unlink(missing_ok=True)

    def stop(self):
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        with self._lock:
            proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            proc.stdin.close()
            proc.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            proc.kill()
        log.info('worker stopped; VRAM released')


def add_stt_routes(app: FastAPI, engine: STTEngine):
    @app.get('/api/stt')
    def stt_status():
        return engine.status()

    @app.post('/api/stt/warm')
    def stt_warm():
        engine.warm()
        return engine.status()

    @app.post('/api/stt')
    async def stt_transcribe(request: Request, language: str = 'zh'):
        try:
            declared = int(request.headers.get('content-length') or 0)
        except ValueError:
            declared = 0
        if declared > MAX_BYTES:
            raise HTTPException(413, f'a recording can be at most {MAX_SECONDS} seconds')
        audio = await request.body()
        try:
            return {'text': await run_in_threadpool(engine.transcribe, audio, language)}
        except TooLong as exc:
            raise HTTPException(413, str(exc)) from None
        except BadAudio as exc:
            raise HTTPException(400, str(exc)) from None
        except EngineError as exc:
            raise HTTPException(503, str(exc)) from None
