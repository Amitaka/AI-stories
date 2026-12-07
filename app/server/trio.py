"""AI 三人跑團: the host keeps a scenario for two investigators, played by the visiting guest and by
a second character called in for this table, while the listener watches.

It is a table of two seats (table_seats.TwoSeatTable) with a character in each: both seats' dice
are thrown at once, nothing waits for the listener, and the afterword is the three of them talking.
The second player is not a visitor; the visit stays the guest's. In the state her seat keeps the
three-person table's names ('user_sheet', the 'user' seat), and the keeper names a seat by its
player's character id.
"""
import copy
import json

from fastapi import HTTPException

import combat
from provider_runner import Cancelled
from table_seats import TwoSeatTable
from trpg import judge, roll_dice, skill_target, weapon_text

# The afterword: each player and then the keeper, twice round.
TALK_TURNS = 6
SEATS = ('guest', 'user')
SHOWN = ('name', 'occupation', 'hp', 'hp_max', 'san', 'san_max')
# SAN lost at one check from which an investigator may break for a while.
MAD_LOSS = 5


class TrioTrpg(TwoSeatTable):
    mode = 'trio'
    audio_kind = 'trio'
    after = ('talk', 'done')

    # ---- who is who --------------------------------------------------------------------------
    def valid(self, data):
        return (super().valid(data) and data.get('second') in self.character_ids
                and data['second'] not in (self.host, data['guest']))

    def initial(self, state, body):
        state.update(second=body['second'], user_sheet=None, round_phase='guest', pending=None, fates={}, notes={})

    def start(self, body):
        second = body.get('second')
        if not isinstance(second, str) or second not in self.character_ids or second in (self.host, body.get('guest')):
            raise HTTPException(400, '請再選一位不是主人、也不是客人的人物當第二位玩家。')
        return super().start(body)

    def playing(self, body):
        return [body.get('guest'), body.get('second')]

    def players(self, state):
        return state['guest'], state['second']

    def seated(self, state):
        return list(self.players(state))

    def seat_speaker(self, state, seat):
        return state['guest'] if seat == 'guest' else state['second']

    @staticmethod
    def seat_sheet(state, seat):
        return state.get('sheet' if seat == 'guest' else 'user_sheet')

    def company(self, state, speaker):
        return [who for who in (self.host, *self.players(state)) if who != speaker]

    def role(self, state, speaker):
        host, room = self.card(self.host)
        guest, second = (self.card(who)[0] for who in self.players(state))
        if speaker == self.host:
            return (f'你是主人，也是這一團的主持人。這裡是你自己的「{room}」。來訪的客人 {guest} 和為了這一團過來的 {second} '
                    '各扮演一位探索者；使用者在旁邊聽，不參與。劇本只有你看得到。')
        mate = second if speaker == state['guest'] else guest
        how = ('你是來訪的客人' if speaker == state['guest'] else '你是為了這一團被請過來的')
        return (f'{how}，也是這一團的玩家。這裡是 {host} 的「{room}」，由 {host} 當主持人；你和 {mate} 各扮演一位探索者，'
                f'你只扮演你自己的那一位，{mate} 的探索者做什麼、說什麼由她自己決定。使用者在旁邊聽，不參與。'
                '這裡是主持人的房間，不是你的；你不是邀請人的一方。劇本只有主持人看得到。')

    def system(self, state, speaker):
        text = super().system({**state, 'sheet': None}, speaker)
        for seat in SEATS:
            sheet, player = self.seat_sheet(state, seat), self.seat_speaker(state, seat)
            if not sheet:
                continue
            reading = f'（日文念法：{sheet["name_ja"]}）' if sheet.get('name_ja') else ''
            mine = player == speaker
            text += (f'\n\n## {"你扮演的探索者" if mine else f"{self.card(player)[0]} 扮演的探索者"}\n'
                     f'{sheet["name"]}{reading}，{sheet["occupation"]}。HP 上限 {sheet["hp_max"]}，SAN 上限 {sheet["san_max"]}。')
            if mine or speaker == self.host:
                skills = '、'.join(f'{n} {v}' for n, v in {**sheet['stats'], **sheet['skills']}.items())
                text += f'\n能擲的項目與數值（百分比）：{skills}'
                if weapon_text(sheet):
                    text += f'\n身上的武器：{weapon_text(sheet)}'
            if speaker == self.host:
                text += f'\n標籤裡用 who="{player}" 指這位探索者。'
        return text

    def brief_text(self, state, speaker):
        """What the players were told before the game, and which of the scenario's two
        investigators each of them plays: the guest the first, the second player the second."""
        brief = state.get('brief')
        if not brief:
            return ''
        text = '\n\n## 開團前的說明（劇本作者寫給玩家的，三個人都看得到）\n' + brief['common']
        for number, seat, role in zip((1, 2), SEATS, brief.get('seats') or ()):
            player = self.seat_speaker(state, seat)
            whose = '你的探索者' if player == speaker else f'{self.card(player)[0]} 的探索者'
            text += f'\n- {whose}是劇本裡的 PC{number}：{role}'
        if brief.get('seats') and speaker == self.host:
            text += '\n劇本寫 PC1、PC2（或 HO1、HO2）的地方都照這個對應，不要對調。'
        return text

    # ---- what comes next ---------------------------------------------------------------------
    def next_step(self, state):
        if self.recap_needed(state):
            return self.host, 'recap'
        guest, second = self.players(state)
        stage = state['stage']
        if stage == 'intro':
            return (second if state.get('sheet') else guest), 'intro'
        if stage == 'play':
            if state.get('reopen'):
                return self.host, 'episode'
            if not any(t['kind'] == 'opening' for t in state['turns']):
                return self.host, 'opening'
            if state.get('told'):
                return self.host, 'result'
            phase = state.get('round_phase')
            if phase == 'guest' and self.seat_alive(state, 'guest'):
                return guest, 'act'
            if phase in ('guest', 'second') and self.seat_alive(state, 'user'):
                return second, 'act'
            return self.host, 'keep'
        order = (guest, second, self.host)
        if stage == 'talk':
            said = self.talks(state)
            return (order[said % 3], 'talk') if said < TALK_TURNS else None
        if stage == 'recess':
            said = self.chats(state)
            return (order[said], 'chat') if said < len(order) else None
        return super().next_step(state)

    # ---- prompts -----------------------------------------------------------------------------
    def end_tag(self, state):
        guest, second = self.players(state)
        return f'<end {guest}="…" {second}="…"/>'

    def task(self, state, speaker, kind):
        if kind == 'intro':
            return ('探索者登場：照「探索者登場」決定你要扮演的探索者並介紹她，最後加 <pc>。'
                    + ('系統提示的「開團前的說明」寫了這一團適合什麼樣的探索者、你這一位在劇本裡的位置，照它挑職業、想這個人。'
                       if state.get('brief') else '')
                    + ('另一位玩家的探索者已經介紹過了（見「探索者們」），挑一個和她不一樣的職業與名字。'
                       if speaker == state['second'] else '另一位玩家在你之後介紹她的探索者。'))
        if kind == 'talk':
            said = self.talks(state)
            if speaker == self.host:
                return ('感想・最後一句：照「感想」由你收尾，1～2 個區塊。' if said == TALK_TURNS - 1 else
                        '感想（主持人）：照「感想」接兩位玩家的話，1～2 個區塊；可以照劇本揭露她們沒發現的真相。')
            return ('感想：這一團剛結束。照「感想」由你先開口，1～2 個區塊。' if said == 0 else
                    '感想：照「感想」接前面的話說，1～2 個區塊；不要重複另一位玩家說過的。')
        if kind == 'chat':
            said = self.chats(state)
            return ('集與集之間：這一集先停在這裡，故事還沒結束。照「集與集之間」由你先開口，1～2 個區塊。' if said == 0 else
                    '集與集之間：照「集與集之間」接另一位玩家的話，1～2 個區塊。' if speaker != self.host else
                    '集與集之間・收尾：照「集與集之間」接兩位玩家的話，由你把這一集收住，1～2 個區塊。')
        if kind == 'act':
            first = speaker == state['guest'] and self.seat_alive(state, 'user')
            seat = 'guest' if speaker == state['guest'] else 'user'
            return ('玩家的回合：照「玩家的回合」寫。說你自己的探索者這一輪要做的一件事，1～3 個區塊。'
                    + ('你的探索者正陷在一時的狂氣裡（見「探索者們」）：照主持人說的症狀演，這一輪她做不出冷靜的判斷。'
                       if self.mad(state, seat) else '')
                    + ('另一位玩家在你之後行動，她的探索者要做什麼留給她。' if first else
                       '另一位玩家這一輪已經說了她的行動（見「至今的經過」），接著她的話，說你這一邊。'
                       if self.seat_alive(state, 'guest') else '另一位探索者已經退場，這一輪只有你行動。'))
        if kind == 'opening':
            return '主持人・開場：照「開場」寫。先對兩位玩家說一句，再說兩位探索者為什麼在這裡、怎麼碰上、眼前是什麼場面，停在兩個人都可以行動的地方。最後加 <title>中文標題</title>。'
        if kind == 'episode':
            return '主持人・下一集：照「下一集」寫。先說一句要接著玩了，提一下上一集停在哪裡，再從那一刻接著描述。兩位探索者的傷、理智與所在的地方都照舊。'
        if kind == 'keep':
            task = ('主持人・一般回合：兩位玩家都說了這一輪的行動（退場的那一位沒有行動）。在這一則裡把兩邊都描述完，'
                    '停在兩個人可以再行動的地方。需要判定時每位探索者最多一個，標籤要寫 who。')
        elif kind == 'result':
            task = '主持人・判定之後：你要求的判定都擲好了，結果在「判定與數值」。照結果接著描述兩邊的後果，停在兩個人可以再行動的地方；不要重擲，也不要改結果。'
        else:
            return super().task(state, speaker, kind)
        if kind == 'keep' and not combat.standing(state.get('foes')):
            task += '\n有人要傷害誰的時候照「戰鬥」：先用 <foe> 讓對方上場，探索者出手用 <attack>，對方出手用 <strike>，不用 <roll> 代替。'
        if combat.standing(state.get('foes')):
            task += ('\n場上有對手（見「場上的對手」）：這一輪照「戰鬥」處理。探索者出手用 <attack>，對手出手用 <strike>，'
                     '照出手的先後寫；打中沒有、傷多少都由伺服器擲，這一則先不要說結果。' if kind == 'keep' else
                     '\n戰鬥還沒結束：描述完這一輪的結果以後，停在兩個人可以決定下一輪怎麼做的地方，這一則不要再出手。')
        if self.closing(state):
            task += f'\n兩位探索者都退場了：這一則照「結局」把結局講完整，兩個人的下場都要交代，最後加 {self.end_tag(state)}。'
        elif self.pausing(state):
            left = self.budget(state) + self.stretch(state) - self.moves(state)
            task += (f'\n這一集的回合數到了，最多還能延長 {left} 輪。照「一集的結尾」：劇本剩下的在這幾輪內走得到結局就接著主持，否則這一則停在一個段落並加 <pause/>。'
                     if left > 0 else f'\n這一集的回合數到了，延長已用完：這一則停在一個段落並加 <pause/>；剛好走到結局才改用 {self.end_tag(state)}。')
        return task

    def prompt(self, state, speaker, kind, task, extra=None):
        local = {**state, 'sheet': None, 'player_note': (state.get('notes') or {}).get(speaker)}
        data = json.loads(super().prompt(local, speaker, kind, task, extra))
        if state['stage'] == 'play':
            data['進度'] = f'第 {self.episode(state)} 集，本團完成 {self.moves(state)} 輪，本集到第 {self.budget(state)} 輪。一輪是兩位玩家各行動一次。'
        sheets = {}
        for seat in SEATS:
            sheet = self.seat_sheet(state, seat)
            if sheet:
                player = self.seat_speaker(state, seat)
                gone = ('' if self.seat_alive(state, seat) else '　已退場') + (
                    f'　一時的狂氣（到第 {sheet["mad_until"]} 輪結束）' if self.mad(state, seat) else '')
                sheets[f'{sheet["name"]}（{"你" if player == speaker else self.card(player)[0]}扮演）'] = (
                    f'{sheet["occupation"]}　HP {sheet["hp"]}/{sheet["hp_max"]}　SAN {sheet["san"]}/{sheet["san_max"]}{gone}')
        if sheets:
            data['探索者們'] = sheets
        foes = state.get('foes')
        if foes and speaker == self.host:
            data['場上的對手'] = {f'{foe["name"]}（id="{foe["id"]}"）': f'HP {foe["hp"]}/{foe["hp_max"]}　裝甲 {foe["armor"]}'
                              + ('　已倒下' if foe['hp'] <= 0 else '') for foe in foes}
        elif foes:
            # A player sees who is in front of her and how they look, never the numbers.
            data['場上的對手'] = [f'{foe["name"]}：{foe["state"]}' for foe in combat.public(foes)]
        return json.dumps(data, ensure_ascii=False)

    def scenario_brief(self, state, theme):
        guest, second = (self.card(who)[0] for who in self.players(state))
        return {'題材': theme, '兩位探索者': f'由 {guest} 和 {second} 各自決定，還沒定'}

    # ---- one turn ----------------------------------------------------------------------------
    def validate_turn(self, speaker, kind, result):
        super().validate_turn(speaker, kind, result)
        first = (self.state or {}).get('sheet')
        if kind == 'intro' and first and speaker == self.state['second'] and result['name'] == first['name']:
            raise ValueError(f'另一位探索者已經叫「{first["name"]}」了，替你的探索者換一個名字')

    def validate_keeper(self, state, kind, result):
        """The keeper names a seat by its player's id; the tags are put into the table's own seat
        names here, before anything is carried out."""
        guest, second = self.players(state)
        seats = {guest: 'guest', second: 'user'}
        if kind == 'result':
            # Describing a round is not another round: the players speak before anyone strikes again.
            result['tags'][:] = [tag for tag in result['tags'] if tag[0] not in ('attack', 'strike')]
        for name, attr in result['tags']:
            if name == 'end':
                if not attr.get(guest) or not attr.get(second):
                    raise ValueError(f'結局要寫兩位探索者各自的下場：{self.end_tag(state)}')
                attr.update(guest=attr[guest], user=attr[second])
            elif name in ('roll', 'sancheck', 'hp', 'san'):
                who = attr.get('who')
                if who in seats:
                    attr['who'] = seats[who]
                elif who != 'both' or name == 'roll':
                    raise ValueError(f'<{name}> 要寫是誰的探索者：who="{guest}" 或 who="{second}"'
                                     + ('' if name == 'roll' else '，兩個人一起時 who="both"'))
            elif name in ('attack', 'strike'):
                if attr.get('who') not in seats:
                    raise ValueError(f'<{name}> 要寫是誰的探索者：who="{guest}" 或 who="{second}"，一次一位')
                attr['who'] = seats[attr['who']]
        combat.validate(result['tags'], state.get('foes'), SEATS)

    def settle(self, state, tags, memo):
        """The fight's tags are carried out after the others, in the order she wrote them; a blow
        thrown gives her a turn to describe it, like any other roll."""
        fight = [tag for tag in tags if tag[0] in combat.TAGS]
        shown, ended, paused = super().settle(state, [tag for tag in tags if tag[0] not in combat.TAGS], memo)
        if ended:
            return shown, ended, paused
        if not fight and state.get('foes') and not combat.standing(state['foes']):
            # Nobody left standing and she has moved on: the fight is over.
            state['foes'] = []
        if not fight:
            return shown, ended, paused
        seats = {seat: (self.seat_sheet(state, seat), self.seat_speaker(state, seat),
                        lambda seat=seat: self.seat_alive(state, seat)) for seat in SEATS}
        lines, told, fought = combat.resolve(state, fight, {**seats, 'host': self.host}, self.rng)
        if fought:
            state['told'] = '\n'.join(filter(None, [state.get('told'), state.get('carry'), *told]))
            state['carry'] = ''
        elif told:
            key = 'told' if state.get('told') else 'carry'
            state[key] = '\n'.join(filter(None, [state.get(key), *told]))
        if not self.alive(state):
            state['needs_ending'] = True
        return shown + lines, ended, paused and not fought

    def mad(self, state, seat):
        """Still out of her mind from a fright: until the round her sheet says."""
        return (self.seat_sheet(state, seat) or {}).get('mad_until', 0) > self.moves(state)

    def _seat_settle(self, state, seat, tags):
        sheet = self.seat_sheet(state, seat)
        before = sheet['san']
        lines, note = super()._seat_settle(state, seat, tags)
        note = note.replace(f'{seat}：', f'{sheet["name"]}：', 1)
        lost = before - sheet['san']
        if lost >= MAD_LOSS and sheet['san'] > 0 and tags[0][0] == 'sancheck' and not self.mad(state, seat):
            # Five points gone at one sight: whether she understood what she saw decides if she breaks.
            label, target = skill_target(sheet, '靈感')
            rolled = self.rng.randint(1, 100)
            verdict = judge(rolled, target)
            broke = rolled <= target
            if broke:
                sheet['mad_until'] = self.moves(state) + roll_dice('1d4', self.rng) + 1
            lines.append({'dice': True, 'speaker': self.seat_speaker(state, seat), 'emotion': 'neutral', 'ja': '', 'key': '',
                          'zh': f'🎲 {label}（{target}）→ {rolled}　{verdict}' + ('　一時的狂氣' if broke else '') + f'（{sheet["name"]}）'})
            note += (f'\n（狂氣）{sheet["name"]} 一次失去 {lost} 點 SAN，擲{label}（{target}）{rolled}，{verdict}：'
                     + (f'她看懂了眼前是什麼，陷入一時的狂氣，到第 {sheet["mad_until"]} 輪結束為止。症狀由你照場面決定'
                        '（僵住、逃開、歇斯底里、說不出話…），在這一則說清楚；這段期間她的判定用 bonus="-20"。'
                        if broke else '她沒有完全理解看到的東西，撐住了，沒有發狂。'))
        return lines, note

    def fate_text(self, state):
        return '；'.join(f'{self.seat_sheet(state, seat)["name"]}（{self.card(self.seat_speaker(state, seat))[0]}）：{state["fates"][seat]}'
                        for seat in SEATS)

    def commit(self, state, speaker, kind, result):
        # Each player keeps her own notes; neither sees the other's.
        if speaker != self.host and result.get('note') is not None:
            state.setdefault('notes', {})[speaker] = result['note']
        result = {k: v for k, v in result.items() if k != 'note'}
        if kind == 'intro':
            first = state.get('sheet')
            lines = super().commit(state, speaker, kind, result)
            if speaker == state['second']:
                state['user_sheet'], state['sheet'] = state['sheet'], first
            else:
                state['stage'] = 'intro'
            return lines
        lines = super().commit(state, speaker, kind, result)
        if 'foes' in state:
            # Who stood there as this turn ended, for whoever hears it later.
            state['turns'][-1]['foes'] = combat.public(state['foes'])
        if state['stage'] == 'user':
            # Where the three-person table waits for the listener, the second player moves.
            state['stage'] = 'play'
            if kind == 'act' and speaker == state['second']:
                state['rounds'] = self.moves(state) + 1
                state['round_phase'] = 'resolve'
            else:
                state['round_phase'] = 'second'
        elif state['stage'] == 'conversation':
            state['stage'] = 'talk'
        return lines

    # ---- what the visit and the page are shown -------------------------------------------------
    def heard_note(self, state, fresh):
        note = super().heard_note(state, fresh)
        sheet = state.get('user_sheet')
        if note:
            second = self.card(state['second'])[0]
            note['另一位玩家'] = (f'{second}，扮演 {sheet["name"]}（{sheet["occupation"]}）' if sheet else second)
        return note

    def played(self, guest):
        note = super().played(guest)
        if note:
            note['trio'] = True
        return note

    def record_extra(self, game):
        sheet = game.get('user_sheet') or {}
        return {'second': game['second'], 'investigator2': sheet.get('name') or '', 'occupation2': sheet.get('occupation') or ''}

    def view(self):
        view = super().view()
        with self.lock:
            state, shown = self.state, view['state']
            if state and shown:
                sheet, fates = state.get('user_sheet'), state.get('fates') or {}
                shown.update(second=state['second'], extendable=False,
                             second_sheet={k: sheet[k] for k in SHOWN} if sheet else None,
                             fates=copy.deepcopy({k: fates[seat] for k, seat in (('guest', 'guest'), ('second', 'user')) if seat in fates}))
        return view
