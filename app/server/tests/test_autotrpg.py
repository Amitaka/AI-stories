"""Offline AI 自動跑團 regressions: providers, pixiv, synthesis and all writes stay in fixtures."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi import HTTPException
import autotrpg
from scenario_players import gate, written_for
import pixiv
from autotrpg import CHAT_TURNS, LENGTHS, OVERTIME, TALK_TURNS, AutoTrpg, parse_choose, parse_intro, parse_keeper, spoken

ROOT = Path(__file__).resolve().parents[3]
IDS = ('claude', 'gpt')


def block(ja='廊下の奥で小さな音がした。', zh='走廊深處傳來小小的聲音。', emotion='worry'):
    return f'[{emotion}]\n{ja}\n{zh}'


def blocks(count, tag=''):
    return '\n\n'.join(block(ja=f'{tag}廊下の奥で音が{i}回した。', zh=f'{tag}走廊深處響了{i}次。') for i in range(count))


class Engine:
    audio_profile = 'voice'

    def __init__(self):
        self.requests = []

    def request(self, path, ja, emotion, priority):
        self.requests.append((path, ja))

    def drop(self, folder):
        pass


class Table:
    """The host's 跑團 table as the auto game uses it."""

    def __init__(self):
        self.records = {'own-1': {'id': 'own-1', 'source': 'original', 'text': 'SECRET 真相：管理員是犯人。' * 40, 'title': '舊劇本'}}
        self.candidates = [{'id': str(1000 + n), 'title': f'シナリオ{n}', 'author': '作者', 'chars': 5000, 'bookmarks': 100 + n,
                            'tags': ['CoC'], 'summary': '簡介', 'url': f'https://example/{n}'} for n in range(10)]

    def _candidates(self, seen, seats=1):
        return [c for c in self.candidates if c['id'] not in seen][:5]

    def reviews_note(self):
        return ''

    def _record(self, ident):
        return self.records.get(ident)

    def _write_record(self, record):
        self.records[record['id']] = record

    def _keep(self, game, theme, novel, record):
        record = record or {'id': f'pixiv-{novel}' if novel else 'own-new', 'source': game['source'], 'text': game['scenario']}
        record['plays'] = record.get('plays', 0) + 1
        self.records[record['id']] = record
        return record

    def acquire(self, source, ident, seats):
        record = self._record(ident if source == 'saved' else f'pixiv-{ident}')
        if not record:
            work = pixiv.fetch(ident)
            record = {'id': f'pixiv-{ident}', 'source': 'pixiv', 'title': work['title'],
                      'text': work['text'], 'credit': {'author': work['author'], 'url': work['url']},
                      'players': written_for(1)}
            self.records[record['id']] = record
        record.setdefault('players', written_for(1))
        gate(record['players'], seats)
        return record

    def kept(self, seats=1):
        return [{'id': r['id'], 'title': r.get('title') or '', 'source': r['source']} for r in self.records.values()]


