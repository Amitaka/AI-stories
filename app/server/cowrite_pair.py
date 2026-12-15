"""一起寫故事 with a guest in the room: 聽她們各說各的 and 兩人各寫一版.

Each turn is one character's own: her persona and her relations.md section about the other."""
from __future__ import annotations

import json
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from cowrite_store import WorkError
from persona import card, pair_system
from provider_runner import Cancelled, speak_once
from talk_memory import about_user
from cowrite_text import (Busy, CONCEDE_TAG, DEBATE_CARDS, HEARD_KEY, IDEA, LOOKUP_GRACE, MODE, RECALL, REVISE_BUDGET,
                          GAME_KEY, SCENARIO_KEY, TALK_DEADLINE, TASKS, WRITE_DEADLINE, core_of, log, parse_draft, parse_notes,
                          parse_revision, parse_speech)


class Pair:
    """Mixed into Cowrite (cowrite.py), which keeps what these methods use of `self`."""

    def overheard(self, work_id: str, scene_id: str, guest: str) -> list[dict]:
        """What he and this host said over a scene while `guest` sat at the desk, as the guest's
        prompt carries it. Not the rows the two of them wrote together: those she keeps herself."""
        rows = [r for r in self.talk(work_id).get(scene_id, [])
                if r.get('heard') == guest and not any(l.get('speaker') for l in r.get('lines', []))]
        return [{'使用者': r.get('user', ''), self.name(self.who): ''.join(l.get('zh', '') for l in r.get('lines', [])),
                 '針對的段落': r.get('ids') or '整個場景'} for r in rows[-RECALL:]]


    def guest(self) -> str:
        """The guest sitting in the room, who can be asked alongside the host."""
        visit = self.visit()
        guest = (visit or {}).get('guest')
        if not self.cast or not guest or guest == self.who or visit.get('status', 'listening') != 'listening':
            raise WorkError('要有客人坐在房間裡，才能同時問她們兩個。先邀請一位過來，等她坐下。')
        return guest


    def seat(self, other: str, host: str) -> str:
        """Who is host and who is guest at the desk, said outright (as the rooms where two meet do)."""
        mine, room = card(self.cast(host).cfg if host != self.who else self.cfg, host)
        if self.who == host:
            return (f'你是主人。這裡是你自己的「{room}」，你正陪使用者在創作桌想他的作品。{self.name(other)} 是使用者請來的客人，'
                    '也坐在桌邊；這一則他把同一件事拿來問你們兩個。稿子是使用者的。')
        return (f'你是客人。使用者邀請你到 {mine} 的「{room}」；他正在創作桌想他的作品，這一則把同一件事拿來問你和 {mine}。'
                '這裡是她的房間，不是你的；稿子是使用者的，不是你們誰的。')


    def pair_turn(self, work_id: str, other: str, host: str, data: dict, texts: list[str], most: int, deadline: float,
                  halted: threading.Event) -> tuple[list[dict], str] | None:
        """One spoken reply of this character's with the other in the room: her own persona and
        her relations.md section about the other. (blocks, the whole reply), or None when it
        could not be written."""
        system = (pair_system(self.cfg, MODE, self.who, other, self.seat(other, host))
                  + about_user(self.cfg.get('stories_dir')) + self.reading_memory())
        problem, looked, tries = '', False, 0
        while tries < 2 and time.monotonic() < deadline and not halted.is_set():
            tries += 1
            try:
                if problem:
                    data['上一次的輸出不合格'] = f'{problem}。照這個任務的格式重寫。'
                reply = speak_once(self.providers, self.claude, self.who, 'talk', system, json.dumps(data, ensure_ascii=False),
                                   deadline - time.monotonic(), owner=self, cancel=halted)
                if not looked and self.lookup(data, work_id, texts, reply):
                    looked, tries, deadline = True, tries - 1, deadline + LOOKUP_GRACE
                    continue
                return parse_speech(reply, '你說的話', most=most), reply
            except Cancelled:
                halted.set()
            except Exception as exc:
                problem = str(exc)
                log.info('%s side of the two-way talk rejected: %s', self.who, problem)
        return None


    def debate(self, work_id: str, text: str) -> dict:
        """兩人各說各的: he puts one question about the work to the host and to the guest in the
        room. Each first takes a side without seeing the other's answer, then answers what the
        other said. Nothing is settled between them: he picks, and only then is a card written."""
        guest = self.guest()
        other = self.cast(guest).cowrite
        if not self.lock.acquire(timeout=3):
            raise Busy()
        if not other.lock.acquire(timeout=3):
            self.lock.release()
            raise Busy()
        halted = self.halted = threading.Event()
        self.partner = other
        try:
            work = self.works.get(work_id)
            pair = (self, other)
            mate = {self: guest, other: self.who}
            sheets = {}
            for who in pair:
                talk = who.talk(work_id).get(IDEA, [])
                texts = who.spoken_of(talk, text)
                data, given = who.idea_data(work, talk, texts)
                data['議題（使用者同時問你們兩個）'] = text
                sheets[who] = (data, texts, given)

            def both(task: str, extra) -> dict:
                deadline = time.monotonic() + TALK_DEADLINE
                with ThreadPoolExecutor(max_workers=2) as pool:
                    jobs = {who: pool.submit(who.pair_turn, work_id, mate[who], self.who,
                                             {**sheets[who][0], **extra(who), '本回合任務': TASKS[task]},
                                             sheets[who][1], 2, deadline, halted) for who in pair}
                    return {who: job.result() for who, job in jobs.items()}

            stands = both('stand', lambda who: {})
            if halted.is_set():
                raise Cancelled()
            missing = [who.cfg['character_name'] for who in pair if not stands[who]]
            if missing:
                return {'lines': [], 'live': False, 'problem': f'{"、".join(missing)}沒有在時間內說好'}
            zh = lambda who: ''.join(l['zh'] for l in stands[who][0])
            rebuts = both('rebut', lambda who: {'你剛才說的': zh(who), f'對方（{who.name(mate[who])}）說的': zh(self if who is other else other)})
            if halted.is_set():
                raise Cancelled()
            lines, sides = [], []
            for stage in (stands, rebuts):
                for who in pair:
                    if stage[who]:
                        lines += [{**l, 'speaker': who.who} for l in who.spoken(work_id, stage[who][0])]
            for who in pair:
                # What her way would write down is worked out against the shared bible, and waits
                # with the host: the card is taken at his desk.
                # Where she ends up is what counts: the entries her way touches once she has heard
                # the other. Her first card stands in when the second round left none.
                cards = []
                for reply, most in ((rebuts[who][1] if rebuts[who] else '', DEBATE_CARDS), (stands[who][1], 1)):
                    try:
                        cards = (self.rewrites(work_id, reply, sheets[who][2], most) + parse_notes(reply, most, core_of(work)))[:most]
                    except ValueError:
                        cards = parse_notes(reply, most, core_of(work))
                    if cards:
                        break
                gave_in = bool(rebuts[who] and CONCEDE_TAG.search(rebuts[who][1]))
                for note in cards:
                    self.pending[note['id']] = {**note, 'work': work_id}
                sides.append({'speaker': who.who, 'name': who.cfg['character_name'], 'stand': zh(who),
                              'rebut': ''.join(l['zh'] for l in rebuts[who][0]) if rebuts[who] else '',
                              'conceded': gave_in, 'notes': cards})
            row = {'at': time.strftime('%Y-%m-%d %H:%M'), 'kind': 'debate', 'user': text, 'ids': [],
                   'lines': [{k: l[k] for k in ('emotion', 'ja', 'zh', 'speaker')} for l in lines]}
            for who in pair:
                who.keep_talk(work_id, IDEA, row)
            # He may leave it undecided: the question and both views, for the open questions.
            later = {'id': uuid.uuid4().hex[:10], 'file': 'open', 'title': text[:20],
                     'body': f'{text}\n' + '\n'.join(f'{s["name"]}：{s["stand"]}' for s in sides)}
            self.pending[later['id']] = {**later, 'work': work_id}
            return {'lines': lines, 'live': True, 'sides': sides, 'open': later}
        finally:
            self.partner = None
            other.lock.release()
            self.lock.release()


    def pair_write(self, work_id: str, other: str, host: str, task: str, data: dict, texts: list[str], deadline: float,
                   halted: threading.Event) -> tuple[list[dict], list[str]] | None:
        """This character's own draft or revision with the other in the room, from her writing
        interface: her own persona and her relations.md section about the other. (what she says
        of it, its paragraphs), or None when it could not be written."""
        system = (pair_system(self.cfg, MODE, self.who, other, self.seat(other, host))
                  + about_user(self.cfg.get('stories_dir')) + self.reading_memory())
        problem, looked, tries = '', False, 0
        while tries < 2 and time.monotonic() < deadline and not halted.is_set():
            tries += 1
            try:
                if problem:
                    data['上一次的輸出不合格'] = f'{problem}。照這個任務的格式重寫。'
                reply = speak_once(self.providers, self.claude, self.who, 'story', system, json.dumps(data, ensure_ascii=False),
                                   deadline - time.monotonic(), owner=self, cancel=halted, voiced=False)
                if task == 'revise' and not looked and self.lookup(data, work_id, texts, reply):
                    looked, tries, deadline = True, tries - 1, deadline + LOOKUP_GRACE
                    continue
                return (parse_speech(reply, '你說的話', most=2),
                        (parse_revision if task == 'revise' else parse_draft)(reply, listed=SCENARIO_KEY in data or GAME_KEY in data))
            except Cancelled:
                halted.set()
            except Exception as exc:
                problem = str(exc)
                log.info('%s version of the two rejected: %s', self.who, problem)
        return None


    def versions(self, work_id: str, scene_id: str, task: str, ids: list[str], direction: str = '',
                 previous: dict | None = None) -> dict:
        """兩人各寫一版: the host and the guest in the room each write the same draft or the same
        revision, at the same time and without seeing the other's. Both are proposals: he reads
        them side by side, and the manuscript changes only with the one he takes."""
        guest = self.guest()
        other = self.cast(guest).cowrite
        if not self.lock.acquire(timeout=3):
            raise Busy()
        if not other.lock.acquire(timeout=3):
            self.lock.release()
            raise Busy()
        halted = self.halted = threading.Event()
        self.partner = other
        try:
            work, scene = self.works.get(work_id), self.works.scene(work_id, scene_id)
            known = {p['id'] for p in scene['paragraphs']}
            ids = [i for i in ids if i in known] if task == 'revise' else []
            if task == 'revise':
                if not ids:
                    raise WorkError('先選要改的段落。')
                if sum(len(p['zh']) for p in scene['paragraphs'] if p['id'] in ids) > REVISE_BUDGET:
                    raise WorkError(f'一次最多改 {REVISE_BUDGET} 字，請少選幾段。')
            pair = (self, other)
            mate = {self: guest, other: self.who}
            sheets = {}
            for who in pair:
                mine = (previous or {}).get(who.who)
                if task == 'revise':
                    data, texts, _ = who.context(work, scene, ids, direction)
                    if direction:
                        data['修改方向'] = direction
                    if mine:
                        data['上一版'] = mine
                    data['本回合任務'] = TASKS['revise']
                else:
                    data, texts = who.draft_data(work, scene, direction, mine), []
                data['本回合任務'] += TASKS['apart']
                # What he and the host settled here while the guest sat by: without it the two
                # versions differ by who was told, not by how each of them writes.
                if who is other and (heard := self.overheard(work_id, scene_id, guest)):
                    data[HEARD_KEY] = heard
                sheets[who] = (data, texts)
            deadline = time.monotonic() + WRITE_DEADLINE
            with ThreadPoolExecutor(max_workers=2) as pool:
                jobs = {who: pool.submit(who.pair_write, work_id, mate[who], self.who, task, *sheets[who], deadline, halted)
                        for who in pair}
                wrote = {who: job.result() for who, job in jobs.items()}
            if halted.is_set():
                raise Cancelled()
            done = [who for who in pair if wrote[who] and wrote[who][1]]
            if not done:
                return {'lines': [], 'live': False, 'problem': '兩個人都沒有在時間內寫好'}
            lines, out = [], []
            for who in done:
                said = [{**l, 'speaker': who.who} for l in who.spoken(work_id, wrote[who][0])]
                lines += said
                out.append({'speaker': who.who, 'name': who.cfg['character_name'], 'texts': wrote[who][1],
                            'said': ''.join(l['zh'] for l in said)})
            row = {'at': time.strftime('%Y-%m-%d %H:%M'), 'kind': task, 'ids': ids,
                   'user': direction or ('（請兩人各改一版）' if task == 'revise' else
                                         '（請兩人各接著寫一段）' if scene['paragraphs'] else '（請兩人各起草一版）'),
                   'lines': [{k: l[k] for k in ('emotion', 'ja', 'zh', 'speaker')} for l in lines]}
            for who in pair:
                who.keep_talk(work_id, scene_id, row)
            return {'lines': lines, 'live': True, 'notes': [], 'versions': out, 'ids': ids, 'draft': task == 'draft',
                    'missing': [who.cfg['character_name'] for who in pair if who not in done]}
        finally:
            self.partner = None
            other.lock.release()
            self.lock.release()
