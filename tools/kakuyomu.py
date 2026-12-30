"""Browse public Kakuyomu novels and save episodes for private local use.

Python 3.10+, standard library only. No official API: read Next.js Apollo data.
Anime exclusion checks metadata text only; it is not an adaptation catalogue.
"""
from __future__ import annotations

import argparse
import calendar
import datetime
import gzip
import json
import os
import re
import sys
import time
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

# tools/ai-story runs this with -I, which leaves the script's own folder off sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import source_images  # noqa: E402

USER_AGENT = "ai-storys/0.1 (personal reader)"
BASE_URL = "https://kakuyomu.jp"
GENRES = {
    "fantasy": ("異世界ファンタジー", "異世界奇幻"),
    "action": ("現代ファンタジー", "現代奇幻"),
    "sf": ("SF", "科幻"),
    "love_story": ("恋愛", "戀愛"),
    "romance": ("ラブコメ", "戀愛喜劇"),
    "drama": ("現代ドラマ", "現代人情劇"),
    "horror": ("ホラー", "恐怖"),
    "mystery": ("ミステリー", "推理"),
    "nonfiction": ("エッセイ・ノンフィクション", "隨筆與非虛構"),
    "history": ("歴史・時代・伝奇", "歷史、時代與傳奇"),
    "criticism": ("創作論・評論", "創作論與評論"),
    "others": ("詩・童話・その他", "詩、童話與其他"),
}
ORDERS = {"weekly": "weekly", "popular": "popular", "new": "published_at",
          "updated": "last_episode_published_at", "published_at": "published_at",
          "last_episode_published_at": "last_episode_published_at"}
ANIME_TEXT = re.compile(r"アニメ(?:化|放送|放映|[0-9０-９一二三四五]+期|第[0-9０-９一二三四五]+期)|"
                        r"(?:TV|ＴＶ|テレビ|劇場版?)アニメ")
_last_request: float | None = None


def _work_id(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]+", value):
        raise ValueError("Invalid work_id: expected ASCII digits")
    return value


def _check_url(url: str) -> None:
    parts = urlsplit(url)
    if not (parts.scheme == "https" and parts.hostname == "kakuyomu.jp"
            and not parts.username and not parts.password and parts.port in (None, 443)
            and not parts.fragment
            and (parts.path == "/search" or re.fullmatch(
                r"/works/[0-9]+(?:/episodes/[0-9]+)?/?", parts.path))):
        raise ValueError(f"Refusing URL outside the public Kakuyomu endpoints: {url}")


def _pace(url: str) -> None:
    global _last_request
    _check_url(url)
    if _last_request is not None:
        delay = 1.5 - (time.monotonic() - _last_request)
        if delay > 0:
            time.sleep(delay)
    _last_request = time.monotonic()


