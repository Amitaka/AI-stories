"""TRPG scenarios posted as pixiv novels: tag search and the full text of one work.

pixiv has no documented API; these are the JSON routes its own pages call. Only works open to
everyone (全年齢, no login) are read, one at a time, when the listener asks for them.
"""
from __future__ import annotations

import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request

BASE = 'https://www.pixiv.net'
HEADERS = {'User-Agent': 'Mozilla/5.0', 'Referer': BASE + '/', 'Accept-Language': 'ja'}
TIMEOUT = 20
# A scenario goes into the keeper's prompt whole; longer ones are refused rather than cut.
MAX_CHARS = 45000
_ID = re.compile(r'(?:novel/show\.php\?id=|/novel/|^\s*)(\d{5,12})(?!\d)')
_TAG = re.compile(r'<[^>]+>')


class PixivError(Exception):
    """Worded for the listener."""


def novel_id(text: str) -> str | None:
    """The work id in a pixiv novel link, or a bare id."""
    m = _ID.search(text or '')
    return m.group(1) if m else None


def _get(path: str, params: dict | None = None) -> dict:
    url = BASE + path + ('?' + urllib.parse.urlencode(params) if params else '')
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=TIMEOUT) as r:
            data = json.loads(r.read().decode('utf-8'))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise PixivError('pixiv 上找不到這篇作品，可能已經刪除或設為不公開。') from None
        raise PixivError(f'pixiv 沒有回應（HTTP {exc.code}）。') from None
    except (OSError, ValueError) as exc:
        raise PixivError(f'連不上 pixiv：{exc}') from None
    if data.get('error') or not isinstance(data.get('body'), dict):
        raise PixivError(f'pixiv 回報錯誤：{data.get("message") or "沒有內容"}')
    return data['body']


def _plain(text: str) -> str:
    text = re.sub(r'<br\s*/?>', '\n', text or '')
    return html.unescape(_TAG.sub('', text)).strip()


def search(word: str, page: int = 1) -> dict:
    """Novels tagged with every word of `word` (partial tag match), newest first, 全年齢 only."""
    word = ' '.join(word.split())
    if not word:
        raise PixivError('請輸入要搜尋的標籤。')
    body = _get('/ajax/search/novels/' + urllib.parse.quote(word, safe=''),
                {'word': word, 'order': 'date_d', 'mode': 'safe', 'p': max(1, int(page)),
                 's_mode': 's_tag', 'lang': 'ja'})
    novel = body.get('novel') or {}
    items = []
    for n in novel.get('data') or []:
        if not n.get('id') or n.get('xRestrict'):
            continue
        chars = int(n.get('textCount') or 0)
        items.append({
            'id': str(n['id']), 'title': n.get('title') or '', 'author': n.get('userName') or '',
            'chars': chars, 'bookmarks': int(n.get('bookmarkCount') or 0),
            'tags': [t for t in (n.get('tags') or []) if isinstance(t, str)][:10],
            'summary': _plain(n.get('description') or ''),
            'date': (n.get('createDate') or '')[:10],
            'too_long': chars > MAX_CHARS,
            'url': f'{BASE}/novel/show.php?id={n["id"]}',
        })
    return {'word': word, 'page': max(1, int(page)), 'total': int(novel.get('total') or 0), 'items': items}


def clean(content: str) -> str:
    """pixiv's novel markup -> plain text the keeper can read."""
    text = content.replace('\r\n', '\n')
    text = re.sub(r'\[newpage\]', '\n\n────────\n\n', text)
    text = re.sub(r'\[chapter:(.*?)\]', lambda m: f'\n## {m.group(1).strip()}\n', text)
    text = re.sub(r'\[\[rb:(.*?)>(.*?)\]\]', lambda m: f'{m.group(1).strip()}（{m.group(2).strip()}）', text)
    text = re.sub(r'\[\[jumpuri:(.*?)>.*?\]\]', lambda m: m.group(1).strip(), text)
    text = re.sub(r'\[jump:\d+\]', '', text)
    text = re.sub(r'\[(?:pixivimage|uploadedimage):[^\]]*\]', '（這裡原本有一張圖，沒有取得）', text)
    return re.sub(r'\n{4,}', '\n\n\n', text).strip()


def fetch(ident: str) -> dict:
    """One novel's full text and what its author wrote about it."""
    ident = novel_id(str(ident)) or ''
    if not ident:
        raise PixivError('這不是 pixiv 小說的網址或編號。')
    body = _get(f'/ajax/novel/{ident}')
    if body.get('xRestrict'):
        raise PixivError('這篇是 R-18 作品，這裡只支援全年齡的劇本。')
    text = clean(body.get('content') or '')
    if len(text) < 300:
        raise PixivError('這篇的內容太短，不像一份劇本（也可能要登入才看得到）。')
    if len(text) > MAX_CHARS:
        raise PixivError(f'這份劇本有 {len(text)} 字，超過一次能讀的 {MAX_CHARS} 字。')
    tags = [t.get('tag') for t in ((body.get('tags') or {}).get('tags') or []) if t.get('tag')]
    return {'id': ident, 'title': body.get('title') or '', 'author': body.get('userName') or '',
            'summary': _plain(body.get('description') or ''), 'tags': tags, 'text': text,
            'images': text.count('（這裡原本有一張圖，沒有取得）'),
            'url': f'{BASE}/novel/show.php?id={ident}'}
