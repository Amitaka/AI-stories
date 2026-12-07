"""What the host and a guest actually said over a book, as the listener heard it.

The chats in stories/<id>/together/<guest>.json are written ahead of playback, so they say what
was prepared, not what was played. This log keeps only the lines that were played, one entry per
guest and stop, in stories/<id>/together/_heard.json. The after-book discussion reads it."""
from __future__ import annotations

import json
import time

from reading import part_of
from storage import atomic_json

# Kinds worth remembering: the remarks along the way and the talk after the last line.
KINDS = ('quip', 'ending')
QUIPS = 20
ENDINGS = 2


def heard_path(story):
    return story.path / 'together' / '_heard.json'


def heard_chats(story) -> list[dict]:
    try:
        data = json.loads(heard_path(story).read_text(encoding='utf-8'))
    except (OSError, ValueError, UnicodeError):
        return []
    rows = data.get('chats') if isinstance(data, dict) else None
    return [e for e in rows if isinstance(e, dict) and isinstance(e.get('guest'), str)
            and isinstance(e.get('id'), str) and e.get('kind') in KINDS
            and type(e.get('index')) is int and isinstance(e.get('lines'), list)] if isinstance(rows, list) else []


def spoken(i: int, line: dict, host: str) -> dict:
    return {'i': i, 'who': 'host' if line.get('speaker') == host else 'guest',
            'zh': line.get('zh', ''), 'key': line.get('key', '')}


def note_played(story, host: str, guest: str, name: str, ident: str, kind: str, index: int, i: int, line: dict):
    """One line of a chat was played. A chat written again since replaces what it had from there on."""
    if kind not in KINDS or not line.get('zh'):
        return
    chats = heard_chats(story)
    entry = next((e for e in chats if e['guest'] == guest and e['id'] == ident), None)
    if not entry:
        entry = {'guest': guest, 'id': ident, 'lines': []}
        chats.append(entry)
    row = spoken(i, line, host)
    same = next((l for l in entry['lines'] if l.get('i') == i), None)
    if same and same.get('key') == row['key']:
        return
    entry['lines'] = sorted([l for l in entry['lines'] if type(l.get('i')) is int and l['i'] < i] + [row],
                            key=lambda l: l['i'])
    entry.update(name=name, kind=kind, index=index, at=int(time.time()))
    atomic_json(heard_path(story), {'chats': chats}, indent=1)


def backfill(story, host: str, guest: str, name: str, saved: dict, sessions: list[dict], points: list[dict]) -> bool:
    """Chats written before this log existed: taken as played where the guest was in the room when
    the story passed the stop. Returns whether anything was added."""
    chats = heard_chats(story)
    known = {(e['guest'], e['id']) for e in chats}
    where = {p['id']: p for p in points}
    added = False
    for ident, record in saved.items():
        point = where.get(ident)
        if not point or point['kind'] not in KINDS or (guest, ident) in known or not isinstance(record, dict):
            continue
        if record.get('status', 'ready') != 'ready' or record.get('fallback'):
            continue
        if not any(s['from'] <= point['index'] <= s['to'] for s in sessions):
            continue
        lines = [spoken(i, l, host) for i, l in enumerate(record.get('lines') or []) if isinstance(l, dict) and l.get('zh')]
        if lines:
            chats.append({'guest': guest, 'id': ident, 'name': name, 'kind': point['kind'], 'index': point['index'],
                          'at': 0, 'lines': lines})
            added = True
    if added:
        atomic_json(heard_path(story), {'chats': chats}, indent=1)
    return added


def script(entry: dict) -> str:
    """Consecutive lines of one speaker run together, as they were said."""
    turns: list[list] = []
    for line in entry['lines']:
        who = '你' if line.get('who') == 'host' else entry.get('name') or '客人'
        if turns and turns[-1][0] == who:
            turns[-1][1] += line.get('zh', '')
        else:
            turns.append([who, line.get('zh', '')])
    return '\n'.join(f'{who}：{text}' for who, text in turns if text)


def chat_parts(story, reach: int) -> set[int]:
    """Parts of the book with a chat the listener has heard."""
    return {story.segments[e['index']].part for e in heard_chats(story)
            if 0 <= e['index'] <= reach and e['index'] < len(story.segments) and e['lines']}


def recalled_chats(story, reach: int, parts, quips: int = QUIPS, endings: int = ENDINGS) -> str:
    """The chats with guests over the given parts of this book, for the host's after-book
    discussion with the listener: the latest remarks up to where the listener has heard, and the
    talk after the end."""
    rows = sorted((e for e in heard_chats(story) if 0 <= e['index'] <= reach and e['lines']
                   and e['index'] < len(story.segments) and story.segments[e['index']].part in parts),
                  key=lambda e: (e['index'], e.get('at', 0)))
    picked = [e for e in rows if e['kind'] == 'quip'][-quips:] + [e for e in rows if e['kind'] == 'ending'][-endings:]
    out = []
    for e in picked:
        name = e.get('name') or '客人'
        head = (f'### 故事講完後，和{name}聊的心得' if e['kind'] == 'ending' else
                f'### 講到{part_of(story, e["index"])}（第 {e["index"] + 1} 句）時，和{name}')
        body = script(e)
        if body:
            out.append(head + '\n' + body)
    return '\n\n'.join(out)