class _Redirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _pace(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _request(url: str) -> bytes:
    global _last_request
    opener = build_opener(_Redirects())
    for attempt in range(4):
        _pace(url)
        try:
            req = Request(url, headers={"User-Agent": USER_AGENT,
                                        "Accept-Encoding": "gzip"})
            with opener.open(req, timeout=45) as response:
                data = response.read()
            return gzip.decompress(data) if data.startswith(b"\x1f\x8b") else data
        except HTTPError as exc:
            status = exc.code
            retry_after = exc.headers.get("Retry-After", "")
            exc.close()
            if status != 429 and not 500 <= status <= 599:
                raise RuntimeError(f"HTTP {status}: {url}") from exc
            if attempt == 3:
                raise RuntimeError(f"HTTP {status} after 3 retries: {url}") from exc
            delay = max(2.0 ** (attempt + 1),
                        float(retry_after) if retry_after.isdigit() else 0.0)
            time.sleep(delay)
        except URLError as exc:
            raise RuntimeError(f"Request failed for {url}: {exc.reason}") from exc
        finally:
            _last_request = time.monotonic()
    raise AssertionError("unreachable")


class _PageParser(HTMLParser):
    """Read JSON and result-title links without depending on generated CSS names."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.in_json = False
        self.heading = False
        self.json_chunks: list[str] = []
        self.work_ids: list[str] = []
        self.text: list[str] = []

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        if tag == 'script' and attr.get('id') == '__NEXT_DATA__':
            self.in_json = True
        if tag in ('h2', 'h3', 'h4'):
            self.heading = True
        if tag == 'a' and self.heading:
            match = re.fullmatch(r'(?:https://kakuyomu.jp)?/works/([0-9]+)/?', attr.get('href') or '')
            if match and match[1] not in self.work_ids:
                self.work_ids.append(match[1])

    def handle_endtag(self, tag):
        if tag == 'script':
            self.in_json = False
        if tag in ('h2', 'h3', 'h4'):
            self.heading = False

    def handle_data(self, data):
        if self.in_json:
            self.json_chunks.append(data)
        else:
            self.text.append(data)


def _page(source: str) -> tuple[dict, _PageParser]:
    parser = _PageParser()
    parser.feed(source)
    parser.close()
    try:
        state = json.loads(''.join(parser.json_chunks))['props']['pageProps']['__APOLLO_STATE__']
        if not isinstance(state, dict):
            raise ValueError('Apollo state is not an object')
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError('Kakuyomu Next.js Apollo data missing or changed') from exc
    return state, parser


def _resolve(value: Any, state: dict) -> dict:
    if not isinstance(value, dict):
        return {}
    return state.get(value['__ref'], {}) if '__ref' in value else value


def _day(stamp: Any) -> str:
    """A time the site gives (UTC) as a day in Japan time; '' when it cannot be read."""
    try:
        parsed = time.strptime(str(stamp)[:19], '%Y-%m-%dT%H:%M:%S')
    except ValueError:
        return ''
    return time.strftime('%Y-%m-%d', time.gmtime(calendar.timegm(parsed) + 9 * 3600))


def _days_since(day: str) -> int | None:
    """Days from a YYYY-MM-DD day to today; None when the day is unknown. The reader of the tool's
    output may not know today's date, so the gap is counted here."""
    try:
        return max(0, (datetime.date.today() - datetime.date.fromisoformat(day)).days)
    except ValueError:
        return None


def _unavailable(work: dict) -> bool:
    # Kakuyomu hosts no R18 works; 性描写有り (isSexual, like Narou's R15) and the
    # cruelty/violence self-ratings are ordinary works. Only private works are skipped.
    return work.get('isPublic') is False


def _novel(work: dict, state: dict) -> dict[str, Any]:
    code = _work_id(work['id'])
    if _unavailable(work):
        raise ValueError(f'Work {code} is private or unavailable')
    author = _resolve(work.get('author'), state)
    writer = work.get('alternateAuthorName') or author.get('activityName') or author.get('name', '')
    genre = str(work.get('genre', '')).lower()
    tags = work.get('tagLabels') or []
    stars = int(work.get('reviewPoint') or work.get('totalReviewPoint') or 0)
    updated = _day(work.get('lastEpisodePublishedAt'))
    return {
        'site': 'kakuyomu', 'work_id': code, 'url': f'{BASE_URL}/works/{code}',
        'title': work['title'], 'writer': writer, 'author': writer,
        'catchphrase': work.get('catchphrase') or '', 'story': work.get('introduction') or '',
        'genre': genre, 'genre_zh': GENRES.get(genre, ('', '未知類別'))[1],
        'keywords': ' '.join(tags), 'tags': tags,
        'chapters': int(work.get('publicEpisodeCount') or 0),
        'length': int(work.get('totalCharacterCount') or 0),
        'end': 'finished' if work.get('serialStatus') == 'COMPLETED' else 'ongoing',
        # The day the newest episode went public: 'ongoing' only means the author never marked
        # the work finished, so this is what tells a live serial from a dropped one.
        'first_published': _day(work.get('publishedAt')),
        'last_updated': updated, 'days_since_update': _days_since(updated),
        'global_point': stars, 'stars': stars,
    }


def _search_page(source: str) -> tuple[list[dict], int | None]:
    state, parser = _page(source)
    # Search results are normalized Work refs reachable from ROOT_QUERY's search
    # connection. Never take every Work entity (recommendations may also exist).
    found: list[dict] = []
    visited: set[str] = set()
    totals: list[int] = []

    def walk(value):
        if isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, dict):
            ref = value.get('__ref')
            if ref:
                if ref in visited:
                    return
                visited.add(ref)
                resolved = _resolve(value, state)
                if ref.startswith('Work:'):
                    found.append(resolved)
                    return
                walk(resolved)
            elif value.get('__typename') == 'Work':
                found.append(value)
            else:
                for key, item in value.items():
                    if key in ('totalCount', 'total', 'totalWorksCount') and type(item) is int:
                        totals.append(item)
                    walk(item)

    connections = [value for key, value in state.get('ROOT_QUERY', {}).items()
                   if 'search' in key.lower()]
    for connection in connections:
        walk(connection)
    if parser.work_ids:
        # Visible result headings are authoritative for order/membership even if
        # the cache also contains other search connections.
        found = [state.get(f'Work:{code}', {}) for code in parser.work_ids]
    text = ''.join(parser.text)
    match = re.search(r'全\s*([0-9,]+)\s*件', text)
    total = int(match[1].replace(',', '')) if match else (max(totals) if totals else None)
    if not connections and not parser.work_ids and total != 0:
        raise ValueError('Kakuyomu search results missing or changed')
    if any(not work.get('id') or not work.get('title') for work in found):
        raise ValueError('Kakuyomu search Work metadata missing or changed')
    return [{**work, '_normalized': None if _unavailable(work) else _novel(work, state)}
            for work in found], total


