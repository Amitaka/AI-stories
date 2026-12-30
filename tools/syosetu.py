"""Browse general-audience Narou novels and save chapters for private local use.

Python 3.11+, standard library only. Examples:
    python syosetu.py genres
    python syosetu.py search --genre 201,202 --type re --limit 3
    python syosetu.py info n0001a
    python syosetu.py fetch n0001a --from 1 --to 10 --out ./novel

search() returns {"novels": [...], "total": int, "scanned": int}; the CLI
prints just the novel list. API type r means ongoing; re includes finished
serials. Chapter counts are filtered locally because the official API does
not document a general_all_no input filter. At most 2,000 candidates are
scanned (the documented API starting-position limit).
"""

from __future__ import annotations

import argparse
import datetime
import os
import gzip
import json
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
API_URL = "https://api.syosetu.com/novelapi/api/"
NOVEL_URL = "https://ncode.syosetu.com/"
GENRES: dict[int, tuple[str, str]] = {
    0: ("未選択〔未選択〕", "未分類"),
    101: ("異世界〔恋愛〕", "異世界戀愛"),
    102: ("現実世界〔恋愛〕", "現實戀愛"),
    201: ("ハイファンタジー〔ファンタジー〕", "高奇幻"),
    202: ("ローファンタジー〔ファンタジー〕", "低奇幻"),
    301: ("純文学〔文芸〕", "純文學"),
    302: ("ヒューマンドラマ〔文芸〕", "人情劇"),
    303: ("歴史〔文芸〕", "歷史"),
    304: ("推理〔文芸〕", "推理"),
    305: ("ホラー〔文芸〕", "恐怖"),
    306: ("アクション〔文芸〕", "動作"),
    307: ("コメディー〔文芸〕", "喜劇"),
    401: ("VRゲーム〔SF〕", "VR遊戲"),
    402: ("宇宙〔SF〕", "宇宙"),
    403: ("空想科学〔SF〕", "科幻"),
    404: ("パニック〔SF〕", "災難"),
    9901: ("童話〔その他〕", "童話"),
    9902: ("詩〔その他〕", "詩"),
    9903: ("エッセイ〔その他〕", "隨筆"),
    9904: ("リプレイ〔その他〕", "桌遊實錄"),
    9999: ("その他〔その他〕", "其他"),
    9801: ("ノンジャンル〔ノンジャンル〕", "無類別"),
}
ORDERS = (
    "new", "favnovelcnt", "reviewcnt", "hyoka", "hyokaasc", "dailypoint",
    "weeklypoint", "monthlypoint", "quarterpoint", "yearlypoint",
    "impressioncnt", "hyokacnt", "hyokacntasc", "weekly", "lengthdesc",
    "lengthasc", "generalfirstup", "ncodeasc", "ncodedesc", "old",
)
TYPES = ("r", "t", "re", "er", "ter")
# Anime adaptation only: book and manga adaptations stay eligible. Big works rarely
# say so in their synopsis, so the ncode list (tools/build_anime_list.py) does most
# of the work; the words catch works the list does not know yet.
ANIME_WORDS = ("アニメ化", "TVアニメ", "テレビアニメ", "劇場アニメ", "アニメ放送", "アニメ放映")
ANIME_TEXT = re.compile(r"アニメ(?:化|放送|放映|[0-9０-９一二三四五]+期|第[0-9０-９一二三四五]+期)|"
                        r"(?:TV|ＴＶ|テレビ|劇場版?)アニメ")
ANIME_LIST = Path(__file__).resolve().parent / "anime_adapted.json"
_anime_ncodes: set[str] | None = None
_last_ncode_request: float | None = None


def _ncode(value: str) -> str:
    value = value.strip().lower()
    if not re.fullmatch(r"n[0-9]{4}[a-z]+", value):
        raise ValueError("Invalid ncode: expected a code such as n1234ab")
    return value


def _check_url(url: str) -> None:
    parts = urlsplit(url)
    valid = (
        parts.scheme == "https"
        and not parts.username and not parts.password
        and parts.port in (None, 443)
        and (
            (parts.hostname == "api.syosetu.com"
             and parts.path == "/novelapi/api/")
            or (parts.hostname == "ncode.syosetu.com"
                and re.fullmatch(r"/n[0-9]{4}[a-z]+/(?:[1-9][0-9]*/)?", parts.path))
        )
    )
    if not valid:
        raise ValueError(f"Refusing URL outside the general Narou endpoints: {url}")


