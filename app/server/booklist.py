"""共用書單: every なろう／カクヨム work on any character's shelf or 想聽的書 list, one row a work.
It is put together from the libraries each time and kept nowhere; only the listener sees it, and it
goes into nobody's prompt. Books of a character's own invention have no page to read from and stay out."""
from __future__ import annotations

import json
from pathlib import Path

from reading import SITE_NAMES, book_key
from reviews import read_review
from story import read_progress
from wishlist import Wishlist

WORK = {'syosetu': 'https://ncode.syosetu.com/{}/', 'kakuyomu': 'https://kakuyomu.jp/works/{}'}


def _text(value, limit: int) -> str:
    return ' '.join(value.split())[:limit] if isinstance(value, str) else ''


def _heard(progress: dict | None) -> str:
    if not progress:
        return 'new'
    return 'finished' if progress.get('finished') else 'started' if int(progress.get('index') or 0) > 0 else 'new'


def _shelf(stories: Path):
    """(key, folder, meta) of each なろう／カクヨム book on one shelf."""
    try:
        folders = sorted(f for f in Path(stories).iterdir() if f.is_dir() and not f.name.startswith('_'))
    except OSError:
        return
    for folder in folders:
        try:
            meta = json.loads((folder / 'meta.json').read_text(encoding='utf-8'))
        except (OSError, ValueError, UnicodeError):
            continue
        key = book_key(meta, folder.name) if isinstance(meta, dict) else ''
        if key.split(':', 1)[0] in WORK and key.split(':', 1)[1] != folder.name:
            yield key, folder, meta


def booklist(rooms: list[dict]) -> list[dict]:
    """`rooms`: {'id', 'name', 'stories'} of every character, in the order they are shown.
    Rows the newest first: by the day a book was made or put aside."""
    rows: dict[str, dict] = {}

    def row(key: str) -> dict:
        site, code = key.split(':', 1)
        return rows.setdefault(key, {
            'key': key, 'site': site, 'site_name': SITE_NAMES[site], 'url': WORK[site].format(code),
            'title': '', 'title_ja': '', 'author': '', 'category': '', 'summary': '', 'total': 0,
            'latest': '', 'holders': [], 'wishers': []})

    for room in rooms:
        for key, folder, meta in _shelf(room['stories']):
            source = meta.get('source') if isinstance(meta.get('source'), dict) else {}
            covered = source.get('chapters_covered')
            total = source.get('total_chapters')
            r = row(key)
            r['title'] = r['title'] or _text(meta.get('title'), 80)
            r['title_ja'] = r['title_ja'] or _text(meta.get('title_ja'), 120) or _text(source.get('title'), 120)
            r['author'] = r['author'] or _text(source.get('author'), 60)
            r['category'] = r['category'] or _text(meta.get('category'), 20)
            r['summary'] = r['summary'] or _text(meta.get('summary'), 200)
            if isinstance(total, int) and not isinstance(total, bool):
                r['total'] = max(r['total'], total)
            r['latest'] = max(r['latest'], _text(meta.get('created'), 10))
            review = read_review(folder) or {}
            r['holders'].append({
                'id': room['id'], 'name': room['name'], 'story': folder.name,
                'covered': covered[1] if isinstance(covered, list) and len(covered) == 2 and isinstance(covered[1], int) else 0,
                'heard': _heard(read_progress(folder)), 'stars': review.get('stars', 0)})
    for room in rooms:
        for wish in Wishlist(room['stories']).items():
            if wish['id'].split(':', 1)[0] not in WORK:
                continue
            r = row(wish['id'])
            # Her own shelf crosses a book off her list; another's shelf has the better words for it.
            r['title'] = r['title'] or _text(wish.get('title'), 80)
            r['summary'] = r['summary'] or _text(wish.get('hook'), 200)
            r['meta'] = r.get('meta') or _text(wish.get('meta'), 40)
            r['latest'] = max(r['latest'], _text(wish.get('added'), 10))
            r['wishers'].append({'id': room['id'], 'name': room['name']})
    return sorted(rows.values(), key=lambda r: r['latest'], reverse=True)


def book_request(entry: dict) -> str:
    """What asking for a row says in the story chat: the title and the work's own page."""
    return f'我想聽《{entry["title_ja"] or entry["title"]}》 {entry["url"]}'
