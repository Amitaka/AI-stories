"""A scenario played again: who remembers the last table, and what each of them is shown."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_autotrpg as fixture
import test_trio
import autotrpg
import table_before

LOOK = ('經過：調查了走廊與地下室。\n結局：湊一個人下地下室，被拖進黑暗裡。\n'
        '主持人揭露的事：鑰匙一直在管理員身上。\n下次想怎麼做：GPT 說下次不要一個人下去。')


class Script(fixture.Script):
    def __init__(self):
        super().__init__()
        self.looks = []
        self.name = '湊|ミナト'

    def __call__(self, providers, claude, speaker, mode, system, prompt, timeout, **kwargs):
        if '整理成四段' in system:
            self.looks.append(prompt)
            return LOOK
        if '探索者登場' in prompt:
            self.calls.append((speaker, mode, system, prompt))
            return fixture.block() + f'\n<pc occupation="偵探" name="{self.name}"/>'
        return super().__call__(providers, claude, speaker, mode, system, prompt, timeout, **kwargs)


class ReplayTests(fixture.AutoTrpgTests):
    """The auto table's own tests run again here too: none of them may notice the look back."""

    def setUp(self):
        super().setUp()
        self.script = Script()
        patcher = patch.object(autotrpg, 'speak_once', self.script)
        patcher.start()
        self.addCleanup(patcher.stop)

    def call(self, speaker, task):
        return [(system, json.loads(prompt)) for who, _, system, prompt in self.script.calls
                if who == speaker and prompt.startswith('{') and json.loads(prompt).get('本回合任務', '').startswith(task)][-1]

    def test_the_first_game_of_a_scenario_knows_no_last_time(self):
        self.finish('20260101-table-000001')
        self.assertIsNone(self.game.state['before'])
        self.assertEqual(self.script.looks, [])
        for speaker, task in (('gpt', '探索者登場'), ('claude', '主持人・開場')):
            system, data = self.call(speaker, task)
            self.assertNotIn('## 這份劇本', system)
            self.assertNotIn('跑過', data['本回合任務'])

    def test_both_remember_the_last_table_when_the_scenario_is_played_again(self):
        self.finish('20260101-table-000001')
        self.finish('20260101-table-000002')
        # Only what was said aloud is looked back on, and the afterword is marked as such.
        look, = self.script.looks
        self.assertNotIn('SECRET', look)
        self.assertIn('（感想）', look)
        system, data = self.call('gpt', '探索者登場')
        for text in ('這份劇本你跑過', 'CLAUDE 主持', '你的探索者：湊（偵探）', '活著離開', '被拖進黑暗裡',
                     '玩家的你知道，這次的探索者不知道）：鑰匙一直在管理員身上', '可以再讓她來'):
            self.assertIn(text, system)
        self.assertNotIn('SECRET', system)
        self.assertIn('這份劇本你跑過：照', data['本回合任務'])
        system, data = self.call('claude', '主持人・開場')
        for text in ('這份劇本這一桌有人跑過', '上次那一團（你主持的）', 'GPT的探索者：湊（偵探）',
                     '你在感想時已經對玩家揭露的事：鑰匙一直在管理員身上', '跑過這份劇本的玩家：GPT'):
            self.assertIn(text, system)
        self.assertIn('再挑戰', data['本回合任務'])
        # It stays in every later turn of theirs, and never reaches the page.
        self.assertIn('這份劇本你跑過', self.call('gpt', '玩家的回合')[0])
        self.assertNotIn('before', self.game.view()['state'])
        self.assertNotIn('管理員身上', json.dumps([self.game.view(), self.game.records()], ensure_ascii=False))

    def test_a_look_back_is_written_once_and_goes_with_its_record(self):
        self.finish('20260101-table-000001')
        self.finish('20260101-table-000002')
        self.finish('20260101-table-000003')
        # The second game was looked back on for the third; the first was not written again.
        self.assertEqual(len(self.script.looks), 2)
        self.assertEqual([g['id'] for g in self.game.state['before']['games']],
                         ['20260101-table-000002', '20260101-table-000001'])
        system, _ = self.call('gpt', '探索者登場')
        self.assertIn('### 上次那一團', system)
        self.assertIn('### 更早的一團', system)
        kept = self.game.dir / 'lookbacks' / '20260101-table-000001.json'
        self.assertTrue(kept.is_file())
        self.game.remove('20260101-table-000001')
        self.assertFalse(kept.exists())

    def test_an_investigator_who_did_not_come_back_is_not_played_again(self):
        self.finish('20260101-table-000001')
        self.game.state['outcome'] = '死亡'
        self.game.save()
        with patch.object(autotrpg, 'new_id', lambda: '20260101-table-000002'):
            self.play()
        state = self.game.state
        self.assertEqual(state['status'], 'failed')
        self.assertIn('已經不在了', state['error'])
        system, _ = self.call('gpt', '探索者登場')
        self.assertIn('已經不在了：這次另做一位新的探索者', system)
        self.script.name = '阿澄|スミ'
        self.game.resume()
        self.game.worker.join(10)
        self.assertEqual((self.game.state['status'], self.game.state['sheet']['name']), ('done', '阿澄'))

    def test_a_look_back_that_fails_still_tells_who_played_and_how_it_ended(self):
        self.finish('20260101-table-000001')
        with patch.object(table_before, 'sections', lambda text: None):
            self.finish('20260101-table-000002')
        system, _ = self.call('gpt', '探索者登場')
        self.assertIn('你的探索者：湊（偵探）', system)
        self.assertIn('細節你記不清楚了', system)