def _pace(url: str) -> None:
    global _last_ncode_request
    _check_url(url)
    if urlsplit(url).hostname == "ncode.syosetu.com":
        if _last_ncode_request is not None:
            delay = 1.5 - (time.monotonic() - _last_ncode_request)
            if delay > 0:
                time.sleep(delay)
        _last_ncode_request = time.monotonic()


class _Redirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _pace(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _request(url: str) -> bytes:
    global _last_ncode_request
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
            if urlsplit(url).hostname == "ncode.syosetu.com":
                _last_ncode_request = time.monotonic()
    raise AssertionError("unreachable")


def _api(params: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
    query = {"out": "json", "gzip": 5,
             "of": "n-t-w-g-s-k-ga-l-e-gp-nt-gf-gl", **params}
    url = API_URL + "?" + urlencode(query)
    payload = json.loads(_request(url).decode("utf-8-sig"))
    if not isinstance(payload, list) or not payload or "allcount" not in payload[0]:
        raise RuntimeError(f"Unexpected API response: {url}")
    return payload[1:], int(payload[0]["allcount"])


def _days_since(day: str) -> int | None:
    """Days from a YYYY-MM-DD day to today; None when the day is unknown. The reader of the tool's
    output may not know today's date, so the gap is counted here."""
    try:
        return max(0, (datetime.date.today() - datetime.date.fromisoformat(day)).days)
    except ValueError:
        return None


def _novel(row: dict[str, Any]) -> dict[str, Any]:
    code = _ncode(row["ncode"])
    genre = int(row["genre"])
    updated = str(row.get("general_lastup") or "")[:10]
    return {
        "ncode": code, "title": row["title"], "writer": row["writer"],
        "genre": genre, "genre_zh": GENRES.get(genre, ("", "未知類別"))[1],
        "story": row["story"], "keywords": row.get("keyword", ""),
        "chapters": int(row["general_all_no"]), "length": int(row["length"]),
        "end": "finished" if int(row["end"]) == 0 else "ongoing",
        "global_point": int(row["global_point"]), "url": NOVEL_URL + code + "/",
        "novel_type": int(row.get("novel_type", row.get("noveltype", 1))),
        "first_published": str(row.get("general_firstup") or "")[:10],
        # The day the newest episode was posted (Japan time): "ongoing" only means the author
        # never marked the work finished, so this is what tells a live serial from a dropped one.
        "last_updated": updated, "days_since_update": _days_since(updated),
    }


def _since(value: str) -> int:
    """'6m', '1y', '2y' or 'YYYY-MM-DD' -> unix time."""
    m = re.fullmatch(r"(\d+)([dmy])", value.strip())
    if m:
        days = int(m.group(1)) * {"d": 1, "m": 30, "y": 365}[m.group(2)]
        return int(time.time()) - days * 86400
    return int(time.mktime(time.strptime(value.strip(), "%Y-%m-%d")))


def anime_ncodes() -> set[str]:
    """ncodes of anime-adapted works from tools/anime_adapted.json (empty if missing)."""
    global _anime_ncodes
    if _anime_ncodes is None:
        try:
            data = json.loads(ANIME_LIST.read_text(encoding="utf-8"))
            _anime_ncodes = {code.lower() for work in data["works"] for code in work["ncodes"]}
        except (OSError, ValueError, KeyError, TypeError):
            _anime_ncodes = set()
    return _anime_ncodes


def _anime(novel: dict[str, Any]) -> bool:
    if novel["ncode"] in anime_ncodes():
        return True
    return bool(ANIME_TEXT.search(f"{novel['title']} {novel['story']} {novel['keywords']}"))


def search(*, genre: str | None = None, word: str | None = None,
           notword: str | None = None, order: str = "hyoka",
           min_chapters: int = 10, type: str = "re", limit: int = 10,
           exclude_isekai_tensei: bool = False, since: str | None = None,
           exclude_anime: bool = False, max_points: int | None = None,
           exclude: str | None = None) -> dict[str, Any]:
    """Return matching novels, API candidate total and number scanned.

    since: only works first posted after this ('1y', '6m', 'YYYY-MM-DD').
    exclude_anime: skip anime-adapted works (book/manga adaptations are kept).
    max_points: skip works above this total rating.
    exclude: comma-separated ncodes to leave out (works the listener already knows).
    """
    if not 1 <= limit <= 50 or min_chapters < 0:
        raise ValueError("limit must be 1..50; min_chapters must be nonnegative")
    if order not in ORDERS or type not in TYPES:
        raise ValueError("Unknown order or type (use --help for supported values)")
    params: dict[str, Any] = {"order": order, "type": type}
    if since:
        params["firstup"] = f"{_since(since)}-{int(time.time())}"
    skip = {c.strip().lower() for c in (exclude or "").split(",") if c.strip()}
    if genre:
        codes = [part.strip() for part in genre.split(",")]
        if any(not code.isdigit() or int(code) not in GENRES for code in codes):
            raise ValueError("genre must be a comma-separated list of known codes")
        params["genre"] = "-".join(codes)
    if word:
        params["word"] = word
    notwords = [notword] if notword else []
    if exclude_anime:
        notwords += ANIME_WORDS
    if notwords:
        params["notword"] = " ".join(notwords)
    if exclude_isekai_tensei:
        params["nottensei"] = 1
    novels: list[dict[str, Any]] = []
    scanned = 0
    total = 0
    while len(novels) < limit and scanned < 2000:
        size = min(50, 2000 - scanned)
        rows, total = _api({**params, "st": scanned + 1, "lim": size})
        if not rows:
            break
        scanned += len(rows)
        for row in rows:
            novel = _novel(row)
            if novel["ncode"] in skip:
                continue
            if exclude_anime and _anime(novel):
                continue
            if max_points is not None and novel["global_point"] > max_points:
                continue
            if novel["chapters"] >= min_chapters:
                novels.append(novel)
                if len(novels) == limit:
                    break
        if scanned >= total or len(rows) < size:
            break
    return {"novels": novels, "total": total, "scanned": scanned,
            "scan_limit_reached": scanned >= 2000 and scanned < total}


def info(ncode: str) -> dict[str, Any]:
    """Return one general-audience novel's metadata; raise if unavailable."""
    code = _ncode(ncode)
    rows, _ = _api({"ncode": code, "lim": 1})
    if not rows:
        raise ValueError(f"Novel {code} not found in the general Narou API "
                         "(it may be private, search-excluded or deleted)")
    return _novel(rows[0])


class _ChapterParser(HTMLParser):
    _VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input",
             "link", "meta", "param", "source", "track", "wbr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, bool]] = []
        self.titles: list[tuple[bool, list[str]]] = []
        self.blocks: list[tuple[bool, str, list[str]]] = []
        self.active: list[str] | None = None
        self.active_depth = 0
        self.images: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = dict(attrs)
        classes = (attr.get("class") or "").split()
        ident = attr.get("id")
        ignored = tag in {"rt", "rp", "script", "style"}
        suppressed = ignored or any(item[1] for item in self.stack)
        if not suppressed and self.active is None:
            modern_title = tag == "h1" and "p-novel__title" in classes
            if modern_title or ident == "novel_subtitle":
                self.active = []
                self.titles.append((modern_title, self.active))
            elif (tag == "div" and "js-novel-text" in classes) or ident in {
                "novel_honbun", "novel_p", "novel_a"
            }:
                kind = "body"
                if "p-novel__text--preface" in classes or ident == "novel_p":
                    kind = "preface"
                elif "p-novel__text--afterword" in classes or ident == "novel_a":
                    kind = "afterword"
                self.active = []
                self.blocks.append((ident not in {"novel_honbun", "novel_p", "novel_a"},
                                    kind, self.active))
            if self.active is not None:
                self.active_depth = len(self.stack)
        if self.active is not None and not suppressed:
            if tag == "p":
                self.active.append("\n\n")
            elif tag == "br":
                self.active.append("\n")
            elif tag == "img" and attr.get("src"):
                self.active.append(source_images.slot(len(self.images)))
                self.images.append(attr["src"])
        if tag not in self._VOID:
            self.stack.append((tag, ignored))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in self._VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                if self.active is not None and not any(item[1] for item in self.stack):
                    if tag == "p":
                        self.active.append("\n\n")
                del self.stack[index:]
                if self.active is not None and len(self.stack) <= self.active_depth:
                    self.active = None
                break

    def handle_data(self, data: str) -> None:
        if self.active is not None and not any(item[1] for item in self.stack):
            if data.strip() or "\n" not in data:
                self.active.append(data.replace("\r\n", "\n").replace("\r", "\n"))

    def extract(self, url: str, with_notes: bool = False) -> tuple[str, str]:
        titles = sorted(self.titles, key=lambda item: not item[0])
        title = re.sub(r"\s+", " ", "".join(titles[0][1])).strip() if titles else ""
        modern = any(is_modern and kind == "body" for is_modern, kind, _ in self.blocks)
        sections: list[str] = []
        has_body = False
        for is_modern, kind, chunks in self.blocks:
            if is_modern != modern:
                continue
            text = re.sub(r"\n{3,}", "\n\n", "".join(chunks)).strip("\n\t ")
            if kind == "body" and text.strip():
                has_body = True
                sections.append(text)
            elif with_notes and text and kind != "body":
                sections.append(f"[{kind}]\n\n{text}")
        if not title or not has_body:
            raise ValueError(f"Chapter title/body not found in supported HTML markup: {url}")
        return title, "\n\n".join(sections)


def _parse_chapter(source: str, url: str, with_notes: bool = False,
                   images: list[str] | None = None) -> tuple[str, str]:
    """Title and text. With `images`, each <img> leaves a source_images slot in the text and its
    src in the list; without it pictures are dropped."""
    parser = _ChapterParser()
    parser.feed(source)
    parser.close()
    title, body = parser.extract(url, with_notes)
    if images is None:
        return title, source_images.drop(body)
    images.extend(parser.images)
    return title, body


def _toc_dates(source: str, code: str) -> dict[int, str]:
    """Chapter number -> the day it was posted (YYYY-MM-DD, Japan time) from one contents page."""
    row = re.compile(r'href="/%s/(\d+)/"(?:(?!p-eplist__sublist).)*?p-eplist__update[^>]*>\s*'
                     r'(\d{4})/(\d{2})/(\d{2})' % re.escape(code), re.S | re.I)
    return {int(m[1]): f"{m[2]}-{m[3]}-{m[4]}" for m in row.finditer(source)}


def _published(novel: dict[str, Any], start: int, end: int) -> dict[int, str]:
    """Posting days for a chapter range. Chapter pages carry no date, so this reads the contents
    pages (100 chapters each); a date that cannot be read is left out, the text is what matters."""
    if novel["novel_type"] == 2:
        return {1: novel["first_published"]}
    dates: dict[int, str] = {}
    for page in range((start - 1) // 100 + 1, (end - 1) // 100 + 2):
        try:
            source = _request(f"{novel['url']}?p={page}").decode("utf-8-sig")
        except (RuntimeError, UnicodeError):
            continue
        dates.update(_toc_dates(source, novel["ncode"]))
    return dates


def fetch(ncode: str, start: int, end: int, out_dir: str | Path, *,
          with_notes: bool = False, force: bool = False) -> dict[str, Any]:
    """Save a chapter range and metadata; return paths and Unicode char counts."""
    code = _ncode(ncode)
    if start < 1 or end < start:
        raise ValueError("Chapter range must satisfy 1 <= from <= to")
    novel = info(code)
    available = 1 if novel["novel_type"] == 2 else novel["chapters"]
    if start > available:
        raise ValueError(f"{code} has only {available} chapters; requested from {start}")
    actual_end = min(end, available)
    out = Path(out_dir).expanduser().resolve()
    meta_path = out / "meta.json"
    if meta_path.exists():
        previous = json.loads(meta_path.read_text(encoding="utf-8"))
        if previous.get("ncode") != code:
            raise ValueError(f"Output directory contains metadata for another novel: {out}")
    out.mkdir(parents=True, exist_ok=True)
    files: list[dict[str, Any]] = []
    published = _published(novel, start, actual_end)
    for number in range(start, actual_end + 1):
        path = out / f"ch_{number:03d}.txt"
        url = novel["url"] if novel["novel_type"] == 2 else f"{novel['url']}{number}/"
        skipped = path.exists() and not force
        if skipped:
            text = path.read_text(encoding="utf-8")
        else:
            sources: list[str] = []
            title, body = _parse_chapter(_request(url).decode("utf-8-sig"), url, with_notes, sources)
            body, images = source_images.place(body, sources, out, path.stem, page_url=url,
                                               user_agent=USER_AGENT)
            text = f"# {title}\n\n{body}\n"
            path.write_text(text, encoding="utf-8", newline="\n")
        if skipped:
            images = sorted(p.name for p in (out / source_images.FOLDER).glob(f"{path.stem}_*"))
        files.append({"chapter": number, "path": str(path), "url": url,
                      "published_at": published.get(number, ""), "chars": len(text), "skipped": skipped, "images": images})
    novel.pop("days_since_update", None)  # true on the day of the fetch only
    meta = {**novel, "requested_range": {"from": start, "to": end},
            "fetched_range": {"from": start, "to": actual_end},
            "fetch_time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "with_notes_requested": with_notes, "files": files}
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8", newline="\n")
    return {"ncode": code, "meta": str(meta_path),
            "requested_range": meta["requested_range"], "fetched_range": meta["fetched_range"],
            "files": files, "total_chars": sum(item["chars"] for item in files)}


def removed_works(site: str) -> list[str]:
    """Works the listener deleted from the active character's shelf (her reading log)."""
    ident = os.environ.get("AI_CHARACTER")
    if ident not in {"claude", "deepseek", "gemini", "gpt", "grok"}:
        return []
    path = Path(__file__).resolve().parents[1] / "characters" / ident / "stories" / "_talk" / "reading.json"
    try:
        removed = json.loads(path.read_text(encoding="utf-8")).get("removed")
    except (OSError, ValueError, UnicodeError, AttributeError):
        return []
    if not isinstance(removed, dict):
        return []
    return [key.split(":", 1)[1] for key in removed if isinstance(key, str) and key.startswith(site + ":")]


def shelf_works(site: str) -> list[str]:
    """Works the active character already has a book of on her own shelf."""
    ident = os.environ.get("AI_CHARACTER")
    if ident not in {"claude", "deepseek", "gemini", "gpt", "grok"}:
        return []
    stories = Path(__file__).resolve().parents[1] / "characters" / ident / "stories"
    codes = []
    try:
        folders = sorted(stories.iterdir())
    except OSError:
        return []
    for folder in folders:
        if folder.name.startswith("_"):
            continue
        try:
            meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
            source = meta.get("source") if meta.get("kind") == site else None
        except (OSError, ValueError, UnicodeError, AttributeError):
            continue
        if not isinstance(source, dict):
            continue
        code = str(source.get("ncode") or "").strip().lower()
        if not code and (found := re.search(r"syosetu\.com/(n\d+[a-z]+)", str(source.get("url") or ""), re.I)):
            code = found[1].lower()
        if re.fullmatch(r"n\d+[a-z]+", code):
            codes.append(code)
    return codes


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("genres", help="Print Japanese and Traditional Chinese genre names")
    finder = commands.add_parser("search", help="Search the official general Narou API")
    finder.add_argument("--genre", help="Comma-separated genre codes")
    finder.add_argument("--word")
    finder.add_argument("--notword")
    finder.add_argument("--order", default="hyoka", choices=ORDERS)
    finder.add_argument("--min-chapters", type=int, default=10,
                        help="Minimum episode count, filtered locally (default: 10)")
    finder.add_argument("--type", default="re", choices=TYPES,
                        help="re: all serials (default); r: ongoing; er: finished; t: short")
    finder.add_argument("--limit", type=int, default=10, help="1..50 (default: 10)")
    finder.add_argument("--exclude-isekai-tensei", action="store_true",
                        help="Exclude works tagged 異世界転生 via nottensei=1")
    finder.add_argument("--since", help="Only works first posted after this: 6m, 1y, 2y or YYYY-MM-DD")
    finder.add_argument("--exclude-anime", action="store_true",
                        help="Skip anime-adapted works; book and manga adaptations stay")
    finder.add_argument("--max-points", type=int,
                        help="Skip works above this total rating, to find lesser-known ones")
    finder.add_argument("--exclude", help="Comma-separated ncodes to leave out")
    detail = commands.add_parser("info", help="Get metadata for one novel")
    detail.add_argument("ncode")
    downloader = commands.add_parser("fetch", help="Save chapters as UTF-8 plain text")
    downloader.add_argument("ncode")
    downloader.add_argument("--from", dest="start", type=int, default=1)
    downloader.add_argument("--to", dest="end", type=int, default=10)
    downloader.add_argument("--out", dest="out_dir", required=True)
    downloader.add_argument("--with-notes", action="store_true")
    downloader.add_argument("--force", action="store_true")
    args = vars(parser.parse_args(argv))
    command = args.pop("command")
    try:
        if command == "genres":
            result: Any = [{"code": code, "ja": names[0], "zh": names[1]}
                           for code, names in GENRES.items()]
        elif command == "search":
            if args["exclude_anime"]:
                # A recommendation search: leave out what the listener deleted and what is
                # already on her shelf. A search for a work he named (no --exclude-anime)
                # still finds it.
                args["exclude"] = ",".join(filter(None, [
                    args["exclude"], *removed_works("syosetu"), *shelf_works("syosetu")]))
            result = search(**args)["novels"]
        elif command == "info":
            result = info(**args)
        else:
            ident = os.environ.get('AI_CHARACTER')
            if ident:
                if ident not in {'claude','deepseek','gemini','gpt','grok'}:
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
        print(json.dumps({"error": str(exc)}, ensure_ascii=False, indent=2))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
