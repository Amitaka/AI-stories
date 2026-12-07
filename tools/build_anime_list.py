"""Rebuild tools/anime_adapted.json: Narou ncodes of works with an anime adaptation.

Run with the project's Python (needs network to ja.wikipedia.org and the Narou API):
    Irodori-TTS\\.venv\\Scripts\\python.exe tools\\build_anime_list.py

Source: articles in Wikipedia's Category:小説家になろう (and its subcategories).
A work counts as anime-adapted when its article uses an anime infobox section
(TVAnime/Film/OVA/ONA), is in an anime category, or links a "<title> (アニメ)"
article. Its ncodes come from the article's ncode.syosetu.com links; works
without such a link are looked up on the Narou API by exact title.
"""

from __future__ import annotations

import json
import re
import sys
import time
import unicodedata
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))
import syosetu  # noqa: E402

WIKI_API = "https://ja.wikipedia.org/w/api.php"
ROOT_CATEGORY = "Category:小説家になろう"
OUT = Path(__file__).resolve().parent / "anime_adapted.json"
ANIME_TEMPLATES = re.compile(r"Template:Infobox animanga/(TVAnime|Film|OVA|ONA)$")
ANIME_CATEGORIES = re.compile(r"テレビアニメ|アニメ映画|OVA|Webアニメ|アニメ作品$|のアニメ$|深夜アニメ|UHFアニメ")
USER_AGENT = "AI-storys-anime-list/1.0 (personal reading list tool)"


def _wiki(**params) -> dict:
    params.update(format="json", formatversion=2, maxlag=5)
    req = Request(WIKI_API + "?" + urlencode(params), headers={"User-Agent": USER_AGENT})
    for attempt in range(6):
        time.sleep(1.0)
        try:
            with urlopen(req, timeout=60) as response:
                return json.load(response)
        except HTTPError as exc:
            if exc.code != 429 and exc.code < 500:
                raise
            time.sleep(10 * (attempt + 1))
    raise RuntimeError("Wikipedia API kept refusing requests")


def _query_all(titles: list[str], **params) -> dict[str, dict]:
    """Run a prop query over titles in batches, merging continuation results."""
    merged: dict[str, dict] = {}
    for i in range(0, len(titles), 20):
        batch, cont = titles[i:i + 20], {}
        while True:
            data = _wiki(action="query", titles="|".join(batch), redirects=1, **params, **cont)
            for page in data["query"]["pages"]:
                entry = merged.setdefault(page["title"], {})
                for key, value in page.items():
                    if isinstance(value, list):
                        entry.setdefault(key, []).extend(value)
            if "continue" not in data:
                break
            cont = data["continue"]
    return merged


def _members(category: str, depth: int = 0, seen: set[str] | None = None) -> set[str]:
    seen = seen if seen is not None else set()
    if category in seen:
        return set()
    seen.add(category)
    pages, cont = set(), {}
    while True:
        data = _wiki(action="query", list="categorymembers", cmtitle=category,
                     cmlimit=500, cmtype="page|subcat", **cont)
        for member in data["query"]["categorymembers"]:
            if member["ns"] == 14 and depth < 2:
                pages |= _members(member["title"], depth + 1, seen)
            elif member["ns"] == 0:
                pages.add(member["title"])
        if "continue" not in data:
            break
        cont = data["continue"]
    return pages


def _base_title(title: str) -> str:
    return re.sub(r"\s*\([^()]*\)$", "", title)


def _norm(text: str) -> str:
    return re.sub(r"[\s　・、。!！?？〜~ー\-]", "", unicodedata.normalize("NFKC", text))


def _is_anime(page: dict) -> bool:
    return (any(ANIME_TEMPLATES.search(t["title"]) for t in page.get("templates", []))
            or any(ANIME_CATEGORIES.search(c["title"]) for c in page.get("categories", [])))


def _lookup_ncodes(title: str) -> list[str]:
    """Find a Narou work whose title starts with the Wikipedia title."""
    want = _norm(_base_title(title))
    rows, _ = syosetu._api({"word": _base_title(title), "title": 1, "order": "hyoka", "lim": 10})
    return sorted({syosetu._ncode(r["ncode"]) for r in rows
                   if _norm(r["title"]).startswith(want) or want.startswith(_norm(r["title"]))})


def build() -> dict:
    titles = sorted(_members(ROOT_CATEGORY))
    print(f"{len(titles)} Wikipedia articles in {ROOT_CATEGORY}", file=sys.stderr)
    pages = _query_all(titles, prop="categories|templates|extlinks|links",
                       cllimit="max", tllimit="max", ellimit="max", pllimit="max", plnamespace=0)
    # Large series keep the anime in its own "<title> (アニメ)" article.
    linked = sorted({link["title"] for title, page in pages.items()
                     for link in page.get("links", [])
                     if link["title"].startswith(_base_title(title)[:6]) and "アニメ" in link["title"]})
    linked_pages = _query_all(linked, prop="categories|templates", cllimit="max", tllimit="max")
    anime_articles = {title for title, page in linked_pages.items() if _is_anime(page)}
    works = []
    for title, page in sorted(pages.items()):
        via = [link["title"] for link in page.get("links", []) if link["title"] in anime_articles
               and link["title"].startswith(_base_title(title)[:6])]
        if not (_is_anime(page) or via):
            continue
        codes = sorted({m.lower() for link in page.get("extlinks", [])
                        for m in re.findall(r"ncode\.syosetu\.com/(n\d{4}[a-z]+)", link["url"], re.I)})
        if not codes:
            codes = _lookup_ncodes(title)
        works.append({"title": title, "ncodes": codes})
        if not codes:
            print(f"no ncode found: {title}", file=sys.stderr)
    return {"source": f"ja.wikipedia.org {ROOT_CATEGORY}",
            "built": time.strftime("%Y-%m-%d"),
            "works": works}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    result = build()
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n",
                   encoding="utf-8", newline="\n")
    codes = sum(len(w["ncodes"]) for w in result["works"])
    print(f"{len(result['works'])} anime-adapted works, {codes} ncodes -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
