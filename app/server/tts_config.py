"""Shared Irodori settings and reference discovery, without loading GPU libraries."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

DEFAULTS = {
    'irodori_model': 'Aratako/Irodori-TTS-v4.1-Small',
    'model_device': 'cuda',
    'model_precision': 'bf16',
    'codec_device': 'cuda',
    'codec_precision': 'fp32',
    'emotion_voice': True,
    'tts_steps': None,
    'duration_scale': 1.0,
}
AUDIO_EXTENSIONS = {'.wav', '.flac', '.mp3', '.ogg', '.opus', '.m4a', '.aac', '.aif', '.aiff'}


def synthesis_options(config: dict) -> dict:
    return {key: config.get(key, value) for key, value in DEFAULTS.items()}


def reference_files(voice: Path) -> list[Path]:
    if voice.is_file() and voice.suffix.lower() in AUDIO_EXTENSIONS:
        return [voice.resolve()]
    if not voice.is_dir():
        raise FileNotFoundError(f'Reference audio folder not found: {voice}')
    files = sorted((p.resolve() for p in voice.rglob('*')
                    if p.is_file() and p.suffix.lower() in AUDIO_EXTENSIONS),
                   key=lambda p: p.as_posix().casefold())
    if not files:
        raise ValueError(f'No reference audio files in: {voice}')
    return files


def voice_references(voice: Path) -> list[Path]:
    """The reference clips of a voice, or nothing when the listener has not put one there yet:
    this project ships without voices, and a character without one is shown in subtitles only."""
    try:
        return reference_files(voice)
    except (FileNotFoundError, ValueError):
        return []


SILENT_PROFILE = 'silent-v1'


def audio_profile(config: dict, references: list[Path]) -> str:
    """Keep audio from different models, voices and sampling settings separate."""
    if not references:
        return SILENT_PROFILE
    payload = {'settings': synthesis_options(config),
               'references': [hashlib.sha256(p.read_bytes()).hexdigest() for p in references]}
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:16]
    return f'irodori-v1-{digest}'
