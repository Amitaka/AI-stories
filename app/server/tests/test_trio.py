"""Offline AI 三人跑團: three scripted, independent providers; the listener only watches."""
import json
import unittest
from unittest.mock import patch

import test_autotrpg as fixture
from fastapi import HTTPException
import autotrpg
from scenario_players import written_for
from trio import TALK_TURNS, TrioTrpg

IDS = ('claude', 'gpt', 'deepseek')


class Dice:
    """Dice that come up as told, in order; the last value repeats."""
    def __init__(self, *values):
        self.values = list(values)

    def randint(self, low, high):
        value = self.values.pop(0) if len(self.values) > 1 else self.values[0]
        return max(low, min(high, value))


class Script(fixture.Script):
    def __init__(self):
        super().__init__()
        self.notes = {}
        self.brief = '<common>現代日本，戰鬥多，推薦戰鬥技能與急救。</common>'

    def __call__(self, providers, claude, speaker, mode, system, prompt, timeout, owner=None, **kwargs):
        data = json.loads(prompt)
        task = data.get('本回合任務', '')
        if '開始前就可以知道' in system:
            self.calls.append((speaker, mode, system, prompt))
            if isinstance(self.brief, Exception):
                raise self.brief
            return self.brief
        if '整理已公開的跑團經過' in system:
            self.calls.append((speaker, mode, system, prompt))
            return '兩位探索者找到門上的刻痕，暫停在走廊。'
        if task.startswith('探索者登場'):
            self.calls.append((speaker, mode, system, prompt))
            name = {'gpt': '湊|ミナト', 'deepseek': '阿澄|スミ'}[speaker]
            return fixture.block() + f'\n<pc occupation="{"偵探" if speaker == "gpt" else "醫生"}" name="{name}"/>'
        if task.startswith('主持人') and not task.startswith(('主持人・開場', '主持人・下一集')):
            self.calls.append((speaker, mode, system, prompt))
            if self.keeper:
                return self.keeper.pop(0)
            if owner.pausing(owner.state):
                return fixture.blocks(4) + '\n<pause/>'
            return fixture.blocks(3) + '\n<memo>MEMO_SECRET</memo>'
        reply = super().__call__(providers, claude, speaker, mode, system, prompt, timeout, owner=owner, **kwargs)
        if task.startswith('玩家的回合') and speaker in self.notes:
            reply += f'\n<note>{self.notes[speaker]}</note>'
        return reply


