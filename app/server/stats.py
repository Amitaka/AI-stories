"""What the listener did in one character's room, in numbers: how long he listened, which books he
finished or left lying, which kinds of book he hears to the end, and what the two of them talk about.

Listening time is the length of the recordings that were played to their end, each line of a book
once: pausing, an idle window, hearing a book again or recording it as a video add nothing. It is
kept in `_talk/listening.json`; everything else is worked out from files the player already keeps."""
from __future__ import annotations

import datetime
import json
import threading
import time
from pathlib import Path

from reading import heard_enough
from reviews import read_review
from storage import atomic_json
from story import BOOK_CATEGORIES, JA_CHARS_PER_SECOND, audio_path
from voice_file import voice_seconds

# A book not touched for this many days is one he left lying.
STALE_DAYS = 14
# Chat voices are counted once each; this many of the latest are remembered.
KEYS_KEPT = 4000
VOICE_MODES = ('story', 'talk', 'discuss', 'trpg')
# What a stretch of 閒聊 can be about. A fixed list, so the counts add up instead of scattering
# over near-synonyms.
TOPICS = ('書與故事', '動畫・漫畫', '遊戲', '音樂', '影劇', '工作', '創作', '科技・AI', '日常生活', '飲食',
          '健康・作息', '心情', '人際', '興趣・收藏', '時事', '其他')
TOPIC_LINE = '話題：'
TOPIC_RULE = ('\n筆記寫完後空一行，最後另起一行寫「' + TOPIC_LINE + '」，接這段新對話裡使用者主要聊的 1 到 3 個話題，'
              '用「、」分開，只能從這份清單選：' + '、'.join(TOPICS) + '。這一行不算在筆記的字數與章節裡。')


def split_topics(text: str) -> tuple[str, list[str]]:
    """Take the trailing 話題 line off a consolidated note: (notes, topics from the list)."""
    if not isinstance(text, str):
        return text, []
    lines = text.rstrip().splitlines()
    if not lines or not lines[-1].strip().startswith(TOPIC_LINE):
        return text, []
    named = lines[-1].strip()[len(TOPIC_LINE):].replace(',', '、').replace('，', '、').split('、')
    topics = []
    for name in (n.strip() for n in named):
        if name in TOPICS and name not in topics:
            topics.append(name)
    return '\n'.join(lines[:-1]).rstrip(), topics[:3]


def _covered(spans: list[list[int]], index: int) -> bool:
    return any(a <= index <= b for a, b in spans)


def _add(spans: list[list[int]], index: int) -> list[list[int]]:
    merged: list[list[int]] = []
    for a, b in sorted([*spans, [index, index]]):
        if merged and a <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return merged


