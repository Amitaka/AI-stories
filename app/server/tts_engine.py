"""Irodori-TTS behind a priority queue, fed to persistent worker processes (tts_worker.py).

Priorities: NOW (the player is waiting), SOON (the next lines), LATER (pre-recording
the rest of the story being listened to), BACKGROUND (other stories, recorded once the GPU is free).
A job asked for again at a higher priority jumps the queue.
"""
from __future__ import annotations

import heapq
import itertools
import json
import logging
import os
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from tts_config import audio_profile, synthesis_options, voice_references

log = logging.getLogger('tts')

NOW, SOON, LATER, BACKGROUND = 0, 1, 2, 3
WORKER = Path(__file__).with_name('tts_worker.py')
MAX_RESTARTS = 3


@dataclass(order=True)
class _Entry:
    priority: int
    seq: int
    job: '_Job' = field(compare=False)


@dataclass
class _Job:
    path: Path
    text: str
    emotion: str
    priority: int
    voice: str = ''
    character_id: str = ''
    done: threading.Event = field(default_factory=threading.Event)
    error: str | None = None
    running: bool = False
    dropped: Path | None = None  # set while recording a line whose story was deleted


class TTSEngine:
    def __init__(self, config: dict):
        self.cfg = config
        self.root = Path(config['irodori_root']).resolve()
        self.voice = Path(config['voice']).resolve()
        self.references = voice_references(self.voice)
        self.options = synthesis_options(config)
        self.audio_profile = audio_profile(config, self.references)
        self.workers = max(1, int(config.get('tts_workers', 1)))
        self._cv = threading.Condition()
        self._heap: list[_Entry] = []
        self._jobs: dict[Path, _Job] = {}
        self._seq = itertools.count()
        self._ids = itertools.count(1)
        self._ready = 0
        self._failed = 0
        self.load_error: str | None = None
        self.current: dict[int, str] = {}
        self.generated = 0
        self.gen_seconds = 0.0
        self.audio_seconds = 0.0
        self._started = time.monotonic()
        # No character has a voice yet: the model is never loaded, and nothing is queued.
        self.enabled = bool(config.get('tts_enabled', True))
        if not self.enabled:
            self.load_error = 'no reference audio in any character folder'
            return
        for i in range(self.workers):
            threading.Thread(target=self._worker_loop, args=(i,), name=f'tts-{i}', daemon=True).start()

    @property
    def state(self) -> str:
        if not self.enabled:
            return 'off'
        if self._ready:
            return 'ready'
        return 'error' if self._failed >= self.workers else 'loading'

    # ---- worker processes ------------------------------------------------------------------
    def _spawn(self, index: int) -> subprocess.Popen:
        python = self.root / '.venv' / 'Scripts' / 'python.exe'
        if not python.exists():
            raise FileNotFoundError(f'Irodori Python environment not found: {python}')
        cmd = [str(python), '-u', str(WORKER), '--root', str(self.root), '--voice', str(self.voice),
               '--settings', json.dumps(self.options, ensure_ascii=False)]
        env = dict(os.environ, PYTHONUTF8='1', PYTHONIOENCODING='utf-8')
        err = open(Path(__file__).parent / f'tts_worker_{index}.log', 'w', encoding='utf-8', errors='replace')
        with err:
            return subprocess.Popen(
                cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, env=env,
                encoding='utf-8', errors='replace', bufsize=1,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )

    @staticmethod
    def _read_reply(proc: subprocess.Popen) -> tuple[str, dict | None] | None:
        """Next "@@TAG {json}" line. None when the worker died."""
        for line in proc.stdout:
            if line.startswith('@@'):
                tag, _, payload = line[2:].strip().partition(' ')
                return tag, (json.loads(payload) if payload else None)
        return None

    def _worker_loop(self, index: int):
        restarts = 0
        while restarts <= MAX_RESTARTS:
            started = time.perf_counter()
            try:
                proc = self._spawn(index)
                ready = self._read_reply(proc)
                if ready is None or ready[0] != 'READY':
                    proc.wait()
                    raise RuntimeError('worker exited before @@READY')
            except (OSError, RuntimeError) as exc:
                restarts += 1
                self.load_error = f'worker {index} failed to load Irodori-TTS: {exc} (see app/server/tts_worker_{index}.log)'
                log.error(self.load_error)
                time.sleep(3)
                continue
            log.info('worker %d loaded Irodori-TTS in %.1fs (%s)', index, time.perf_counter() - started, ready[1])
            with self._cv:
                if not self._ready and not self.generated:
                    self._started = time.monotonic()  # measure speed from the first ready model
                self._ready += 1
            alive = self._serve(index, proc)
            with self._cv:
                self._ready -= 1
            if alive:
                return
            restarts += 1
            log.warning('worker %d exited, restarting', index)
        with self._cv:
            self._failed += 1
            if self.state == 'error':
                for job in self._jobs.values():
                    job.error = self.load_error
                    job.done.set()

    def _serve(self, index: int, proc: subprocess.Popen) -> bool:
        """Feed jobs to one worker until it dies (returns False)."""
        while True:
            job = self._take(index)
            if job.path.exists():
                self._finish(index, job)
                continue
            request = {'id': next(self._ids), 'text': job.text, 'emotion': job.emotion, 'path': str(job.path),
                       'voice': job.voice or str(self.voice)}
            try:
                proc.stdin.write(json.dumps(request, ensure_ascii=False) + '\n')
                proc.stdin.flush()
            except OSError:
                self._requeue(index, job)
                return False
            reply = self._read_reply(proc)
            if reply is None:
                self._requeue(index, job)
                return False
            data = reply[1] or {}
            if data.get('ok'):
                self.generated += 1
                self.gen_seconds += data['elapsed']
                self.audio_seconds += data['duration']
                log.info('tts[%d] %.1fs audio in %.1fs  %s', index, data['duration'], data['elapsed'], job.path.name)
            else:
                job.error = data.get('error', 'synthesis failed')
                log.error('tts[%d] %s: %s', index, job.path.name, job.error)
            self._finish(index, job)
            if job.dropped is not None:
                self._discard(job.path, job.dropped)

    def _take(self, index: int) -> _Job:
        with self._cv:
            while True:
                while self._heap:
                    entry = heapq.heappop(self._heap)
                    job = entry.job
                    # Stale heap entries: a re-prioritised duplicate, a dropped job, or one taken.
                    if job.done.is_set() or job.running or entry.priority != job.priority:
                        continue
                    job.running = True
                    self.current[index] = job.path.name
                    return job
                self.current.pop(index, None)
                self._cv.wait()

    def _finish(self, index: int, job: _Job):
        with self._cv:
            self._jobs.pop(job.path, None)
            self.current.pop(index, None)
        job.done.set()

    def _requeue(self, index: int, job: _Job):
        with self._cv:
            job.running = False
            self.current.pop(index, None)
            heapq.heappush(self._heap, _Entry(job.priority, next(self._seq), job))
            self._cv.notify()

    # ---- public --------------------------------------------------------------------------------
    def request(self, path: Path, text: str, emotion: str, priority: int, *,
                voice: str = '', character_id: str = '') -> _Job | None:
        """Queue synthesis of `text` into `path`. Returns None when the file already exists."""
        if path.exists():
            return None
        with self._cv:
            job = self._jobs.get(path)
            if job is None:
                job = _Job(path, text, emotion, priority, voice=voice,
                           character_id=character_id or self.cfg.get('character_id', ''))
                if self.state in ('error', 'off'):
                    job.error = self.load_error
                    job.done.set()
                    return job
                self._jobs[path] = job
            elif priority >= job.priority or job.running:
                return job
            job.priority = priority
            heapq.heappush(self._heap, _Entry(priority, next(self._seq), job))
            self._cv.notify()
            return job

    def focus(self, folder: Path):
        """The listener switched to the story whose audio lives in `folder`: other stories' queued
        lines step back to BACKGROUND instead of being dropped, so they still get recorded later."""
        with self._cv:
            for job in self._jobs.values():
                if job.path.parent != folder and SOON <= job.priority < BACKGROUND and not job.running:
                    job.priority = BACKGROUND
                    heapq.heappush(self._heap, _Entry(BACKGROUND, next(self._seq), job))

    def drop(self, folder: Path):
        """A story was deleted: forget its queued lines, so nothing records into `folder` again.
        A line already being recorded is deleted as soon as the worker finishes it."""
        folder = folder.resolve()
        with self._cv:
            for path, job in list(self._jobs.items()):
                if not job.path.resolve().is_relative_to(folder):
                    continue
                if job.running:
                    job.dropped = folder
                else:
                    del self._jobs[path]
                    job.error = 'story deleted'
                    job.done.set()

    def keep(self, folder: Path, names: set[str]):
        """A story was rewritten: of the lines queued into `folder`, only `names` are still in the
        script. The others are forgotten; one being recorded right now is deleted when it is done."""
        folder = folder.resolve()
        with self._cv:
            for path, job in list(self._jobs.items()):
                if job.path.resolve().parent != folder or job.path.name in names:
                    continue
                if job.running:
                    job.dropped = folder
                else:
                    del self._jobs[path]
                    job.error = 'line rewritten'
                    job.done.set()

    @staticmethod
    def _discard(path: Path, folder: Path):
        """Remove a line recorded after its story was deleted, and the folders it re-created."""
        path.unlink(missing_ok=True)
        for parent in path.resolve().parents:
            if not parent.is_relative_to(folder):
                break
            try:
                parent.rmdir()
            except OSError:
                break

    def status(self) -> dict:
        with self._cv:
            queued = {p: 0 for p in (NOW, SOON, LATER, BACKGROUND)}
            by_character: dict[str, dict[str, int]] = {}
            for job in self._jobs.values():
                if job.priority in queued and not job.running:
                    queued[job.priority] += 1
                if job.character_id and not job.done.is_set():
                    counts = by_character.setdefault(job.character_id, {'running': 0, 'foreground': 0, 'background': 0})
                    counts['running'] += int(job.running)
                    counts['background' if job.priority == BACKGROUND else 'foreground'] += 1
            current = sorted(self.current.values())
        rtf = self.gen_seconds / self.audio_seconds if self.audio_seconds else None
        return {
            'backend': 'irodori', 'model': self.options['irodori_model'],
            'references': len(self.references), 'audio_profile': self.audio_profile,
            'state': self.state, 'error': self.load_error if self.state in ('error', 'off') else None,
            'current': current[0] if current else None, 'working_on': current,
            'workers': {'ready': self._ready, 'total': self.workers},
            'queued': {'now': queued[NOW], 'soon': queued[SOON], 'later': queued[LATER],
                       'background': queued[BACKGROUND]},
            'by_character': by_character,
            'generated': self.generated, 'rtf': round(rtf, 3) if rtf else None,
            # Seconds of audio recorded per second of wall time, across all workers.
            'speed': round(self.audio_seconds / (time.monotonic() - self._started), 2) if self.generated else None,
        }
