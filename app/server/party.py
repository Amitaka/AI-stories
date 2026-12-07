"""Three people, two investigators: the guest plays one and the listener the other.

The table itself (two seats, their dice, the episodes) is table_seats.TwoSeatTable; here is what
the listener's seat needs: his sheet, his turn to type or pass, talking it over, his dice on a button."""
import copy
import json

from fastapi import Body, HTTPException
from table_seats import TwoSeatTable
from trpg import OCCUPATIONS, make_sheet, roll_dice, judge


class PartyTrpg(TwoSeatTable):
    manual_seat = 'user'
    mode = 'party'
    audio_kind = 'party'
    # Times a round the listener may talk it over with the guest before acting.
    asks = 2
    # After the ending the listener talks it over with the two of them, turn by turn.
    after = ('talk', 'done', 'conversation')

    def valid(self, data):
        return super().valid(data) and isinstance(data.get('user_sheet'), dict)

    def initial(self, state, body):
        state.update(user_sheet=make_sheet(body['occupation'], ' '.join(str(body.get('name') or '').split())[:12]),
                     round_phase='guest', pending=None, fates={})

    def start(self, body):
        if body.get('occupation') not in OCCUPATIONS:
            raise HTTPException(400, '先替你的探索者選一個職業。')
        return super().start(body)

    def _start(self, body):
        if self.state:
            raise HTTPException(409, '桌上還有一團三人跑團，先把它收起來。')
        return super()._start(body)

    def role(self, state, speaker):
        host, room = self.card(self.host)
        guest = self.card(state['guest'])[0]
        return (f'這裡是 {host} 的「{room}」。主人 {host} 當主持人，客人 {guest} 與使用者各扮演一位探索者。'
                + ('你是主持人，劇本只有你看得到。' if speaker == self.host else
                   '你是客人，只扮演你自己的探索者；使用者的探索者做什麼、說什麼，由他自己決定。'))

    def seated(self, state):
        return [state['guest'], 'user']

    def system(self, state, speaker):
        text = super().system(state, speaker)
        sheet = state.get('user_sheet')
        if sheet:
            text += '\n\n## 使用者的探索者\n' + json.dumps(sheet, ensure_ascii=False)
        return text

    def task(self, state, speaker, kind):
        if kind == 'keep':
            task = ('主持人・一般回合：客人和使用者都說了這一輪的行動（使用者讓過時，他的探索者只是看著）。'
                    '在這一則裡把兩邊都描述完，停在兩個人可以再行動的地方。需要判定時每位探索者最多一個，標籤要寫 who。'
                    '沒有要求使用者判定時，最後加一行 <choices> 給使用者的探索者兩三個可以做的事。')
        elif kind == 'result':
            task = '主持人・判定之後：你要求的判定都擲好了，結果在「判定與數值」。照結果接著描述兩邊的後果，停在兩個人可以再行動的地方；不要重擲，也不要改結果。'
        elif kind == 'talk':
            return ('感想：這一團結束了。接著剛才那句話說，1～2 個區塊。'
                    + ('你是主持人，可以照劇本揭露他們沒發現的真相。'
                       '最後加一行 <choices>，給使用者兩三個接下來可以聊這一團的話題。' if speaker == self.host else '你是玩家，說你自己的感受，也可以問主持人或使用者。'))
        elif kind == 'opening':
            return '主持人・開場：照「開場」寫。先對兩位玩家說一句，再說兩位探索者為什麼在這裡、怎麼碰上、眼前是什麼場面，停在兩個人都可以行動的地方。最後加 <title>中文標題</title>。'
        elif kind == 'episode':
            return '主持人・下一集：照「下一集」寫。先說一句要接著玩了，提一下上一集停在哪裡，再從那一刻接著描述。兩位探索者的傷、理智與所在的地方都照舊。'
        elif kind == 'consult':
            asked = next((t['lines'][0]['zh'] for t in reversed(state['turns']) if t['kind'] == 'ask'), '')
            return ('商量（客人）：照「商量」寫。使用者在決定他這一輪的行動以前，先對你說了這句話：'
                    f'「{asked}」。用你自己的口吻回他，1～2 個區塊；他的探索者要做什麼仍然由他決定，'
                    '你這一輪的行動已經說過了，不要再加新的行動。')
        elif kind == 'act':
            return '玩家的回合（客人）：照「客人的回合」寫。說你自己的探索者這一輪要做的一件事，1～3 個區塊；使用者的探索者要做什麼留給他自己決定。'
        else:
            return super().task(state, speaker, kind)
        if self.closing(state):
            task += '\n兩位探索者都退場了：這一則照「結局」把結局講完整，兩個人的下場都要交代，最後加 <end guest="…" user="…"/>。'
        elif self.pausing(state):
            left = self.budget(state) + self.stretch(state) - self.moves(state)
            task += (f'\n這一集的回合數到了，最多還能延長 {left} 輪。照「一集的結尾」：劇本剩下的在這幾輪內走得到結局就接著主持，否則這一則停在一個段落並加 <pause/>。'
                     if left > 0 else '\n這一集的回合數到了，延長已用完：這一則停在一個段落並加 <pause/>；剛好走到結局才改用 <end guest="…" user="…"/>。')
        return task

    def fate_text(self, state):
        return (f'{state["sheet"]["name"]}（客人）：{state["fates"]["guest"]}；'
                f'{state["user_sheet"]["name"]}（你）：{state["fates"]["user"]}')

    def next_step(self, state):
        if self.recap_needed(state):
            return self.host, 'recap'
        stage = state['stage']
        if stage in ('user', 'rolls', 'conversation'):
            return None
        if stage == 'consult':
            return state['guest'], 'consult'
        if stage == 'play':
            if state.get('reopen'):
                return self.host, 'episode'
            if not any(t['kind'] == 'opening' for t in state['turns']):
                return self.host, 'opening'
            if state.get('told'):
                return self.host, 'result'
            if state.get('round_phase') == 'resolve':
                return self.host, 'keep'
            if self.seat_alive(state, 'guest'):
                return state['guest'], 'act'
            return None
        if stage == 'talk':
            n = self.talks(state)
            if n < 2 or (n % 2):
                return (state['guest'] if n % 2 == 0 else self.host), 'talk'
            return None
        return super().next_step(state)

    def prompt(self, state, speaker, kind, task, extra=None):
        data = json.loads(super().prompt(state, speaker, kind, task, extra))
        data['進度'] = f'第 {self.episode(state)} 集，本團完成 {self.moves(state)} 輪，本集到第 {self.budget(state)} 輪。'
        data['兩位探索者'] = {seat: {k: sheet[k] for k in ('name', 'occupation', 'hp', 'hp_max', 'san', 'san_max')}
                              for seat, sheet in [('guest', state.get('sheet')), ('user', state.get('user_sheet'))] if sheet}
        return json.dumps(data, ensure_ascii=False)

    def scenario_brief(self, state, theme):
        return {'題材': theme, '使用者探索者': state['user_sheet'], '客人探索者': '由她決定'}

    def brief_text(self, state, speaker):
        """With which of the scenario's two investigators each seat plays, when it tells them apart:
        the guest the first, the user the second."""
        text = super().brief_text(state, speaker)
        roles = (state.get('brief') or {}).get('seats') or ()
        for number, whose, role in zip((1, 2), ('你的探索者' if speaker == state.get('guest') else '客人的探索者', '使用者的探索者'), roles):
            text += f'\n- {whose}是劇本裡的 PC{number}：{role}'
        if roles and speaker == self.host:
            text += '\n劇本寫 PC1、PC2（或 HO1、HO2）的地方都照這個對應，不要對調。'
        return text

    def seat_speaker(self, state, seat):
        """Under whose name a seat's dice are shown."""
        return state['guest'] if seat == 'guest' else 'user'

    def validate_keeper(self, state, kind, result):
        for name, attr in result['tags']:
            if name == 'end' and (not attr.get('guest') or not attr.get('user')):
                raise ValueError('結局要寫兩位探索者各自的下場：<end guest="…" user="…"/>')
            if name in ('roll', 'sancheck', 'hp', 'san') and attr.get('who') not in (
                    ('guest', 'user') if name == 'roll' else ('guest', 'user', 'both')):
                raise ValueError(f'<{name}> 要寫是誰的：who="guest" 或 who="user"')

    def act(self, body=None, passing=False):
        text = '（這一輪先看著，沒有行動。）' if passing else str((body or {}).get('text') or '').strip()[:2000]
        if not text:
            raise HTTPException(400, '先寫下你的探索者要做什麼。')
        with self.lock:
            state = self.state
            if not state or state['status'] == 'writing' or state['stage'] not in ('user', 'rolls', 'conversation'):
                raise HTTPException(409, '現在還沒輪到你。')
            if state['stage'] != 'conversation' and not self.seat_alive(state, 'user'):
                raise HTTPException(409, '你的探索者已經退場了。')
            if state.get('pending'):
                state['told'] += '\n使用者沒有擲骰，改說了別的事：他的那個判定作廢，照他新說的行動處理。'
                state['pending'] = None
            state['turns'].append({'speaker': 'user', 'kind': 'pass' if passing else 'user', 'episode': self.episode(state),
                                   'place': '使用者', 'lines': [{'speaker': 'user', 'dice': True, 'emotion': 'neutral',
                                                              'ja': '', 'zh': text, 'key': ''}]})
            state['choices'] = []
            state['asked'] = 0
            if state['stage'] == 'conversation':
                state['stage'] = 'talk'
            else:
                state['rounds'] = self.moves(state) + (state['stage'] == 'user')
                state['stage'] = 'play'
                state['round_phase'] = 'resolve'
            self.launch()
            return self.view()

    def ask(self, body=None):
        """Talking it over with the guest before acting: she answers, and the turn is still his."""
        text = str((body or {}).get('text') or '').strip()[:300]
        if not text:
            raise HTTPException(400, '先寫下想跟她商量的話。')
        with self.lock:
            state = self.state
            if not state or state['status'] == 'writing' or state['stage'] != 'user':
                raise HTTPException(409, '現在還沒輪到你。')
            if state.get('asked', 0) >= self.asks:
                raise HTTPException(409, '這一輪商量夠了，決定你的探索者要做什麼吧。')
            state['asked'] = state.get('asked', 0) + 1
            state['turns'].append({'speaker': 'user', 'kind': 'ask', 'episode': self.episode(state),
                                   'place': '商量', 'lines': [{'speaker': 'user', 'dice': True, 'emotion': 'neutral',
                                                            'ja': '', 'zh': text, 'key': ''}]})
            state['stage'] = 'consult'
            self.launch()
            return self.view()

    def roll(self):
        with self.lock:
            state = self.state
            if not state or state['status'] == 'writing' or state['stage'] != 'rolls' or not state.get('pending'):
                raise HTTPException(409, '現在沒有要你擲的判定。')
            pending = state['pending']
            sheet = state['user_sheet']
            target, rolled = pending['target'], self.rng.randint(1, 100)
            verdict = judge(rolled, target)
            shown = f'🎲 {pending["label"]}（{target}）→ {rolled}　{verdict}'
            note = f'user：{pending["label"]}，目標 {target}，擲出 {rolled}：{verdict}。'
            if pending['tag'] == 'sancheck':
                win, _, lose = pending['attr'].get('loss', '0/1').partition('/')
                expr = (win or '0') if rolled <= target else (lose or '1')
                lost = abs(roll_dice(expr, self.rng))
                before = sheet['san']
                sheet['san'] = max(0, before - lost)
                shown += f'　SAN −{lost}（{before} → {sheet["san"]}）'
                note += f'SAN 損失 {lost}，{before} → {sheet["san"]}。'
            note += '結果已定，不重擲。'
            lines = [{'speaker': 'user', 'dice': True, 'emotion': 'neutral', 'ja': '', 'key': '',
                      'zh': shown + f'（{sheet["name"]}）'}]
            state['pending'] = None
            state['told'] += '\n' + note
            state['turns'].append({'speaker': 'user', 'kind': 'dice', 'lines': lines, 'episode': self.episode(state), 'place': '判定'})
            state['stage'] = 'play'
            if not self.alive(state):
                state['needs_ending'] = True
            self.launch()
            return self.view()

    def remember(self, state, wrote=False):
        # The visit notes that a game was played, so a guest invited to play is not sent home as
        # if none had started; what was heard of it is kept for the goodbye, in this table's own
        # folder apart from the auto table's.
        visit = self.visit()
        if visit and visit.get('guest') == state['guest'] and visit.get('status') == 'listening':
            visit['party'] = True
        super().remember(state, wrote)

    def heard_note(self, state, fresh):
        note = super().heard_note(state, fresh)
        sheet = state.get('user_sheet')
        if note and sheet:
            note['使用者的探索者'] = f'{sheet["name"]}（{sheet["occupation"]}），由使用者自己扮演'
        return note

    def view(self):
        view = super().view()
        if self.state and view['state']:
            state, shown = self.state, view['state']
            sheet = state.get('user_sheet')
            shown.update(user_sheet={k: sheet[k] for k in ('name', 'occupation', 'hp', 'hp_max', 'san', 'san_max')} if sheet else None,
                         pending={k: state['pending'][k] for k in ('label', 'target')} if state.get('pending') else None,
                         fates=copy.deepcopy(state.get('fates', {})), extendable=False,
                         asks_left=max(0, self.asks - state.get('asked', 0)) if state['stage'] == 'user' else 0,
                         choices=list(state.get('choices') or []) if state['stage'] in ('user', 'conversation') else [])
        view['occupations'] = list(OCCUPATIONS)
        return view

    def routes(self, app):
        super().routes(app)

        @app.post('/api/party/act')
        def act(body: dict = Body(...)):
            return self.act(body)

        @app.post('/api/party/ask')
        def ask(body: dict = Body(...)):
            return self.ask(body)

        @app.post('/api/party/pass')
        def passing():
            return self.act(passing=True)

        @app.post('/api/party/roll')
        def roll():
            return self.roll()