class ListenLog:
    """`books`: per book folder, the lines heard (merged [from, to] stretches) and their seconds.
    `voice`: seconds of her chat voice heard, per chat mode. `days`: seconds per day, books and
    chat together. `topics`: how often each topic came up in 閒聊."""
    _registry_lock = threading.Lock()
    _locks: dict[Path, threading.RLock] = {}

    def __init__(self, stories_dir: Path):
        self.path = Path(stories_dir) / '_talk' / 'listening.json'
        with self._registry_lock:
            self.lock = self._locks.setdefault(self.path.resolve(), threading.RLock())

    def read(self) -> dict:
        with self.lock:
            try:
                data = json.loads(self.path.read_text(encoding='utf-8'))
            except (OSError, ValueError, UnicodeError):
                data = {}
            if not isinstance(data, dict):
                data = {}
            books = {}
            for key, book in (data.get('books') if isinstance(data.get('books'), dict) else {}).items():
                if not isinstance(book, dict):
                    continue
                spans = [[a, b] for a, b in (s for s in book.get('lines', []) if isinstance(s, list) and len(s) == 2)
                         if type(a) is int and type(b) is int and 0 <= a <= b]
                seconds = book.get('seconds')
                books[key] = {'title': str(book.get('title', key)), 'lines': spans,
                              'seconds': float(seconds) if type(seconds) in (int, float) and seconds > 0 else 0.0}

            def amounts(name):
                rows = data.get(name) if isinstance(data.get(name), dict) else {}
                return {k: v for k, v in rows.items() if type(v) in (int, float) and v > 0}
            keys = data.get('keys') if isinstance(data.get('keys'), list) else []
            return {'books': books, 'voice': amounts('voice'), 'days': amounts('days'), 'topics': amounts('topics'),
                    'keys': [k for k in keys if isinstance(k, str)], 'seeded': data.get('seeded') is True}

    def _write(self, data: dict):
        atomic_json(self.path, data, indent=1)

    @staticmethod
    def _today(data: dict, seconds: float):
        day = time.strftime('%Y-%m-%d')
        data['days'][day] = round(data['days'].get(day, 0) + seconds, 2)

    def heard_line(self, story_id: str, title: str, index: int, seconds: float) -> bool:
        """Line `index` of a book was played to its end. False when it was heard before."""
        if type(index) is not int or index < 0 or not seconds > 0:
            return False
        with self.lock:
            data = self.read()
            book = data['books'].get(story_id) or {'lines': [], 'seconds': 0.0}
            if _covered(book['lines'], index):
                return False
            book.update(title=title, lines=_add(book['lines'], index), seconds=round(book['seconds'] + seconds, 2))
            data['books'][story_id] = book
            self._today(data, seconds)
            self._write(data)
            return True

    def heard_voice(self, mode: str, key: str, seconds: float) -> bool:
        """One of her spoken chat lines was played to its end. False when it was counted before."""
        if mode not in VOICE_MODES or not seconds > 0:
            return False
        with self.lock:
            data = self.read()
            if key in data['keys']:
                return False
            data['keys'] = [*data['keys'], key][-KEYS_KEPT:]
            data['voice'][mode] = round(data['voice'].get(mode, 0) + seconds, 2)
            self._today(data, seconds)
            self._write(data)
            return True

    def add_topics(self, topics: list[str]):
        topics = [t for t in topics if t in TOPICS]
        if not topics:
            return
        with self.lock:
            data = self.read()
            for topic in topics:
                data['topics'][topic] = data['topics'].get(topic, 0) + 1
            self._write(data)

    def clear(self):
        """Back to nothing heard. Left marked as seeded, so the reading log is not counted in again."""
        with self.lock:
            self._write({'books': {}, 'voice': {}, 'days': {}, 'topics': {}, 'keys': [], 'seeded': True})

    def seed(self, books):
        """Once, for what was heard before this log existed: (story, furthest line) pairs from the
        reading log. Lines 0..furthest count as heard, at the length of their recordings; a line
        whose recording is gone counts as long as the others on average. Not added to `days`:
        when those lines were heard is not known."""
        with self.lock:
            data = self.read()
            if data['seeded']:
                return
            for story, furthest in books:
                if story.id in data['books'] or type(furthest) is not int or furthest < 0 or not story.segments:
                    continue
                heard = story.segments[:furthest + 1]
                lengths = [voice_seconds(audio_path(story, seg)) for seg in heard]
                found = [x for x in lengths if x > 0]
                if found:
                    seconds = sum(found) + (len(heard) - len(found)) * (sum(found) / len(found))
                else:
                    seconds = sum(len(seg.ja) / JA_CHARS_PER_SECOND for seg in heard)
                data['books'][story.id] = {'title': story.meta.get('title', story.id),
                                           'lines': [[0, len(heard) - 1]], 'seconds': round(seconds, 2)}
            data['seeded'] = True
            self._write(data)


def _days_ago(day: str, today: datetime.date) -> int | None:
    try:
        return (today - datetime.date.fromisoformat(day[:10])).days
    except ValueError:
        return None


def book_state(book: dict, told: dict | None, today: datetime.date) -> dict | None:
    """Where the listener stands with a shelf book; None when he never opened it.
    complete: heard to the end, nothing more to hear. following / stalled: heard everything that
    was written when he finished, and there is more (new parts, or episodes of the original not
    told yet); stalled when he has left it for STALE_DAYS. listening / dropped: not heard to the
    end, the same way. sampled: only the opening."""
    told = told if isinstance(told, dict) else {}
    progress = book.get('progress') if isinstance(book.get('progress'), dict) else {}
    total = book.get('segments', 0)
    furthest = told.get('furthest', -1) if type(told.get('furthest')) is int else -1
    if type(progress.get('index')) is int:
        furthest = max(furthest, progress['index'])
    times = told.get('times', 0) if type(told.get('times')) is int else 0
    if furthest < 0 and not times or not total:
        return None
    furthest = min(furthest, total - 1)
    last = max(str(told.get('last', '')), str(progress.get('updated', ''))[:10])
    age = _days_ago(last, today)
    recent = age is not None and age < STALE_DAYS
    source = book.get('source') if isinstance(book.get('source'), dict) else {}
    covered = source.get('chapters_covered')
    covered = covered[-1] if isinstance(covered, list) and covered and type(covered[-1]) is int else None
    chapters = source.get('total_chapters') if type(source.get('total_chapters')) is int else None
    percent = round((furthest + 1) * 100 / total)
    if times or progress.get('finished') is True:
        unheard = furthest + 1 < total
        untold = bool(covered and chapters and chapters > covered)
        if not unheard and not untold:
            state, detail = 'complete', ''
        else:
            state = 'following' if recent else 'stalled'
            detail = f'聽到第 {covered} 話，原作有 {chapters} 話' if untold and not unheard else '新寫的後續還沒聽'
    elif not heard_enough(furthest, total):
        state, detail = 'sampled', ''
    else:
        state, detail = ('listening' if recent else 'dropped'), f'聽到 {percent}%'
    return {'state': state, 'detail': detail, 'last': last, 'times': times}


