"""Offline three-person table integration with scripted, independent providers."""
import json
from pathlib import Path
import threading
import unittest
from unittest.mock import patch

import test_autotrpg as fixture
from fastapi import HTTPException
import autotrpg
from party import PartyTrpg
from table_seats import TWO_SEATS, spec_drift, two_seat_spec
from scenario_players import written_for
from test_trpg import Fixed


class Script(fixture.Script):
    def __init__(self):
        super().__init__()
        self.notes = ''

    def __call__(self, providers, claude, speaker, mode, system, prompt, timeout, owner=None, **kwargs):
        data = json.loads(prompt)
        task = data.get('本回合任務', '')
        if '整理已公開的跑團經過' in system:
            self.calls.append((speaker, mode, system, prompt))
            return '兩位探索者找到門上的刻痕，暫停在走廊。'
        if task.startswith('主持人') and not task.startswith(('主持人・開場', '主持人・下一集')):
            self.calls.append((speaker, mode, system, prompt))
            if self.keeper:
                return self.keeper.pop(0)
            if owner.pausing(owner.state):
                return fixture.blocks(4) + '\n<pause/>'
            return fixture.blocks(3) + '\n<memo>MEMO_SECRET</memo>'
        reply = super().__call__(providers, claude, speaker, mode, system, prompt, timeout, owner=owner, **kwargs)
        if task.startswith('玩家的回合') and self.notes:
            reply += f'\n<note>{self.notes}</note>'
        return reply


class TwoSeatSpecTests(unittest.TestCase):
    def test_the_scenario_spec_still_has_every_phrase_the_two_seat_version_rewrites(self):
        spec = (Path(__file__).resolve().parents[3] / '.claude/skills/ai-story/trpg-scenario.md').read_text(encoding='utf-8')
        self.assertEqual(spec_drift(spec), [])
        rewritten = two_seat_spec(spec)
        for old, new in TWO_SEATS:
            self.assertNotIn(old, rewritten)
            self.assertIn(new, rewritten)


