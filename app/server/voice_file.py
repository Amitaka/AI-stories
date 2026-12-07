"""The format every synthesised line is kept in: Opus at 64 kbps in an Ogg file, about a twelfth of
the 48 kHz 16-bit WAV the model produces. Reference clips and voice samples stay WAV."""
from __future__ import annotations

import shutil
from functools import lru_cache
import subprocess
from pathlib import Path

VOICE_EXT = '.ogg'
VOICE_MEDIA_TYPE = 'audio/ogg'
VOICE_BITRATE = '64k'
# Opus counts time in 48 kHz samples whatever the rate of the audio that went in.
OPUS_RATE = 48000
# An Ogg page is at most 65307 bytes, so the last one always starts inside this much of the end.
TAIL_BYTES = 65536


def find_encoder() -> str:
    path = shutil.which('ffmpeg')
    if not path:
        raise RuntimeError('ffmpeg is not on PATH; voice lines are stored as Opus and need it')
    return path


def encode_voice(source: Path, target: Path, encoder: str = 'ffmpeg'):
    """Encode one WAV into `target`. stdin is closed off: the worker's own stdin carries its jobs."""
    done = subprocess.run(
        [encoder, '-nostdin', '-v', 'error', '-y', '-i', str(source), '-map', '0:a:0', '-map_metadata', '-1',
         '-c:a', 'libopus', '-b:a', VOICE_BITRATE, '-f', 'ogg', str(target)],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if done.returncode or not target.is_file() or not target.stat().st_size:
        raise RuntimeError('ffmpeg could not encode the line: '
                           + done.stderr.decode('utf-8', 'replace').strip()[-300:])


def voice_seconds(path: Path) -> float:
    """Length of a recording, read from the Ogg pages without decoding; 0 when it cannot be read."""
    try:
        with open(path, 'rb') as f:
            head = f.read(40)
            f.seek(0, 2)
            f.seek(max(0, f.tell() - TAIL_BYTES))
            tail = f.read()
    except OSError:
        return 0.0
    last = tail.rfind(b'OggS\x00')
    if head[:4] != b'OggS' or head[28:36] != b'OpusHead' or last < 0 or len(tail) < last + 14:
        return 0.0
    skipped = int.from_bytes(head[38:40], 'little')
    end = int.from_bytes(tail[last + 6:last + 14], 'little', signed=True)
    return max(0, end - skipped) / OPUS_RATE


# Subtitle-only lines: how long a silent stand-in lasts for a line of Japanese.
SILENT_BASE_SECONDS = 0.8
SILENT_SECONDS_PER_CHAR = 0.14
SILENT_MAX_SECONDS = 20.0
SILENT_STEP_SECONDS = 0.2


def silent_seconds(text: str) -> float:
    """About as long as the line would take to say: the subtitle types itself out over it.
    Rounded to a few lengths, so one encoded silence serves every line of that length."""
    spoken = sum(1 for ch in text if ch.isalnum())
    seconds = min(SILENT_MAX_SECONDS, SILENT_BASE_SECONDS + SILENT_SECONDS_PER_CHAR * spoken)
    return round(round(seconds / SILENT_STEP_SECONDS) * SILENT_STEP_SECONDS, 2)


@lru_cache(maxsize=None)
def _silence(seconds: float, encoder: str) -> bytes:
    done = subprocess.run(
        [encoder, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', f'anullsrc=r={OPUS_RATE}:cl=mono',
         '-t', f'{seconds:.2f}', '-c:a', 'libopus', '-b:a', '16k', '-f', 'ogg', 'pipe:1'],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if done.returncode or not done.stdout:
        raise RuntimeError('ffmpeg could not write a silent line: '
                           + done.stderr.decode('utf-8', 'replace').strip()[-300:])
    return done.stdout


def write_silence(target: Path, seconds: float, encoder: str | None = None):
    """Write `seconds` of silence in the format recorded lines are kept in."""
    data = _silence(seconds, encoder or find_encoder())
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f'{target.stem}.silent.tmp')
    try:
        tmp.write_bytes(data)
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)
