"""Check a story's files and estimate its length; optionally ask the running player to pre-record it.

    python tools/story_check.py <story-id> [--pregen]
    python tools/story_check.py --all
"""
from __future__ import annotations

import argparse
import os
import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app' / 'server'))

from story import BOOK_CATEGORIES, CHINESE_ONLY, source_ref, adopt_figures, glossary_issues, kana_issues, load_story, overuse_issues  # noqa: E402

CHARACTER = os.environ.get('AI_CHARACTER', 'claude')
if CHARACTER not in {'claude', 'deepseek', 'gemini', 'gpt', 'grok'}:
    raise ValueError('Unknown AI_CHARACTER')
STORIES = ROOT / 'characters' / CHARACTER / 'stories'
SERVER = f'http://127.0.0.1:7871/c/{CHARACTER}'
# Things the TTS cannot read aloud, or reads badly.
UNSPEAKABLE = re.compile(r'[()（）\[\]【】※★☆♪♡♥→←#＃*＊_~〜]|https?://|[\U0001F300-\U0001FAFF☀-➿]')
LONG_LINE = 90


def check(story_id: str) -> bool:
    path = STORIES / story_id
    try:
        meta = json.loads((path / 'meta.json').read_text(encoding='utf-8'))
    except FileNotFoundError:
        print(f'[{story_id}] meta.json not found')
        return False
    except json.JSONDecodeError as e:
        print(f'[{story_id}] meta.json is not valid JSON: {e}')
        return False
    problems = []
    for key in ('title', 'kind', 'summary'):
        if not meta.get(key):
            problems.append(f'meta.json: missing "{key}"')
    if meta.get('category') not in BOOK_CATEGORIES:
        problems.append(f'meta.json: "category" must be one of {"、".join(BOOK_CATEGORIES)}')
    if meta.get('kind') == 'syosetu' and not (meta.get('source') or {}).get('ncode'):
        problems.append('meta.json: syosetu story needs source.ncode')
    if meta.get('kind') == 'kakuyomu':
        source = meta.get('source')
        code = source.get('work_id') if isinstance(source, dict) else None
        if not isinstance(code, str) or not re.fullmatch(r'[0-9]+', code):
            problems.append('meta.json: kakuyomu story needs valid source.work_id')
    if meta.get('kind') == 'cowrite' and not source_ref(meta):
        problems.append('meta.json: cowrite story needs valid source.work_id')

    story = load_story(path)
    problems += [f'part {i.part} line {i.line}: {i.message}' for i in story.issues]
    for s in story.segments:
        where = f'part {s.part} #{s.index}'
        if len(s.ja) > LONG_LINE:
            problems.append(f'{where}: Japanese line has {len(s.ja)} chars (max {LONG_LINE}), split it')
        bad = UNSPEAKABLE.findall(s.ja)
        if bad:
            problems.append(f'{where}: unspeakable characters {"".join(sorted(set(bad)))} in: {s.ja[:30]}')
        chinese = CHINESE_ONLY.findall(s.ja)
        if chinese:
            problems.append(f'{where}: Chinese-only characters {"".join(sorted(set(chinese)))} in the spoken line, '
                            f'write it in Japanese (use the persona\'s Japanese form of address): {s.ja[:30]}')
        if re.search(r'[぀-ヿ]', s.zh) and not re.search(r'[一-鿿]', s.zh):
            problems.append(f'{where}: subtitle line looks Japanese, ja/zh order swapped?')
        if not re.search(r'[぀-ヿ一-鿿]', s.ja):
            problems.append(f'{where}: spoken line has no Japanese: {s.ja[:30]}')
    problems += adopt_figures(story)
    problems += glossary_issues(story)
    problems += kana_issues(story)
    problems += overuse_issues(story)

    info = story.summary()
    parts = info['parts']
    print(f'[{story_id}] {meta.get("title")} — {len(parts)} parts, {info["segments"]} lines, '
          f'{info["ja_chars"]} JA chars, about {info["est_minutes"]} min')
    for p in parts:
        print(f'   part {p["part"]}: {p["zh"]}')
    for p in problems[:60]:
        print('   !', p)
    if len(problems) > 60:
        print(f'   ! ... {len(problems) - 60} more')
    return not problems


def pregen(story_id: str):
    try:
        req = urllib.request.Request(f'{SERVER}/api/stories/{story_id}/pregen', method='POST')
        with urllib.request.urlopen(req, timeout=5) as r:
            status = json.loads(r.read())
        print(f'pre-recording queued: {status["queued"]}')
    except OSError:
        print('player server is not running; audio will be recorded when the story is played '
              '(start it with Start-AI.cmd)')


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    ap = argparse.ArgumentParser()
    ap.add_argument('story', nargs='?')
    ap.add_argument('--all', action='store_true')
    ap.add_argument('--pregen', action='store_true', help='queue TTS for the whole story on the running server')
    args = ap.parse_args()
    ids = sorted(p.name for p in STORIES.iterdir() if (p / 'meta.json').exists()) if args.all else [args.story]
    if not ids or ids == [None]:
        ap.error('give a story id or --all')
    ok = all([check(i) for i in ids])
    if args.pregen and ok and args.story:
        pregen(args.story)
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
