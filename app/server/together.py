"""One guest, sequential story interludes, durable scripts and speaker-local recordings."""
from __future__ import annotations

import copy
import hashlib
from itertools import groupby
import json
import logging
from pathlib import Path
import random
import re
import shutil
import threading
import time

from fastapi import Body, HTTPException
from fastapi.responses import FileResponse
from greetings import DEFAULT_GREETINGS, load_greetings, now_note
from persona import card, mode_path, pair_system, relation
from reply_format import VOICE_KEY, validate_spoken, voice_key
from together_gags import Gags
from together_heard import KINDS as HEARD_KINDS, backfill, heard_path, note_played
from reading import book_key, heard_note, known_from, own_note, own_telling, shelf_book, source_author, told_note
from provider_runner import Cancelled, speak_once
from storage import atomic_json
from story import CHINESE_ONLY, EMOTIONS, read_progress
from tts_engine import LATER, NOW, SOON
from voice_file import VOICE_EXT, VOICE_MEDIA_TYPE

log = logging.getLogger('together')


# Bumped when the shape of the chats changes, so scripts cached under the old shape are rewritten.
SCRIPT_VERSION = 4
# Seconds before the arrival or goodbye falls back to the fixed lines in greetings.json. The host
# waits for the arrival (a cold speech engine alone can take most of a minute to load).
ARRIVAL_DEADLINE = 180
LEAVE_DEADLINE = 30
# Where the story stops for a remark is picked by the two of them, part by part: each may pick one
# line per this many lines of the part (~2 minutes of narration), at most three, or none at all.
PICK_EVERY = 24
PICK_MAX = 3
# Two picks closer than this are one stop: the earlier one.
PICK_GAP = 6
# No stop in a part's first or last few lines.
QUIP_MARGIN = 5
# How much of what was just told a remark's prompt quotes as 剛聽到的幾句.
RECENT = 12
# A turn that may be declined is answered with this alone.
PASS = '[pass]'
PASS_RE = re.compile(r'\[\s*pass\s*\]', re.I)
PICK_LINE = re.compile(r'^[ \t>*\-]*(?:第[ \t]*)?(\d+)[ \t]*行?[ \t]*[｜|:：][ \t]*(\S.*?)[ \t]*$', re.M)
# The final part has no remarks in its last 36 lines. The discussion can be prepared earlier.
ENDING_LEAD = 36
# A guest who heard fewer lines than this (about 5 minutes), and under half the book, came in too
# late for a real discussion: she says she missed the rest instead of faking an opinion.
LATE_HEARD = 60
# Stands in for the book in the API paths while the guest is in the room and no book has been opened.
ROOM = '_room'