class Script:
    """Stands in for the providers: answers by the task in the prompt, and keeps every call."""

    def __init__(self):
        self.calls = []
        self.keeper = []   # queued keeper replies; a default narration follows
        self.bad = {}
        # What the keeper does when an episode's moves are used up: None ends the scenario there
        # (it fits in one episode); a reply stops the episode with it instead.
        self.pause = None
        # Turns she plays on past an episode's moves because the ending is near.
        self.stretch = 0

    def __call__(self, providers, claude, speaker, mode, system, prompt, timeout, owner=None, lock=None, cancel=None):
        self.calls.append((speaker, mode, system, prompt))
        if '整理已公開的跑團經過' in system:
            return '大家調查走廊，在門前停下。'
        if mode == 'talk':
            return '# 秘密的標題\n' + 'SECRET 真相：鄰居早就不在了。' * 40
        task = json.loads(prompt)['本回合任務']
        n = len(self.calls)
        for key, reply in self.bad.items():
            if task.startswith(key):
                return reply
        if task.startswith('選劇本・介紹候選'):
            return blocks(5, 'あ') + '\n<picks>1|2|3</picks>'
        if task.startswith('選劇本・挑一本'):
            return block() + '\n<pick>2</pick>'
        if task.startswith('探索者登場'):
            return block(ja='わたしの探索者はミナトだよ。', zh='我的探索者叫湊。') + '\n<pc occupation="偵探" name="湊|ミナト"/>'
        if task.startswith('主持人・接著玩') or task.startswith('主持人・下一集'):
            return blocks(5, f'{n}の')
        if task.startswith('集與集之間'):
            return block(ja=f'{n}回目、続きが気になるね。', zh=f'第{n}次，好在意後面。', emotion='curious')
        if task.startswith('主持人・開場'):
            return blocks(5, f'{n}の') + '\n<title>霧裡的漁港</title>'
        if task.startswith('主持人'):
            if '就不要停' in task and self.stretch:
                self.stretch -= 1
                return blocks(3, f'{n}の')
            if '照「一集的結尾」' in task and self.pause is not None:
                return self.pause
            if '照「結局」' in task or '照「一集的結尾」' in task:
                return blocks(5, f'{n}の') + '\n<end outcome="生還"/>'
            return self.keeper.pop(0) if self.keeper else blocks(3, f'{n}の')
        if task.startswith('玩家的回合'):
            return block(ja=f'{n}番目の引き出しを開けてみる。', zh=f'我打開第{n}個抽屜看看。', emotion='curious')
        if task.startswith('感想'):
            return block(ja=f'{n}回目の感想だよ、楽しかったね。', zh=f'第{n}次感想，玩得很開心。', emotion='smile')
        raise AssertionError(task)


class ParseTests(unittest.TestCase):
    def test_the_listeners_test_sheet_is_not_for_a_character_to_pick(self):
        with self.assertRaises(ValueError) as caught:
            parse_intro(block() + '\n<pc occupation="超人" name="湊|ミナト"/>')
        self.assertNotIn('超人', str(caught.exception))
        self.assertIn('偵探', str(caught.exception))

    def test_choose_needs_a_pick_in_range(self):
        lines, index = parse_choose(block() + '\n<pick>3</pick>', 3)
        self.assertEqual((len(lines), index), (1, 2))
        for text in (block(), block() + '\n<pick>4</pick>'):
            with self.assertRaisesRegex(ValueError, '<pick>'):
                parse_choose(text, 3)

    def test_intro_reads_the_investigator(self):
        lines, occupation, name, reading = parse_intro(block() + '\n<pc occupation="醫生" name="小林 遙|コバヤシハルカ"/>')
        self.assertEqual((len(lines), occupation, name, reading), (1, '醫生', '小林 遙', 'コバヤシハルカ'))
        with self.assertRaisesRegex(ValueError, 'occupation'):
            parse_intro(block() + '\n<pc occupation="魔法師" name="甲|コウ"/>')
        with self.assertRaisesRegex(ValueError, '<pc'):
            parse_intro(block())

    def test_japanese_blocks_followed_by_their_chinese_are_paired_up(self):
        text = ('[think]\nええ、お察しの通りですわ。\n\n[sad]\nそれで終わりでしたの。\n\n'
                '[think]\n是的，正如妳所猜的。\n\n[sad]\n然後一切就結束了。')
        lines = spoken(text, 1, 3)
        self.assertEqual([(l['emotion'], l['ja'], l['zh']) for l in lines],
                         [('think', 'ええ、お察しの通りですわ。', '是的，正如妳所猜的。'), ('sad', 'それで終わりでしたの。', '然後一切就結束了。')])
        result = parse_keeper(text + '\n<roll skill="目星"/>', 'keep', False)
        self.assertEqual(len(result['lines']), 2)
        # Each sentence as a Japanese block and then a Chinese block of its own.
        apart = ('[think]\nええ、お察しの通りですわ。\n\n[think]\n是的，正如妳所猜的。\n\n'
                 '[sad]\nそれで終わりでしたの。\n\n[sad]\n然後一切就結束了。\n\n[smile]\nさあ、次へ。\n\n[smile]\n來，往下走吧。')
        self.assertEqual([(l['emotion'], l['zh']) for l in spoken(apart, 1, 3)],
                         [('think', '是的，正如妳所猜的。'), ('sad', '然後一切就結束了。'), ('smile', '來，往下走吧。')])
        # Not that shape: three loose rows stay unreadable.
        with self.assertRaisesRegex(ValueError, '0 個'):
            spoken('[think]\nええ、そうですわ。\n\n[sad]\n終わりでしたの。\n\n[sad]\n結束了。', 1, 3)

    def test_keeper_turn_keeps_tags_out_of_the_spoken_lines(self):
        result = parse_keeper(blocks(3) + '\n<roll skill="目星" bonus="20"/>\n<memo>鑰匙在抽屜</memo>', 'keep', False)
        self.assertEqual(len(result['lines']), 3)
        self.assertEqual(result['tags'], [('roll', {'skill': '目星', 'bonus': '20'})])
        self.assertEqual(result['memo'], '鑰匙在抽屜')
        with self.assertRaisesRegex(ValueError, '<title>'):
            parse_keeper(blocks(5), 'opening', False)
        with self.assertRaisesRegex(ValueError, '區塊'):
            parse_keeper(blocks(1), 'keep', False)


class AutoTrpgTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.ctx = {}
        for ident in IDS:
            folder = root / 'characters' / ident
            (folder / 'stories').mkdir(parents=True)
            (folder / 'persona.md').write_text(f'PERSONA_{ident}', encoding='utf-8')
            (folder / 'relations.md').write_text(''.join(f'## {other}\nABOUT_{other}_BY_{ident}\n' for other in IDS if other != ident), encoding='utf-8')
            (folder / 'character.json').write_text(json.dumps({'name': ident.upper(), 'room': f'{ident}房'}), encoding='utf-8')
            cfg = {'character_id': ident, 'project_root': str(ROOT), 'persona_path': str(folder / 'persona.md'),
                   'stories_dir': str(folder / 'stories'), 'output_dir': str(folder / 'output')}
            self.ctx[ident] = SimpleNamespace(cfg=cfg, engine=Engine())
        self.table = Table()
        self.visit = {'guest': 'gpt', 'status': 'listening'}
        self.script = Script()
        patcher = patch.object(autotrpg, 'speak_once', self.script)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.game = self.make()

    def make(self):
        return AutoTrpg(self.ctx['claude'].cfg, lambda ident: self.ctx[ident], list(IDS), None,
                        table=lambda: self.table, visit=lambda: self.visit)

    def play(self, **body):
        view = self.game.start({'guest': 'gpt', 'source': 'saved', 'scenario': 'own-1', 'length': 'short', **body})
        self.game.worker.join(10)
        return view

    def kinds(self):
        return [(t['speaker'], t['kind']) for t in self.game.state['turns']]

    def test_a_guest_must_be_in_the_room(self):
        for visit in (None, {'guest': 'gpt', 'status': 'arriving'}, {'guest': 'gemini', 'status': 'listening'}):
            self.visit = visit
            with self.subTest(visit=visit), self.assertRaises(HTTPException) as caught:
                self.game.start({'guest': 'gpt', 'source': 'original', 'length': 'short'})
            self.assertEqual(caught.exception.status_code, 409)

    def test_a_character_who_helped_write_a_scenario_does_not_play_it(self):
        self.table.records['cowrite-1'] = {'id': 'cowrite-1', 'source': 'cowrite', 'text': 'SECRET' * 100, 'title': '霧之館',
                                           'authors': ['gpt'], 'work': '20261205-abcdef'}
        with self.assertRaises(HTTPException) as caught:
            self.game.start({'guest': 'gpt', 'source': 'saved', 'scenario': 'cowrite-1', 'length': 'short'})
        self.assertEqual((caught.exception.status_code, caught.exception.detail['code']), (409, 'author_player'))
        self.assertIn('GPT', caught.exception.detail['message'])
        self.assertIsNone(self.game.state)
        # The keeper may have written it; so may anyone who is not sitting down to play.
        self.table.records['cowrite-1']['authors'] = ['claude', 'gemini']
        self.play(scenario='cowrite-1')
        self.assertEqual(self.game.state['status'], 'done', self.game.state.get('error'))
        # Having talked it over at the desk since it was put on the shelf counts as well.
        talk = Path(self.ctx['gpt'].cfg['persona_path']).parent / 'cowrite' / '20261205-abcdef' / 'talk.json'
        talk.parent.mkdir(parents=True)
        talk.write_text(json.dumps({'idea': [{'user': '真相是什麼'}], '_count': 1}), encoding='utf-8')
        self.game.discard()
        with self.assertRaises(HTTPException) as caught:
            self.game.start({'guest': 'gpt', 'source': 'saved', 'scenario': 'cowrite-1', 'length': 'short'})
        self.assertEqual(caught.exception.detail['code'], 'author_player')

    def test_a_saved_scenario_is_played_to_the_end_and_talked_over(self):
        self.play()
        state = self.game.state
        self.assertEqual(state['status'], 'done', state.get('error'))
        kinds = self.kinds()
        self.assertEqual(kinds[:3], [('gpt', 'intro'), ('claude', 'opening'), ('gpt', 'act')])
        self.assertEqual(sum(1 for _, k in kinds if k == 'act'), LENGTHS['short'])
        self.assertEqual(kinds[-TALK_TURNS:], [('gpt', 'talk'), ('claude', 'talk')] * (TALK_TURNS // 2))
        self.assertEqual((state['sheet']['name'], state['sheet']['occupation'], state['sheet']['name_ja']), ('湊', '偵探', 'ミナト'))
        self.assertEqual(state['outcome'], '生還')
        self.assertEqual(self.table.records['own-1']['finished'], 1)
        # Every spoken line was sent to its own speaker's voice.
        spoken = [l for t in state['turns'] for l in t['lines'] if not l.get('dice')]
        self.assertEqual(len(self.ctx['claude'].engine.requests) + len(self.ctx['gpt'].engine.requests), len(spoken))
        self.assertTrue(all('gpt' in str(path) for path, _ in self.ctx['gpt'].engine.requests))

    def test_the_visit_remembers_the_game_as_far_as_it_was_heard(self):
        self.play()
        # Written but not listened to yet: nothing the two have done in front of the listener.
        self.assertIsNone(self.game.played('gpt'))
        self.game.heard({'heard': 3})
        note = self.game.played('gpt')['game']
        self.assertIn('跑到一半', note['進度'])
        self.assertNotIn('結局', note)
        self.assertEqual(len(note['最後說的幾句']), 3)
        self.game.heard({'heard': sum(len(t['lines']) for t in self.game.state['turns'])})
        note = self.game.played('gpt')['game']
        self.assertEqual((note['標題'], note['結局']), ('舊劇本', '生還'))
        self.assertIn('湊（偵探）', note['探索者'])
        self.assertNotIn('以前跑的', note['進度'])
        self.assertNotIn('SECRET', json.dumps(note, ensure_ascii=False))
        self.assertIsNone(self.game.played('gemini'))
        # The game goes back to the records; the visit still had it.
        self.game.discard()
        self.assertIsNone(self.game.state)
        self.assertEqual(self.game.played('gpt')['game']['結局'], '生還')
        self.game.forget()
        self.assertIsNone(self.game.played('gpt'))
        # Without the guest in the room nothing is kept for a goodbye.
        self.visit = None
        self.game.open({'id': self.game.records()[0]['id']})
        self.game.heard({'heard': 2})
        self.assertIsNone(self.game.played('gpt'))

    def test_only_the_keeper_ever_sees_the_scenario(self):
        self.play()
        # The call that reads out what the players may know carries the scenario and no persona.
        calls = [c for c in self.script.calls if not c[2].startswith('你在替一場桌上角色扮演做準備')]
        self.assertEqual(len(calls), len(self.script.calls) - 1)
        for speaker, mode, system, prompt in calls:
            with self.subTest(speaker=speaker):
                self.assertEqual('SECRET' in system, speaker == 'claude')
                self.assertNotIn('SECRET', prompt)
                self.assertIn(f'PERSONA_{speaker}', system)
                self.assertNotIn(f'PERSONA_{"gpt" if speaker == "claude" else "claude"}', system)
        self.assertNotIn('SECRET', json.dumps(self.game.view(), ensure_ascii=False))
        self.assertNotIn('memo', self.game.view()['state'])

    def test_a_roll_is_thrown_by_the_server_and_handed_back_to_the_keeper(self):
        self.script.keeper = [blocks(3, 'ろ') + '\n<roll skill="目星"/>\n<memo>鑰匙在抽屜</memo>',
                              blocks(3, 'は') + '\n<hp change="-2"/>']
        with patch.object(self.game.rng, 'randint', return_value=3):
            self.play()
        kinds = self.kinds()
        first = kinds.index(('claude', 'keep'))
        self.assertEqual(kinds[first + 1], ('claude', 'result'))
        dice = self.game.state['turns'][first]['lines'][-1]
        self.assertTrue(dice['dice'])
        self.assertEqual(dice['speaker'], 'gpt')
        self.assertIn('觀察（70）→ 3　大成功', dice['zh'])
        told = [json.loads(p) for s, m, _, p in self.script.calls if s == 'claude' and m == 'trpg']
        result = next(d for d in told if d['本回合任務'].startswith('主持人・判定之後'))
        self.assertIn('擲出 3：大成功', result['判定與數值'])
        self.assertEqual(result['你的主持人筆記'], '鑰匙在抽屜')
        # The plain change of that turn reaches her at her next one, and the sheet already has it.
        after = told[told.index(result) + 1]
        self.assertIn('HP -2 → -2', after['判定與數值'])
        self.assertIn('HP 10/12', after['探索者現在的狀態'])
        self.assertNotIn('判定與數值', told[told.index(result) + 2])

    def test_a_longer_episode_may_run_on_further(self):
        self.assertEqual([self.game.stretch({'length': length}) for length in ('short', 'medium', 'long')], [4, 6, 10])

    def test_a_keeper_who_never_stops_has_the_episode_cut_after_the_overtime(self):
        self.script.bad = {'主持人・一般回合': blocks(3, 'ず')}
        self.play()
        state = self.game.state
        self.assertEqual((state['status'], state['stage']), ('resting', 'recess'))
        self.assertEqual(sum(1 for _, k in self.kinds() if k == 'act'), LENGTHS['short'] + OVERTIME)
        self.assertEqual(self.table.records['own-1'].get('finished', 0), 0)

    def test_an_episode_runs_on_a_little_before_it_stops(self):
        self.script.pause = blocks(4, 'と') + '\n<pause/>'
        self.script.stretch = 2
        self.play()
        state = self.game.state
        self.assertEqual((state['status'], state['stage']), ('resting', 'recess'), state.get('error'))
        self.assertEqual(sum(1 for _, k in self.kinds() if k == 'act'), LENGTHS['short'] + 2)
        told = [json.loads(p) for s, m, _, p in self.script.calls if s == 'claude' and m == 'trpg']
        asked = [d['本回合任務'] for d in told if '這一集的回合數到了' in d.get('本回合任務', '')]
        self.assertIn(f'大約 {OVERTIME} 次以內', asked[0])
        progress = next(d['進度'] for d in told if '進度' in d)
        self.assertIn(f'最晚到第 {LENGTHS["short"] + OVERTIME} 次', progress)

    def test_an_ending_that_is_near_is_reached_without_a_second_episode(self):
        self.script.stretch = 3
        self.play()
        state = self.game.state
        self.assertEqual((state['status'], state['outcome']), ('done', '生還'), state.get('error'))
        self.assertEqual(sum(1 for _, k in self.kinds() if k == 'act'), LENGTHS['short'] + 3)
        self.assertNotIn('chat', [k for _, k in self.kinds()])
        self.assertEqual(self.game.view()['state']['episode'], 1)

    def test_an_episode_stops_at_a_break_and_the_next_one_goes_on_from_there(self):
        self.script.pause = blocks(4, 'と') + '\n<roll skill="目星"/>\n<pause/>'
        # A break called before the episode's moves are used up is not taken.
        self.script.keeper = [blocks(3, 'は') + '\n<pause/>']
        with patch.object(self.game.rng, 'randint', return_value=40):
            self.play()
        state = self.game.state
        self.assertEqual((state['status'], state['stage'], state['outcome']), ('resting', 'recess', ''), state.get('error'))
        kinds = self.kinds()
        self.assertEqual(sum(1 for _, k in kinds if k == 'act'), LENGTHS['short'])
        self.assertEqual(kinds[-CHAT_TURNS:], [('gpt', 'chat'), ('claude', 'chat')])
        self.assertNotIn('talk', [k for _, k in kinds])
        view = self.game.view()['state']
        self.assertEqual((view['episode'], view['continuable'], view['extendable'], view['logged'], view['resumable']),
                         (1, True, False, True, False))
        record = self.game.records()[0]
        self.assertEqual((record['resting'], record['finished'], record['episode']), (True, False, 1))
        self.assertEqual(self.table.records['own-1'].get('finished', 0), 0)
        # 接著跑 and 再玩 are not how the next episode begins.
        for body in (None, {'length': 'short'}):
            with self.subTest(body=body), self.assertRaises(HTTPException):
                self.game.resume(body)
        first = len(state['turns'])
        lines = sum(len(t['lines']) for t in state['turns'])
        self.script.pause = None
        self.game.resume({'next': True})
        self.game.worker.join(10)
        self.assertEqual((state['status'], state['outcome']), ('done', '生還'), state.get('error'))
        more = [(t['speaker'], t['kind'], t['episode']) for t in state['turns'][first:]]
        self.assertEqual(more[:2], [('claude', 'episode', 2), ('gpt', 'act', 2)])
        self.assertEqual(sum(1 for _, k, _ in more if k == 'act'), LENGTHS['short'])
        self.assertEqual([(s, k) for s, k, _ in more[-TALK_TURNS:]], [('gpt', 'talk'), ('claude', 'talk')] * (TALK_TURNS // 2))
        self.assertIn('第 2 集', state['turns'][first]['place'])
        self.assertEqual(self.game.view()['state']['episodes'], [{'episode': 1, 'line': 0}, {'episode': 2, 'line': lines}])
        self.assertEqual(self.table.records['own-1']['finished'], 1)
        # The roll thrown as the first episode stopped reaches her as the second one opens.
        opened = next(json.loads(p) for sp, _, _, p in self.script.calls
                      if sp == 'claude' and json.loads(p).get('本回合任務', '').startswith('主持人・下一集'))
        self.assertIn('擲出 40：成功', opened['判定與數值'])
        self.assertIn('第 2 集', opened['進度'])

    def test_a_game_resting_between_episodes_can_be_set_aside_and_taken_up_again(self):
        self.script.pause = blocks(4, 'と') + '\n<pause/>'
        with patch.object(autotrpg, 'new_id', lambda: '20260101-table-000001'):
            self.play()
        self.script.pause = None
        self.finish('20260101-table-000002')
        self.assertEqual([(r['id'], r['resting']) for r in self.game.records()],
                         [('20260101-table-000002', False), ('20260101-table-000001', True)])
        view = self.game.open({'id': '20260101-table-000001'})['state']
        self.assertEqual((view['status'], view['continuable']), ('resting', True))
        self.game.resume({'next': True})
        self.game.worker.join(10)
        self.assertEqual(self.game.state['status'], 'done', self.game.state.get('error'))

    def test_episode_recaps_and_player_notes_are_shared_without_private_leaks(self):
        self.script.bad = {'玩家的回合': block() + '\n<note>PLAYER_NOTE_PRIVATE</note>'}
        self.script.pause = blocks(4) + '\n<pause/>'
        self.play()
        state = self.game.state
        self.assertEqual(state['status'], 'resting', state.get('error'))
        self.assertEqual(state['player_note'], 'PLAYER_NOTE_PRIVATE')
        self.assertEqual(state['recaps'][0]['episode'], 1)
        self.assertNotIn('PLAYER_NOTE_PRIVATE', json.dumps(self.game.view(), ensure_ascii=False))
        for speaker, _, system, prompt in self.script.calls:
            if speaker == 'claude':
                self.assertNotIn('PLAYER_NOTE_PRIVATE', system + prompt)
        state['turns'][1]['lines'][0]['zh'] = 'OLD_EPISODE_LINE'
        before = len(self.script.calls)
        self.script.pause = None
        self.game.resume({'next': True})
        self.game.worker.join(10)
        prompt = json.loads(self.script.calls[before][3])
        self.assertIn('大家調查走廊', prompt['至今的經過'])
        self.assertNotIn('OLD_EPISODE_LINE', prompt['至今的經過'])
        self.assertTrue(next(t for t in state['turns'] if t['kind'] == 'episode')['lines'][0]['recap'])

    def test_scouted_scenarios_can_be_chosen_by_the_guest(self):
        work = {'title': 'シナリオ1', 'author': '作者', 'summary': '', 'images': 0, 'text': 'SECRET 本文', 'url': 'u'}
        with patch.object(autotrpg.pixiv, 'fetch', return_value=work) as fetch:
            self.play(source='scout', chooser='guest')
        fetch.assert_called_once_with('1001')
        self.assertEqual(self.kinds()[:3], [('claude', 'offer'), ('gpt', 'choose'), ('gpt', 'intro')])
        self.assertEqual(self.game.state['title'], 'シナリオ1')

    def test_scouted_scenarios_can_wait_for_the_listener(self):
        self.play(source='scout', chooser='user')
        view = self.game.view()['state']
        self.assertEqual((view['status'], view['stage'], len(view['picks'])), ('choosing', 'pick', 3))
        with self.assertRaises(HTTPException):
            self.game.pick({'novel': '9999'})
        self.game.pick({'more': True})
        self.game.worker.join(10)
        self.assertEqual([p['id'] for p in self.game.view()['state']['picks']], ['1005', '1006', '1007'])
        work = {'title': 'シナリオ6', 'author': '作者', 'summary': '', 'images': 0, 'text': 'SECRET 本文', 'url': 'u'}
        with patch.object(autotrpg.pixiv, 'fetch', return_value=work):
            self.game.pick({'novel': '1006'})
            self.game.worker.join(10)
        self.assertEqual(self.game.state['status'], 'done', self.game.state.get('error'))

    def test_her_own_scenario_is_written_out_of_sight_and_named_by_her(self):
        self.play(source='original', theme='大霧裡的漁港')
        state = self.game.state
        self.assertEqual(state['status'], 'done', state.get('error'))
        self.assertEqual(state['title'], '霧裡的漁港')
        self.assertEqual(self.table.records['own-new']['title'], '霧裡的漁港')
        self.assertNotIn('秘密的標題', json.dumps(self.game.view(), ensure_ascii=False))

    def test_a_bad_turn_stops_the_game_and_can_be_tried_again(self):
        self.script.bad = {'玩家的回合': 'no blocks here'}
        self.play()
        self.assertEqual(self.game.state['status'], 'failed')
        self.assertTrue(self.game.view()['state']['resumable'])
        self.script.bad = {}
        self.game.resume()
        self.game.worker.join(10)
        self.assertEqual(self.game.state['status'], 'done')

    def test_a_finished_game_can_be_played_on_with_the_same_investigator(self):
        self.play()
        first = len(self.game.state['turns'])
        self.assertTrue(self.game.view()['state']['extendable'])
        with self.assertRaises(HTTPException):
            self.game.resume()
        self.game.resume({'length': 'short'})
        self.game.worker.join(10)
        state = self.game.state
        self.assertEqual(state['status'], 'done', state.get('error'))
        more = [(t['speaker'], t['kind']) for t in state['turns'][first:]]
        self.assertEqual(more[:2], [('claude', 'reopen'), ('gpt', 'act')])
        self.assertEqual(sum(1 for _, k in more if k == 'act'), LENGTHS['short'])
        self.assertEqual(more[-TALK_TURNS:], [('gpt', 'talk'), ('claude', 'talk')] * (TALK_TURNS // 2))
        self.assertEqual(self.table.records['own-1']['finished'], 1)
        # Declared dead by the keeper, with hit points to spare: nobody is left to play on.
        state['outcome'] = '死亡'
        self.assertFalse(self.game.view()['state']['extendable'])
        with self.assertRaises(HTTPException):
            self.game.resume({'length': 'short'})

    def test_a_failed_afterword_waits_to_be_tried_again(self):
        self.script.bad = {'感想': 'nothing she can say'}
        self.play()
        view = self.game.view()['state']
        self.assertEqual((view['status'], view['stage'], view['resumable']), ('failed', 'talk', True))
        self.assertEqual(self.game.state['outcome'], '生還')
        self.script.bad = {}
        self.game.resume()
        self.game.worker.join(10)
        self.assertEqual(self.game.state['status'], 'done')
        self.assertEqual(self.kinds()[-TALK_TURNS:], [('gpt', 'talk'), ('claude', 'talk')] * (TALK_TURNS // 2))

    def test_state_survives_a_restart_and_an_unfinished_game_is_archived(self):
        self.script.bad = {'主持人・一般回合': 'nothing she can say'}
        self.play()
        self.assertEqual(self.game.state['status'], 'failed')
        again = self.make()
        self.assertEqual(again.state['id'], self.game.state['id'])
        self.game.discard()
        self.assertIsNone(self.game.state)
        self.assertEqual(len(list((self.game.dir / 'archive').glob('*.json'))), 1)
        self.assertEqual(self.game.records(), [])

    def finish(self, game_id):
        """Play one game to its end under a given id (two games in one second would share one)."""
        with patch.object(autotrpg, 'new_id', lambda: game_id):
            self.play()
        self.assertEqual(self.game.state['status'], 'done', self.game.state.get('error'))

    def test_a_finished_game_is_kept_as_a_record_when_another_guest_plays_the_same_scenario(self):
        self.finish('20260101-table-000001')
        self.game.heard({'heard': 3})
        self.assertTrue(self.game.view()['state']['logged'])
        dropped = []
        self.game.drop_audio = dropped.append
        self.finish('20260101-table-000002')
        self.assertEqual(dropped, [])
        self.assertEqual(list((self.game.dir / 'archive').glob('*.json')), [])
        records = self.game.records()
        self.assertEqual([(r['id'], r['current'], r['finished']) for r in records],
                         [('20260101-table-000002', True, True), ('20260101-table-000001', False, True)])
        first = records[1]
        self.assertEqual((first['guest'], first['investigator'], first['outcome'], first['heard'], first['moves']),
                         ('gpt', '湊', '生還', 3, LENGTHS['short']))
        self.assertNotIn('SECRET', json.dumps(records, ensure_ascii=False))
        # Back on the table as it was heard, and the newer one stays in the records.
        view = self.game.open({'id': '20260101-table-000001'})['state']
        self.assertEqual((view['id'], view['heard'], view['status'], view['extendable']), ('20260101-table-000001', 3, 'done', True))
        self.assertEqual(len(self.game.records()), 2)
        self.assertEqual(self.make().state['id'], '20260101-table-000001')

    def test_a_record_waits_while_an_unfinished_game_is_on_the_table(self):
        self.finish('20260101-table-000001')
        self.script.bad = {'主持人・一般回合': 'nothing she can say'}
        self.play()
        with self.assertRaises(HTTPException) as caught:
            self.game.open({'id': '20260101-table-000001'})
        self.assertEqual(caught.exception.status_code, 409)
        for bad in ('../state', '20260101-table-999999'):
            with self.subTest(bad=bad), self.assertRaises(HTTPException):
                self.game.open({'id': bad})

    def test_a_record_follows_the_game_played_on_and_is_removed_with_its_voices(self):
        self.finish('20260101-table-000001')
        lines = self.game.records()[0]['lines']
        self.game.resume({'length': 'short'})
        self.game.worker.join(10)
        self.game.discard()
        self.assertIsNone(self.game.state)
        record = self.game.records()[0]
        self.assertGreater(record['lines'], lines)
        self.assertEqual(record['moves'], LENGTHS['short'] * 2)
        dropped = []
        self.game.drop_audio = dropped.append
        self.game.remove('20260101-table-000001')
        self.assertEqual((self.game.records(), dropped), ([], ['20260101-table-000001']))
        with self.assertRaises(HTTPException):
            self.game.remove('20260101-table-000001')

    def test_games_finished_before_records_were_kept_are_adopted(self):
        self.finish('20260101-table-000001')
        state = {k: v for k, v in self.game.state.items() if k != 'logged'}
        self.game.remove('20260101-table-000001')
        archive = self.game.dir / 'archive'
        archive.mkdir(parents=True)
        (archive / '20260101-000002.json').write_text(json.dumps(state, ensure_ascii=False), encoding='utf-8')
        (archive / '20260101-000003.json').write_text(
            json.dumps({**state, 'id': '20260101-table-000003', 'stage': 'play'}, ensure_ascii=False), encoding='utf-8')
        again = self.make()
        self.assertEqual([r['id'] for r in again.records()], ['20260101-table-000001'])
        self.assertEqual([p.name for p in archive.glob('*.json')], ['20260101-000003.json'])


if __name__ == '__main__':
    unittest.main()