def search(*, word: str | None = None, genre: str | None = None,
           order: str = 'popular', min_chapters: int = 10, limit: int = 10,
           exclude_anime: bool = False, exclude: str | None = None) -> dict[str, Any]:
    if not 1 <= limit <= 50 or min_chapters < 0:
        raise ValueError('limit must be 1..50; min_chapters must be nonnegative')
    if order not in ORDERS:
        raise ValueError('Unknown search order')
    if genre and genre not in GENRES:
        raise ValueError('genre must be a known code (see genres)')
    skip = {_work_id(part.strip()) for part in (exclude or '').split(',') if part.strip()}
    params = {'q': word or '', 'order': ORDERS[order]}
    if genre:
        params['genre_name'] = genre
    novels: list[dict] = []
    seen: set[str] = set()
    total = None
    scanned = 0
    for page in range(1, 101):
        rows, total = _search_page(_request(BASE_URL + '/search?' + urlencode(
            {**params, 'page': page})).decode('utf-8-sig'))
        fresh = [row for row in rows if row['id'] not in seen]
        if not fresh:
            break
        for row in fresh:
            seen.add(row['id'])
            scanned += 1
            if row['id'] in skip or _unavailable(row):
                continue
            novel = row['_normalized']
            if genre and novel['genre'] != genre:
                continue
            if novel['chapters'] < min_chapters:
                continue
            if exclude_anime and ANIME_TEXT.search(' '.join(
                    str(novel[key]) for key in ('title', 'catchphrase', 'story', 'keywords'))):
                continue
            novels.append(novel)
            if len(novels) == limit:
                break
        if len(novels) == limit or (total is not None and len(seen) >= total):
            break
    return {'novels': novels, 'total': total, 'scanned': scanned,
            'scan_limit_reached': page == 100 and (total is None or len(seen) < total)}


def _work_page(work_id: str) -> tuple[dict, dict, dict]:
    code = _work_id(work_id)
    state, _ = _page(_request(f'{BASE_URL}/works/{code}').decode('utf-8-sig'))
    work = state.get(f'Work:{code}', {})
    if work.get('id') != code or not work.get('title'):
        raise ValueError(f'Public work {code} not found in Kakuyomu Apollo data')
    return _novel(work, state), work, state


def info(work_id: str) -> dict[str, Any]:
    return _work_page(work_id)[0]


def _episodes(work: dict, state: dict) -> list[dict]:
    toc = work.get('tableOfContentsV2')
    if toc is None:
        toc = work.get('tableOfContents')
    if not isinstance(toc, list):
        raise ValueError('Kakuyomu public table of contents missing or changed')
    episodes = []
    seen = set()
    for entry in toc:
        chapter = _resolve(entry, state)
        for ref in chapter.get('episodeUnions', []):
            ep = _resolve(ref, state)
            if ep.get('__typename') not in ('Episode', 'PublicEpisode'):
                continue
            if (ep.get('isPublic') is False or ep.get('isPublished') is False
                    or ep.get('publicationStatus', 'PUBLISHED') not in ('PUBLIC', 'PUBLISHED')):
                continue
            code = _work_id(ep.get('id'))
            if code not in seen:
                episodes.append(ep)
                seen.add(code)
    if len(episodes) != int(work.get('publicEpisodeCount') or 0):
        raise ValueError('Public episode count differs from TOC; refusing to misnumber chapters')
    return episodes


def _published(ep: dict) -> str:
    """The day the episode went public; '' when unknown."""
    return _day(ep.get('publishedAt'))


