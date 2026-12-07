"""A table with two investigators: what 三人跑團 (party.py) and AI 三人跑團 (trio.py) share.

Two seats, each with its own sheet, dice and fate; rounds counted once both have moved; episodes
that stop at a place of the keeper's choosing; and a scenario written for two. In the kept state
the first seat is the guest's ('sheet') and the second is named as the three-person table names
it ('user_sheet', the 'user' seat), whoever plays it. Who sits there, what each is told and how a
turn is taken are the tables' own.
"""
import json
import logging
from pathlib import Path
import re

from fastapi import HTTPException

from autotrpg import AutoTrpg
from persona import relation
from trpg import roll_dice, skill_target

log = logging.getLogger('table_seats')
# trpg-scenario.md is written for one investigator: these are its phrases that say so, and what
# the keeper of a two-seat table reads in their place. The section is the file's own.
TWO_SEATS = (('一位主持人、一位玩家', '一位主持人、兩位玩家'), ('1500～2500', '2500～4000'),
             ('一位探索者，', '兩位探索者，'), ('單人跑團', '三人跑團'))
TWO_SEAT_SECTION = '兩位探索者的版本'


def spec_drift(spec: str) -> list[str]:
    """What `two_seat_spec` looks for in the scenario spec and no longer finds there."""
    return [text for text in [old for old, _ in TWO_SEATS] + [TWO_SEAT_SECTION] if text not in spec]


def two_seat_spec(spec: str) -> str:
    """The scenario spec as the keeper of a two-investigator table reads it."""
    missing = spec_drift(spec)
    if missing:
        log.warning('trpg-scenario.md no longer says %s: the two-seat spec is only partly rewritten', missing)
    for old, new in TWO_SEATS:
        spec = spec.replace(old, new)
    return spec + f'\n\n這一份是三人跑團的劇本：照「{TWO_SEAT_SECTION}」寫。'