def _discussed(folder: Path) -> int:
    """How many things the listener said about a book in 讀後討論."""
    try:
        history = json.loads((folder / 'discuss/history.json').read_text(encoding='utf-8'))
    except (OSError, ValueError, UnicodeError):
        return 0
    return sum(1 for e in history if isinstance(e, dict) and e.get('type') == 'user') if isinstance(history, list) else 0


def compute(name: str, stories_dir: Path, books: list[dict], told: dict, removed: list[dict], listen: dict,
            today: datetime.date | None = None) -> dict:
    """`books` is the shelf (Library.list(), with the serials' current episode counts), `told` and
    `removed` come from the reading log, `listen` from ListenLog.read()."""
    today = today or datetime.date.today()
    stories_dir = Path(stories_dir)
    counts = dict.fromkeys(('heard', 'complete', 'following', 'stalled', 'listening', 'dropped', 'sampled', 'removed'), 0)
    categories: dict[str, dict] = {}
    genres: dict[str, int] = {}
    shelved, longest, stars, discussed, created = [], [], [], [], []
    for book in books:
        if book.get('error'):
            continue
        ident, title = book['id'], book.get('title') or book['id']
        folder = stories_dir / ident
        said = _discussed(folder)
        if said:
            discussed.append({'id': ident, 'title': title, 'messages': said})
        review = read_review(folder)
        rating = review['stars'] if review and review['stars'] else None
        if rating:
            stars.append(rating)
        state = book_state(book, told.get(ident), today)
        if not state:
            continue
        if isinstance(book.get('created'), str) and book['created']:
            created.append(book['created'][:10])
        counts[state['state']] += 1
        seconds = (listen['books'].get(ident) or {}).get('seconds', 0)
        if seconds:
            longest.append({'id': ident, 'title': title, 'seconds': round(seconds), 'times': state['times'], 'stars': rating})
        if state['state'] == 'sampled':
            continue
        counts['heard'] += 1
        category = book.get('category') if book.get('category') in BOOK_CATEGORIES else '其他'
        row = categories.setdefault(category, {'name': category, 'heard': 0, 'complete': 0, 'dropped': 0,
                                               'seconds': 0, '_stars': []})
        row['heard'] += 1
        row['seconds'] += seconds
        if rating:
            row['_stars'].append(rating)
        if state['state'] == 'complete':
            row['complete'] += 1
        if state['state'] in ('complete', 'following'):
            for genre in book.get('genres') if isinstance(book.get('genres'), list) else []:
                if isinstance(genre, str) and genre.strip():
                    genres[genre.strip()] = genres.get(genre.strip(), 0) + 1
        if state['state'] in ('stalled', 'dropped'):
            row['dropped'] += 1
            shelved.append({'id': ident, 'title': title, 'category': category, 'state': state['state'],
                            'detail': state['detail'], 'last': state['last']})
    # A book taken off the shelf after it was heard to the end is still a book he heard; one taken
    # off before that is only counted as removed.
    for row in removed:
        if row.get('finished'):
            counts['heard'] += 1
            counts['complete'] += 1
        else:
            counts['removed'] += 1
    for row in categories.values():
        marks = row.pop('_stars')
        row['seconds'] = round(row['seconds'])
        row['stars'] = round(sum(marks) / len(marks), 1) if marks else None
    days = listen['days']
    week = [(today - datetime.timedelta(days=n)).isoformat() for n in range(7)]
    voice = {mode: round(listen['voice'].get(mode, 0)) for mode in VOICE_MODES}
    story = round(sum(b['seconds'] for b in listen['books'].values()))
    return {
        'name': name,
        'since': min(created, default=''),
        # Her voice in 點故事 goes with 閒聊: both are him talking with her.
        'time': {'story': story, 'talk': voice['talk'] + voice['story'], 'discuss': voice['discuss'],
                 'trpg': voice['trpg'], 'total': story + sum(voice.values()),
                 'today': round(days.get(week[0], 0)), 'week': round(sum(days.get(d, 0) for d in week)),
                 'tracked_since': min(days, default='')},
        'books': counts,
        'categories': sorted(categories.values(), key=lambda r: (-r['heard'], -r['complete'], r['name'])),
        'genres': [{'name': k, 'count': v} for k, v in sorted(genres.items(), key=lambda g: (-g[1], g[0]))[:12]],
        'shelved': sorted(shelved, key=lambda r: r['last'])[:20],
        'longest': sorted(longest, key=lambda r: -r['seconds'])[:5],
        'ratings': {'count': len(stars), 'average': round(sum(stars) / len(stars), 1) if stars else None},
        'discuss': {'books': len(discussed), 'messages': sum(d['messages'] for d in discussed),
                    'top': sorted(discussed, key=lambda d: -d['messages'])[:5]},
        'topics': [{'name': k, 'count': v} for k, v in sorted(listen['topics'].items(), key=lambda t: (-t[1], t[0]))[:10]],
    }