class _EpisodeParser(HTMLParser):
    _VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
             'link', 'meta', 'param', 'source', 'track', 'wbr'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, bool]] = []
        self.depth: int | None = None
        self.chunks: list[str] = []
        self.images: list[str] = []

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        classes = (attr.get('class') or '').split()
        if self.depth is None and 'widget-episodeBody' in classes:
            self.depth = len(self.stack)
        suppressed = tag in ('rt', 'rp', 'script', 'style') or any(v for _, v in self.stack)
        if self.depth is not None and not suppressed:
            if tag == 'p':
                self.chunks.append('\n\n')
            elif tag == 'br':
                self.chunks.append('\n')
            elif tag == 'img' and attr.get('src'):
                self.chunks.append(source_images.slot(len(self.images)))
                self.images.append(attr['src'])
        if tag not in self._VOID:
            self.stack.append((tag, suppressed))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self._VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                if self.depth is not None and tag == 'p' and not self.stack[index][1]:
                    self.chunks.append('\n\n')
                del self.stack[index:]
                if self.depth is not None and len(self.stack) <= self.depth:
                    self.depth = None
                break

    def handle_data(self, data):
        if self.depth is not None and not any(v for _, v in self.stack):
            if data.strip() or '\n' not in data:
                self.chunks.append(data.replace('\r\n', '\n').replace('\r', '\n'))


def _parse_episode(source: str, url: str, images: list[str] | None = None) -> str:
    """The episode text. With `images`, each <img> leaves a source_images slot in the text and
    its src in the list; without it pictures are dropped."""
    parser = _EpisodeParser()
    parser.feed(source)
    parser.close()
    body = re.sub(r'\n{3,}', '\n\n', ''.join(parser.chunks)).strip('\n\t ')
    if images is None:
        body = source_images.drop(body)
    else:
        images.extend(parser.images)
    if not body:
        raise ValueError(f'Public episode body missing or inaccessible: {url}')
    return body


def fetch(work_id: str, start: int, end: int, out_dir: str | Path, *,
          force: bool = False) -> dict[str, Any]:
    code = _work_id(work_id)
    if start < 1 or end < start:
        raise ValueError('Chapter range must satisfy 1 <= from <= to')
    novel, work, state = _work_page(code)
    episodes = _episodes(work, state)
    if start > len(episodes):
        raise ValueError(f'{code} has only {len(episodes)} public episodes')
    actual_end = min(end, len(episodes))
    out = Path(out_dir).expanduser().resolve()
    meta_path = out / 'meta.json'
    if meta_path.exists():
        previous = json.loads(meta_path.read_text(encoding='utf-8'))
        if previous.get('work_id') != code or previous.get('site') != 'kakuyomu':
            raise ValueError(f'Output directory contains metadata for another novel: {out}')
    out.mkdir(parents=True, exist_ok=True)
    files = []
    for number in range(start, actual_end + 1):
        ep = episodes[number - 1]
        url = f"{novel['url']}/episodes/{ep['id']}"
        path = out / f'ch_{number:03d}.txt'
        skipped = path.exists() and not force
        if skipped:
            text = path.read_text(encoding='utf-8')
        else:
            sources: list[str] = []
            body = _parse_episode(_request(url).decode('utf-8-sig'), url, sources)
            body, images = source_images.place(body, sources, out, path.stem, page_url=url,
                                               user_agent=USER_AGENT)
            text = f"# {ep['title']}\n\n{body}\n"
            path.write_text(text, encoding='utf-8', newline='\n')
        if skipped:
            images = sorted(p.name for p in (out / source_images.FOLDER).glob(f'{path.stem}_*'))
        files.append({'chapter': number, 'episode_id': ep['id'], 'path': str(path),
                      'url': url, 'published_at': _published(ep),
                      'chars': len(text), 'skipped': skipped, 'images': images})
    novel.pop('days_since_update', None)  # true on the day of the fetch only
    meta = {**novel, 'requested_range': {'from': start, 'to': end},
            'fetched_range': {'from': start, 'to': actual_end},
            'fetch_time': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'files': files}
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + '\n',
                         encoding='utf-8', newline='\n')
    return {'site': 'kakuyomu', 'work_id': code, 'meta': str(meta_path),
            'requested_range': meta['requested_range'], 'fetched_range': meta['fetched_range'],
            'files': files, 'total_chars': sum(item['chars'] for item in files)}


