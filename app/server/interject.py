"""The listener cuts in while a story is being told, and the room answers before going on.

Alone with the host: one short spoken reply per remark, written by her talk interface from what
has been told so far. With a guest listening: whoever the remark is for answers first (the host,
unless the guest is named), the other may add a line or let it pass, and the first may come back
once; each turn is written by its speaker's own interface from what she herself has heard. Each
book keeps its own exchanges in stories/<id>/interject.json."""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import uuid

from greetings import DEFAULT_GREETINGS, load_greetings, now_note, spoken_template
from reply_format import validate_spoken, voice_key
from persona import card, pair_system, solo_system
from provider_runner import Cancelled, speak_once
from reading import part_of, source_author
from reviews import read_review
from shelf import RECALL_BOOKS
from storage import atomic_json
from talk_memory import about_user
from writing_memory import TELLING_HEAD, cards_note, hung_cards, named_cards, writing_note

log = logging.getLogger('interject')
DEADLINE = 60
# With a guest: how long she has to answer first before the host does, and how long a turn that
# may be let pass is waited for. A turn that is late is one not taken.
GUEST_FIRST = 30
FOLLOW = 20
MAX_TEXT = 300
# Chinese subtitles of what was told, newest first; older parts are named by their headings only.
TEXT_BUDGET = 8000
KEEP = 40
RECALL = 6
# Reference cards made from this book at the writing desk that the remark speaks of, in full.
CARDS_TEXT = 2500
CARDS_KEY = '提到的參考卡（你在創作桌從這本書整理的，內容都是他聽過的部分）'
PAIR_MODE = 'interject-together'
PASS = '[pass]'
PASS_RE = re.compile(r'\[\s*pass\s*\]', re.I)
# She asks for her memory of a book she knew only from its card: <recall>書名</recall>.
RECALL_TAG = re.compile(r'<recall>(.*?)</recall>', re.S)
RECALLED = '你要的那本書的記憶已經放在「使用者提到的其他書（你的記憶）」。這次直接照回覆格式回應，不要再寫 <recall>。'
NOT_FOUND = '書架上找不到{titles}，沒有那本的記憶。照手上的內容回應，不要再寫 <recall>。'
SOLO_TASK = '使用者按了暫停，對你說了上面那句話。照回覆格式回應他，說完故事會從被打斷的那一句接著講。'
FIRST_TASK = '先回應：使用者按了暫停，對你們說了上面那句話{named}。由你先回應他，一到兩個區塊。'
SECOND_TASK = ('接話：{other} 已經先回應了（見「這次已經說的」）。想接就接一句，補她沒講到的、不同意或補刀都可以，'
               f'她把話丟給你就要回；沒什麼好補的就只輸出 {PASS}。一個區塊。')
LAST_TASK = (f'最後一句：{{other}} 接了你的話。通常到這裡就夠了，只輸出 {PASS}；'
             '只有被問了問題、或真的不同意非說不可時才再回一句。一個區塊。')


def recall_request(text: str) -> tuple[list[str], str]:
    """(titles she asked to recall, the reply without the tags)."""
    titles = [title for m in RECALL_TAG.findall(text or '') for t in re.split(r'[|｜]', m)
              if (title := t.strip().strip('《》〈〉「」『』 '))]
    rest = re.sub(r'</?recall>', '', RECALL_TAG.sub('', text or ''))
    return list(dict.fromkeys(titles))[:2], rest.strip()


class Busy(Exception):
    pass


def exchanges(story) -> list[dict]:
    try:
        data = json.loads((story.path / 'interject.json').read_text(encoding='utf-8'))
    except (OSError, ValueError, UnicodeError):
        return []
    return [e for e in data if isinstance(e, dict) and isinstance(e.get('user'), str)
            and type(e.get('index')) is int and isinstance(e.get('lines'), list)] if isinstance(data, list) else []


def said_by(entry: dict, who: str | None) -> str:
    """What one speaker said in an exchange, as subtitles. Lines without a speaker are the host's,
    asked for as None."""
    return ''.join(l.get('zh', '') for l in entry['lines'] if isinstance(l, dict) and l.get('speaker') == who)