class PartyTests(unittest.TestCase):
    def setUp(self):
        fixture.AutoTrpgTests.setUp(self)
        self.table.records['own-1']['players'] = written_for(2)
        self.script = Script()
        p = patch.object(autotrpg, 'speak_once', self.script)
        p.start()
        self.addCleanup(p.stop)

    def make(self):
        return PartyTrpg(self.ctx['claude'].cfg, lambda ident: self.ctx[ident], list(fixture.IDS), None,
                         table=lambda: self.table, visit=lambda: self.visit)

    def start(self, **body):
        self.game.start({'guest': 'gpt', 'source': 'saved', 'scenario': 'own-1',
                         'occupation': '醫生', 'name': '阿明', 'length': 'short', **body})
        self.wait()

    def wait(self):
        self.game.worker.join(5)
        self.assertFalse(self.game.worker.is_alive())
        self.assertNotEqual(self.game.state['status'], 'failed', self.game.state.get('error'))

    def act(self, text='我調查另一扇門'):
        self.game.act({'text': text})
        self.wait()

    def test_full_round_waits_for_user_and_resolves_both_together(self):
        self.start()
        self.assertEqual([(t['speaker'], t['kind']) for t in self.game.state['turns']],
                         [('gpt', 'intro'), ('claude', 'opening'), ('gpt', 'act')])
        self.assertEqual((self.game.state['stage'], self.game.state['status']), ('user', 'waiting'))
        self.act()
        turns = self.game.state['turns']
        self.assertEqual([t['kind'] for t in turns[-3:]], ['user', 'keep', 'act'])
        self.assertEqual(self.game.moves(self.game.state), 1)
        keeper = json.loads(next(p for sp, _, _, p in self.script.calls if sp == 'claude' and '主持人・一般回合' in p))
        self.assertIn('我調查另一扇門', keeper['至今的經過'])
        self.assertIn('打開', keeper['至今的經過'])
        self.assertEqual(self.game.state['stage'], 'user')

    def test_keeper_choices_wait_for_the_users_turn_and_go_with_it(self):
        self.start()
        self.assertEqual(self.game.view()['state']['choices'], [])
        self.script.keeper = [fixture.blocks(3) + '\n<choices>去問老闆| 看看車牌 |跟她一起進去|第四個不收</choices>',
                              fixture.blocks(3) + '\n<roll who="user" skill="醫學"/>\n<choices>不該出現</choices>']
        self.act()
        shown = self.game.view()['state']
        self.assertEqual((shown['stage'], shown['choices']), ('user', ['去問老闆', '看看車牌', '跟她一起進去']))
        self.assertNotIn('去問老闆', ' '.join(l['zh'] for t in shown['turns'] for l in t['lines']))
        # A pressed choice is an ordinary action; while a roll is asked of the user none are offered.
        self.act('去問老闆')
        shown = self.game.view()['state']
        self.assertEqual((shown['stage'], shown['choices']), ('rolls', []))

    def test_talking_it_over_with_the_guest_keeps_the_users_turn(self):
        self.start()
        self.script.keeper = [fixture.blocks(3) + '\n<choices>去問老闆|看看車牌</choices>']
        self.act()
        self.script.bad = {'商量': fixture.block(zh='我覺得先問老闆比較好。')}
        before = self.game.moves(self.game.state)
        self.game.ask({'text': '要不要分頭走？'})
        self.wait()
        state = self.game.state
        self.assertEqual([(t['speaker'], t['kind']) for t in state['turns'][-2:]], [('user', 'ask'), ('gpt', 'consult')])
        shown = self.game.view()['state']
        # Still his turn, with the keeper's suggestions and one more chance to ask.
        self.assertEqual((shown['stage'], shown['status'], shown['choices'], shown['asks_left']),
                         ('user', 'waiting', ['去問老闆', '看看車牌'], 1))
        self.assertEqual(self.game.moves(state), before)
        task = json.loads(self.script.calls[-1][3])['本回合任務']
        self.assertIn('要不要分頭走？', task)
        self.assertNotIn('SECRET', self.script.calls[-1][2] + self.script.calls[-1][3])
        self.game.ask({'text': '那我去看車牌'})
        self.wait()
        with self.assertRaises(HTTPException) as caught:
            self.game.ask({'text': '再問一次'})
        self.assertEqual(caught.exception.status_code, 409)
        self.script.bad = {}
        self.act('去問老闆')
        keeper = json.loads(next(p for sp, _, _, p in reversed(self.script.calls) if sp == 'claude'))
        self.assertIn('使用者｜（商量）要不要分頭走？', keeper['至今的經過'])
        self.assertIn('｜（商量）我覺得先問老闆比較好。', keeper['至今的經過'])
        self.assertEqual(self.game.moves(state), before + 1)
        self.assertEqual(self.game.view()['state']['asks_left'], 2)

    def test_two_rolls_wait_until_the_user_dice_arrive(self):
        self.start()
        self.game.rng = Fixed(3, 80)
        self.script.keeper = [fixture.blocks(3) + '\n<roll who="guest" skill="觀察"/><roll who="user" skill="醫學"/>']
        self.act()
        state = self.game.state
        self.assertEqual(state['stage'], 'rolls')
        self.assertEqual(self.game.view()['state']['pending'], {'label': '醫學', 'target': 75})
        self.assertIn('目標 70，擲出 3', state['told'])
        before = len(self.script.calls)
        view = json.dumps(self.game.view(), ensure_ascii=False)
        self.assertNotIn('擲出 80', view)
        self.game.roll()
        self.wait()
        self.assertEqual(self.script.calls[before][0], 'claude')
        prompt = json.loads(self.script.calls[before][3])
        self.assertIn('guest：', prompt['判定與數值'])
        self.assertIn('user：', prompt['判定與數值'])
        self.assertIn('目標 75，擲出 80', prompt['判定與數值'])
        dice = [l for t in state['turns'] for l in t['lines'] if l.get('dice') and l['zh'].startswith('🎲')]
        self.assertEqual([l['speaker'] for l in dice], ['gpt', 'user'])
        self.assertEqual(self.game.moves(state), 1)

    def test_typing_instead_of_rolling_voids_only_user_request(self):
        self.start()
        self.game.rng = Fixed(45)
        self.script.keeper = [fixture.blocks(3) + '\n<roll who="guest" skill="觀察"/><roll who="user" skill="醫學"/>']
        self.act()
        before = len(self.script.calls)
        self.act('等等，我先問客人')
        prompt = json.loads(self.script.calls[before][3])
        self.assertIn('判定作廢', prompt['判定與數值'])
        self.assertIn('擲出 45', prompt['判定與數值'])
        self.assertIn('等等，我先問客人', prompt['至今的經過'])
        self.assertEqual(self.game.moves(self.game.state), 1)
        self.assertIsNone(self.game.view()['state']['pending'])

    def test_pass_is_a_recorded_unspoken_user_line(self):
        self.start()
        self.game.act(passing=True)
        self.wait()
        turn = next(t for t in self.game.state['turns'] if t['kind'] == 'pass')
        self.assertEqual(turn['lines'][0]['zh'], '（這一輪先看著，沒有行動。）')
        self.assertTrue(turn['lines'][0]['dice'])
        self.assertEqual(turn['speaker'], 'user')

    def test_guest_out_leaves_user_in_play(self):
        self.start()
        self.script.keeper = [fixture.blocks(3) + '\n<hp who="guest" change="-99"/>']
        self.act()
        before = sum(t['kind'] == 'act' for t in self.game.state['turns'])
        self.assertEqual(self.game.state['stage'], 'user')
        self.act()
        self.assertEqual(sum(t['kind'] == 'act' for t in self.game.state['turns']), before)
        self.assertEqual(self.game.moves(self.game.state), 2)
        self.assertEqual(self.game.state['sheet']['hp'], 0)

    def test_user_out_never_waits_for_action(self):
        self.start()
        self.script.keeper = [fixture.blocks(3) + '\n<san who="user" change="-99"/>']
        self.act()
        self.assertEqual(self.game.state['user_sheet']['san'], 0)
        self.assertEqual(self.game.state['stage'], 'recess')
        self.assertGreaterEqual(self.game.moves(self.game.state), 8)
        with self.assertRaises(HTTPException):
            self.game.act({'text': '再行動'})

    def test_both_sanity_requests_and_per_seat_roll_limit(self):
        self.start()
        self.game.rng = Fixed(99, 2, 10)
        self.script.keeper = [fixture.blocks(3) + '\n<sancheck who="both" loss="0/1d3"/><roll who="guest" skill="觀察"/>']
        self.act()
        self.assertEqual(self.game.state['sheet']['san'], 58)
        self.assertEqual(self.game.state['stage'], 'rolls')
        self.game.roll()
        self.wait()
        self.assertEqual(self.game.state['user_sheet']['san'], 70)
        self.assertEqual(self.game.state['stage'], 'user')

    def test_episode_recap_continuation_and_persisted_record(self):
        self.start()
        state = self.game.state
        state['budget'] = 1
        self.act()
        self.assertEqual((state['stage'], state['status']), ('recess', 'resting'))
        self.assertEqual([t['kind'] for t in state['turns'][-2:]], ['chat', 'chat'])
        self.assertEqual(self.game.view()['state']['recaps'][0]['episode'], 1)
        old = 'OLD_EPISODE_LINE'
        state['turns'][1]['lines'][0]['zh'] = old
        before = len(self.script.calls)
        self.game.resume({'next': True})
        self.wait()
        prompt = json.loads(self.script.calls[before][3])
        self.assertIn('兩位探索者找到門上的刻痕', prompt['至今的經過'])
        self.assertNotIn(old, prompt['至今的經過'])
        self.assertEqual((state['episode'], state['stage']), (2, 'user'))
        self.assertTrue(self.game.record_path(state['id']).is_file())
        again = self.make()
        self.assertEqual(again.state['recaps'], state['recaps'])

    def test_secrets_and_player_notes_stay_in_their_own_prompts(self):
        self.script.notes = 'PLAYER_NOTE_PRIVATE'
        self.start()
        self.act()
        state = self.game.state
        self.assertEqual(state['player_note'], 'PLAYER_NOTE_PRIVATE')
        self.assertIn('PLAYER_NOTE_PRIVATE', self.script.calls[-1][3])
        for speaker, mode, system, prompt in self.script.calls:
            if system.startswith('你在替一場桌上角色扮演做準備'):
                continue
            if speaker == 'claude':
                self.assertNotIn('PLAYER_NOTE_PRIVATE', system + prompt)
                self.assertNotIn('PERSONA_gpt', system)
            else:
                self.assertNotIn('SECRET', system + prompt)
                self.assertNotIn('MEMO_SECRET', system + prompt)
                self.assertNotIn('PERSONA_claude', system)
            self.assertIn(f'PERSONA_{speaker}', system)
            self.assertEqual(mode, 'trpg')
        payload = json.dumps(self.game.view(), ensure_ascii=False)
        for secret in ('SECRET', 'MEMO_SECRET', 'PLAYER_NOTE_PRIVATE'):
            self.assertNotIn(secret, payload)

    def test_separate_fates_and_open_ended_table_talk(self):
        self.start()
        self.script.keeper = [fixture.blocks(5) + '\n<end guest="失蹤" user="生還"/>']
        self.act()
        state = self.game.state
        self.assertEqual(state['fates'], {'guest': '失蹤', 'user': '生還'})
        self.assertEqual([t['kind'] for t in state['turns'][-2:]], ['talk', 'talk'])
        self.assertEqual((state['stage'], state['status']), ('conversation', 'waiting'))
        # Waiting for the listener's word after the ending is a finished game, not one to play on.
        self.assertTrue(self.game.records()[0]['finished'])
        self.game.heard({'heard': sum(len(t['lines']) for t in state['turns'])})
        played = self.game.played('gpt')
        self.assertTrue(played['party'])
        self.assertIn('跑到結局', played['game']['進度'])
        self.assertIn('阿明（醫生）', played['game']['使用者的探索者'])
        self.assertTrue(self.visit['party'])
        self.act('另一扇門裡是什麼？')
        self.assertEqual([t['speaker'] for t in state['turns'][-3:]], ['user', 'gpt', 'claude'])
        self.assertEqual(state['stage'], 'conversation')

    def test_keeper_offers_things_to_talk_about_after_the_ending(self):
        self.start()
        self.script.keeper = [fixture.blocks(5) + '\n<end guest="失蹤" user="生還"/>']
        self.script.bad = {'感想': fixture.block() + '\n<choices>另一扇門裡是什麼|她後來怎麼了</choices>'}
        self.act()
        host_task = json.loads(next(p for sp, _, _, p in reversed(self.script.calls) if sp == 'claude'))['本回合任務']
        guest_task = json.loads(next(p for sp, _, _, p in reversed(self.script.calls) if sp == 'gpt'))['本回合任務']
        self.assertIn('<choices>', host_task)
        self.assertNotIn('<choices>', guest_task)
        shown = self.game.view()['state']
        self.assertEqual((shown['stage'], shown['choices']), ('conversation', ['另一扇門裡是什麼', '她後來怎麼了']))
        self.assertNotIn('另一扇門裡是什麼', ' '.join(l['zh'] for t in shown['turns'] for l in t['lines']))
        # A pressed topic is an ordinary message; the next pair brings its own, or none.
        self.script.bad = {}
        self.act('另一扇門裡是什麼')
        shown = self.game.view()['state']
        self.assertEqual((shown['stage'], shown['choices']), ('conversation', []))

    def test_gates_at_auto_party_and_solo_entry_before_creating_game(self):
        self.table.records['own-1']['players'] = written_for(1)
        with self.assertRaises(HTTPException) as caught:
            self.start()
        self.assertEqual(caught.exception.status_code, 409)
        self.assertIsNone(self.game.state)
        self.table.records['own-1']['players'] = {**written_for(2), 'secret': True}
        with self.assertRaises(HTTPException):
            self.start()
        self.table.records['own-1']['players'] = written_for(2)
        auto = fixture.AutoTrpg(self.ctx['claude'].cfg, lambda ident: self.ctx[ident], list(fixture.IDS), None,
                               table=lambda: self.table, visit=lambda: self.visit)
        with self.assertRaises(HTTPException) as caught:
            auto.start({'guest': 'gpt', 'source': 'saved', 'scenario': 'own-1'})
        self.assertEqual(caught.exception.detail['code'], 'players_mismatch')
        self.assertIsNone(auto.state)
        self.assertNotIn('plays', self.table.records['own-1'])

    def test_one_party_and_mutual_exclusion_with_auto(self):
        self.start()
        with self.assertRaises(HTTPException):
            self.start()
        auto = fixture.AutoTrpg(self.ctx['claude'].cfg, lambda ident: self.ctx[ident], list(fixture.IDS), None,
                               table=lambda: self.table, visit=lambda: self.visit,
                               other=lambda: self.game)
        with self.assertRaises(HTTPException):
            auto.start({'guest': 'gpt', 'source': 'original'})
        self.game.discard()
        auto.state = {'status': 'writing'}
        self.game.other = lambda: auto
        with self.assertRaises(HTTPException):
            self.start()

    def test_guest_must_have_arrived_and_rules_are_party_specific(self):
        self.visit['status'] = 'arriving'
        with self.assertRaises(HTTPException):
            self.start()
        self.assertIsNone(self.game.state)

    def test_pending_san_chance_stays_fixed_and_loss_uses_current_san(self):
        self.start()
        self.script.keeper = [fixture.blocks(3) + '\n<sancheck who="user" loss="0/1d3"/><san who="user" change="-10"/>']
        self.act()
        self.assertEqual(self.game.view()['state']['pending']['target'], 70)
        self.assertEqual(self.game.state['user_sheet']['san'], 60)
        self.game.rng = Fixed(80, 2)
        self.game.roll()
        self.wait()
        self.assertEqual(self.game.state['user_sheet']['san'], 58)
        user_dice = next(t for t in self.game.state['turns'] if t['kind'] == 'dice')
        self.assertIn('SAN 檢定（70）→ 80', user_dice['lines'][0]['zh'])

    def test_long_game_does_not_end_at_the_auto_tables_total_move_cap(self):
        self.start()
        self.game.state.update(rounds=155, budget=200)
        self.act()
        self.assertEqual(self.game.state['stage'], 'user')
        self.assertEqual(self.game.moves(self.game.state), 156)
        self.assertFalse(self.game.state.get('fates'))

    def test_recap_receives_only_public_log_and_is_shown_at_next_episode(self):
        self.script.notes = 'PLAYER_NOTE_PRIVATE'
        self.start()
        self.game.state['budget'] = 1
        self.act()
        call = next(c for c in self.script.calls if '整理已公開的跑團經過' in c[2])
        for secret in ('SECRET', 'MEMO_SECRET', 'PLAYER_NOTE_PRIVATE'):
            self.assertNotIn(secret, call[2] + call[3])
        self.game.resume({'next': True})
        self.wait()
        turn = next(t for t in self.game.state['turns'] if t['kind'] == 'episode')
        self.assertTrue(turn['lines'][0]['recap'])
        self.assertTrue(turn['lines'][0]['dice'])
        self.assertIn('第 1 集前情提要', turn['lines'][0]['zh'])

    def test_both_out_ends_without_another_action_from_either_seat(self):
        self.start()
        self.script.keeper = [fixture.blocks(5) + '\n<hp who="both" change="-99"/>']
        self.act()
        self.assertEqual(self.game.state['stage'], 'conversation')
        self.assertEqual(self.game.state['fates'], {'guest': '倒下', 'user': '倒下'})
        self.assertEqual(sum(t['kind'] == 'act' for t in self.game.state['turns']), 1)

    def test_public_http_routes_wait_act_roll_and_stop_without_a_live_server(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        app = FastAPI()
        self.game.routes(app)
        client = TestClient(app)
        self.table.records['own-1']['players'] = written_for(1)
        body = {'guest': 'gpt', 'source': 'saved', 'scenario': 'own-1', 'occupation': '醫生'}
        rejected = client.post('/api/party/start', json=body)
        self.assertEqual(rejected.status_code, 409)
        self.assertEqual(rejected.json()['detail']['code'], 'players_mismatch')
        self.assertIsNone(self.game.state)
        self.table.records['own-1']['players'] = written_for(2)
        self.assertEqual(client.post('/api/party/start', json=body).status_code, 200)
        self.wait()
        self.assertEqual(client.get('/api/party/state').json()['state']['status'], 'waiting')
        self.assertEqual(client.post('/api/party/roll').status_code, 409)
        self.assertEqual(client.post('/api/party/pass').status_code, 200)
        self.wait()
        self.assertEqual(client.post('/api/party/act', json={'text': '我敲門'}).status_code, 200)
        self.wait()
        self.assertEqual(client.post('/api/party/stop').status_code, 200)
        self.assertEqual(client.delete('/api/party').status_code, 200)
        self.assertIsNone(client.get('/api/party/state').json()['state'])


if __name__ == '__main__':
    unittest.main()