class TrioReplayTests(unittest.TestCase):
    """The two players of a table that was wiped out sit down to the same scenario again."""
    setUp, make, start, wait, prompts = (test_trio.TrioTests.__dict__[name] for name in ('setUp', 'make', 'start', 'wait', 'prompts'))

    def test_both_players_remember_being_wiped_out(self):
        self.script.keeper = [fixture.blocks(3) + '\n<hp who="both" change="-99"/>',
                              fixture.blocks(5) + '\n<end gpt="死亡" deepseek="死亡"/>']
        with patch.object(autotrpg, 'new_id', lambda: '20260101-table-000001'):
            self.start()
        self.assertEqual(self.game.state['status'], 'done')
        with patch.object(autotrpg, 'new_id', lambda: '20260101-table-000002'):
            self.game.start({'guest': 'gpt', 'second': 'deepseek', 'source': 'saved', 'scenario': 'own-1', 'length': 'short'})
            self.game.worker.join(10)
        state = self.game.state
        self.assertEqual(state['before']['played'], ['claude', 'deepseek', 'gpt'])
        # The script gives her the same name again, which the table does not take.
        self.assertEqual(state['status'], 'failed')
        self.assertIn('上次的探索者「湊」已經不在了', state['error'])
        system, data = self.prompts('gpt', '探索者登場')[-1]
        for text in ('這份劇本你跑過', '你的探索者：湊（偵探）', '下場：死亡——已經不在了', 'DEEPSEEK的探索者：阿澄（醫生）',
                     '上次你的探索者 湊 已經不在了：這次另做一位新的探索者'):
            self.assertIn(text, system)
        self.assertNotIn('沒跑過這份劇本', system)
        self.assertNotIn('SECRET', system)
        self.assertIn('這份劇本你跑過：照', data['本回合任務'])
        keeper = self.game.system(state, 'claude')
        self.assertIn('跑過這份劇本的玩家：GPT、DEEPSEEK。\n', keeper)
        self.assertIn('上次那一團（你主持的）', keeper)


class MemoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.libraries = {who: str(self.root / who) for who in ('claude', 'gpt', 'deepseek', 'gemini')}
        self.name = lambda ident: '使用者' if ident == 'user' else ident.upper()

    def record(self, owner, folder, game_id, **game):
        sheet = lambda name, hp: {'name': name, 'occupation': '偵探', 'hp': hp, 'hp_max': 10, 'san': 40, 'san_max': 50}
        data = {'id': game_id, 'host': owner, 'guest': 'claude', 'stage': 'done', 'scenario': {'kept': 'pixiv-5'},
                'sheet': sheet('湊', 0), 'outcome': '', 'turns': [
                    {'speaker': owner, 'kind': 'keep', 'episode': 1, 'lines': [{'zh': '門開了。'}]},
                    {'speaker': 'claude', 'kind': 'talk', 'episode': 1, 'lines': [{'zh': '早知道不開門。'}]}], **game}
        path = self.root / owner / '_trpg' / folder / 'records' / f'{game_id}.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        return sheet

    def gather(self, host, kept='pixiv-5'):
        return table_before.gather(self.libraries, host, {'id': 'new', 'scenario': {'kept': kept}}, self.name,
                                   lambda system, prompt: LOOK)

    def test_a_game_at_another_keepers_table_counts_for_those_who_sat_there(self):
        sheet = self.record('gpt', 'trio', '20260101-table-000001', second='deepseek', fates={'guest': '死亡', 'user': '生還'})
        self.record('gpt', 'trio', '20260101-table-000001', second='deepseek', fates={'guest': '死亡', 'user': '生還'},
                    user_sheet=sheet('阿澄', 6))
        before = self.gather('gemini')
        self.assertEqual(before['played'], ['claude', 'deepseek', 'gpt'])
        mine = table_before.player_text(before, 'claude', ['user'], self.name)
        for text in ('GPT 主持', '你的探索者：湊（偵探）', '下場：死亡——已經不在了', 'DEEPSEEK的探索者：阿澄',
                     '這一桌的使用者沒跑過這份劇本', '另做一位新的探索者'):
            self.assertIn(text, mine)
        self.assertEqual(table_before.gone_names(before, 'claude'), {'湊'})
        self.assertEqual(table_before.gone_names(before, 'deepseek'), set())
        # A keeper who was not there only knows that it was played and how it ended.
        hers = table_before.keeper_text(before, 'gemini', ['claude', 'user'], self.name)
        self.assertIn('GPT 主持，你不在場', hers)
        self.assertIn('跑過這份劇本的玩家：CLAUDE。沒跑過的：使用者', hers)
        self.assertNotIn('鑰匙', hers)
        # Whoever did not sit at it is told nothing, and a table of strangers to it has no section at all.
        self.assertEqual(table_before.player_text(before, 'gemini', ['claude'], self.name), '')
        self.assertEqual(table_before.keeper_text(before, 'gemini', ['user'], self.name), '')

    def test_the_one_who_kept_it_before_plays_without_giving_it_away(self):
        self.record('gpt', 'auto', '20260101-table-000001')
        mine = table_before.player_text(self.gather('claude'), 'gpt', ['user'], self.name)
        self.assertIn('上次那一團（你自己主持）', mine)
        self.assertIn('上次你是主持人，真相你讀過', mine)

    def test_only_a_finished_game_of_the_same_scenario_counts(self):
        self.record('gpt', 'auto', '20260101-table-000001', stage='recess')
        self.record('gpt', 'auto', '20260101-table-000002', scenario={'kept': 'pixiv-6'})
        self.record('gpt', 'auto', '20260101-table-000003', scenario={'kept': 'own-1'})
        self.assertIsNone(self.gather('claude'))
        # Her own scenario is the same one only on her own shelf.
        self.assertIsNone(self.gather('claude', 'own-1'))
        self.assertEqual([g['id'] for g in self.gather('gpt', 'own-1')['games']], ['20260101-table-000003'])

    def test_a_look_back_needs_its_four_paragraphs(self):
        self.assertEqual(table_before.sections(LOOK)['下次想怎麼做'], 'GPT 說下次不要一個人下去。')
        for bad in ('', '上次很慘。', '經過：走廊。\n<end/>', '結局：死了。'):
            self.assertIsNone(table_before.sections(bad))


if __name__ == '__main__':
    unittest.main()