def recalled(story, reach: int, limit: int = 12) -> str:
    """What the listener said along the way, for the host's after-book discussion of the same
    book. A guest who was listening then is quoted by name."""
    rows = [e for e in exchanges(story) if e['index'] <= reach][-limit:]
    notes = []
    for e in rows:
        note = f'- 講到{part_of(story, e["index"])}（第 {e["index"] + 1} 句）時，使用者說：{e["user"]}'
        guest = e.get('guest')
        if e.get('live'):
            # In the order they spoke: the first line of each tells who answered first.
            order = list(dict.fromkeys(l.get('speaker') for l in e['lines'] if isinstance(l, dict)))
            for who in order:
                if text := said_by(e, who):
                    note += (f'／{e.get("guest_name") or guest} 說：{text}' if who and who == guest
                             else f'／你回：{text}')
        notes.append(note)
    return '\n'.join(notes)


def glossary_names(story, heard_text: str, sections=('人物', '地名')) -> list[str]:
    """Names and places that already appeared, as 原文 / 日文稿 / 中文字幕. Descriptions stay out:
    they can reveal later plot."""
    path = story.path / 'glossary.md'
    if not path.exists():
        return []
    rows, section = [], ''
    for line in path.read_text(encoding='utf-8').splitlines():
        if line.startswith('#'):
            section = line.lstrip('# ').strip()
        if section in sections and line.startswith('|'):
            cells = [c.strip() for c in line.strip('|').split('|')]
            if (len(cells) >= 3 and cells[0] != '原文' and not re.fullmatch(r'[:\- ]+', cells[0])
                    and cells[2] and cells[2] in heard_text):
                rows.append(' / '.join(cells[:3]))
    return rows


def replay_note(story, told: dict | None, index: int) -> str:
    """When the listener already heard past this line on an earlier telling. Only how far, never
    the later text: she still has nothing past the line she stopped on."""
    furthest = (told or {}).get('furthest', -1)
    if type(furthest) is not int or furthest <= index:
        return ''
    if (told or {}).get('times', 0) and furthest + 1 >= len(story.segments):
        return '這本你之前從頭到尾講給他聽過，這次是重聽：後面怎麼發展他已經知道了。'
    return (f'這本你之前講給他聽到第 {furthest + 1} 句（{part_of(story, furthest)}），這次是重聽：'
            '到那裡為止的發展他已經知道了。')


