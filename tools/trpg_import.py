"""Put a scenario file the user brought onto the TRPG shelf ("保存的劇本") of one or all characters.

    Irodori-TTS/.venv/Scripts/python.exe tools/trpg_import.py <scenario.txt> --id <ascii-slug> --title <title>
        --author <author> [--url <where it is published>] [--preface <notes.txt>] [--players 1-3]
        [--character <id>|all]

The record is written to characters/<id>/stories/_trpg/scenarios/file-<slug>/scenario.json with
source "file". Importing the same id again replaces the text, title and credit and keeps the play
counts and the review. The seat count is read from the text the same way as for pixiv works; when it
cannot be read, pass --players.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'app' / 'server'))
from scenario_players import known, read_players  # noqa: E402

SLUG = re.compile(r'[a-z0-9][a-z0-9-]{0,34}')


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ('utf-8-sig', 'cp932', 'utf-16'):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise SystemExit(f'讀不出 {path} 的編碼')
    return text.replace('\r\n', '\n').replace('\r', '\n').strip() + '\n'


def characters(which: str) -> list[Path]:
    folders = sorted(p for p in (ROOT / 'characters').iterdir() if (p / 'persona.md').is_file())
    if which == 'all':
        return folders
    chosen = [p for p in folders if p.name == which]
    if not chosen:
        raise SystemExit(f'沒有這位人物：{which}（有 {", ".join(p.name for p in folders)}）')
    return chosen


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('file', type=Path)
    parser.add_argument('--id', required=True, help='ASCII slug; the shelf id becomes file-<slug>')
    parser.add_argument('--title', required=True)
    parser.add_argument('--author', required=True)
    parser.add_argument('--url', default='')
    parser.add_argument('--preface', type=Path, help='notes put before the text (maps, author terms, ...)')
    parser.add_argument('--players', help='seat range when the text does not say, e.g. 1 or 1-3')
    parser.add_argument('--character', default='all')
    args = parser.parse_args()

    if not SLUG.fullmatch(args.id):
        raise SystemExit('--id 只能用小寫英數字與 -，最多 35 字')
    body = read_text(args.file)
    text = (read_text(args.preface) + '\n' if args.preface else '') + body
    if args.players:
        low, _, high = args.players.partition('-')
        players = {'min': int(low), 'max': int(high or low), 'secret': read_players({'text': text})['secret'], 'source': 'explicit'}
    else:
        players = read_players({'text': body})
    if not known(players):
        raise SystemExit('看不出這份劇本是寫給幾位探索者的，請加上 --players')

    ident = f'file-{args.id}'
    now = time.strftime('%Y-%m-%dT%H:%M:%S')
    for folder in characters(args.character):
        target = folder / 'stories' / '_trpg' / 'scenarios' / ident / 'scenario.json'
        try:
            record = json.loads(target.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            record = {'id': ident, 'source': 'file', 'created': now[:10], 'theme': '', 'plays': 0, 'finished': 0, 'played': now}
        record.update(title=args.title, text=text, players=players,
                      credit={'author': args.author, 'url': args.url})
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_suffix('.tmp')
        temp.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding='utf-8')
        os.replace(temp, target)
        print(f'{folder.name}: {target.relative_to(ROOT)}')
    span = players['min'] if players['min'] == players['max'] else f'{players["min"]}～{players["max"]}'
    print(f'《{args.title}》{len(text):,} 字，{span} 位探索者')


if __name__ == '__main__':
    main()
