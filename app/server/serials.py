"""Serials on the shelf: whether the original has new episodes since the book caught up with it.

meta.json holds the episode count from the day the book was last written, so a serial told up to
its latest episode looks finished on the shelf. The player asks なろう and カクヨム again for those
books and keeps the answer in `_talk/serials.json`; the shelf reads the count from there until the
book's own meta.json is written again."""
from __future__ import annotations

import json
import logging
import re
import sys
import threading
import time
from pathlib import Path

from storage import atomic_json

TOOLS = Path(__file__).resolve().parents[2] / 'tools'
# How long before the same book is asked about again, whether or not the last request got through.
CHECK_SECONDS = 2 * 3600
# One request at a time for all characters: the tools pace themselves per process, not per thread.
_network = threading.Lock()
_CODES = {'kakuyomu': ('work_id', r'[0-9]+'), 'syosetu': ('ncode', r'n[0-9]{4}[a-z]+')}


def source_chapters(kind: str, code: str) -> int:
    """Public episodes of the original right now."""
    if str(TOOLS) not in sys.path:
        sys.path.append(str(TOOLS))
    if kind == 'kakuyomu':
        import kakuyomu
        return int(kakuyomu.info(code)['chapters'])
    import syosetu
    return int(syosetu.info(code)['chapters'])


def _code(meta: dict) -> str | None:
    key, pattern = _CODES.get(meta.get('kind'), (None, None))
    source = meta.get('source')
    code = source.get(key) if key and isinstance(source, dict) else None
    return code if isinstance(code, str) and re.fullmatch(pattern, code) else None


def _caught_up(meta: dict, total: int) -> bool:
    """Told up to the last episode the player knows of, and not marked as over."""
    covered = meta['source'].get('chapters_covered')
    return (meta.get('status') != 'complete' and isinstance(covered, list) and len(covered) == 2
            and type(covered[1]) is int and covered[1] >= total)


class SerialWatch:
    def __init__(self, stories_dir: Path, lookup=source_chapters):
        self.stories = Path(stories_dir)
        self.path = self.stories / '_talk' / 'serials.json'
        self.lookup = lookup
        self.lock = threading.Lock()

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError, ValueError, UnicodeError):
            return {}
        return {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}

    def _total(self, story_id: str, meta: dict, entry: dict) -> int:
        """The count asked for after meta.json was last written, or else the one in meta.json."""
        total = meta['source'].get('total_chapters')
        total = total if type(total) is int else 0
        known, checked = entry.get('total'), entry.get('checked')
        if type(known) is not int or not isinstance(checked, (int, float)):
            return total
        try:
            written = (self.stories / story_id / 'meta.json').stat().st_mtime
        except OSError:
            return total
        return known if checked > written else total

    def apply(self, books: list[dict]) -> list[dict]:
        """Put the current episode count into the books sent to the shelf and the player."""
        with self.lock:
            data = self._read()
        for book in books:
            entry = data.get(book.get('id'))
            if entry and _code(book):
                book['source'] = {**book['source'], 'total_chapters': self._total(book['id'], book, entry)}
        return books

    def check(self, library, now: float | None = None) -> list[str]:
        """Ask about the caught-up serials that are due; returns the books that got new episodes."""
        now = time.time() if now is None else now
        ids = library.ids()
        with self.lock:
            data = self._read()
        news = []
        for story_id in ids:
            try:
                meta = library.get(story_id).meta
            except Exception:  # a half-written book must not stop the others
                continue
            code = _code(meta)
            entry = data.get(story_id, {})
            tried = entry.get('tried')
            if not code or (isinstance(tried, (int, float)) and 0 <= now - tried < CHECK_SECONDS):
                continue
            before = self._total(story_id, meta, entry)
            if not _caught_up(meta, before):
                continue
            row = {**entry, 'tried': now}
            try:
                with _network:
                    chapters = self.lookup(meta['kind'], code)
                row.update(total=chapters, checked=now)
                if chapters > before:
                    news.append(story_id)
                    logging.getLogger('api').info('%s has new episodes: %s -> %s', story_id, before, chapters)
            except Exception as e:
                logging.getLogger('api').warning('could not ask about new episodes of %s: %s', story_id, e)
            with self.lock:
                data = self._read()
                data[story_id] = row
                self.path.parent.mkdir(parents=True, exist_ok=True)
                atomic_json(self.path, {k: v for k, v in data.items() if k in ids})
        return news