class TrioTests(unittest.TestCase):
    def setUp(self):
        ids = patch.object(fixture, 'IDS', IDS)
        ids.start()
        self.addCleanup(ids.stop)
        fixture.AutoTrpgTests.setUp(self)
        self.table.records['own-1']['players'] = written_for(2)
        self.script = Script()
        p = patch.object(autotrpg, 'speak_once', self.script)
        p.start()
        self.addCleanup(p.stop)

    def make(self):
        return TrioTrpg(self.ctx['claude'].cfg, lambda ident: self.ctx[ident], list(IDS), None,
                        table=lambda: self.table, visit=lambda: self.visit)

    def start(self, **body):
        self.game.start({'guest': 'gpt', 'second': 'deepseek', 'source': 'saved', 'scenario': 'own-1', 'length': 'short', **body})
        self.wait()

    def wait(self):
        self.game.worker.join(10)
        self.assertFalse(self.game.worker.is_alive())
        self.assertNotEqual(self.game.state['status'], 'failed', self.game.state.get('error'))

    def turns(self):
        return [(t['speaker'], t['kind']) for t in self.game.state['turns']]

    def prompts(self, speaker, starts):
        return [(system, json.loads(prompt)) for who, _, system, prompt in self.script.calls
                if who == speaker and json.loads(prompt).get('本回合任務', '').startswith(starts)]

    def briefs(self):
        return [call for call in self.script.calls if '開始前就可以知道' in call[2]]

    def test_the_players_are_told_what_the_author_wrote_for_them(self):
        self.script.brief = ('<common>現代日本，戰鬥多，推薦戰鬥技能與急救。</common>\n'
                             '<pc n="1">被捲進來的一方，過去得罪過人。</pc>\n<pc n="2">收到委託信的一方。</pc>')
        self.start()
        (who, mode, system, prompt), = self.briefs()
        # The keeper's interface reads it, without her persona and without the truth leaving her side.
        self.assertEqual((who, mode), ('claude', 'talk'))
        self.assertIn('SECRET', json.loads(prompt)['劇本'])
        for speaker, mine, other in (('gpt', '你的探索者是劇本裡的 PC1：被捲進來的一方', '的探索者是劇本裡的 PC2：收到委託信的一方'),
                                     ('deepseek', '你的探索者是劇本裡的 PC2：收到委託信的一方', '的探索者是劇本裡的 PC1')):
            system, data = self.prompts(speaker, '探索者登場')[0]
            self.assertIn('推薦戰鬥技能與急救', system)
            self.assertIn(mine, system)
            self.assertIn(other, system)
            self.assertIn('開團前的說明', data['本回合任務'])
            self.assertNotIn('不要對調', system)
            self.assertNotIn('SECRET', system)
        system, _ = self.prompts('claude', '主持人・開場')[0]
        self.assertIn('不要對調', system)
        self.assertNotIn('- 你的探索者是劇本裡的', system)
        # It is kept with the scenario: the next table that plays it does not ask again.
        self.assertEqual(self.table.records['own-1']['brief']['seats'], ['被捲進來的一方，過去得罪過人。', '收到委託信的一方。'])
        self.game.discard()
        self.start()
        self.assertEqual(len(self.briefs()), 1)
        self.assertIn('收到委託信的一方', self.prompts('deepseek', '探索者登場')[-1][0])

    def test_a_table_without_a_briefing_goes_on_as_before(self):
        for bad in ('看不出來', RuntimeError('接口壞了')):
            with self.subTest(bad=bad):
                self.script.brief = bad
                self.start()
                self.assertIsNone(self.game.state['brief'])
                self.assertNotIn('brief', self.table.records['own-1'])
                system, data = self.prompts('gpt', '探索者登場')[-1]
                self.assertNotIn('## 開團前的說明', system)
                self.assertNotIn('開團前的說明', data['本回合任務'])
                self.game.discard()

    def test_neither_player_may_have_helped_write_the_scenario(self):
        self.table.records['own-1']['authors'] = ['deepseek']
        with self.assertRaises(HTTPException) as caught:
            self.game.start({'guest': 'gpt', 'second': 'deepseek', 'source': 'saved', 'scenario': 'own-1', 'length': 'short'})
        self.assertEqual((caught.exception.status_code, caught.exception.detail['code']), (409, 'author_player'))
        self.assertIn('DEEPSEEK', caught.exception.detail['message'])

    def test_the_second_player_must_be_someone_else(self):
        for second in (None, 'claude', 'gpt', 'nobody'):
            with self.assertRaises(HTTPException) as caught:
                self.game.start({'guest': 'gpt', 'second': second, 'source': 'saved', 'scenario': 'own-1', 'length': 'short'})
            self.assertEqual(caught.exception.status_code, 400)
        self.assertIsNone(self.game.state)

    def test_the_guest_still_has_to_be_in_the_room(self):
        self.visit['guest'] = 'deepseek'
        with self.assertRaises(HTTPException) as caught:
            self.game.start({'guest': 'gpt', 'second': 'deepseek', 'source': 'saved', 'scenario': 'own-1', 'length': 'short'})
        self.assertEqual(caught.exception.status_code, 409)

    def test_an_episode_plays_itself_round_by_round_and_rests(self):
        self.start()
        state = self.game.state
        self.assertEqual((state['status'], state['stage']), ('resting', 'recess'), state.get('error'))
        turns = self.turns()
        self.assertEqual(turns[:6], [('gpt', 'intro'), ('deepseek', 'intro'), ('claude', 'opening'),
                                     ('gpt', 'act'), ('deepseek', 'act'), ('claude', 'keep')])
        # Eight rounds: each player once a round, the keeper after both.
        acts = [who for who, kind in turns if kind == 'act']
        self.assertEqual(acts, ['gpt', 'deepseek'] * 8)
        self.assertEqual(self.game.moves(state), 8)
        self.assertEqual(turns[-3:], [('gpt', 'chat'), ('deepseek', 'chat'), ('claude', 'chat')])
        self.assertEqual((state['sheet']['name'], state['user_sheet']['name']), ('湊', '阿澄'))
        self.assertEqual(len(state['recaps']), 1)
        view = self.game.view()['state']
        self.assertEqual((view['second'], view['second_sheet']['occupation'], view['continuable'], view['extendable']),
                         ('deepseek', '醫生', True, False))
        for secret in ('scenario', 'memo', 'notes', 'told', 'user_sheet', 'pending'):
            self.assertNotIn(secret, view)
        self.assertNotIn('SECRET', json.dumps(view, ensure_ascii=False))
        # Each line is recorded in its speaker's own voice.
        for ident in IDS:
            folders = {path.parts[-5:-3] for path, _ in self.ctx[ident].engine.requests}
            self.assertEqual(folders, {('trio', 'claude')})
        record = self.game.records()[0]
        self.assertEqual((record['second'], record['investigator'], record['investigator2']), ('deepseek', '湊', '阿澄'))

    def test_each_speaker_reads_her_own_persona_and_both_relation_cards_only(self):
        self.script.notes = {'gpt': 'NOTE_GPT', 'deepseek': 'NOTE_DEEPSEEK'}
        self.start()
        for speaker in IDS:
            others = [o for o in IDS if o != speaker]
            for _, mode, system, prompt in (c for c in self.script.calls if c[0] == speaker and c[1] == 'trpg'):
                if '整理已公開的跑團經過' in system:
                    continue
                self.assertIn(f'PERSONA_{speaker}', system)
                for other in others:
                    self.assertNotIn(f'PERSONA_{other}', system)
                    self.assertIn(f'ABOUT_{other}_BY_{speaker}', system)
                    self.assertNotIn(f'_BY_{other}', system)
                secret = 'SECRET' in system or 'MEMO_SECRET' in prompt
                self.assertEqual(secret and speaker != 'claude', False)
        # A player's notes come back to her alone.
        last = {who: self.prompts(who, '玩家的回合')[-1][1] for who in ('gpt', 'deepseek')}
        self.assertEqual((last['gpt']['你的探索者筆記'], last['deepseek']['你的探索者筆記']), ('NOTE_GPT', 'NOTE_DEEPSEEK'))
        keeper = json.dumps([p for _, p in self.prompts('claude', '主持人')], ensure_ascii=False)
        self.assertNotIn('NOTE_', keeper)
        # The keeper sees both sheets with skills; a player sees her own skills and only who the other is.
        system, data = self.prompts('deepseek', '玩家的回合')[-1]
        self.assertIn('## 你扮演的探索者\n阿澄', system)
        self.assertIn('## GPT 扮演的探索者\n湊', system)
        self.assertEqual(system.count('能擲的項目與數值'), 1)
        self.assertIn('阿澄（你扮演）', data['探索者們'])
        self.assertIn('湊（GPT扮演）', data['探索者們'])
        system, _ = self.prompts('claude', '主持人・一般回合')[-1]
        self.assertEqual(system.count('能擲的項目與數值'), 2)
        self.assertIn('who="deepseek"', system)

    def test_the_second_player_acts_after_reading_the_first(self):
        self.start()
        _, data = self.prompts('deepseek', '玩家的回合')[0]
        self.assertIn('另一位玩家這一輪已經說了她的行動', data['本回合任務'])
        self.assertTrue(data['對方剛才說的'])
        self.assertIn('GPT｜', data['至今的經過'].splitlines()[-1])

    def test_dice_are_thrown_at_once_for_whoever_the_keeper_names(self):
        self.script.keeper = [fixture.blocks(3) + '\n<roll who="deepseek" skill="醫學"/>\n<hp who="gpt" change="-2"/>']
        with patch.object(self.game.rng, 'randint', return_value=3):
            self.start()
        state = self.game.state
        first = next(t for t in state['turns'] if t['kind'] == 'keep')
        dice = [(l['speaker'], l['zh']) for l in first['lines'] if l.get('dice')]
        self.assertEqual([who for who, _ in dice], ['deepseek', 'gpt'])
        self.assertIn('（阿澄）', dice[0][1])
        self.assertIn('HP -2', dice[1][1])
        self.assertEqual(state['sheet']['hp'], state['sheet']['hp_max'] - 2)
        self.assertIsNone(state['pending'])
        result = self.prompts('claude', '主持人・判定之後')[0][1]['判定與數值']
        self.assertIn('阿澄：', result)
        self.assertIn('湊：', result)
        self.assertNotIn('user', result)
        # The keeper spoke twice in a row there; the players' order is unbroken.
        self.assertEqual([who for who, kind in self.turns() if kind == 'act'], ['gpt', 'deepseek'] * 8)

    def test_a_tag_without_a_player_id_is_sent_back(self):
        self.script.keeper = [fixture.blocks(3) + '\n<roll who="user" skill="目星"/>',
                              fixture.blocks(3) + '\n<roll who="gpt" skill="目星"/>']
        with patch.object(self.game.rng, 'randint', return_value=50):
            self.start()
        retry = self.prompts('claude', '主持人・一般回合')[1][1]['本回合任務']
        self.assertIn('who="gpt" 或 who="deepseek"', retry)

    def test_the_ending_names_both_fates_and_three_talk_it_over(self):
        self.script.keeper = [fixture.blocks(5) + '\n<end gpt="生還"/>',
                              fixture.blocks(5) + '\n<end gpt="生還" deepseek="失蹤"/>']
        self.start()
        state = self.game.state
        self.assertEqual((state['status'], state['stage']), ('done', 'done'), state.get('error'))
        self.assertEqual(state['fates'], {'guest': '生還', 'user': '失蹤'})
        self.assertEqual(state['outcome'], '湊（GPT）：生還；阿澄（DEEPSEEK）：失蹤')
        self.assertEqual(self.game.view()['state']['fates'], {'guest': '生還', 'second': '失蹤'})
        talks = [who for who, kind in self.turns() if kind == 'talk']
        self.assertEqual(talks, ['gpt', 'deepseek', 'claude'] * (TALK_TURNS // 3))
        self.assertTrue(self.game.over(state))
        self.assertEqual(self.table.records['own-1']['finished'], 1)
        with self.assertRaises(HTTPException):
            self.game.resume({'length': 'short'})

    def test_one_who_falls_leaves_the_other_playing(self):
        self.script.keeper = [fixture.blocks(3) + '\n<hp who="gpt" change="-99"/>']
        self.start()
        acts = [who for who, kind in self.turns() if kind == 'act']
        self.assertEqual(acts, ['gpt', 'deepseek'] + ['deepseek'] * 7)
        self.assertEqual(self.game.moves(self.game.state), 8)
        _, data = self.prompts('deepseek', '玩家的回合')[-1]
        self.assertIn('已退場', data['探索者們']['湊（GPT扮演）'])
        self.assertIn('只有你行動', data['本回合任務'])

    def test_both_down_lands_the_ending(self):
        self.script.keeper = [fixture.blocks(3) + '\n<hp who="both" change="-99"/>',
                              fixture.blocks(5) + '\n<end gpt="死亡" deepseek="死亡"/>']
        self.start()
        self.assertEqual(self.game.state['stage'], 'done', self.game.state.get('error'))
        self.assertIn('兩位探索者都退場了', self.prompts('claude', '主持人・判定之後')[0][1]['本回合任務'])

    def test_the_next_episode_goes_on_with_all_three(self):
        self.start()
        self.game.resume({'next': True})
        self.wait()
        state = self.game.state
        self.assertEqual((state['episode'], state['stage']), (2, 'recess'))
        second = [(who, kind) for (who, kind), t in zip(self.turns(), state['turns']) if t['episode'] == 2]
        self.assertEqual(second[:3], [('claude', 'episode'), ('gpt', 'act'), ('deepseek', 'act')])
        self.assertEqual(self.game.moves(state), 16)

    def test_the_goodbye_knows_who_else_played(self):
        self.start()
        self.game.heard({'heard': 6})
        note = self.game.played('gpt')
        self.assertTrue(note['trio'])
        self.assertEqual(note['game']['另一位玩家'], 'DEEPSEEK，扮演 阿澄（醫生）')
        self.assertIsNone(self.game.played('deepseek'))

    def test_a_busy_table_next_door_blocks_it(self):
        other = type('Other', (), {'state': {'status': 'writing'}, 'mode': 'autotrpg'})()
        self.game.other = lambda: (None, other)
        with self.assertRaises(HTTPException) as caught:
            self.game.start({'guest': 'gpt', 'second': 'deepseek', 'source': 'saved', 'scenario': 'own-1', 'length': 'short'})
        self.assertEqual(caught.exception.detail['code'], 'table_busy')


    # ---- fights ---------------------------------------------------------------------------------
    FIGHT = ('\n<foe id="g1" name="食屍鬼甲" hp="6" armor="1"/>\n<strike by="g1" who="deepseek" chance="45" damage="1d6"/>'
             '\n<attack who="gpt" on="g1" skill="格鬥" damage="1d3+1d4"/>')

    def test_a_round_of_blows_is_thrown_at_once_and_told_to_the_keeper(self):
        self.script.keeper = [fixture.blocks(3) + self.FIGHT,
                              fixture.blocks(3) + '\n<attack who="gpt" on="g1" skill="格鬥"/>']
        with patch.object(self.game.rng, 'randint', return_value=3):
            self.start()
        state = self.game.state
        first = next(t for t in state['turns'] if t['kind'] == 'keep')
        dice = [(l['speaker'], l['zh']) for l in first['lines'] if l.get('dice')]
        # The foe hits, she dodges; then a critical blow fells it (3+4, one off for armor).
        self.assertEqual([who for who, _ in dice], ['claude', 'deepseek', 'gpt'])
        self.assertIn('食屍鬼甲 −6（倒下）（湊）', dice[2][1])
        self.assertEqual(first['foes'], [{'name': '食屍鬼甲', 'state': '倒下'}])
        task = self.prompts('claude', '主持人・判定之後')[0][1]
        self.assertIn('食屍鬼甲 HP 6 → 0', task['判定與數值'])
        self.assertIn('阿澄 閃避', task['判定與數值'])
        self.assertIn('g1', ''.join(task['場上的對手']))
        # Describing the round is not another round: the blow in that reply is not thrown, and with
        # nobody standing the table is cleared.
        result = next(t for t in state['turns'] if t['kind'] == 'result')
        self.assertFalse([l for l in result['lines'] if l.get('dice')])
        self.assertEqual((result['foes'], state['foes']), ([], []))
        self.assertEqual([who for who, kind in self.turns() if kind == 'act'], ['gpt', 'deepseek'] * 8)
        view = json.dumps(self.game.view()['state'], ensure_ascii=False)
        self.assertNotIn('"armor"', view)
        self.assertNotIn('hp_max": 6', view)

    def test_players_see_who_stands_there_but_not_the_numbers(self):
        self.script.keeper = [fixture.blocks(3) + '\n<foe id="g1" name="食屍鬼甲" hp="13"/>']
        self.start()
        _, data = self.prompts('gpt', '玩家的回合')[1]
        self.assertEqual(data['場上的對手'], ['食屍鬼甲：沒受傷'])
        keep = self.prompts('claude', '主持人・一般回合')[1][1]
        self.assertIn('這一輪照「戰鬥」處理', keep['本回合任務'])
        self.assertEqual(list(keep['場上的對手'].values()), ['HP 13/13　裝甲 0'])

    def test_a_bad_fight_tag_is_sent_back_with_the_reason(self):
        self.script.keeper = [fixture.blocks(3) + '\n<attack who="gpt" on="g1" skill="格鬥"/>', fixture.blocks(3)]
        self.start()
        retry = self.prompts('claude', '主持人・一般回合')[1][1]['本回合任務']
        self.assertIn('先用 <foe> 讓她上場', retry)

    def test_a_great_fright_may_break_her_for_a_few_rounds(self):
        self.script.keeper = [fixture.blocks(3) + '\n<sancheck who="gpt" loss="0/6"/>']
        # The check fails (90), she understands what she saw (靈感 70 against 40), and it lasts 1d4 (2) + 1 rounds.
        self.game.rng = Dice(90, 40, 2, 50)
        self.start()
        state = self.game.state
        first = next(t for t in state['turns'] if t['kind'] == 'keep')
        dice = [l['zh'] for l in first['lines'] if l.get('dice')]
        self.assertIn('SAN −6', dice[0])
        self.assertEqual(dice[1], '🎲 靈感（70）→ 40　成功　一時的狂氣（湊）')
        self.assertEqual(state['sheet']['mad_until'], 4)
        told = self.prompts('claude', '主持人・判定之後')[0][1]['判定與數值']
        self.assertIn('陷入一時的狂氣，到第 4 輪結束為止', told)
        acts = self.prompts('gpt', '玩家的回合')
        self.assertEqual(['狂氣' in data['本回合任務'] for _, data in acts[:6]], [False, True, True, True, False, False])
        self.assertIn('一時的狂氣（到第 4 輪結束）', acts[1][1]['探索者們']['湊（你扮演）'])
        self.assertIn('一時的狂氣', self.prompts('deepseek', '玩家的回合')[1][1]['探索者們']['湊（GPT扮演）'])
        self.assertNotIn('mad_until', json.dumps(self.game.view()['state'], ensure_ascii=False))

    def test_a_fright_she_does_not_grasp_or_a_small_one_leaves_her_whole(self):
        for loss, dice, lines in (('0/6', (90, 80, 50), 2), ('0/4', (90, 50), 1)):
            with self.subTest(loss=loss):
                self.script.keeper = [fixture.blocks(3) + f'\n<sancheck who="gpt" loss="{loss}"/>']
                self.game.rng = Dice(*dice)
                self.start()
                state = self.game.state
                first = next(t for t in state['turns'] if t['kind'] == 'keep')
                self.assertEqual(len([l for l in first['lines'] if l.get('dice')]), lines)
                self.assertNotIn('mad_until', state['sheet'])
                self.game.discard()

    def test_the_sheet_lists_what_she_carries(self):
        self.start()
        system, data = self.prompts('gpt', '探索者登場')[0]
        self.assertIn('帶著：日本刀', data['可以選的職業']['劍士'])
        self.assertNotIn('帶著', data['可以選的職業']['醫生'])
        system, _ = self.prompts('claude', '主持人・一般回合')[0]
        self.assertEqual(system.count('身上的武器：徒手（格鬥'), 2)
        system, _ = self.prompts('deepseek', '玩家的回合')[0]
        self.assertEqual(system.count('身上的武器：徒手'), 1)

    def test_both_felled_in_a_fight_end_the_game(self):
        blows = ''.join(f'\n<strike by="g1" who="{who}" chance="90" damage="99" dodge="no"/>' for who in ('gpt', 'deepseek'))
        self.script.keeper = [fixture.blocks(3) + '\n<foe id="g1" name="黑山羊幼仔" hp="31"/>' + blows,
                              fixture.blocks(5) + '\n<end gpt="死亡" deepseek="死亡"/>']
        with patch.object(self.game.rng, 'randint', return_value=50):
            self.start()
        state = self.game.state
        self.assertEqual((state['sheet']['hp'], state['user_sheet']['hp']), (0, 0))
        self.assertIn('都退場了', self.prompts('claude', '主持人・判定之後')[0][1]['本回合任務'])
        self.assertEqual(state['fates'], {'guest': '死亡', 'user': '死亡'})


if __name__ == '__main__':
    unittest.main()