def removed_works(site: str) -> list[str]:
    """Works the listener deleted from the active character's shelf (her reading log)."""
    ident = os.environ.get('AI_CHARACTER')
    if ident not in {'claude', 'deepseek', 'gemini', 'gpt', 'grok'}:
        return []
    path = Path(__file__).resolve().parents[1] / 'characters' / ident / 'stories' / '_talk' / 'reading.json'
    try:
        removed = json.loads(path.read_text(encoding='utf-8')).get('removed')
    except (OSError, ValueError, UnicodeError, AttributeError):
        return []
    if not isinstance(removed, dict):
        return []
    return [key.split(':', 1)[1] for key in removed
            if isinstance(key, str) and re.fullmatch(re.escape(site) + r':[0-9]+', key)]


def shelf_works(site: str) -> list[str]:
    """Works the active character already has a book of on her own shelf."""
    ident = os.environ.get('AI_CHARACTER')
    if ident not in {'claude', 'deepseek', 'gemini', 'gpt', 'grok'}:
        return []
    stories = Path(__file__).resolve().parents[1] / 'characters' / ident / 'stories'
    codes = []
    try:
        folders = sorted(stories.iterdir())
    except OSError:
        return []
    for folder in folders:
        if folder.name.startswith('_'):
            continue
        try:
            meta = json.loads((folder / 'meta.json').read_text(encoding='utf-8'))
            source = meta.get('source') if meta.get('kind') == site else None
        except (OSError, ValueError, UnicodeError, AttributeError):
            continue
        if not isinstance(source, dict):
            continue
        code = str(source.get('work_id') or '').strip()
        if not code and (found := re.search(r'kakuyomu\.jp/works/(\d+)', str(source.get('url') or ''))):
            code = found[1]
        if re.fullmatch(r'[0-9]+', code):
            codes.append(code)
    return codes


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('genres', help='Print Japanese and Traditional Chinese genre names', allow_abbrev=False)
    finder = commands.add_parser('search', help='Search public Kakuyomu works', allow_abbrev=False)
    finder.add_argument('--word')
    finder.add_argument('--genre', help='Genre code (see genres)')
    finder.add_argument('--order', default='popular', choices=ORDERS)
    finder.add_argument('--min-chapters', type=int, default=10)
    finder.add_argument('--limit', type=int, default=10)
    finder.add_argument('--exclude-anime', action='store_true', help='Metadata text only')
    finder.add_argument('--exclude', help='Comma-separated work IDs')
    detail = commands.add_parser('info', allow_abbrev=False)
    detail.add_argument('work_id')
    downloader = commands.add_parser('fetch', allow_abbrev=False)
    downloader.add_argument('work_id')
    downloader.add_argument('--from', dest='start', type=int, default=1)
    downloader.add_argument('--to', dest='end', type=int, default=10)
    downloader.add_argument('--out', dest='out_dir', required=True)
    downloader.add_argument('--force', action='store_true')
    args = vars(parser.parse_args(argv))
    command = args.pop('command')
    try:
        if command == 'genres':
            result = [{'code': code, 'ja': names[0], 'zh': names[1]} for code, names in GENRES.items()]
        elif command == 'search':
            if args['exclude_anime']:
                # A recommendation search: leave out what the listener deleted and what is
                # already on her shelf. A search for a work he named (no --exclude-anime)
                # still finds it.
                args['exclude'] = ','.join(filter(None, [
                    args['exclude'], *removed_works('kakuyomu'), *shelf_works('kakuyomu')]))
            result = search(**args)['novels']
        elif command == 'info':
            result = info(**args)
        else:
            ident = os.environ.get('AI_CHARACTER')
            if ident:
                if ident not in {'claude', 'deepseek', 'gemini', 'gpt', 'grok'}:
                    raise ValueError('Unknown AI_CHARACTER')
                root = Path(__file__).resolve().parents[1]
                library = (root / 'characters' / ident / 'stories').resolve()
                output = Path(args['out_dir'])
                if not output.is_absolute() and output.parts and output.parts[0] == 'stories':
                    output = library.joinpath(*output.parts[1:])
                else:
                    output = (root / output).resolve()
                if not output.resolve().is_relative_to(library):
                    raise ValueError('Novel source output must stay in the active character library')
                args['out_dir'] = str(output)
            result = fetch(**args)
    except (ValueError, RuntimeError, OSError, EOFError) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False, indent=2))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())


