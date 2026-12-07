"""The music folder: lists playable tracks and unpacks zip archives dropped into it.

Each zip is extracted once into a folder named after it (the zip itself is left alone). Only audio
files are taken, flattened by name so nothing can escape the folder. Albums often ship every track
twice (mp3 + ogg); one copy per track is kept, and listing skips duplicates the same way.
"""
from __future__ import annotations

import logging
import re
import shutil
import threading
import zipfile
from pathlib import Path

log = logging.getLogger('music')

# Earlier = preferred when one track comes in several formats.
AUDIO_EXTS = ('.mp3', '.ogg', '.m4a', '.opus', '.flac', '.wav', '.webm')
MAX_TRACK_BYTES = 300 * 1024 * 1024
_lock = threading.Lock()


def _track_key(path: Path) -> str:
    # "01 Artist - Title.mp3.ogg" and "01 Artist - Title.mp3.mp3" are the same track.
    name = path.name.lower()
    while True:
        stem, ext = name.rsplit('.', 1) if '.' in name else (name, '')
        if f'.{ext}' not in AUDIO_EXTS:
            return f'{path.parent.as_posix().lower()}/{name}'
        name = stem


def _rank(path: Path) -> int:
    return AUDIO_EXTS.index(path.suffix.lower())


def _extract(archive: Path, target: Path):
    partial = target.with_name(target.name + '.partial')
    shutil.rmtree(partial, ignore_errors=True)
    partial.mkdir(parents=True)
    with zipfile.ZipFile(archive) as z:
        best: dict[str, zipfile.ZipInfo] = {}
        for info in z.infolist():
            name = Path(info.filename.replace('\\', '/')).name
            if info.is_dir() or Path(name).suffix.lower() not in AUDIO_EXTS or info.file_size > MAX_TRACK_BYTES:
                continue
            key = _track_key(Path(name))
            if key not in best or _rank(Path(name)) < _rank(Path(Path(best[key].filename).name)):
                best[key] = info
        for info in best.values():
            with z.open(info) as src, open(partial / Path(info.filename.replace('\\', '/')).name, 'wb') as dst:
                shutil.copyfileobj(src, dst)
    partial.rename(target)
    log.info('unpacked %s: %d tracks', archive.name, len(best))


def unpack_archives(folder: Path):
    """Extract any zip in `folder` that has not been extracted yet."""
    with _lock:
        for archive in sorted(folder.glob('*.zip')):
            target = folder / archive.stem
            if target.exists():
                continue
            try:
                _extract(archive, target)
            except (zipfile.BadZipFile, OSError) as e:
                # A zip still being copied in reads as broken; try again on the next scan.
                log.warning('could not unpack %s: %s', archive.name, e)


def list_tracks(folder: Path) -> list[str]:
    unpack_archives(folder)
    best: dict[str, Path] = {}
    for p in folder.rglob('*'):
        if p.suffix.lower() not in AUDIO_EXTS or any(part.endswith('.partial') for part in p.parts):
            continue
        key = _track_key(p.relative_to(folder))
        if key not in best or _rank(p) < _rank(best[key]):
            best[key] = p
    return sorted(p.relative_to(folder).as_posix() for p in best.values())