def late_guest(story, heard_from) -> bool:
    total = len(story.segments)
    return heard_from > 0 and total - heard_from < min(LATE_HEARD, total // 2)


def pick_range(lines, start, final=False):
    """The lines of one part a remark may follow, as (first, last) story indices, for a guest
    who has been listening since `start`; None when the part leaves no room. The story's last
    stretch belongs to the ending discussion, never to a remark."""
    lo = max(lines[0].index, start) + QUIP_MARGIN
    hi = lines[-1].index - max(QUIP_MARGIN, ENDING_LEAD if final else 0, 1 if final else 0)
    return (lo, hi) if lo <= hi else None


def pick_limit(lo, hi) -> int:
    return max(1, min(PICK_MAX, round((hi - lo + 1) / PICK_EVERY)))


def parse_picks(text, first, lo, hi, limit) -> list[tuple[int, str]]:
    """A 選點 reply -> [(story index, what made her want to speak)]. Lines are numbered from 1 at
    story index `first`. Raises ValueError when it is neither picks nor a pass."""
    found = PICK_LINE.findall(text)
    if not found:
        if PASS_RE.search(text):
            return []
        raise ValueError(f'選點要一行一個寫成「行號｜反應」，一個都不選就只寫 {PASS}')
    picks: dict[int, str] = {}
    for number, why in found:
        index = first + int(number) - 1
        if lo <= index <= hi:
            picks.setdefault(index, why[:80])
    return sorted(picks.items())[:limit]


def merge_picks(picks: dict) -> list[dict]:
    """Both speakers' picks as one part's stops, in story order. `picks` lists the guest first:
    on the same line she is the one who speaks up."""
    rows = sorted((index, order, who, why) for order, (who, found) in enumerate(picks.items()) for index, why in found)
    stops: list[dict] = []
    for index, _, who, why in rows:
        if not stops or index - stops[-1]['index'] >= PICK_GAP:
            stops.append({'index': index, 'by': who, 'why': why})
    return stops


def quip_point(stop) -> dict:
    """An index is the last spoken line BEFORE the interlude, never the next line."""
    return {'id': f"q{stop['index']}", 'kind': 'quip', 'index': stop['index'], 'by': stop['by'], 'why': stop['why']}


def ending_stop(story, settled=False) -> list[dict]:
    """The discussion after the last line; an ongoing book has none until it is settled."""
    if story.segments and (story.meta.get('status') != 'ongoing' or settled):
        return [{'id': 'end', 'kind': 'ending', 'index': story.segments[-1].index}]
    return []


def validate_reply(text: str) -> list[dict]:
    # The spec asks for 50; the slack keeps a line a few characters over from costing the whole turn.
    return validate_spoken(text, '一起聽', longest=65)


CHATS = ('often', 'ending_only')


def episode_of(story, part: int) -> int:
    """Which 集 a part belongs to: each writing session of the book starts one (batches.json)."""
    return sum(1 for start in story.batches if start <= part)


def wanted(chat, kind):
    """often: quick remarks and the ending; ending_only: only the ending discussion."""
    return kind == 'ending' or chat == 'often'


PICK_TASK = ('選點：「這一段的內容」是等一下要講的這一段，每句前面是行號。想像你正在聽，挑出聽到那一句時你會忍不住開口的地方；'
             '故事會在那一句之後停下來，由你先說。最多選「最多幾個」寫的數量，只能選「可選行號」範圍裡的行；'
             f'沒有特別想說話的地方就一個都不選，只寫 {PASS}。'
             '一個選點寫一行「行號｜你在那一刻的反應」，反應 20 字以內、只憑到那一行為止的內容。'
             '這一回合不說話，不用回覆格式的區塊，除了選點什麼都不要寫')


def turns(kind, host, guest, late=False, opener=None, why=''):
    if kind == 'ending' and late:
        # She only caught the end: an honest short exchange, not eleven turns of made-up opinions.
        return [(host, '心得開頭：請對方說說聽完的感想'),
                (guest, '老實說你很晚才進來，只聽到最後一小段，前面的劇情沒聽到，不要假裝能聊整個故事；'
                        '說一點只聽到結尾的感覺，表示想從頭聽一次'),
                (host, '接受對方沒聽到前面，用一兩句帶過這本大概在講什麼，不要劇透太多，答應之後從頭講給她聽，'
                       '替這次收尾；不要等回答')]
    if kind == 'quip':
        # Whoever picked this line speaks first, about what made her pick it. The other may answer
        # or let it pass, and the opener may come back once; the story then simply goes on.
        opener = opener or guest
        other = guest if opener == host else host
        return [(opener, f'故事在你自己選的這一句之後停下來，由你先開口。選它的時候你想的是：{why or "（沒有留下理由）"}。'
                         '照這個反應用你自己的口氣說出來，只談到「停下來的那一句」為止聽到的內容。一到兩個區塊'),
                (other, f'對方在這裡開口了。想接就接一句：回答、同意、反駁或補刀都可以，對方問了問題就要回答。'
                        f'真的沒什麼好接的就只輸出 {PASS}，故事會直接講下去。一個區塊'),
                (opener, f'對方接了你的話。通常到這裡就夠了，只輸出 {PASS}；只有被問了問題、或真的不同意非說不可時才再回一句。'
                         '這是故事接回去前的最後一句，不要再丟問題，也不必宣告故事要繼續。一個區塊')]
    # Eleven turns keep strict alternation while the host both opens and closes.
    tasks = ['第一印象：請對方說說聽完的感想',
             '第一印象：說出最喜歡或最在意的一個地方，講具體的場景或台詞',
             '第一印象：接住對方說的地方，再補上自己最在意的一處',
             '角色與選擇：挑一個角色在故事裡做的決定，說你怎麼看',
             '角色與選擇：從自己的口味提出不同的看法，可以直接反對',
             '角色與選擇：回應這個分歧，可以讓步一點，也可以堅持',
             '主題與餘韻：說說你覺得這個故事到底在講什麼',
             '主題與餘韻：說一個聽完還留在心裡的畫面，連到自己的喜好或經歷',
             '主題與餘韻：接住對方的畫面，說它對你來說代表什麼',
             '收尾：用一兩句、用自己的口氣說這個故事在你心裡留下了什麼；不要用「總評」「總結」「結論」這類字眼開頭',
             '收尾：用自己的話替這個故事和這次心得收個尾，不要用「我的總評是」「總結來說」這類制式說法；可以問使用者怎麼看，但不要等回答']
    return [(host if i % 2 == 0 else guest, task) for i, task in enumerate(tasks)]


# The arrival and goodbye when no book is open; with a book the tasks speak of the story instead.
ROOM_TASKS = {
    'enter': ('即時來訪：主人還沒開始講故事，你先到她的房間來。向主人打招呼，可以說說為什麼來、期待等一下聽什麼；'
              '不要說成故事已經在講，也不要問講到哪了',
              '即時歡迎：回應客人的來訪。故事還沒開始、書也還沒選，可以招呼她坐下，或說等使用者挑好書就開始；'
              '不要宣告故事繼續'),
    'leave': ('即時送客：這次還沒一起聽故事就要回去了，向主人告辭，不要提聽過什麼故事',
              '即時送客：主人用一個區塊送別，可以約下次一起聽'),
}
# Invited to play (AI 自動跑團 or 三人跑團) rather than to listen: the arrival before any game is on
# the table, and the goodbye when none was ever started.
GAME_TASKS = {
    'enter': ('即時來訪：你是被請來跑團的，主人還沒開團，劇本也還沒決定。向主人打招呼，可以說說對這一團的期待、'
              '想玩什麼樣的探索者；不要說成是來聽故事的，也不要說成已經開團',
              '即時歡迎：回應客人的來訪。等一下由你主持，現在還沒開團、劇本也還沒選，可以招呼她坐下，或說等使用者選好劇本就開始；'
              '不要透露或編造劇本內容，也不要說成要講故事'),
    'leave': ('即時送客：這次是來跑團的，但還沒開團就要回去了，向主人告辭；不要提玩過哪一團或聽過什麼故事',
              '即時送客：主人用一個區塊送別，可以約下次再開團'),
}
# The goodbye of a visit spent at the table (AI 自動跑團 or 三人跑團): it is about the game, not about a book.
TABLE_TASKS = ('即時送客：這次來訪是在跑團，你是玩家（見「這次跑的團」）。依這一團的經過向主人告辭，'
               '可以留一句跟這一團有關的話；不要說成是來聽她說故事的',
               '即時送客：主人用一個區塊送別。你是這一團的主持人，可以提這一團的一件事，或約下次再跑；'
               '不要說成剛講完故事，也不要透露客人還沒發現的劇本內容')


class Together:
    def __init__(self, cfg, library, lookup, character_ids, providers, claude=None, table=None):
        self.cfg, self.library, self.lookup = cfg, library, lookup
        # The host's AI 自動跑團 table: what a visit was spent on there is said at the goodbye.
        self.table = table or (lambda: None)
        self.host = cfg['character_id']
        self.character_ids = character_ids
        self.providers, self.claude = providers, claude
        self.lock = threading.RLock()
        self.visit = None
        self.records = {}
        # The stops picked for each part of the book being told: part -> {status, start, source_hash, points}.
        self.plans = {}
        # (guest, work) -> the folder of her own book of that work, or None.
        self.own_books = {}
        self.played = set()
        # Lines of the open book the listener cut in at on this visit: no remark right after one.
        self.cuts = set()
        self.worker = None
        self.runner = None
        self.cancelled = threading.Event()
        self.ephemeral = {}
        self.target = None
        self.generation_locks = cfg.get('together_locks', {})
        self.gags = Gags(lookup, relation)
        self.reported = set()
        self.transition_timer = None

    def check_guest(self, guest):
        if not isinstance(guest, str) or guest == self.host or guest not in self.character_ids:
            raise HTTPException(400, '請選擇另一位存在的人物。')

    def stop(self):
        with self.lock:
            self.cancelled.set()
            if self.transition_timer:
                self.transition_timer.cancel()
                self.transition_timer = None
            if self.runner:
                self.runner.stop()
            self.target = None

    @staticmethod
    def usable(choices):
        """The well-formed [emotion, Japanese, Chinese] lines among a greetings.json list."""
        return [v for v in (choices or []) if isinstance(v, list) and len(v) == 3
                and all(isinstance(x, str) and x.strip() for x in v) and v[0] in EMOTIONS
                and not CHINESE_ONLY.search(v[1]) and not re.search(r'[A-Za-z]', v[1])]

    def prerecord_fixed(self):
        """Record every pre-written arrival and goodbye line of the host's ahead of time, so an
        invitation never waits on one that has not come up before. Kept ones are skipped."""
        ctx = self.lookup(self.host)
        greetings = load_greetings(ctx.cfg.get('greetings_path'))['together']
        for action, section in greetings.items():
            for other in self.character_ids:
                if other != self.host:
                    for emotion, ja, _zh in self.choices(section, action, other):
                        ctx.engine.request(ctx.FIXED_VOICE_DIR / f'{voice_key(ja, emotion)}{VOICE_EXT}', ja, emotion, LATER)

    def choices(self, section, action, other):
        """The lines `action` picks from when said to `other`: her own list, else the default one."""
        return (self.usable(section.get(other, section.get('default')) if isinstance(section, dict) else None)
                or DEFAULT_GREETINGS['together'][action]['default'])

    def template(self, speaker, action, other):
        ctx = self.lookup(speaker)
        greetings = load_greetings(ctx.cfg.get('greetings_path'))['together']
        valid = self.choices(greetings.get(action), action, other)
        emotion, ja, zh = random.choice(valid)
        # A pre-written line comes round again and again: its recording is kept across restarts.
        line = dict(speaker=speaker, emotion=emotion, ja=ja, zh=zh, key=voice_key(ja, emotion), temporary=True, kept=True)
        self.ephemeral[(speaker, line['key'])] = line
        ctx.engine.request(ctx.FIXED_VOICE_DIR / f"{line['key']}{VOICE_EXT}", ja, emotion, SOON)
        return line

    def start(self, body):
        guest, story_id = body.get('guest'), body.get('story_id')
        self.check_guest(guest)
        self.own_books = {}
        story = self.scope(story_id)
        story_id = story and story.id
        # What she was asked over for; with a book open she walks into the story whatever was meant.
        purpose = 'trpg' if body.get('purpose') == 'trpg' and not story else None
        restore = body.get('restore') is True
        idle = restore and body.get('idle') is True
        # No book is open: she comes to the room, and listens from wherever the first book starts.
        index = body.get('index', 0) if story else 0
        heard_from = body.get('heard_from', index) if restore and story else index
        if idle and story and type(heard_from) is int:
            # Use the closed book only as context for room dialogue, without advancing either reader.
            last_index = (read_progress(story.path) or {}).get('index')
            index = min(max(heard_from, last_index), len(story.segments)) if type(last_index) is int else heard_from
        chat = body.get('chat', 'often')
        lines = len(story.segments) if story else 0
        if ((story and not lines) or type(index) is not int or not 0 <= index <= lines
                or type(heard_from) is not int or not 0 <= heard_from <= lines or chat not in CHATS):
            raise HTTPException(400, '播放位置或中途聊天設定無效。')
        with self.lock:
            if restore:
                if self.visit and self.visit['guest'] == guest:
                    self.visit['chat'] = chat
                    if story and not idle:
                        self.position(story_id, {'index': index})
                    return {**self.visit, 'lines': []}
                # The player was closed with a guest and the server stopped: she is still invited.
                # A guest who was listening stays without a new entrance; one still on her way
                # arrives again. One who was leaving has left.
                phase = body.get('status')
                if self.visit or phase not in ('arriving', 'listening'):
                    raise HTTPException(409, '伺服器中的拜訪已結束。')
                self.stop()
                now = time.monotonic()
                self.visit = dict(guest=guest, story_id=story_id, heard_from=heard_from if phase == 'listening' else index,
                                  index=index, chat=chat, status=phase, invited_at=now,
                                  entered_at=now if phase == 'listening' else None, mid_story=index > 0,
                                  # What a settled guest did before the restart is not known here.
                                  told_before=self.told(story_id), purpose=purpose if phase == 'arriving' else None)
                if phase == 'listening' and story:
                    # The visit's own stretch was logged before the restart: keep extending it.
                    self.visit['logged'] = (story_id, heard_from)
                self.records, self.plans, self.played, self.reported, self.cuts = {}, {}, set(), set(), set()
                if phase == 'arriving':
                    self.begin_transition(story, 'enter')
                elif story and not idle:
                    self.position(story_id, {'index': index})
                return {**self.visit, 'lines': []}
            if self.visit and self.visit['guest'] != guest:
                raise HTTPException(409, '請先送目前的客人回去。')
            self.stop()
            if not self.visit:
                self.forget_table()
            self.visit = dict(guest=guest, story_id=story_id, heard_from=heard_from, index=index, chat=chat,
                              status='arriving', invited_at=time.monotonic(), entered_at=None,
                              mid_story=bool(story) and body.get('mid_story', index > 0) is True,
                              told_before=self.told(story_id), purpose=purpose)
            self.records, self.plans, self.played, self.reported, self.cuts = {}, {}, set(), set(), set()
            self.begin_transition(story, 'enter')
            return {**self.visit, 'lines': []}

    def leave(self, now=False):
        with self.lock:
            if not self.visit:
                return {'status': 'left', 'lines': []}
            if now:
                self.stop()
                self.visit = None
                self.forget_table()
                return {'status': 'left', 'lines': []}
            if self.visit['status'] != 'leaving':
                try:
                    story = self.scope(self.visit['story_id'])
                except HTTPException as exc:
                    if exc.status_code != 404:
                        raise
                    return self.leave(now=True)
                self.stop()
                # Whichever table was heard last: AI 自動跑團 or 三人跑團.
                notes = [n for n in (t.played(self.visit['guest']) for t in self.tables()) if n]
                self.visit.update(status='leaving', table=max(notes, key=lambda n: n['at'], default=None))
                self.begin_transition(story, 'leave')
            return {k: v for k, v in self.visit.items() if k != 'table'} | {'lines': []}

    def tables(self):
        found = self.table()
        return [t for t in (found if isinstance(found, tuple) else (found,)) if t]

    def forget_table(self):
        for table in self.tables():
            table.forget()

    def at_table(self, story, ident, v):
        """The game the goodbye is about (AI 自動跑團 or 三人跑團): the visit had one, and no book
        was told after it. None otherwise."""
        note = v.get('table') if ident == 'leave' else None
        return note if note and (story is None or note['at'] > v.get('story_at', 0)) else None

    def for_game(self, story, v):
        """She was invited to play, and no book has been opened since: the room talk is about the
        game to come (or the one that never started), not about a story. A game of 三人跑團 marks
        the visit even before any of it was heard: after one, the goodbye no longer says none was
        played."""
        return story is None and v.get('purpose') == 'trpg' and not v.get('party')

    def begin_transition(self, story, ident):
        v = dict(self.visit)
        record = self.records[ident] = dict(kind=ident, status='pending', lines=[], turns=0, mode='each', temporary=True)
        cancel = self.cancelled = threading.Event()
        self.target = (story and story.id, ident)
        if not self.providers.data.get('live_greetings', True):
            # Switched off in the settings: the pre-written lines, and no call to either provider.
            self.fixed_transition(story, ident, v, record)
            return
        self.transition_timer = threading.Timer(ARRIVAL_DEADLINE if ident == 'enter' else LEAVE_DEADLINE,
                                                self.transition_fallback, args=(story, ident, v, cancel, record))
        self.transition_timer.daemon = True
        self.transition_timer.start()
        self.worker = threading.Thread(target=self.generate_transition, args=(story, ident, v, cancel, record), daemon=True)
        self.worker.start()

    def tag_turn(self, lines, speaker, turn, info, temporary=False):
        return [{**line, 'speaker': speaker, 'turn': turn, 'turn_end': i == len(lines) - 1,
                 'gag_signature': info['gag_signature'], 'gag_events': info['gag_events'],
                 **({'temporary': True} if temporary else {})} for i, line in enumerate(lines)]

    def write_turn(self, story, point, v, who, lines, task, cancel, turn=0, single=False, temporary=False,
                   may_pass=False):
        """One speaker's turn as tagged lines; none when she was allowed to let it pass and did."""
        other = v['guest'] if who == self.host else self.host
        used_events = [event for line in lines for event in line.get('gag_events', [])]
        info = self.gags.context(who, other, include_once=point.get('live_gags', True), used_events=used_events)
        due = self.own_due(story, point, v, who, lines)
        problem = ''
        for attempt in range(2):
            try:
                # The retry says what was wrong instead of asking the same thing twice.
                ask = task if not problem else f'{task}\n上一次的輸出不合格：{problem}。照回覆格式重寫這一回合。'
                raw = self.complete(who, self.system(who, other, idle=story is None,
                                                     table=self.at_table(story, point['kind'], v),
                                                     game=self.for_game(story, v)),
                                    self.prompt(story, point, v, who, lines, ask, info), cancel)
                if may_pass and PASS_RE.search(raw):
                    return []
                parsed = validate_reply(raw)
                if single and len(parsed) != 1:
                    raise ValueError(f'這一回合只要一個區塊，這次有 {len(parsed)} 個')
                return [{**line, **({'own_said': True} if due else {})}
                        for line in self.tag_turn(parsed, who, turn, info, temporary)]
            except Cancelled:
                raise
            except Exception as exc:
                problem = str(exc)
                log.info('%s turn rejected: %s', who, problem)
                if attempt:
                    raise

    def transition_fallback(self, story, ident, v, cancel, record):
        with self.lock:
            if cancel.is_set() or not self.visit or self.records.get(ident) is not record:
                return
            # The deadline includes audio readiness, not just the model call.
            if record['status'] == 'ready' and all(self.audio_path(None, l).is_file() for l in record['lines']):
                return
            cancel.set()
            if self.runner:
                self.runner.stop()
            self.fixed_transition(story, ident, v, record)

    def fixed_transition(self, story, ident, v, record):
        """The arrival or goodbye from the pre-written lines in greetings.json: the guest, then the host."""
        # With no book open, the lines are about dropping by, not about a story told or under way.
        # After a game of AI 自動跑團 they are about the game.
        # Invited to play with no game started yet (or ever): they are about the table to come.
        idle = ('_trpg' if self.at_table(story, ident, v) else '' if story
                else '_table' if self.for_game(story, v) else '_idle')
        actions = ('visit', 'welcome') if ident == 'enter' else ('leave', 'farewell')
        record.update(lines=[], turns=0, status='ready', fallback=True)
        for turn, (who, action, other) in enumerate(((v['guest'], actions[0], self.host), (self.host, actions[1], v['guest']))):
            info = {**self.gags.context(who, other), 'gag_events': []}
            record['lines'].extend(self.tag_turn([self.template(who, action + idle, other)], who, turn, info, True))
            record['turns'] += 1
        self.queue(None, record['lines'])

    def generate_transition(self, story, ident, v, cancel, record, offset=0):
        gate = self.generation_locks.get(v['guest'], threading.Lock())
        acquired = False
        try:
            while not cancel.is_set():
                if gate.acquire(timeout=.1):
                    acquired = True
                    break
            if cancel.is_set():
                return
            with self.lock:
                record['status'] = 'writing'
            point = {'id': ident, 'kind': ident, 'index': min(v['index'], len(story.segments) - 1) if story else 0}
            for turn, who in enumerate((v['guest'], self.host)):
                if turn < offset:
                    continue
                table = self.at_table(story, ident, v)
                if table:
                    task = TABLE_TASKS[turn]
                    if table.get('party'):
                        task += '。使用者也在這一團裡玩了一位探索者（見「使用者的探索者」），可以順口對他說一句'
                elif story:
                    task = ('即時入場：向主人打招呼' if turn == 0 else '即時歡迎：回應客人的入場') if ident == 'enter' else (
                            '即時送客：依一起聽過的經歷告辭' if turn == 0 else '即時送客：主人用一個區塊送別')
                    if ident == 'leave' and v.get('table'):
                        task += '。聽這本書之前兩人還跑了一團（見「這次也跑了一團」），可以順口提一句'
                else:
                    task = (GAME_TASKS if self.for_game(story, v) else ROOM_TASKS)[ident][turn]
                batch = self.write_turn(story, point, v, who, record['lines'], task, cancel,
                                        turn, single=ident == 'leave' and turn == 1, temporary=True)
                with self.lock:
                    if cancel.is_set():
                        raise Cancelled()
                    record['lines'].extend(batch)
                    record['turns'] = turn + 1
                    for line in batch:
                        self.ephemeral[(line['speaker'], line['key'])] = line
                    self.queue(None, batch)
            with self.lock:
                if not cancel.is_set():
                    record['status'] = 'ready'
        except Cancelled:
            pass
        except Exception:
            log.warning('live %s failed; using last-resort greeting', ident, exc_info=True)
            self.transition_fallback(story, ident, v, cancel, record)
        finally:
            if acquired:
                gate.release()

    def get_story(self, ident):
        if not isinstance(ident, str):
            raise HTTPException(400, '請選擇故事。')
        try:
            return self.library.get(ident)
        except KeyError:
            raise HTTPException(404, '找不到故事。') from None

    def scope(self, ident):
        """The book a visit is at, or None while the guest is in the room with no book opened yet."""
        return None if ident is None or ident == ROOM else self.get_story(ident)

    def file(self, story, guest):
        return story.path / 'together' / f'{guest}.json'

    def told(self, story_id):
        """The host's record of telling this book, as it stood when the guest came to it."""
        return self.lookup(self.host).reading.told(story_id) if story_id else None

    def sessions(self, story, v):
        entry = self.lookup(v['guest']).reading.heard(self.host, story.id) or {}
        return [s for s in entry.get('sessions', []) if type(s.get('from')) is int and type(s.get('to')) is int]

    def previous(self, story, v):
        """The guest's earlier visits to this book, without the one going on now."""
        sessions = self.sessions(story, v)
        if sessions and v.get('logged') == (story.id, v['heard_from']) and sessions[-1]['from'] == v['heard_from']:
            sessions = sessions[:-1]
        return sessions

    def known_from(self, story, v):
        """Where the guest's knowledge of the book starts: earlier visits can reach back past her entrance."""
        return known_from(self.sessions(story, v), v['heard_from'])

    def late(self, story, v):
        return late_guest(story, self.known_from(story, v))

    def log_heard(self, story, v):
        if not story.segments:
            return
        new = v.get('logged') != (story.id, v['heard_from'])
        v['logged'] = (story.id, v['heard_from'])
        index = min(v['index'], len(story.segments) - 1)
        self.lookup(v['guest']).reading.record_heard(self.host, story, min(v['heard_from'], index), index, new_visit=new)

    def own_telling(self, story, guest, index):
        """The guest's own telling of the work this book is made from, as it stands against the
        host's line `index`; None when her shelf has no book of that work she has told from."""
        try:
            ctx = self.lookup(guest)
            # Asked for every prompt and cache check: her shelf is looked through once a visit.
            key = (guest, book_key(story.meta, story.id))
            if key not in self.own_books:
                self.own_books[key] = shelf_book(ctx.library.root, key[1])
            ident = self.own_books[key]
            if not ident:
                return None
            return own_telling(ctx.library.get(ident), ctx.reading.told(ident), story, index)
        except Exception:
            log.warning("%s's own telling of %s not looked up", guest, story.id, exc_info=True)
            return None

    def spoken_before(self, story, v, point):
        """Played lines, and the stops between the listener and this one already written ahead:
        they will have played by the time this one does."""
        rank = {p['id']: p['index'] for p in self.stops(story)}
        with self.lock:
            ordered = sorted(self.records.items(), key=lambda item: rank.get(item[0], -1))
            return [l for ident, rec in ordered for i, l in enumerate(rec['lines'])
                    if (story.id, ident, i) in self.reported
                    or (v['index'] <= rank.get(ident, -1) < point['index'] and rec.get('status') == 'ready')]

    def own_raised(self, story, v, point, lines):
        """Whether the guest has had her turn to say she has told this work herself: until then
        the host is not told of it, so it is the guest who brings it up."""
        with self.lock:
            entry = list(self.records.get('enter', {}).get('lines', []))
        return any(l.get('own_said') for l in [*entry, *self.spoken_before(story, v, point), *lines])

    def own_due(self, story, point, v, who, lines):
        """This turn is the guest's first at this book with a telling of her own to mention."""
        if story is None or who != v['guest'] or self.at_table(story, point['kind'], v):
            return False
        return bool(self.own_telling(story, who, point['index'])) and not self.own_raised(story, v, point, lines)

    def history_note(self, story, v, speaker, index, raised, bring_up=False):
        previous = self.previous(story, v)
        own = self.own_telling(story, v['guest'], index)
        if speaker == v['guest']:
            notes = [heard_note(story, previous, index, you=True),
                     own_note(own, you=True, bring_up=bring_up and not raised)]
        else:
            name = self.card(v['guest'])[0]
            notes = [told_note(story, v.get('told_before')),
                     heard_note(story, previous, index, you=False, guest_name=name),
                     own_note(own, you=False, guest_name=name) if raised else '']
        text = ''.join(n for n in notes if n)
        # The script is replayed on later listens, when any count would be out of date.
        return text + '提起時只說之前聽過、講過，不要說這是第幾次。' if text else ''

    def read(self, story, guest):
        try:
            data = json.loads(self.file(story, guest).read_text(encoding='utf-8'))
            if data.get('guest') == guest and isinstance(data.get('segments'), dict):
                return data
        except (OSError, ValueError, AttributeError):
            pass
        return {'guest': guest, 'segments': {}, 'variants': {}}

    def writing_rules(self, guest):
        """Everything the chat was written from besides the story: the mode spec, both personas
        and both relation cards. Editing any of them retires scripts written under the old text."""
        texts = [mode_path(self.cfg, 'together')]
        for ident in (self.host, guest):
            persona = Path(self.lookup(ident).cfg['persona_path'])
            texts += [persona, persona.with_name('relations.md')]
        digest = hashlib.sha256()
        for path in texts:
            try:
                digest.update(path.read_bytes())
            except OSError:
                pass
            digest.update(b'\0')
        return digest.hexdigest()

    def source_hash(self, story, point):
        guest = self.visit['guest'] if self.visit else ''
        # A remark is written from who picked the line and why, so a new pick is a new chat.
        source = [SCRIPT_VERSION, self.writing_rules(guest) if guest else '', story.meta,
                  [(s.ja, s.zh, s.part, s.pause) for s in story.segments[:point['index'] + 1]],
                  point.get('by'), point.get('why')]
        # A guest who has told this work herself talks differently once her own telling passes this line.
        own = self.own_telling(story, guest, point['index']) if guest else None
        if own:
            # 'guest-first': written since it became hers to bring up before the host knows of it.
            source.append(['own', own['finished'], own['here'], 'guest-first'])
        return hashlib.sha256(json.dumps(source, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

    # ---- where the two of them stop the story: picked by themselves, part by part ----------
    def plan_start(self, story, v, part):
        """Where the guest's listening to this part begins: its first line, or her entrance."""
        return max(v['heard_from'], next(s.index for s in story.segments if s.part == part))

    def plan_hash(self, story, part, guest, start):
        lines = [(s.ja, s.zh, s.pause) for s in story.segments if s.part == part]
        source = [SCRIPT_VERSION, self.writing_rules(guest), part, start, part == story.segments[-1].part,
                  QUIP_MARGIN, ENDING_LEAD, lines]
        return hashlib.sha256(json.dumps(source, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

    def plan_for(self, story, v, part, data):
        """The stops picked for one part on this visit: the ones in memory, else the saved ones.
        None while they are still to be picked."""
        start = self.plan_start(story, v, part)
        source = self.plan_hash(story, part, v['guest'], start)
        plan = self.plans.get(part)
        if plan and plan['source_hash'] == source and plan['start'] == start:
            return plan if plan['status'] != 'pending' else None
        saved = data.get('plans', {}).get(str(part), {}).get(str(start))
        if (isinstance(saved, dict) and saved.get('source_hash') == source and isinstance(saved.get('points'), list)
                and all(isinstance(p, dict) and type(p.get('index')) is int and p.get('by') in (self.host, v['guest'])
                        for p in saved['points'])):
            return self.set_plan(story, part, dict(status='ready', start=start, source_hash=source,
                                                   points=copy.deepcopy(saved['points'])))
        return None

    def set_plan(self, story, part, plan):
        """Chats written for stops this part no longer has are dropped with the old picks."""
        self.plans[part] = plan
        kept = {quip_point(p)['id'] for p in plan['points']}
        for ident, record in list(self.records.items()):
            index = record.get('index')
            if (record.get('kind') == 'quip' and ident not in kept and type(index) is int
                    and index < len(story.segments) and story.segments[index].part == part):
                del self.records[ident]
        return plan

    def stops(self, story, settled=True):
        """Every stop known on this visit, in story order: the picks of the parts planned so far,
        then the ending discussion."""
        with self.lock:
            quips = [quip_point(p) for plan in self.plans.values() for p in plan['points'] if not self.muted(p)]
        return sorted(quips, key=lambda p: p['index']) + ending_stop(story, settled)

    def due(self, story, v, data):
        """The stops from the part being told to the end of its 集, and the first part there
        whose stops are still to be picked (None when all are): nothing after it is known yet."""
        if not story.segments or v['status'] != 'listening':
            return [], None
        at = story.segments[min(v['index'], len(story.segments) - 1)].part
        episode = episode_of(story, at)
        points, missing = [], None
        if wanted(v['chat'], 'quip'):
            for part in sorted({s.part for s in story.segments if s.part >= at}):
                if episode_of(story, part) != episode:
                    break
                plan = self.plan_for(story, v, part, data)
                if plan is None:
                    missing = part
                    break
                points += [quip_point(p) for p in plan['points'] if not self.muted(p)]
        if missing is None:
            points += ending_stop(story, v.get('settled', False))
        return points, missing

    def pick_prompt(self, story, v, part, who, lo, hi, limit, task):
        lines = [s for s in story.segments if s.part == part]
        first = lines[0].index
        # The guest is shown the part from where she came in; the reply is line numbers, never speech.
        start = v['heard_from'] if who == v['guest'] else 0
        heading = next((s.heading['zh'] for s in reversed(story.segments[:lines[0].index + 1]) if s.heading), '')
        return json.dumps({'你的身分': self.role(who, v['guest']), '書名': story.meta.get('title'),
                           '簡介': story.meta.get('summary', ''), '目前段落': {'part': part, 'title': heading},
                           '這一段的內容': '\n'.join(f'{s.index - first + 1}｜{s.zh}' for s in lines if s.index >= start),
                           '可選行號': f'{lo - first + 1}～{hi - first + 1}', '最多幾個': limit,
                           '本回合任務': task}, ensure_ascii=False)

    def pick(self, story, v, part, who, lo, hi, limit, cancel):
        """Where `who` would speak up in this part, asked of her own interface."""
        other = v['guest'] if who == self.host else self.host
        first = next(s.index for s in story.segments if s.part == part)
        problem = ''
        for attempt in range(2):
            try:
                task = PICK_TASK if not problem else f'{PICK_TASK}\n上一次的輸出不合格：{problem}。重寫這一回合。'
                raw = self.complete(who, self.system(who, other),
                                    self.pick_prompt(story, v, part, who, lo, hi, limit, task), cancel)
                return parse_picks(raw, first, lo, hi, limit)
            except Cancelled:
                raise
            except Exception as exc:
                problem = str(exc)
                log.info('%s picks rejected: %s', who, problem)
                if attempt:
                    raise

    def co_pick(self, story, v, part, lo, hi, limit, cancel):
        """Both speakers' picks from the host's interface in one call (合寫模式)."""
        guest = v['guest']
        first = next(s.index for s in story.segments if s.part == part)
        system = self.system(self.host, guest) + '\n\n## 合寫模式：另一人物\n' + self.system(guest, self.host)
        prompt = '\n'.join(self.pick_prompt(story, v, part, who, lo, hi, limit, PICK_TASK) for who in (guest, self.host))
        prompt += (f'\n兩人各自選點，互不商量。以 <turn speaker="人物識別">選點</turn> 依序寫出 {guest} 與 {self.host} 的選點；'
                   f'不選的那一位也要寫 <turn speaker="人物識別">{PASS}</turn>。')
        for attempt in range(2):
            try:
                raw = self.complete(self.host, system, prompt, cancel)
                chunks = dict(re.findall(r'<turn speaker="([a-z0-9]+)">\s*(.*?)\s*</turn>', raw, re.S))
                if set(chunks) != {guest, self.host}:
                    raise ValueError('合寫選點要有兩人各一段')
                return {who: parse_picks(chunks[who], first, lo, hi, limit) for who in (guest, self.host)}
            except Cancelled:
                raise
            except Exception:
                if attempt:
                    raise

    def make_plan(self, story, point, v, cancel):
        """Ask each of them where in this part she would speak up, and keep the answer with the chats."""
        part, guest = point['part'], v['guest']
        plan = dict(status='ready', start=point['start'], source_hash=point['source_hash'], points=[])
        span = pick_range([s for s in story.segments if s.part == part], point['start'], part == story.segments[-1].part)
        gate = self.generation_locks.get(guest, threading.Lock())
        acquired = False
        try:
            while span and not cancel.is_set():
                if gate.acquire(timeout=.1):
                    acquired = True
                    break
            if cancel.is_set():
                return
            if span:
                limit = pick_limit(*span)
                picks = None
                if self.providers.data.get('together_mode', 'each') != 'host':
                    try:
                        picks = {guest: self.pick(story, v, part, guest, *span, limit, cancel)}
                    except Cancelled:
                        raise
                    except Exception:
                        # Her interface cannot be used: the host's writes for both, as with the chats.
                        picks = None
                    if picks is not None:
                        picks[self.host] = self.pick(story, v, part, self.host, *span, limit, cancel)
                if picks is None:
                    picks = self.co_pick(story, v, part, *span, limit, cancel)
                plan['points'] = merge_picks(picks)
        except Exception as exc:
            if cancel.is_set():
                return
            if isinstance(exc, Cancelled):
                log.warning('timed out picking stops in %s part %s with %s', story.id, part, guest)
            else:
                log.exception('no stops picked in %s part %s with %s', story.id, part, guest)
            # Told without remarks this time; not saved, so the next visit asks again.
            plan['status'] = 'failed'
        finally:
            if acquired:
                gate.release()
        with self.lock:
            if cancel.is_set():
                return
            self.set_plan(story, part, plan)
            if plan['status'] == 'ready' and span:
                data = self.read(story, guest)
                data.setdefault('plans', {}).setdefault(str(part), {})[str(plan['start'])] = {
                    'source_hash': plan['source_hash'], 'points': plan['points']}
                atomic_json(self.file(story, guest), data, indent=2)

    def persist(self, story, guest, ident, record):
        data = self.read(story, guest)
        # An ending cannot survive extension, including the archived heard_from variants.
        current_end = {'index': len(story.segments) - 1}
        old_end = data['segments'].get('end')
        if old_end and old_end.get('source_hash') != self.source_hash(story, current_end):
            data['segments'].pop('end', None)
            data.setdefault('variants', {}).pop('end', None)
        # Chats from before each one said where it stops the story can never be used again.
        for stale in [key for key, old in data['segments'].items() if not isinstance(old, dict) or 'index' not in old]:
            data['segments'].pop(stale, None)
            data.setdefault('variants', {}).pop(stale, None)
        data['segments'][ident] = copy.deepcopy(record)
        data.setdefault('variants', {}).setdefault(ident, {})[str(record['heard_from'])] = copy.deepcopy(record)
        path = self.file(story, guest)
        atomic_json(path, data, indent=2)

    def audio_path(self, story_id, line):
        ctx = self.lookup(line['speaker'])
        if line.get('kept'):
            return ctx.FIXED_VOICE_DIR / f"{line['key']}{VOICE_EXT}"
        if line.get('temporary'):
            return ctx.VOICE_DIR / f"{line['key']}{VOICE_EXT}"
        return Path(ctx.cfg['output_dir']) / 'together' / self.host / story_id / ctx.engine.audio_profile / f"{line['key']}{VOICE_EXT}"

    def queue(self, story_id, lines):
        for line in lines:
            self.lookup(line['speaker']).engine.request(self.audio_path(story_id, line), line['ja'], line['emotion'], SOON)

    def admit(self, story_id, v, index):
        entry = self.records.get('enter', {})
        if entry.get('status') != 'ready' or not all(self.audio_path(story_id, l).is_file() for l in entry.get('lines', [])):
            raise HTTPException(409, '客人還在準備入場。')
        v.update(status='listening', heard_from=index, entered_at=time.monotonic())

    def position(self, story_id, body):
        story = self.scope(story_id)
        with self.lock:
            if not self.visit:
                return {'segments': {}}
            v = self.visit
            if story is None:
                # The room without a book: the only thing that moves is the guest coming in.
                if v['story_id'] is None and v['status'] == 'arriving' and body.get('entered') is True:
                    self.admit(None, v, 0)
                return self.status(v['story_id'], v['guest'])
            index = body.get('index', v['index'])
            if type(index) is not int or not 0 <= index <= len(story.segments):
                raise HTTPException(400, '播放位置無效。')
            if v['story_id'] != story_id:
                self.stop()
                self.records, self.plans, self.played, self.cuts = {}, {}, set(), set()
                v.update(story_id=story_id, heard_from=index, settled=False, told_before=self.told(story_id))
                if v['status'] in ('arriving', 'leaving'):
                    v['index'] = index
                    self.begin_transition(story, 'enter' if v['status'] == 'arriving' else 'leave')
                    return self.status(story_id, v['guest'])
            v['index'] = index
            # When the book was last being told, against when a game at the table was last heard.
            v['story_at'] = time.time()
            if body.get('chat') in CHATS:
                v['chat'] = body['chat']
            if isinstance(body.get('played'), str):
                self.played.add(body['played'])
            if v['status'] == 'arriving' and body.get('entered') is True:
                self.admit(story_id, v, index)
            if v['status'] != 'listening':
                return self.status(story_id, v['guest'])
            self.log_heard(story, v)
            if isinstance(body.get('settled'), bool):
                v['settled'] = body['settled']
            work = self.next_chat(story, v)
            if work and work[1] != self.target:
                self.stop()
                point, target = work
                record, offset = self.begin_chat(story, point, v, target)
                self.start_chapter_worker(story, point, v, record, offset)
            elif not work and self.target:
                self.stop()
            return self.status(story_id, v['guest'])

    def chapter_points(self, story, v, points):
        """The stops still ahead in the 集 being told (one writing session of the book), so the
        whole 集 is written and recorded while it plays instead of one part at a time."""
        if not story.segments or v['status'] != 'listening':
            return []
        index = v['index']
        episode = episode_of(story, story.segments[min(index, len(story.segments) - 1)].part)
        return [p for p in points if p['index'] >= max(index, v['heard_from'])
                and episode_of(story, story.segments[p['index']].part) == episode
                and wanted(v['chat'], p['kind']) and p['id'] not in self.played]

    def next_chat(self, story, v):
        """Queue cached audio and find the next unwritten stop in the current 集."""
        data = self.read(story, v['guest'])
        saved_end = data['segments'].get('end')
        end = self.records.get('end') or saved_end
        if end and story.segments:
            last = {'index': len(story.segments) - 1}
            if end.get('source_hash') != self.source_hash(story, last):
                self.records.pop('end', None)
                self.records.pop('wrap', None)
                self.played.discard('end')
                self.reported = {key for key in self.reported if key[0] != story.id or key[1] not in ('end', 'wrap')}
                if saved_end:
                    data['segments'].pop('end', None)
                    data.setdefault('variants', {}).pop('end', None)
                    self.file(story, v['guest']).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        points, unpicked = self.due(story, v, data)
        for order, point in enumerate(self.chapter_points(story, v, points)):
            ident = point['id']
            point = {**point, 'live_gags': order == 0}
            source = self.source_hash(story, point)
            target = (story.id, ident, v['heard_from'], source)
            if not self.reuse_chat(story, point, v, data, source):
                return point, target
            record = self.records[ident]
            if record['status'] != 'ready':
                continue
            # A stage change can affect the next exchange. Leave farther recordings in place
            # until they come up, when the final relationship state for that exchange is known.
            started = any((story.id, ident, i) in self.reported for i in range(len(record['lines'])))
            if not order and not started:
                offset = self.gag_rewrite_from(record, v)
                if offset is not None:
                    return {**point, 'rewrite_from': offset}, target
            self.queue(story.id, [line for line in record['lines'] if not self.audio_path(story.id, line).is_file()])
        if unpicked is not None:
            # Everything up to this part is written: now the two of them pick its stops.
            start = self.plan_start(story, v, unpicked)
            source = self.plan_hash(story, unpicked, v['guest'], start)
            return ({'id': f'plan{unpicked}', 'kind': 'plan', 'part': unpicked, 'start': start, 'source_hash': source},
                    (story.id, 'plan', unpicked, start, source))
        return None

    def reuse_chat(self, story, point, v, data, source):
        ident = point['id']
        record = self.records.get(ident, {})
        if record.get('source_hash') == source and record.get('heard_from') == v['heard_from']:
            return record.get('status') in ('ready', 'failed')
        cached = data.get('variants', {}).get(ident, {}).get(str(v['heard_from']), data['segments'].get(ident, {}))
        late = point['kind'] == 'ending' and self.late(story, v)
        if (cached.get('source_hash') == source and cached.get('heard_from') == v['heard_from']
                and cached.get('late', False) == late and cached.get('status', 'ready') == 'ready'):
            record = self.records[ident] = {**copy.deepcopy(cached), 'status': 'ready'}
            self.persist(story, v['guest'], ident, record)
            return True
        return False

    def begin_chat(self, story, point, v, target):
        self.target = target
        if point['kind'] == 'plan':
            self.plans[point['part']] = dict(status='pending', start=point['start'],
                                             source_hash=point['source_hash'], points=[])
            return None, 0
        record = self.records.get(point['id'], {})
        if 'rewrite_from' in point:
            offset = point['rewrite_from']
            record['lines'] = [line for line in record['lines'] if line.get('turn', 0) < offset]
            record.update(turns=offset, status='writing')
            self.queue(story.id, [line for line in record['lines'] if not self.audio_path(story.id, line).is_file()])
            return record, offset
        if (record.get('status') == 'writing' and record.get('source_hash') == target[3]
                and record.get('heard_from') == v['heard_from']):
            return record, record['turns']
        if point['kind'] == 'ending':
            self.records.pop('wrap', None)
        late = point['kind'] == 'ending' and self.late(story, v)
        record = dict(kind=point['kind'], index=point['index'], heard_from=v['heard_from'], source_hash=target[3],
                      mode=self.providers.data.get('together_mode', 'each'), lines=[], turns=0,
                      status='pending', **({'late': True} if late else {}),
                      **({'by': point['by'], 'why': point['why']} if point['kind'] == 'quip' else {}))
        self.records[point['id']] = record
        return record, 0

    def start_chapter_worker(self, story, point, v, record, offset=0):
        cancel = self.cancelled = threading.Event()
        self.worker = threading.Thread(target=self.prefetch_chapter, args=(story, point, dict(v), cancel, record, offset), daemon=True)
        self.worker.start()

    def prefetch_chapter(self, story, point, v, cancel, record, offset):
        while not cancel.is_set():
            if point['kind'] == 'plan':
                self.make_plan(story, point, v, cancel)
            else:
                self.generate(story, point, v, cancel, record, offset)
            with self.lock:
                if cancel.is_set():
                    return
                self.target = None
                story = self.get_story(story.id)
                v = dict(self.visit)
                work = self.next_chat(story, v)
                if not work:
                    return
                point, target = work
                record, offset = self.begin_chat(story, point, v, target)

    def status(self, story_id, guest):
        self.check_guest(guest)
        story = self.scope(story_id)
        story_id = story and story.id
        with self.lock:
            if not self.visit or self.visit['story_id'] != story_id or self.visit['guest'] != guest:
                raise HTTPException(409, '拜訪已結束。')
            stops = self.stops(story, self.visit.get('settled', False)) if story else []
            points = {p['id']: {'status': 'pending', **p} for p in stops}
            for ident, record in self.records.items():
                if record.get('kind') == 'quip' and self.muted(record):
                    continue
                lines = []
                for raw in record['lines']:
                    line = dict(raw)
                    line['ready'] = self.audio_path(story_id, line).is_file()
                    lines.append(line)
                # Keep where the stop sits (index) when a record replaces the pending point.
                points[ident] = {**points.get(ident, {}), **record, 'lines': lines,
                                 'audio_turns': sum(all(self.audio_path(story_id, l).is_file() for l in record['lines'] if l.get('turn') == i)
                                                    for i in range(record.get('turns', 0)))}
            chapter = [p['id'] for p in self.chapter_points(story, self.visit, stops)] if story else []
            listening = self.visit['status'] == 'listening'
            return {'guest': guest, 'status': self.visit['status'], 'heard_from': self.visit['heard_from'],
                    'segments': points, 'chapter_chats': chapter,
                    # Parts whose stops are being picked right now: their chats are not listed yet.
                    'planning': sorted(part for part, plan in self.plans.items() if plan['status'] == 'pending'),
                    # More of this 集 is still being picked or written.
                    'preparing': listening and self.target is not None}

    # ---- the listener cuts in while a guest is listening (interject.py) ---------------------
    def muted(self, point) -> bool:
        """A remark that would stop the story right after the listener cut in is left out: the
        three of them have only just talked."""
        index = point.get('index')
        return type(index) is int and any(0 <= index - cut < PICK_GAP for cut in self.cuts)

    def cut_room(self, story, index):
        """Who is in the room when the listener cuts in at line `index`: None with no guest,
        else what each of the two is told about the visit. Refused while the guest is on her way
        in or out, or has not come to this book yet."""
        with self.lock:
            if not self.visit:
                return None
            v = dict(self.visit)
            if v['status'] != 'listening' or v['story_id'] != story.id:
                raise HTTPException(409, '客人正要回去，等她離開再說。' if v['status'] == 'leaving'
                                    else '客人還沒坐下來，等她進來再說。')
            guest = v['guest']
            # What the two said at the stops of this 集 that have played: not to be said again.
            episode = episode_of(story, story.segments[index].part)
            stops = sorted((record['index'], ident) for ident, record in self.records.items()
                           if record.get('kind') == 'quip' and type(record.get('index')) is int
                           and record['index'] < len(story.segments)
                           and episode_of(story, story.segments[record['index']].part) == episode)
            chats = [line for _, ident in stops for i, line in enumerate(self.records[ident]['lines'])
                     if (story.id, ident, i) in self.reported]
            return {'guest': guest, 'visit': v['invited_at'], 'heard_from': v['heard_from'],
                    'known_from': self.known_from(story, v),
                    'roles': {who: self.role(who, guest) for who in (self.host, guest)},
                    # The host hears of the guest's own telling once she has said so at a stop that played.
                    'history': lambda who, at, raised=any(
                        self.records[ident]['lines'][i].get('own_said') for book, ident, i in self.reported
                        if book == story.id and i < len(self.records.get(ident, {}).get('lines', []))):
                        self.history_note(story, v, who, at, raised),
                    'chats': [{'speaker': l['speaker'], 'zh': l['zh']} for l in chats[-RECENT:]]}

    def cut_in(self, story, index):
        """The listener cut in at this line and was answered."""
        with self.lock:
            if self.visit and self.visit['story_id'] == story.id:
                self.cuts.add(index)

    def voice_live(self, lines):
        """Record a guest's lines said once and not kept with the book, served like her arrival."""
        with self.lock:
            for line in lines:
                line = {**line, 'temporary': True}
                self.ephemeral[(line['speaker'], line['key'])] = line
                self.lookup(line['speaker']).engine.request(self.audio_path(None, line), line['ja'], line['emotion'], NOW)

    def card(self, ident):
        return card(self.lookup(ident).cfg, ident)

    def role(self, speaker, guest, idle=False, table=False, game=False):
        """Who is host and who is guest, said outright: a guest whose own persona runs a room of
        her own otherwise sometimes talks as if she had invited the host."""
        host, room = self.card(self.host)
        visitor, _ = self.card(guest)
        if table:
            # The visit was spent on a game at the table: keeper and player, not teller and listener.
            if table.get('party'):
                # 三人跑團: the listener had a seat at the table too.
                if speaker == self.host:
                    return (f'你是主人。這裡是你自己的「{room}」。{visitor} 是使用者請來的客人；'
                            '這次你當主持人，她和使用者各玩一位探索者，三個人一起跑團。')
                return (f'你是客人。使用者邀請你到 {host} 的「{room}」；這次由 {host} 當主持人，你和使用者各玩一位探索者，'
                        '三個人一起跑團。這裡是她的房間，不是你的；你不是邀請人的一方，也不是主持人。')
            # AI 三人跑團: another character was called in to play the second investigator.
            cast = '她和另一位玩家各玩一位探索者，三人' if table.get('trio') else '她當玩家，兩人'
            if speaker == self.host:
                return (f'你是主人。這裡是你自己的「{room}」。{visitor} 是使用者請來的客人；'
                        f'這次你當主持人、{cast}跑團給使用者聽。')
            cast = '你和另一位玩家各玩一位探索者，三人' if table.get('trio') else '你當玩家，兩人'
            return (f'你是客人。使用者邀請你到 {host} 的「{room}」；這次由 {host} 當主持人、{cast}跑團給使用者聽。'
                    f'這裡是她的房間，不是你的；你不是邀請人的一方。')
        if game:
            # She was invited to play and no game is on the table yet: keeper and player to be.
            if speaker == self.host:
                return (f'你是主人。這裡是你自己的「{room}」。{visitor} 是使用者請來跑團的客人：等一下你當主持人、她當玩家，'
                        '使用者可能在旁邊聽，也可能一起當玩家；現在還沒開團，劇本也還沒決定。')
            return (f'你是客人。使用者邀請你到 {host} 的「{room}」跑團：等一下由 {host} 當主持人、你當玩家，'
                    '使用者可能在旁邊聽，也可能一起當玩家；現在還沒開團，劇本也還沒決定。'
                    '這裡是她的房間，不是你的；你不是邀請人的一方，也不是主持人。')
        if idle:
            # She came before any book was opened: nobody is telling a story yet.
            if speaker == self.host:
                return (f'你是主人。這裡是你自己的「{room}」。{visitor} 是使用者請來的客人，等一下要一起聽你說故事；'
                        '現在故事還沒開始，要講哪本書也還沒決定。')
            return (f'你是客人。使用者邀請你到 {host} 的「{room}」，等一下一起聽 {host} 說故事；現在故事還沒開始。'
                    f'這裡是她的房間，不是你的；你不是邀請人的一方，也不是說故事的人。')
        if speaker == self.host:
            return (f'你是主人。這裡是你自己的「{room}」，你正在為使用者說故事。'
                    f'{visitor} 是使用者請來一起聽的客人。')
        return (f'你是客人。使用者邀請你到 {host} 的「{room}」，一起聽 {host} 說故事。'
                f'故事是 {host} 在講，這裡是她的房間，不是你的；你不是邀請人的一方，也不是說故事的人。')

    def system(self, speaker, other, idle=False, table=False, game=False):
        guest = other if speaker == self.host else speaker
        return pair_system(self.lookup(speaker).cfg, 'together', speaker, other,
                           self.role(speaker, guest, idle, table, game))

    def room_prompt(self, story, point, v, speaker, lines, task, gag_info=None):
        """Arrival or goodbye that is not about a book being told: none is open, or the visit
        ended at the table (AI 自動跑團)."""
        name = lambda ident: self.card(ident)[0]
        info = gag_info or self.gags.context(speaker, v['guest'] if speaker == self.host else self.host)
        table = self.at_table(story, point['kind'], v)
        game = self.for_game(story, v)
        if table:
            note = (('客人這次來訪是跑團：主人當主持人，客人和使用者各扮演一位探索者。現在客人要回去了。'
                     if table.get('party') else '客人這次來訪是跑團：主人當主持人，客人和另一位玩家（見「另一位玩家」）各扮演一位探索者，使用者在旁邊聽。現在客人要回去了。'
                     if table.get('trio') else '客人這次來訪是跑團：主人當主持人，客人當玩家，使用者在旁邊聽。現在客人要回去了。')
                    + (f'跑團之前兩人也一起聽了《{story.meta.get("title")}》。' if story else '這次沒有聽主人說故事。'))
        elif game:
            note = ('客人是被請來跑團的：主人當主持人，客人當玩家。現在還沒開團，劇本也還沒決定，客人先到房間來等。'
                    if point['kind'] == 'enter' else '客人是被請來跑團的，但這次還沒開團就要回去了；也沒有一起聽故事。')
        elif point['kind'] == 'enter':
            note = '主人還沒開始講故事，要講哪本書也還沒決定。客人是先到房間來，等一下一起聽。'
        else:
            note = '客人到房間來坐了一會兒，這次沒有一起聽故事就要回去了。'
        return json.dumps({'你的身分': self.role(speaker, v['guest'], idle=True, table=table, game=game), '目前狀況': note,
                           **({'這次跑的團': v['table']['game']} if table else {}),
                           '本段已有回合': [{'人物': name(l['speaker']), '字幕': l['zh']} for l in lines],
                           '本回合任務': task, '現在時間': now_note(),
                           '在房間待了幾秒': max(0, int(time.monotonic() - (v.get('entered_at') or time.monotonic()))),
                           '你和對方之間正在進行的梗': info['notes']}, ensure_ascii=False)

    def prompt(self, story, point, v, speaker, lines, task, gag_info=None):
        if story is None or self.at_table(story, point['kind'], v):
            return self.room_prompt(story, point, v, speaker, lines, task, gag_info)
        start = v['heard_from'] if speaker == v['guest'] else 0
        heard = [s for s in story.segments[:point['index'] + 1] if s.index >= start]
        # Chapter names reach back as far as her earlier visits joined up to this one.
        known = self.known_from(story, v) if speaker == v['guest'] else 0
        if heard:
            # Only the part being told: the full book would make every remark's prompt huge.
            heard = [s for s in heard if s.part == heard[-1].part]
        # What was said since the previous stop, so a remark is about what was just heard.
        stops = self.stops(story)
        before = [p['index'] for p in stops if p['index'] < point['index']]
        recent = [s for s in heard if s.index > max(before, default=-1)][-RECENT:] if point['kind'] == 'quip' else []
        headings = [s.heading['zh'] for s in story.segments[:point['index'] + 1]
                    if s.heading and s.index >= known]
        history = self.history_note(story, v, speaker, point['index'],
                                    self.own_raised(story, v, point, lines), bring_up=True)
        # What has been said at this book so far, so this stop does not repeat it.
        previous = self.spoken_before(story, v, point)
        info = gag_info or self.gags.context(speaker, v['guest'] if speaker == self.host else self.host)
        part = next((s for s in reversed(story.segments[:point['index'] + 1]) if s.heading), None)
        if point['kind'] == 'enter':
            # Arrival is not story knowledge; the guest hears narration only after admission.
            heard = [] if speaker == v['guest'] else heard
        name = lambda ident: self.card(ident)[0]
        if point['kind'] == 'enter':
            presence = {'是否中途闖入': v.get('mid_story', v['index'] > 0)}
        elif point.get('late'):
            heard_count = max(0, point['index'] + 1 - v['heard_from'])
            presence = {'客人在場狀態': f'{name(v["guest"])} 很晚才進來，只聽到故事最後 {heard_count} 句左右，前面的劇情都沒聽到。'
                                     '這次心得她要老實說沒聽到前面，不要假裝聽過，主人也不要拉她硬聊整本。'}
        else:
            # Only the part being told is in 已聽內容, so at a new part's first stop the guest
            # otherwise reads as just arrived and greets or asks what she missed all over again.
            since = next((s.heading['zh'] for s in reversed(story.segments[:min(v['heard_from'] + 1, len(story.segments))])
                          if s.heading), '')
            presence = {'客人在場狀態': f'{name(v["guest"])} 早就入場了，入場招呼已經打過，之後一直在旁邊一起聽'
                                     + (f'（從「{since}」開始聽）' if since else '')
                                     + '。已聽內容只附上目前這一段，前面幾段她也聽過。'
                                     '不要再說剛到、中途才進來，也不要問現在講到哪。'}
        return json.dumps({'你的身分': self.role(speaker, v['guest']),
                           '書名': story.meta.get('title'),
                           **({'原作作者': source_author(story.meta)} if source_author(story.meta) else {}),
                           '簡介': story.meta.get('summary', ''),
                           '至今章節': headings, '已聽內容': '\n'.join(s.zh for s in heard),
                           '剛聽到的幾句': '\n'.join(s.zh for s in recent),
                           **({'停下來的那一句': story.segments[point['index']].zh} if point['kind'] == 'quip' else {}),
                           '本書已播插話': [{'人物': name(l['speaker']), '日文': l['ja'], '字幕': l['zh'],
                                         '情緒': l.get('emotion', '')} for l in previous[-12:]],
                           '本段已有回合': [{'人物': name(l['speaker']), '字幕': l['zh']} for l in lines],
                           '本回合任務': task, '客人入場索引': v['heard_from'], '現在時間': now_note(),
                           '目前段落': {'part': story.segments[point['index']].part,
                                       'title': part.heading['zh'] if part else ''},
                           **presence,
                           **({'這次也跑了一團': v['table']['game']} if point['kind'] == 'leave' and v.get('table') else {}),
                           **({'之前的紀錄': history} if history else {}),
                           '一起聽了幾秒': max(0, int(time.monotonic() - (v.get('entered_at') or time.monotonic()))),
                           '你和對方之間正在進行的梗': info['notes']}, ensure_ascii=False)

    def gag_rewrite_from(self, record, v):
        if not self.gags.pair(self.host, v['guest']):
            return None
        used_events = []
        for turn, lines in groupby(record['lines'], key=lambda line: line.get('turn', 0)):
            lines = list(lines)
            speaker = lines[0]['speaker']
            other = v['guest'] if speaker == self.host else self.host
            info = self.gags.context(speaker, other, used_events=used_events)
            if any(line.get('gag_signature') != info['gag_signature'] for line in lines):
                return turn
            used_events.extend(info['gag_events'])
        return None

    def acknowledge(self, story_id, body):
        story = self.scope(story_id)
        story_id = story and story.id
        ident, index = body.get('segment'), body.get('line')
        if not isinstance(ident, str) or type(index) is not int or index < 0:
            raise HTTPException(400, '播放回報無效。')
        with self.lock:
            if not self.visit or self.visit['story_id'] != story_id:
                raise HTTPException(409, '拜訪已結束。')
            record = self.records.get(ident)
            if not record or index >= len(record['lines']):
                raise HTTPException(400, '找不到這句對話。')
            key = (story_id, ident, index)
            if key in self.reported:
                return {'ok': True, 'duplicate': True}
            guest = self.visit['guest']
            before = [self.gags.context(w, o)['gag_signature'] for w, o in ((self.host, guest), (guest, self.host))]
            line = record['lines'][index]
            acknowledged = dict(line)
            acknowledged['turn_end'] = line.get('turn_end', False) and all(
                i == index or (story_id, ident, i) in self.reported
                for i, previous in enumerate(record['lines']) if previous.get('turn') == line.get('turn'))
            self.gags.acknowledge(self.host, guest, acknowledged)
            self.reported.add(key)
            self.note_heard(story, guest, ident, record, index)
            after = [self.gags.context(w, o)['gag_signature'] for w, o in ((self.host, guest), (guest, self.host))]
            if before != after:
                self.refresh_gag_turns(story_id, ident, line.get('turn', 0))
            return {'ok': True, 'duplicate': False}

    def note_heard(self, story, guest, ident, record, index):
        """Keep the played line for the host's after-book discussion with the listener."""
        if not story or record.get('kind') not in HEARD_KINDS or record.get('fallback'):
            return
        try:
            where = record.get('index')
            if type(where) is int and where < len(story.segments):
                note_played(story, self.host, guest, self.card(guest)[0], ident, record['kind'],
                            where, index, record['lines'][index])
        except Exception:
            log.warning('played chat line not kept for the discussion', exc_info=True)

    def backfill_heard(self):
        """Books chatted over before played lines were logged: once per book, take the saved chats
        at the stops each guest sat through as played."""
        try:
            ids = [i for i in self.library.ids() if (self.library.root / i / 'together').is_dir()]
        except OSError:
            return
        for story_id in ids:
            try:
                with self.lock:
                    story = self.library.get(story_id)
                    if heard_path(story).exists():
                        continue
                    for guest in self.character_ids:
                        if guest == self.host or not self.file(story, guest).is_file():
                            continue
                        entry = self.lookup(guest).reading.heard(self.host, story.id) or {}
                        sessions = [s for s in entry.get('sessions', [])
                                    if type(s.get('from')) is int and type(s.get('to')) is int]
                        saved = self.read(story, guest)['segments']
                        # Each saved chat says where it stopped the story.
                        points = [{'id': ident, 'kind': record.get('kind'), 'index': record['index']}
                                  for ident, record in saved.items() if isinstance(record, dict)
                                  and type(record.get('index')) is int and record['index'] < len(story.segments)]
                        backfill(story, self.host, guest, self.card(guest)[0], saved, sessions, points)
                    if not heard_path(story).exists():
                        atomic_json(heard_path(story), {'chats': []}, indent=1)
            except Exception:
                log.warning('earlier chats over %s not kept for the discussion', story_id, exc_info=True)

    def refresh_gag_turns(self, story_id, ident, completed_turn):
        """Replace prefetched future turns when playback crosses a stage/one-shot boundary."""
        v = self.visit
        record = self.records.get(ident)
        if not record:
            return
        kind = record['kind']
        if kind in ('enter', 'leave'):
            offset = completed_turn + 1
            if offset >= 2:
                if v['status'] == 'listening':
                    self.position(story_id, {'index': v['index']})
                return
            if record.get('fallback'):
                # Pre-written lines carry no running gag, so there is nothing to rewrite.
                return
            # Transitional lines are inexpensive; regenerate their unplayed host turn too.
            self.stop()
            record['lines'] = [l for l in record['lines'] if l.get('turn', 0) < offset]
            record.update(turns=offset, status='writing')
            cancel = self.cancelled = threading.Event()
            self.transition_timer = threading.Timer(ARRIVAL_DEADLINE if kind == 'enter' else LEAVE_DEADLINE, self.transition_fallback,
                args=(self.scope(story_id), ident, dict(v), cancel, record))
            self.transition_timer.daemon = True
            self.transition_timer.start()
            self.worker = threading.Thread(target=self.generate_transition,
                args=(self.scope(story_id), ident, dict(v), cancel, record, offset), daemon=True)
            self.worker.start()
            return
        if kind not in ('quip', 'ending'):
            return
        plan = turns(kind, self.host, v['guest'], record.get('late', False), record.get('by'), record.get('why', ''))
        offset = completed_turn + 1
        # A chat that ended with someone letting it pass has nothing further to rewrite.
        if offset >= len(plan) or (record.get('status') == 'ready' and offset >= record.get('turns', 0)):
            return
        self.stop()
        record['lines'] = [l for l in record['lines'] if l.get('turn', 0) < offset]
        record.update(turns=offset, status='writing')
        point = {'id': ident, 'kind': kind, 'index': record.get('index', v['index']), 'late': record.get('late', False)}
        self.target = (story_id, ident, v['heard_from'], record['source_hash'])
        self.start_chapter_worker(self.get_story(story_id), point, v, record, offset)

    def complete(self, speaker, system, prompt, cancel):
        return speak_once(self.providers, self.claude, speaker, 'talk', system, prompt, 120,
                          owner=self, lock=self.lock, cancel=cancel)

    def co_write(self, story, point, v, lines, plan, offset, cancel):
        system = self.system(self.host, v['guest']) + '\n\n## 合寫模式：另一人物\n' + self.system(v['guest'], self.host)
        infos = {}
        used_events = [event for line in lines for event in line.get('gag_events', [])]
        for i, (who, _) in enumerate(plan[offset:], offset):
            other = v['guest'] if who == self.host else self.host
            infos[i] = self.gags.context(who, other, include_once=point.get('live_gags', True), used_events=used_events)
            used_events.extend(infos[i]['gag_events'])
        prompt = '\n'.join(self.prompt(story, point, v, who, lines, f'第 {i + 1} 回合：{task}', infos[i])
                           for i, (who, task) in enumerate(plan) if i >= offset)
        prompt += '\n以 <turn speaker="人物識別">區塊</turn> 依序補齊以下回合：' + json.dumps(plan[offset:], ensure_ascii=False)
        quip = point['kind'] == 'quip'
        due = self.own_due(story, point, v, v['guest'], lines)
        prompt += ('\n第一回合一到兩個區塊，之後每回合一個區塊。寫明可以讓過的回合，沒什麼好說時就不要寫，對話到前一回合為止。'
                   '客人只知道她聽過的內容。' if quip else '\n心得每回合以兩個區塊為主。客人只知道她聽過的內容；主人最後總結。')
        for attempt in range(2):
            try:
                raw = self.complete(self.host, system, prompt, cancel)
                if '<choices' in raw:
                    raise ValueError('合寫不能有選項')
                chunks = re.findall(r'<turn speaker="([a-z0-9]+)">\s*(.*?)\s*</turn>', raw, re.S)
                if quip:
                    # A turn answered with a pass, or left out, ends the chat there.
                    cut = next((i for i, (_, text) in enumerate(chunks) if PASS_RE.search(text)), len(chunks))
                    chunks = chunks[:cut]
                fewest = (0 if offset else 1) if quip else len(plan) - offset
                if not fewest <= len(chunks) <= len(plan) - offset:
                    raise ValueError('合寫回合數不符')
                result = []
                for i, (who, text) in enumerate(chunks, offset):
                    if who != plan[i][0]:
                        raise ValueError('合寫說話者不符')
                    block = validate_reply(text)
                    said = due and who == v['guest'] and not any(l.get('own_said') for l in result)
                    result.extend({**line, **({'own_said': True} if said else {})}
                                  for line in self.tag_turn(block, who, i, infos[i]))
                return result
            except Cancelled:
                raise
            except Exception:
                if attempt:
                    raise

    def prepare_wrap(self, story, point, v, cancel, record):
        with self.lock:
            if cancel.is_set():
                raise Cancelled()
            if 'wrap' in self.records:
                return
        try:
            lines = self.write_turn(story, {**point, 'live_gags': False}, v, self.host, record['lines'],
                                    '心得備用收尾：依這次已經聊過的內容，寫一個區塊自然結束。不是正式心得回合。',
                                    cancel, single=True, temporary=True)
        except Cancelled:
            raise
        except Exception:
            line = self.template(self.host, 'wrap', v['guest'])
            line.update(turn=0, turn_end=True)
            lines = [line]
        with self.lock:
            if cancel.is_set():
                raise Cancelled()
            self.records['wrap'] = dict(kind='wrap', status='ready', lines=lines, turns=1)
            for line in lines:
                self.ephemeral[(line['speaker'], line['key'])] = line
            self.queue(story.id, lines)

    def generate(self, story, point, v, cancel, record, offset=0):
        ident, guest = point['id'], v['guest']
        point = {**point, 'late': record.get('late', False)}
        quip = point['kind'] == 'quip'
        plan = turns(point['kind'], self.host, guest, point['late'], record.get('by'), record.get('why', ''))
        generation_lock = self.generation_locks.get(guest, threading.Lock())
        acquired = False
        try:
            while not cancel.is_set():
                if generation_lock.acquire(timeout=.1):
                    acquired = True
                    break
            with self.lock:
                if cancel.is_set():
                    return
                record['status'] = 'writing'
            if point['kind'] == 'ending':
                self.prepare_wrap(story, point, v, cancel, record)
            for i, (who, task) in enumerate(plan):
                if i < offset:
                    continue
                if cancel.is_set():
                    raise Cancelled()
                # After the opening remark of a chat along the way, every turn may be let pass.
                optional = quip and i > 0
                done = False
                if record['mode'] == 'host':
                    batch = self.co_write(story, point, v, record['lines'], plan, i, cancel)
                    done = True
                else:
                    batch = None
                    try:
                        batch = self.write_turn(story, point, v, who, record['lines'],
                            f'第 {i + 1} 回合：{task}。' if quip else f'第 {i + 1} 回合／{len(plan)}：{task}。本回合兩個區塊。',
                            cancel, i, single=optional, may_pass=optional)
                    except Cancelled:
                        raise
                    except Exception:
                        if optional:
                            # What was already said stands; an answer that cannot be written is one not given.
                            batch = []
                        elif who == self.host:
                            raise
                    if batch is None:
                        batch = self.co_write(story, point, v, record['lines'], plan, i, cancel)
                        record['mode'] = 'host'
                        done = True
                with self.lock:
                    if cancel.is_set():
                        raise Cancelled()
                    record['lines'].extend(batch)
                    record['turns'] = max((l['turn'] for l in record['lines']), default=-1) + 1
                    self.queue(story.id, batch)
                    if done or not batch or i == len(plan) - 1:
                        record['status'] = 'ready'
                        if point['kind'] == 'ending':
                            self.records.pop('wrap', None)
                    self.persist(story, guest, ident, record)
                if record['status'] == 'ready':
                    break
        except Exception as exc:
            with self.lock:
                if not cancel.is_set():
                    record['status'] = 'failed'
                    if isinstance(exc, Cancelled):
                        log.warning('timed out writing %s/%s with %s', story.id, ident, guest)
                    else:
                        log.exception('abandoned %s/%s with %s', story.id, ident, guest)
        finally:
            if acquired:
                generation_lock.release()

    def delete_book(self, story_id):
        with self.lock:
            if self.visit and self.visit['story_id'] == story_id:
                self.stop()
                self.records, self.plans = {}, {}
            for speaker in self.character_ids:
                ctx = self.lookup(speaker)
                folder = Path(ctx.cfg['output_dir']) / 'together' / self.host / story_id
                ctx.engine.drop(folder)
                shutil.rmtree(folder, ignore_errors=True)

    def routes(self, app):
        @app.post('/api/together/visit')
        def visit(body: dict = Body(...)):
            return self.start(body)

        @app.delete('/api/together/visit')
        def leave(body: dict | None = Body(None)):
            now = (body or {}).get('now', False)
            if type(now) is not bool:
                raise HTTPException(400, '離場設定無效。')
            return self.leave(now)

        @app.get('/api/together/{story_id}/segments')
        def segments(story_id: str, guest: str):
            return self.status(story_id, guest)

        @app.post('/api/together/{story_id}/position')
        def position(story_id: str, body: dict = Body(...)):
            return self.position(story_id, body)

        @app.post('/api/together/{story_id}/played')
        def played(story_id: str, body: dict = Body(...)):
            return self.acknowledge(story_id, body)

        @app.get('/api/together/{story_id}/audio/{speaker}/{key}')
        async def audio(story_id: str, speaker: str, key: str):
            import asyncio
            story = self.scope(story_id)
            saved = lambda who: self.read(story, who)['segments'].values() if story else []
            with self.lock:
                guest = self.visit['guest'] if self.visit else None
                line = self.ephemeral.get((speaker, key))
                if line and speaker != self.host:
                    guest = speaker
                # Previously played cached lines remain replayable after the guest has left.
                if speaker != self.host and speaker != guest and not line:
                    guest = next((g for g in self.character_ids if g != self.host and
                                  any(l.get('speaker') == speaker and l.get('key') == key
                                      for rec in saved(g) for l in rec.get('lines', []))), guest)
                if speaker not in (self.host, guest) or not VOICE_KEY.fullmatch(key):
                    raise HTTPException(400, '說話者或語音識別無效。')
                records = [*self.records.values(), *saved(guest)] if guest else []
                if not line:
                    line = next((l for rec in records for l in rec.get('lines', [])
                                 if l['speaker'] == speaker and l['key'] == key), None)
                if not line:
                    raise HTTPException(404, '找不到這句對話。')
                path = self.audio_path(story and story.id, line)
                job = self.lookup(speaker).engine.request(path, line['ja'], line['emotion'], NOW)
            if job is not None:
                await asyncio.to_thread(job.done.wait, 300)
                if job.error:
                    raise HTTPException(503, job.error)
            if not path.is_file():
                raise HTTPException(504, '語音合成逾時。')
            return FileResponse(path, media_type=VOICE_MEDIA_TYPE, headers={'Cache-Control': 'no-cache'})

        @app.get('/api/together-wrap')
        def wrap():
            record = self.records.get('wrap')
            if not record:
                raise HTTPException(404, '沒有備用收尾。')
            return record['lines'][0]
