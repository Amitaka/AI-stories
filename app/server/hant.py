"""Subtitles a model wrote in simplified Chinese, put back into Taiwan traditional Chinese.

The prompts ask for traditional Chinese, but some models now and then answer a line in simplified
or in a mix of both. Only a line that has a character used in simplified Chinese alone is touched,
so text that is already traditional is never rewritten. The table (hant.txt) is built from the
OpenCC dictionaries by tools/build_hant.mjs.
"""
from __future__ import annotations

import logging
import re
from functools import lru_cache
from pathlib import Path

log = logging.getLogger('hant')

KANA = re.compile(r'[぀-ヿ]')


def _pairs(row: str) -> dict[str, str]:
    return dict(p.split(' ', 1) for p in row.split('|') if ' ' in p)


def _big5(c: str) -> bool:
    try:
        c.encode('big5')
        return True
    except UnicodeEncodeError:
        return False


@lru_cache(maxsize=1)
def _table() -> tuple[dict[str, str], dict[str, str], int, dict[int, str], frozenset[str]]:
    try:
        chars, phrases, variants = (Path(__file__).with_name('hant.txt').read_text(encoding='utf-8').splitlines() + ['', '', ''])[:3]
    except OSError:
        log.exception('hant.txt is missing; subtitles are shown as written')
        return {}, {}, 1, {}, frozenset()
    chars, phrases = _pairs(chars), _pairs(phrases)
    # OpenCC writes 臺; subtitles here use 台 like the rest of the project.
    after = {**{ord(k): v for k, v in _pairs(variants).items()}, ord('臺'): '台'}
    # 后, 里, 干, 面… are simplified forms that traditional Chinese uses too (for other words), so
    # they do not tell the two apart; a character Big5 cannot write does.
    simplified = frozenset(c for c in chars if not _big5(c))
    return chars, phrases, max(map(len, phrases), default=1), after, simplified


def is_simplified(text: str) -> bool:
    simplified = _table()[4]
    return any(c in simplified for c in text)


def to_hant(text: str) -> str:
    """`text` in traditional Chinese; unchanged unless it has simplified-only characters."""
    if not text or not is_simplified(text):
        return text
    chars, phrases, longest, after, _ = _table()
    out, i = [], 0
    while i < len(text):
        for n in range(min(longest, len(text) - i), 1, -1):
            if (hit := phrases.get(text[i:i + n])) is not None:
                out.append(hit)
                i += n
                break
        else:
            out.append(chars.get(text[i], text[i]))
            i += 1
    return ''.join(out).translate(after)


def rows_to_hant(text: str) -> str:
    """Row by row, leaving Japanese rows (anything with kana) alone."""
    return '\n'.join(r if KANA.search(r) else to_hant(r) for r in text.split('\n'))
