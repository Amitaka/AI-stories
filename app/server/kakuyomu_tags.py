"""How a tag is used on カクヨム: how many works carry it, and what else the popular ones among
them carry. Read from the tag's own public page, a page a tag, kept for an hour."""
from __future__ import annotations

import gzip
import html
import re
import threading
import time
from collections import Counter
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, build_opener

from impressions import MAX_BYTES, TIMEOUT, USER_AGENT, _NoRedirect

TAG_URL = 'https://kakuyomu.jp/tags/{}'
COUNT = re.compile(r'<p id="tagCount">\s*([\d,]+)\s*作品')
KEYWORD = re.compile(r'<a href="/tags/[^"]*" itemprop="keywords"><span>(.*?)</span></a>', re.S)
KEEP = 3600
PAUSE = 0.4
NEAR = 12
MOST = 12
# What a tag page's works carry that says nothing of the story: where it is posted, a contest or
# an event it was entered in, how an AI was used.
NOT_ABOUT = re.compile(r'カクヨム|コンテスト|コン\d|賞$|杯$|大会|お題|フェス|企画|書籍化|コミカライズ|^AI(本文|補助)|KAC|\d{4}')

_kept: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()


def fetch(tag: str) -> str | None:
    """The tag's page, or None when no work carries the tag."""
    req = Request(TAG_URL.format(quote(tag, safe='')), headers={'User-Agent': USER_AGENT, 'Accept-Encoding': 'gzip'})
    try:
        with build_opener(_NoRedirect()).open(req, timeout=TIMEOUT) as response:
            data = response.read(MAX_BYTES + 1)
    except HTTPError as exc:
        status = exc.code
        exc.close()
        if status == 404:
            return None
        raise RuntimeError(f'カクヨム回應 {status}') from exc
    except (URLError, OSError) as exc:
        raise RuntimeError('連不上カクヨム') from exc
    if data.startswith(b'\x1f\x8b'):
        data = gzip.decompress(data)
    return data[:MAX_BYTES].decode('utf-8', 'replace')


def parse(tag: str, page: str | None) -> dict:
    """`works`: how many carry the tag. `near`: what the popular works carrying it carry besides,
    the commonest first, each with how many of them do."""
    if page is None:
        return {'tag': tag, 'works': 0, 'near': []}
    found = COUNT.search(page)
    if not found:
        raise RuntimeError('カクヨム的標籤頁讀不出作品數')
    others = Counter(html.unescape(t).strip() for t in KEYWORD.findall(page))
    others.pop(tag, None)
    near = [[t, n] for t, n in others.most_common() if t and not NOT_ABOUT.search(t)][:NEAR]
    return {'tag': tag, 'works': int(found.group(1).replace(',', '')), 'near': near}


def known(tag: str) -> dict | None:
    """What was read of the tag within the hour, without asking again."""
    with _lock:
        kept = _kept.get(tag)
    return kept[1] if kept and time.monotonic() - kept[0] < KEEP else None


def look_up(tag: str) -> dict:
    if (kept := known(tag)) is not None:
        return kept
    row = parse(tag, fetch(tag))
    with _lock:
        _kept[tag] = (time.monotonic(), row)
    return row


def survey(tags: list[str]) -> list[dict]:
    """Each tag as it stands on the site, a page at a time. A tag that could not be read has
    `works` None and says why."""
    rows = []
    for tag in list(dict.fromkeys(t.strip() for t in tags if t.strip() and len(t.strip()) <= 40))[:MOST]:
        asked = known(tag) is None
        try:
            rows.append(look_up(tag))
        except RuntimeError as exc:
            rows.append({'tag': tag, 'works': None, 'near': [], 'problem': str(exc)})
        if asked:
            time.sleep(PAUSE)
    return rows