class TwoSeatTable(AutoTrpg):
    seats = 2
    # The seat whose dice wait for a button, when a person sits there; the other seat's are thrown at once.
    manual_seat = None
    lengths = {'short': 8, 'medium': 14, 'long': 20}

    @staticmethod
    def seat_alive(state, seat):
        sheet = state.get('sheet' if seat == 'guest' else 'user_sheet') or {}
        return sheet.get('hp', 0) > 0 and sheet.get('san', 0) > 0


    def alive(self, state):
        return self.seat_alive(state, 'guest') or self.seat_alive(state, 'user')


    def closing(self, state):
        return not self.alive(state)


    def forced_end(self, state):
        return False


    def stretch(self, state):
        return -(-self.lengths[state['length']] // 3)


    def moves(self, state):
        return state.get('rounds', 0)


    def write_scenario(self, state, theme, cancel):
        cfg = self.lookup(self.host).cfg
        spec = (Path(cfg['project_root']) / '.claude/skills/ai-story/trpg-scenario.md').read_text(encoding='utf-8')
        spec = two_seat_spec(spec)
        persona = Path(cfg['persona_path'])
        system = (spec + '\n\n' + persona.read_text(encoding='utf-8') + '\n關於對方：\n'
                  + relation(persona.with_name('relations.md'), state['guest']))
        prompt = json.dumps(self.scenario_brief(state, theme), ensure_ascii=False)
        raw = (self.complete(self.host, system, prompt, cancel, mode='talk', timeout=300) or '').strip()
        raw = re.sub(r'^```\w*\n|\n```\s*$', '', raw)
        if len(raw) < 400:
            raise ValueError('寫出來的劇本太短。')
        return raw[:12000]


    def _seat_settle(self, state, seat, tags):
        local = {**state, 'sheet': state['sheet' if seat == 'guest' else 'user_sheet'], 'told': '', 'carry': ''}
        lines, _, _ = super().settle(local, tags, None)
        who = self.seat_speaker(state, seat)
        for line in lines:
            line.update(speaker=who, zh=f'{line["zh"]}（{local["sheet"]["name"]}）')
        told = '\n'.join(filter(None, [local['told'], local['carry']]))
        return lines, f'{seat}：{told}' if told else ''


    def can_pause(self, state):
        return not state.get('pending') and not state.get('told')


    def validate_turn(self, speaker, kind, result):
        if kind in ('talk', 'chat', 'consult') and not 1 <= len(result['lines']) <= 2:
            raise ValueError('這一則要 1～2 個區塊')


    def settle(self, state, tags, memo):
        if memo is not None:
            state['memo'] = memo[:1500]
        shown, told, rolled = [], [], set()
        state['pending'] = None
        ended = False
        for name, attr in tags:
            if name == 'end':
                if not attr.get('guest') or not attr.get('user'):
                    raise ValueError('結局要寫兩位探索者各自的下場：<end guest="…" user="…"/>')
                state['fates'] = {seat: attr[seat][:40] for seat in ('guest', 'user')}
                state['outcome'] = self.fate_text(state)
                ended = True
                continue
            if name not in ('roll', 'sancheck', 'hp', 'san'):
                continue
            who = attr.get('who')
            seats = ('guest', 'user') if who == 'both' and name != 'roll' else (who,)
            for seat in seats:
                if seat not in ('guest', 'user') or not self.seat_alive(state, seat):
                    continue
                if name in ('roll', 'sancheck'):
                    if seat in rolled:
                        continue
                    rolled.add(seat)
                    if seat == self.manual_seat:
                        sheet = state['user_sheet']
                        if name == 'roll':
                            label, target = skill_target(sheet, attr.get('skill', ''), attr.get('target', ''))
                            bonus = max(-50, min(50, int(attr.get('bonus') or 0)))
                            target = max(1, min(99, target + bonus))
                        else:
                            label, target = 'SAN 檢定', sheet['san']
                            win, _, lose = attr.get('loss', '0/1').partition('/')
                            roll_dice(win or '0'), roll_dice(lose or '1')
                        state['pending'] = {'tag': name, 'attr': attr, 'label': label, 'target': target}
                        continue
                lines, note = self._seat_settle(state, seat, [(name, attr)])
                shown.extend(lines)
                if note:
                    told.append(note)
        if not self.seat_alive(state, 'user'):
            state['pending'] = None
        state['told'] = '\n'.join(told) if rolled and not ended else ''
        state['carry'] = '\n'.join(told) if not rolled and not ended else ''
        if not self.alive(state) and not ended:
            if state.get('needs_ending'):
                state['fates'] = {seat: ('倒下' if state['sheet' if seat == 'guest' else 'user_sheet']['hp'] <= 0 else '失去理智')
                                  for seat in ('guest', 'user')}
                state['outcome'] = self.fate_text(state)
                ended = True
            else:
                state['needs_ending'] = True
        if ended:
            state['pending'] = None
        paused = self.pausing(state) and any(n == 'pause' for n, _ in tags) and not ended and not state['pending']
        return shown, ended, paused


    def commit(self, state, speaker, kind, result):
        # Resolve tags before publishing a turn; a malformed ending never appends spoken lines.
        lines = super().commit(state, speaker, kind, result)
        if kind == 'act':
            if self.seat_alive(state, 'user'):
                state['stage'] = 'user'
            else:
                state['rounds'] = self.moves(state) + 1
                state['round_phase'] = 'resolve'
        if speaker == self.host and kind in ('opening', 'keep', 'result', 'episode', 'talk'):
            # What she suggests the listener could do next (after the ending: what to talk about);
            # it waits for his turn and goes with it.
            state['choices'] = result.get('choices') or []
        if kind in ('opening', 'keep', 'result', 'episode') and state['stage'] == 'play':
            state['round_phase'] = 'guest'
            if state.get('pending'):
                state['stage'] = 'rolls'
            elif not state.get('told'):
                if not self.alive(state):
                    state['told'] = '兩位探索者都退場了，把兩個人的下場各自講完，結束這一團。'
                elif not self.seat_alive(state, 'guest'):
                    state['stage'] = 'user'
        elif kind == 'talk' and self.talks(state) % 2 == 0:
            state['stage'] = 'conversation'
        elif kind == 'consult':
            state['stage'] = 'user'
        return lines


    def resume(self, body=None):
        if (body or {}).get('length'):
            raise HTTPException(409, '這一團已經結束了。')
        return super().resume(body)
