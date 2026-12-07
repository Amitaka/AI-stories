"""一起寫故事: a scenario and the tables. Who wrote it, sending it to the 跑團 shelves, and reading a
finished game against it."""
from __future__ import annotations

import json
import time
import uuid

from cowrite_store import SCENARIO, WorkError
from greetings import now_note
from provider_runner import Cancelled
from scenario_players import written_for, wrote
from storage import atomic_json
from cowrite_text import (Busy, IDEA, PLAY_TEXT, SCENARIO_LEAST, SPACE, SYNC_CARDS, TABLES, TASKS, WRITE_DEADLINE,
                          log, parse_notes, parse_speech, play_rows)


class Tables:
    """Mixed into Cowrite (cowrite.py), which keeps what these methods use of `self`."""

    # ---- a game played from the scenario, looked back on -------------------------------------
    def _plays(self, work_id: str) -> dict:
        """The games played from the scenario that reached their ending, at any character's table."""
        ident, found = f'cowrite-{work_id}', {}
        for person in sorted(self.home.parent.parent.iterdir()):
            if not (person / 'persona.md').is_file():
                continue
            for table in TABLES:
                folder = person / 'stories' / '_trpg' / table
                for path in (*sorted((folder / 'records').glob('*.json')), folder / 'state.json'):
                    try:
                        game = json.loads(path.read_text(encoding='utf-8'))
                    except (OSError, ValueError):
                        continue
                    if (isinstance(game, dict) and isinstance(game.get('scenario'), dict) and game['scenario'].get('kept') == ident
                            and game.get('outcome') and isinstance(game.get('turns'), list) and isinstance(game.get('id'), str)):
                        found[f'{person.name}/{table}/{game["id"]}'] = {**game, 'host': game.get('host') or person.name}
        return found


    def play_seats(self, game: dict) -> list[dict]:
        seats = [(game.get('sheet'), self.name(game.get('guest')) if game.get('guest') else '', 'guest')]
        if game.get('user_sheet'):
            seats.append((game['user_sheet'], self.name(game['second']) if game.get('second') else '使用者', 'user'))
        fates = game.get('fates') or {}
        return [{'name': sheet.get('name') or '', 'occupation': sheet.get('occupation') or '', 'by': by, 'fate': fates.get(seat) or '',
                 'hp': f'{sheet.get("hp")}/{sheet.get("hp_max")}', 'san': f'{sheet.get("san")}/{sheet.get("san_max")}'}
                for sheet, by, seat in seats if isinstance(sheet, dict)]


    def plays(self, work_id: str) -> list[dict]:
        """The finished games of the scenario, newest first, each with whether it was looked back on."""
        if self.works.get(work_id).get('kind') != SCENARIO:
            raise WorkError('這部作品不是跑團劇本。')
        done, text = self.works.reviews(work_id), self.works.scenario_text(work_id)
        rows = []
        for key, game in self._plays(work_id).items():
            table = key.split('/')[1]
            made = done.get(key)
            rows.append({'key': key, 'table': TABLES[table], 'host': self.name(game['host']), 'created': game.get('created') or '',
                         'outcome': game.get('outcome') or '', 'seats': [{k: s[k] for k in ('name', 'occupation', 'by', 'fate')} for s in self.play_seats(game)],
                         'changed': game['scenario'].get('text') != text,
                         'reviewed': {'by': self.name(made.get('by')), 'at': made.get('at') or ''} if made else None})
        return sorted(rows, key=lambda row: (row['created'], row['key'].rsplit('/', 1)[1]), reverse=True)


    def review_play(self, work_id: str, key: str) -> dict:
        """She reads a finished game against the scenario and says what the game showed of it. Only
        what happened at the table counts, and a game is gone through once: asked again, what was
        said then is shown, with the cards he has not kept yet."""
        if not self.lock.acquire(timeout=3):
            raise Busy()
        try:
            work = self.works.get(work_id)
            if work.get('kind') != SCENARIO:
                raise WorkError('這部作品不是跑團劇本。')
            asked = [e['title'] for e in self.works.entries(work_id, 'open.md')]
            if made := self.works.reviews(work_id).get(key):
                cards = []
                for card in made.get('cards') or []:
                    if card.get('taken') or card['title'] in asked:
                        continue
                    card = {'id': uuid.uuid4().hex[:10], 'file': 'open', **{k: card[k] for k in ('title', 'body', 'part', 'scene') if card.get(k)}}
                    self.pending[card['id']] = {**card, 'work': work_id, 'play': key}
                    cards.append(card)
                return {'lines': made.get('lines') or [], 'live': True, 'notes': cards, 'again': True,
                        'by': self.name(made.get('by')), 'at': made.get('at') or ''}
            game = self._plays(work_id).get(key)
            if not game:
                raise KeyError(key)
            table = TABLES[key.split('/')[1]]
            rows = '\n'.join(play_rows(game, self.name))
            if len(rows) > PLAY_TEXT:
                rows = rows[:PLAY_TEXT // 3] + '\n（中間略）\n' + rows[-PLAY_TEXT * 2 // 3:]
            data = {'現在時間': now_note(), '作品': {'書名': work['title']}}
            self.put_design(data, work, whole=True)
            self.put_scenario(data, work, whole=True)
            data['場景清單'] = [s['title'] for s in work['scenes']][-60:]
            played = {'哪一種桌': table, '主持人': self.name(game['host']), '結局': game.get('outcome') or '',
                      '探索者': [{'名字': s['name'], '職業': s['occupation'], '誰玩的': s['by'], '結束時的 HP': s['hp'], '結束時的 SAN': s['san'],
                               **({'下場': s['fate']} if s['fate'] else {})} for s in self.play_seats(game)]}
            if brief := (game.get('brief') or {}).get('common'):
                played['開團前給玩家的說明（主持人從劇本整理的）'] = brief
            if game.get('memo'):
                played['主持人最後的筆記'] = str(game['memo'])[:2000]
            if game['scenario'].get('text') != self.works.scenario_text(work_id):
                played['注意'] = '這一團跑的是劇本改之前的版本。紀錄裡出的事，如果「劇本目前的內容」已經處理了，就不要提。'
            played['紀錄'] = rows
            data['這一團'] = played
            if asked:
                data['待確認已經有的條目（不要再提一次）'] = asked
            if before := [r for r in self.works.raised(work_id) if r.split('：', 1)[0] not in asked]:
                data['之前檢查提過、他已經處理或決定不管的（不要換個說法再提）'] = before
            if notes := self.notes(work_id):
                data['你的筆記'] = notes
            data['本回合任務'] = TASKS['review_play']
            deadline = time.monotonic() + WRITE_DEADLINE
            lines, cards, problem = None, [], ''
            for _ in range(2):
                if time.monotonic() >= deadline:
                    break
                try:
                    if problem:
                        data['上一次的輸出不合格'] = f'{problem}。照這個任務的格式重寫。'
                    reply = self.ask('story', json.dumps(data, ensure_ascii=False), deadline, voiced=False)
                    lines = parse_speech(reply, '你說的話', most=3)
                    cards = [n for n in parse_notes(reply, SYNC_CARDS) if n['file'] == 'open' and n['title'] not in asked]
                    for card in cards:
                        at = next((s['id'] for s in work['scenes'] if s['title'] == card.get('part')), None)
                        card.pop('part', None) if at is None else card.update(scene=at)
                    break
                except Cancelled:
                    raise
                except Exception as exc:
                    lines, problem = None, str(exc)
                    log.info('%s reply on a game of the scenario rejected: %s', self.who, problem)
            if lines is None:
                return {'lines': [], 'live': False, 'problem': problem or '沒有在時間內寫好'}
            lines = self.spoken(work_id, lines)
            said = [{k: l[k] for k in ('emotion', 'ja', 'zh')} for l in lines]
            at = time.strftime('%Y-%m-%d %H:%M')
            self.keep_talk(work_id, IDEA, {'at': at, 'kind': 'check', 'user': f'（請她檢討{game.get("created", "")[:10]}的{table}）', 'ids': [], 'lines': said})
            for card in cards:
                self.pending[card['id']] = {**card, 'work': work_id, 'play': key}
            if cards:
                self.works.raised(work_id, [f'{c["title"]}：{c["body"]}' for c in cards])
            self.works.reviews(work_id, key, made={'by': self.who, 'at': at, 'lines': said,
                                                   'cards': [{k: c[k] for k in ('title', 'body', 'part', 'scene') if c.get(k)} for c in cards]})
            return {'lines': lines, 'live': True, 'notes': cards}
        finally:
            self.lock.release()


    def wrote(self, work_id: str) -> list[str]:
        """The characters who took part in writing a work: each one who talked it over at the desk
        or wrote a version of its text. They know what it hides, so at a table they may only keep it."""
        return wrote(self.home.parent.parent, work_id)


    def table_view(self, work_id: str) -> dict:
        """Who was at the desk while the scenario was written, for him to say which of them
        count as its writers: all of them, but for those he excused the last time it was put on the shelf."""
        if self.works.get(work_id).get('kind') != SCENARIO:
            raise WorkError('這部作品不是跑團劇本。')
        try:
            record = json.loads((self.home.parent / 'stories' / '_trpg' / 'scenarios' / f'cowrite-{work_id}' / 'scenario.json')
                                .read_text(encoding='utf-8'))
        except (OSError, ValueError):
            record = None
        excused = (record or {}).get('excused') or []
        return {'placed': bool(record),
                'writers': [{'id': who, 'name': self.name(who), 'on': who not in excused} for who in self.wrote(work_id)]}


    def to_table(self, work_id: str, chosen: list[str] | None = None, players=None) -> dict:
        """The scenario goes to the 跑團 shelf of every character (`cowrite-<work>`), to be kept
        like one read from pixiv. Put there again, the text and title are replaced and the plays
        and the review stay. It says who wrote it: those characters may not take a player's seat.
        `chosen`: the ones among those who were at the desk that he says count; all of them when not said."""
        work = self.works.get(work_id)
        if work.get('kind') != SCENARIO:
            raise WorkError('這部作品不是跑團劇本。')
        if players:
            work = self.works.update(work_id, players=players)
        seats = work.get('players')
        if not seats:
            raise WorkError('還沒決定這份劇本給幾位探索者玩。先選好人數再放上跑團桌。')
        text = self.works.scenario_text(work_id)
        if len(SPACE.sub('', text)) < SCENARIO_LEAST:
            raise WorkError(f'劇本還太短（{SCENARIO_LEAST} 字以上才能上桌）。')
        present = self.wrote(work_id)
        authors = [who for who in present if chosen is None or who in chosen]
        excused = [who for who in present if who not in authors]
        names = [self.name(who) for who in authors]
        ident, now = f'cowrite-{work_id}', time.strftime('%Y-%m-%dT%H:%M:%S')
        shelves = []
        for person in sorted(self.home.parent.parent.iterdir()):
            if not (person / 'persona.md').is_file():
                continue
            path = person / 'stories' / '_trpg' / 'scenarios' / ident / 'scenario.json'
            try:
                record = json.loads(path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                record = {'id': ident, 'source': 'cowrite', 'created': now[:10], 'theme': '', 'plays': 0, 'finished': 0, 'played': now}
            # What the players are told before a game was read out of the old text.
            if record.get('text') != text:
                record.pop('brief', None)
            record.update(title=work['title'], text=text, players=written_for(seats['min'], seats['max']), work=work_id,
                          authors=authors, excused=excused, credit={'author': '、'.join(['使用者', *names]), 'url': ''})
            atomic_json(path, record, indent=1)
            shelves.append(person.name)
        return {'title': work['title'], 'chars': len(SPACE.sub('', text)), 'players': seats,
                'authors': names, 'excused': [self.name(who) for who in excused], 'shelves': len(shelves)}