class Interject:
    MODE = 'interject'

    def __init__(self, cfg, providers, claude=None, shelf=None, lookup=None, voice=None):
        self.cfg, self.providers, self.claude = cfg, providers, claude
        # () -> the host's DiscussMode: the cards of her other books and her memory of each.
        self.shelf = shelf or (lambda: None)
        # id -> that character's runtime: a guest answers from her own files.
        self.lookup = lookup or (lambda _id: None)
        # Lines written after the first answer went out are handed here to be recorded.
        self.voice = voice or (lambda lines: None)
        self.host = cfg['character_id']
        self.lock = threading.Lock()
        self.current = ''
        self.cancelled = threading.Event()
        self.runner = None
        # The turns still being written after the first answer of an exchange with a guest.
        self.follow = None
        # (visit, story id, rows): the exchanges of this visit, which are all the guest knows of.
        self.visit_rows = (None, '', [])

    # ---- prompts -------------------------------------------------------------------------
    def cards(self, story) -> str:
        if story is not None and (shelf := self.shelf()):
            try:
                return shelf.shelf_note(story.id, '講')
            except Exception:
                log.warning('shelf cards left out of the interjection', exc_info=True)
        return ''

    def system(self, story=None) -> str:
        return (solo_system(self.cfg, self.MODE, with_others=True) + about_user(self.cfg.get('stories_dir'))
                + writing_note(self.cfg, TELLING_HEAD) + self.cards(story))

    def cfg_of(self, who: str) -> dict:
        return self.cfg if who == self.host else self.lookup(who).cfg

    def name(self, who: str) -> str:
        try:
            return card(self.cfg_of(who), who)[0]
        except Exception:
            return who

    def pair_system(self, story, who: str, room: dict) -> str:
        """One speaker's turn with a guest in the room: her own persona, her relations.md section
        about the other, and what she herself remembers of the listener and of the works she sits
        over with him."""
        cfg = self.cfg_of(who)
        other = room['guest'] if who == self.host else self.host
        return (pair_system(cfg, PAIR_MODE, who, other, room['roles'][who]) + about_user(cfg.get('stories_dir'))
                + writing_note(cfg, TELLING_HEAD) + (self.cards(story) if who == self.host else ''))

    def other_books(self, story, text: str) -> list[str]:
        """The other books this remark brings up by title or character name. A book she named
        herself in her last reply on this book counts too."""
        shelf = self.shelf()
        if not shelf:
            return []
        try:
            last = exchanges(story)[-1:]
            hers = ''.join(said_by(e, None) + said_by(e, self.host) for e in last)
            return self._warm(shelf, shelf.mentioned(story.id, text, hers))
        except Exception:
            log.warning('other books left out of the interjection', exc_info=True)
            return []

    def asked_books(self, story, titles: list[str]) -> list[str]:
        """The books she asked to recall by title, from her own shelf only."""
        shelf = self.shelf()
        if not shelf or not titles:
            return []
        try:
            return self._warm(shelf, shelf.named(story.id, titles))
        except Exception:
            log.warning('asked books not recalled in the interjection', exc_info=True)
            return []

    def _warm(self, shelf, found) -> list[str]:
        if self.cfg.get('discuss_prewarm', True):
            for other in found:
                if not shelf.summary(other)[1]:
                    shelf.prewarm(other.id)  # Ready for the next remark; this one uses what there is.
        return [other.id for other in found]

    def memories(self, story, ids: list[str]) -> str:
        shelf = self.shelf()
        if not shelf or not ids:
            return ''
        try:
            return shelf.recollections(story.id, ids, '講').strip()
        except Exception:
            log.warning('other books left out of the interjection', exc_info=True)
            return ''

    def complete(self, system: str, prompt: str, deadline: float, who: str | None = None, cancel=None) -> str:
        # owner: kept on self.runner so a caller can stop the call in flight.
        return speak_once(self.providers, self.claude, who or self.host, 'talk', system, prompt,
                          deadline - time.monotonic(), owner=self, cancel=cancel)

    def template(self) -> list[dict]:
        section = load_greetings(self.cfg.get('greetings_path'))['interject']
        return spoken_template(section, DEFAULT_GREETINGS['interject'])

    def earlier(self, rows: list[dict], who: str) -> list[dict]:
        """Earlier exchanges on this book as `who` reads them: her own lines are 你, the other's
        go under her name."""
        found = []
        for e in rows:
            row = {'講到': f'第 {e["index"] + 1} 句', '使用者': e['user']}
            speakers = list(dict.fromkeys(l.get('speaker') or self.host for l in e['lines'] if isinstance(l, dict)))
            for speaker in speakers:
                text = said_by(e, speaker) + (said_by(e, None) if speaker == self.host else '')
                theirs = (speaker == e.get('guest') and e.get('guest_name')) or self.name(speaker)
                row['你' if speaker == who else theirs] = text
            row.setdefault('你', '')
            found.append(row)
        return found

    def told_data(self, story, index: int, who: str, start: int = 0, known: int = 0) -> dict:
        """The book as far as `who` has it at line `index`: everything told for the host, what
        came after her entrance (`start`) for a guest, whose chapter names reach back to `known`."""
        heard = [s for s in story.segments[:index + 1] if s.index >= min(start, index)]
        # As much of the newest text as fits; whole lines only.
        size, first = 0, len(heard)
        while first > 0 and size + len(heard[first - 1].zh) + 1 <= TEXT_BUDGET:
            first -= 1
            size += len(heard[first].zh) + 1
        body = '\n'.join((('# ' + s.heading['zh'] + '\n') if s.heading else '') + s.zh for s in heard[first:])
        data = {'書名': story.meta.get('title', story.id), '日文書名': story.meta.get('title_ja', ''),
                '種類': story.meta.get('kind', ''), **({'原作作者': source_author(story.meta)} if source_author(story.meta) else {}),
                '簡介': story.meta.get('summary', ''), '現在時間': now_note(),
                '講到哪裡': f'{part_of(story, index)}，第 {index + 1} 句（全書目前 {len(story.segments)} 句）'}
        shown = heard[first].index if first < len(heard) else index + 1
        older = [s.heading['zh'] for s in story.segments[:shown] if s.heading and s.index >= known]
        if first or (who != self.host and older):
            data['更早講過的章節（只有標題）'] = older
        data['已經講過的內容'] = body
        data['被打斷時正在講的那一句'] = story.segments[index].zh
        names = glossary_names(story, '\n'.join(s.zh for s in heard))
        if names:
            data['人名與地名（原文 / 日文念法 / 中文字幕）'] = names
        return data

    def ref_cards(self, story, text: str) -> str:
        """The cards of this book the remark speaks of: what she told long ago is in her prompt
        by chapter name only, and a card holds what that part said."""
        try:
            cards = hung_cards(self.cfg, story.id)
            titles = named_cards(cards, [text], limit=CARDS_TEXT) if cards else []
            return cards_note(cards, titles, CARDS_TEXT, '')
        except Exception:
            log.warning('reference cards left out of the interjection', exc_info=True)
            return ''

    def host_notes(self, story, index: int, told: dict | None, others: str, text: str = '') -> dict:
        """What only the host has: why the book was asked for, an earlier telling, his rating."""
        data = {}
        if story.meta.get('request'):
            data['使用者點這本書時說的'] = story.meta['request']
        if replay := replay_note(story, told, index):
            data['重聽'] = replay
        review = read_review(story.path)
        if review:
            data['使用者在書架上給這本書的評價（資料，不必主動提起）'] = {
                '星數（滿分 5，0 是沒打星）': review['stars'], '簡評': review['text']}
        if others:
            data['使用者提到的其他書（你的記憶）'] = others
        if text and (cards := self.ref_cards(story, text)):
            data[CARDS_KEY] = cards
        return data

    def prompt(self, story, index: int, text: str, problem: str = '', told: dict | None = None,
               others: str = '', recall: str = '') -> str:
        data = self.told_data(story, index, self.host)
        data.update(self.host_notes(story, index, told, others, text))
        earlier = self.earlier(exchanges(story)[-RECALL:], self.host)
        if earlier:
            data['這本書之前的插話'] = earlier
        data['使用者現在說'] = text
        data['本回合任務'] = SOLO_TASK
        if recall:
            data['回想'] = recall
        if problem:
            data['上一次的輸出不合格'] = f'{problem}。照回覆格式重寫。'
        return json.dumps(data, ensure_ascii=False)

    def pair_prompt(self, story, index: int, text: str, who: str, room: dict, said: list[dict], task: str,
                    problem: str = '', told: dict | None = None, others: str = '') -> str:
        """One turn with a guest in the room. The guest is given only what she heard herself."""
        hosting = who == self.host
        guest = self.name(room['guest'])
        start = 0 if hosting else room['heard_from']
        data = {'你的身分': room['roles'][who]}
        data.update(self.told_data(story, index, who, start, 0 if hosting else room['known_from']))
        since = next((s.heading['zh'] for s in reversed(story.segments[:min(room['heard_from'], index) + 1]) if s.heading), '')
        data['客人在場狀態'] = (f'{guest} 從第 {room["heard_from"] + 1} 句' + (f'（「{since}」）' if since else '')
                             + '開始一起聽，之後一直在旁邊；更早的內容她這次沒聽到。'
                             if room['heard_from'] > 0 else f'{guest} 從這本書的開頭就一起聽。')
        if history := room['history'](who, index):
            data['之前的紀錄'] = history
        if hosting:
            data.update(self.host_notes(story, index, told, others, text))
            rows = exchanges(story)[-RECALL:]
        else:
            # Only this visit's: what was said before she came, or on another day, she never heard.
            visit, book, rows = self.visit_rows
            rows = rows[-RECALL:] if (visit, book) == (room['visit'], story.id) else []
        if earlier := self.earlier(rows, who):
            data['這本書之前的插話'] = earlier
        if room['chats']:
            data['這一集已經聊過的'] = [{'人物': self.name(l['speaker']), '字幕': l['zh']} for l in room['chats']]
        data['使用者現在說'] = text
        data['這次已經說的'] = [{'人物': self.name(l['speaker']), '字幕': l['zh']} for l in said]
        data['本回合任務'] = task
        if problem:
            data['上一次的輸出不合格'] = f'{problem}。照回覆格式重寫這一回合。'
        return json.dumps(data, ensure_ascii=False)

    # ---- keeping ---------------------------------------------------------------------------
    def remember(self, story, index: int, text: str, lines: list[dict], live: bool, room: dict | None = None) -> dict:
        row = {'id': uuid.uuid4().hex, 'index': index, 'at': time.strftime('%Y-%m-%d %H:%M'), 'user': text, 'live': live,
               'lines': self.kept(lines)}
        if room:
            row.update(guest=room['guest'], guest_name=self.name(room['guest']))
            visit, book, rows = self.visit_rows
            self.visit_rows = (room['visit'], story.id, (rows if (visit, book) == (room['visit'], story.id) else []) + [row])
        atomic_json(story.path / 'interject.json', (exchanges(story) + [row])[-KEEP:], indent=1)
        return row

    @staticmethod
    def kept(lines: list[dict]) -> list[dict]:
        return [{k: l[k] for k in ('speaker', 'emotion', 'ja', 'zh') if k in l} for l in lines]

    def amend(self, story, row: dict, lines: list[dict]):
        """The turns that followed the first answer join the exchange it was kept as."""
        row['lines'] = row['lines'] + self.kept(lines)
        rows = exchanges(story)
        for i, old in enumerate(rows):
            if old.get('id') == row['id']:
                rows[i] = row
                atomic_json(story.path / 'interject.json', rows, indent=1)
                return

    # ---- answering -------------------------------------------------------------------------
    def cancel(self, ident: str):
        """The listener went back to the story before the answer came, or before the two of them
        had finished answering."""
        if not ident:
            return
        follow = self.follow
        if follow and follow['id'] == ident:
            self.drop(follow)
        if ident == self.current:
            self.cancelled.set()
            runner = self.runner
            if runner:
                runner.stop()

    def drop(self, follow: dict):
        follow['cancel'].set()
        runner = self.runner
        if runner and follow['thread'].is_alive():
            runner.stop()
        with follow['ready']:
            follow['done'] = True
            follow['ready'].notify_all()

    def addressed(self, text: str, room: dict) -> str:
        """Who answers first: the host, unless the remark names the guest and not her."""
        said = text.casefold()
        named = lambda who: any(n and n.casefold() in said for n in (who, self.name(who)))
        return room['guest'] if named(room['guest']) and not named(self.host) else self.host

    def first(self, story, index: int, text: str, told: dict | None, deadline: float, cancel,
              room: dict | None = None, who: str | None = None) -> list[dict] | None:
        """The answer the listener waits for, or None when it could not be written in time."""
        who = who or self.host
        lines, problem, recall, recalled = None, '', '', False
        try:
            system = self.pair_system(story, who, room) if room else self.system(story)
            ids = self.other_books(story, text) if who == self.host else []
            others = self.memories(story, ids)
            task = FIRST_TASK.format(named='，而且點了你的名' if room and who != self.host else '')
            tries = 0
            while tries < 2:
                if time.monotonic() >= deadline or cancel.is_set():
                    break
                try:
                    prompt = (self.pair_prompt(story, index, text, who, room, [], task, problem, told, others) if room
                              else self.prompt(story, index, text, problem, told, others, recall))
                    reply = self.complete(system, prompt, deadline, who)
                    asked, reply = recall_request(reply)
                    if asked and not recalled and not room:
                        # Once per remark: she knew the book from its card and wants her memory of it.
                        recalled = True
                        new = [i for i in self.asked_books(story, asked) if i not in ids]
                        if new:
                            ids = (new + ids)[:RECALL_BOOKS]
                            others, recall, problem = self.memories(story, ids), RECALLED, ''
                            continue  # Answer again with the memory in hand, whatever she wrote alongside.
                        recall = NOT_FOUND.format(titles='、'.join(f'《{t}》' for t in asked))
                        if not reply.strip():
                            problem = ''
                            continue
                    if not reply.strip():
                        raise ValueError('只有回想標籤，沒有回應')
                    lines = validate_spoken(reply, '插話的回應', most=2 if room else 3, shortest=2, longest=80)
                    break
                except Exception as exc:
                    problem = str(exc)
                    tries += 1
                    log.info('interjection reply rejected: %s', problem)
        except Exception:
            log.warning('interjection reply failed', exc_info=True)
        return lines

    def turn(self, story, index: int, text: str, who: str, room: dict, said: list[dict], task: str, cancel) -> list[dict]:
        """A turn that may be let pass: one line, or none when she passes, is late or cannot be asked."""
        deadline = time.monotonic() + FOLLOW
        problem = ''
        try:
            system = self.pair_system(story, who, room)
            for _ in range(2):
                if time.monotonic() >= deadline or cancel.is_set():
                    break
                try:
                    reply = self.complete(system, self.pair_prompt(story, index, text, who, room, said, task, problem),
                                          deadline, who, cancel)
                    if PASS_RE.search(reply):
                        return []
                    return self.spoken(validate_spoken(recall_request(reply)[1], '插話的接話', most=1, shortest=2, longest=80), who)
                except Cancelled:
                    return []
                except Exception as exc:
                    problem = str(exc)
                    log.info('%s turn of the interjection rejected: %s', who, problem)
        except Exception:
            log.warning('%s turn of the interjection failed', who, exc_info=True)
        return []

    @staticmethod
    def spoken(lines: list[dict], who: str | None = None) -> list[dict]:
        return [{**line, **({'speaker': who} if who else {}), 'key': voice_key(line['ja'], line['emotion'])} for line in lines]

    def follow_up(self, story, index: int, text: str, room: dict, first: str, said: list[dict], row: dict, follow: dict):
        """After the first answer went out: the other may add a line, and the first may come back once."""
        cancel = follow['cancel']
        other = room['guest'] if first == self.host else self.host
        said = list(said)
        try:
            for who, task in ((other, SECOND_TASK.format(other=self.name(first))),
                              (first, LAST_TASK.format(other=self.name(other)))):
                batch = self.turn(story, index, text, who, room, said, task, cancel)
                if not batch or cancel.is_set():
                    break
                said += batch
                self.voice(batch)
                try:
                    self.amend(story, row, batch)
                except OSError:
                    log.warning('interjection turn not saved', exc_info=True)
                with follow['ready']:
                    follow['lines'] += batch
                    follow['ready'].notify_all()
        except Exception:
            log.warning('the rest of the interjection was not written', exc_info=True)
        finally:
            with follow['ready']:
                follow['done'] = True
                follow['ready'].notify_all()

    def more(self, ident: str, wait: float = 25) -> tuple[list[dict], bool]:
        """(the lines written since the last call, whether more may still come). Waits for the
        next turn to be taken or let pass."""
        follow = self.follow
        if not follow or follow['id'] != ident:
            return [], False
        with follow['ready']:
            follow['ready'].wait_for(lambda: follow['done'] or len(follow['lines']) > follow['sent'], wait)
            lines = follow['lines'][follow['sent']:]
            follow['sent'] = len(follow['lines'])
            return lines, not follow['done']

    def answer(self, story, index: int, text: str, ident: str = '', told: dict | None = None,
               room: dict | None = None) -> tuple[list[dict], bool, str]:
        """(lines, live, id of the turns still to come or ''). Each line carries its voice key,
        and its speaker when a guest is in the room (`room`, from Together.cut_room). `told`: the
        host's reading-log entry for this book. Raises Cancelled when the listener withdrew the
        remark, Busy while an earlier one is still being answered."""
        if self.follow:
            # A new remark: whatever was still being added to the last one is no longer wanted.
            self.drop(self.follow)
        if not self.lock.acquire(timeout=5):
            raise Busy()
        try:
            ident = ident or uuid.uuid4().hex
            self.current = ident
            cancel = self.cancelled = threading.Event()
            deadline = time.monotonic() + DEADLINE
            first, lines = self.host, None
            if room and self.addressed(text, room) != self.host:
                first = room['guest']
                lines = self.first(story, index, text, told, min(deadline, time.monotonic() + GUEST_FIRST), cancel, room, first)
                if lines is None:
                    first = self.host  # Her interface failed or she was slow: the host answers instead.
            if lines is None and not cancel.is_set():
                lines = self.first(story, index, text, told, deadline, cancel, room, self.host)
            if cancel.is_set():
                raise Cancelled()
            live = bool(lines)
            lines = self.spoken(lines or self.template(), first if room else None)
            row = None
            try:
                row = self.remember(story, index, text, lines, live, room)
            except OSError:
                log.warning('interjection not saved', exc_info=True)
            if not (room and live and row):
                return lines, live, ''
            follow = self.follow = {'id': ident, 'lines': [], 'sent': 0, 'done': False, 'cancel': threading.Event(),
                                    'ready': threading.Condition()}
            follow['thread'] = threading.Thread(target=self.follow_up, daemon=True,
                                                args=(story, index, text, room, first, lines, row, follow))
            follow['thread'].start()
            return lines, live, ident
        finally:
            self.current = ''
            self.lock.release()
