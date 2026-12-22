"""Offline invitation regressions. All story/audio writes use TemporaryDirectory."""
import copy
import json
import re
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
import unittest
from fake_cli import cli_proc, sent
import wave
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
from greetings import DEFAULT_GREETINGS, load_greetings
from main import create_app, load_config
from provider_runner import Cancelled, ProviderRunner
from story import CHINESE_ONLY, Library, write_progress
from persona import relation, relation_labels
from together import PASS, ending_stop, merge_picks, parse_picks, pick_limit, pick_range, turns, validate_reply
from together_gags import state as gag_state, read as read_gags

ROOT = Path(__file__).resolve().parents[3]
from reply_format import voice_key
IDS = ('claude', 'deepseek', 'gemini', 'gpt', 'grok')
BLOCK = '[think]\nその選択には、別の理由があると思う。\n那個選擇還有另一個理由。'
SECOND = '[smile]\nなるほど、その気持ちはよく分かるよ。\n原來如此，我明白那種心情。'

# Marks of the two kinds of turn that are not ordinary speech: picking stops, and the opener's optional last word.
PICKING = '"本回合任務": "選點'
LAST_WORD = '通常到這裡就夠了'


def fake_picks(data):
    """As many picks as allowed, spread over the allowed lines, the last one on the last line."""
    low, high = map(int, data['可選行號'].split('～'))
    count = data['最多幾個']
    return '\n'.join(f'{low + (high - low) * k // count}｜想在這裡說話' for k in range(1, count + 1))


class FakeSettings:
    data = {'together_mode': 'each'}

    def __init__(self):
        self.data = dict(self.data)
        self.bad = set()

    def resolve(self, character, mode):
        assert mode == 'talk'
        return {'id': character, 'kind': 'openai-compatible', 'name': character}

    def problem(self, provider, claude=None):
        return 'broken provider' if provider['id'] in self.bad else None

    def prepare(self, provider):
        return provider


class FakeRunner:
    calls = []
    fail = None
    blocked = None
    entered = None

    def __init__(self, provider):
        self.provider = provider
        self.stopped = threading.Event()

    def stop(self):
        self.stopped.set()

    def complete(self, system, prompt, env, voiced=True):
        self.calls.append((self.provider['id'], system, prompt, dict(env), voiced))
        if type(self).entered:
            type(self).entered.set()
        if type(self).blocked:
            type(self).blocked.wait(3)
            if self.stopped.is_set():
                raise Cancelled()
        if type(self).fail:
            value = type(self).fail(self.provider['id'], system, prompt)
            if value is not None:
                return value
        if '## 合寫模式：另一人物' in system and '依序補齊以下回合：' not in prompt:
            guest, host = re.search(r'依序寫出 (\w+) 與 (\w+) 的選點', prompt).groups()
            picks = fake_picks(json.JSONDecoder().raw_decode(prompt)[0])
            return f'<turn speaker="{guest}">\n{picks}\n</turn>\n<turn speaker="{host}">\n{PASS}\n</turn>'
        if '## 合寫模式：另一人物' in system:
            plan = json.JSONDecoder().raw_decode(prompt.split('依序補齊以下回合：')[-1])[0]
            ending = any('第一印象' in task or '收尾：主人最後' in task for _, task in plan)
            return '\n'.join(f'<turn speaker="{who}">\n{BLOCK}' + (f'\n\n{SECOND}' if ending else '') + '\n</turn>'
                             for who, _ in plan)
        if PICKING in prompt:
            # By default the guest picks and the host does not, so every chat runs guest -> host.
            data = json.loads(prompt)
            return fake_picks(data) if data['你的身分'].startswith('你是客人') else PASS
        if LAST_WORD in prompt:
            return PASS
        return BLOCK + ('\n\n' + SECOND if '本回合兩個區塊' in prompt else '')


class TogetherTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        shutil.copytree(ROOT / '.claude', self.root / '.claude')
        (self.root / 'music').mkdir()
        for ident in IDS:
            folder = self.root / 'characters' / ident
            for sub in ('voice_reference', 'spine_rig/export', 'background', 'stories/book/parts', 'output'):
                (folder / sub).mkdir(parents=True)
            with wave.open(str(folder / 'voice_reference/voice.wav'), 'wb') as wav:
                wav.setparams((1, 2, 48000, 0, 'NONE', 'not compressed'))
                wav.writeframes(bytes([IDS.index(ident) + 1, 0]) * 400)
            manifest = json.loads((ROOT / 'characters' / ident / 'character.json').read_text(encoding='utf-8'))
            manifest['voice'] = 'voice_reference/voice.wav'
            (folder / 'character.json').write_text(json.dumps(manifest), encoding='utf-8')
            (folder / 'persona.md').write_text(f'PERSONA_{ident}', encoding='utf-8')
            (folder / 'relations.md').write_text('\n'.join(f'## {other}\n標籤: 標籤_{other}\nREL_{ident}_{other}\n'
                                                         for other in IDS if other != ident), encoding='utf-8')
            shutil.copyfile(ROOT / 'characters' / ident / 'greetings.json', folder / 'greetings.json')
            (folder / 'stories/book/meta.json').write_text(json.dumps({'title': '測試故事', 'kind': 'original', 'status': 'complete',
                                                                      'summary': '書本簡介'}), encoding='utf-8')
            (folder / 'stories/book/parts/01.txt').write_text('# 前半 | 前半章節\n\n'+BLOCK+'\n\n'+SECOND+'\n', encoding='utf-8')
            (folder / 'stories/book/parts/02.txt').write_text('# 後半 | 後半章節\n\n'+BLOCK+'\n', encoding='utf-8')
            # Each part a 集 of its own (written in separate sessions): chats are prepared a 集 at a time.
            (folder / 'stories/book/batches.json').write_text(json.dumps({'starts': [1, 2], 'parts': 2}), encoding='utf-8')
        self.broker = Mock()
        self.broker.status.return_value = {'state': 'ready'}
        def synthesize(path, text, emotion, priority, **kwargs):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(Path(kwargs['voice']).read_bytes())
        self.broker.request.side_effect = synthesize
        config = load_config(self.root)
        config['pregen_on_start'] = False
        with patch('chat.find_claude', return_value='claude.exe'):
            self.app = create_app(self.root, self.broker, config)
        self.client = TestClient(self.app)
        self.ctx = self.app.state.players['claude'].state.runtime
        self.manager = self.ctx.together
        self.settings = FakeSettings()
        self.manager.providers = self.settings
        FakeRunner.calls, FakeRunner.fail, FakeRunner.blocked, FakeRunner.entered = [], None, None, None
        self.patch = patch('provider_runner.ProviderRunner', FakeRunner)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.addCleanup(self.stop)
        self.base = '/c/claude/api/together'
        margin = patch('together.QUIP_MARGIN', 0)
        margin.start()
        self.addCleanup(margin.stop)
        lead = patch('together.ENDING_LEAD', 0)
        lead.start()
        self.addCleanup(lead.stop)

    def stop(self):
        self.manager.stop()
        if FakeRunner.blocked:
            FakeRunner.blocked.set()
        if self.manager.worker:
            self.manager.worker.join(4)
        # A book told to the end is digested in the background; it writes into the folder
        # that is removed next, so let it finish first.
        for player in self.app.state.players.values():
            for summarized in list(player.state.runtime.discuss.summaries.values()):
                summarized.wait(4)

    def start(self, index=0, **extra):
        previous_calls = len(FakeRunner.calls)
        response = self.client.post(self.base + '/visit', json={'guest': 'gpt', 'story_id': 'book', 'index': index,
                                                              'chat': 'often', **extra})
        response.raise_for_status()
        self.wait()
        if not extra.get('restore'):
            del FakeRunner.calls[previous_calls:]
            self.client.post(self.base + '/book/position', json={'index': index, 'entered': True}).raise_for_status()
            self.wait()
        return response.json()

    def depart(self):
        return self.client.request('DELETE', self.base + '/visit', json={'now': True})

    def wait(self):
        if self.manager.worker:
            self.manager.worker.join(4)
            self.assertFalse(self.manager.worker.is_alive(), 'fake generation did not finish')

    def position(self, index, **extra):
        response = self.client.post(self.base + '/book/position', json={'index': index, **extra})
        response.raise_for_status()
        self.wait()
        return response.json()

    def script(self):
        return json.loads((self.ctx.library.root / 'book/together/gpt.json').read_text(encoding='utf-8'))

    def test_ending_stop_follows_the_last_line_and_waits_for_an_ongoing_book_to_settle(self):
        story = copy.deepcopy(self.ctx.library.get('book'))
        self.assertEqual(ending_stop(story), [{'id': 'end', 'kind': 'ending', 'index': 2}])
        story.meta['status'] = 'ongoing'
        self.assertEqual(ending_stop(story), [])
        self.assertEqual([p['id'] for p in ending_stop(story, True)], ['end'])
        story.segments = []
        self.assertEqual(ending_stop(story, True), [])

    def test_the_two_pick_their_own_stops_and_the_story_stops_only_there(self):
        self.start()
        calls = [(c[0], json.loads(c[2])) for c in FakeRunner.calls]
        # Each is asked where she would speak up before anything is written.
        self.assertEqual([who for who, data in calls if data['本回合任務'].startswith('選點')], ['gpt', 'claude'])
        asked = calls[0][1]
        self.assertEqual((asked['可選行號'], asked['最多幾個']), ('1～2', 1))
        self.assertEqual(asked['這一段的內容'], '1｜那個選擇還有另一個理由。\n2｜原來如此，我明白那種心情。')
        data = self.client.get(self.base + '/book/segments?guest=gpt').json()
        self.assertEqual((data['chapter_chats'], data['planning'], data['preparing']), (['q1'], [], False))
        point = data['segments']['q1']
        self.assertEqual((point['kind'], point['index'], point['by'], point['why']), ('quip', 1, 'gpt', '想在這裡說話'))
        self.assertEqual(self.script()['plans']['1']['0']['points'], [{'index': 1, 'by': 'gpt', 'why': '想在這裡說話'}])
        # The one who picked the line opens with her own reason, about the line the story stopped on.
        opening = next(data for who, data in calls if data['本回合任務'].startswith('第 1 回合'))
        self.assertIn('想在這裡說話', opening['本回合任務'])
        self.assertEqual(opening['停下來的那一句'], '原來如此，我明白那種心情。')
        self.assertTrue(opening['你的身分'].startswith('你是客人'))

    def test_nobody_picking_a_line_leaves_the_part_without_a_stop(self):
        FakeRunner.fail = lambda who, system, prompt: PASS if PICKING in prompt else None
        self.start()
        self.assertEqual([c[0] for c in FakeRunner.calls], ['gpt', 'claude'])
        data = self.client.get(self.base + '/book/segments?guest=gpt').json()
        self.assertEqual((data['chapter_chats'], set(data['segments'])), ([], {'enter', 'end'}))
        # An empty choice is a choice: it is kept, and the next listen does not ask again.
        self.assertEqual(self.script()['plans']['1']['0']['points'], [])
        self.depart(); self.start()
        self.assertEqual(len(FakeRunner.calls), 2)

    def test_host_who_picked_the_line_speaks_first_and_a_reply_may_be_let_pass(self):
        def host_picks(who, system, prompt):
            if PICKING in prompt:
                return '2｜這句我自己都想吐槽' if who == 'claude' else PASS
            return PASS if '沒什麼好接' in prompt else None
        FakeRunner.fail = host_picks
        self.start()
        # The guest has nothing to add: the host's remark stands alone and the story goes on.
        self.assertEqual([c[0] for c in FakeRunner.calls], ['gpt', 'claude', 'claude', 'gpt'])
        record = self.manager.records['q1']
        self.assertEqual((record['by'], record['status'], record['turns']), ('claude', 'ready', 1))
        self.assertEqual([l['speaker'] for l in record['lines']], ['claude'])
        self.assertEqual(self.script()['segments']['q1']['status'], 'ready')

    def test_a_reply_that_cannot_be_written_counts_as_none_given(self):
        FakeRunner.fail = lambda who, system, prompt: 'bad' if who == 'claude' and PICKING not in prompt else None
        self.start()
        record = self.manager.records['q1']
        self.assertEqual((record['status'], [l['speaker'] for l in record['lines']]), ('ready', ['gpt']))

    def test_failed_picking_tells_the_part_without_remarks_and_asks_again_next_time(self):
        FakeRunner.fail = lambda who, system, prompt: '不是選點' if PICKING in prompt and who == 'claude' else None
        with self.assertLogs('together', level='ERROR'):
            self.start()
        data = self.client.get(self.base + '/book/segments?guest=gpt').json()
        self.assertEqual((data['chapter_chats'], data['planning']), ([], []))
        self.assertNotIn('plans', self.script() if self.manager.file(self.ctx.library.get('book'), 'gpt').is_file() else {})
        FakeRunner.fail = None
        self.depart(); self.start()
        self.assertEqual(self.manager.records['q1']['status'], 'ready')

    def test_status_keeps_where_each_stop_sits_once_it_is_written(self):
        self.start()
        point = self.client.get(self.base + '/book/segments?guest=gpt').json()['segments']['q1']
        self.assertEqual((point['kind'], point['index'], point['status']), ('quip', 1, 'ready'))

    def test_picks_stay_inside_the_part_and_close_ones_become_one_stop(self):
        patch('together.QUIP_MARGIN', 5).start()
        patch('together.ENDING_LEAD', 36).start()
        self.addCleanup(patch.stopall)
        original = self.ctx.library.get('book').segments[0]
        lines = []
        for i in range(70, 140):
            line = copy.deepcopy(original); line.index = i
            lines.append(line)
        # Not in a part's first or last few lines; a guest who came in halfway picks from there on.
        self.assertEqual(pick_range(lines, 0), (75, 134))
        self.assertEqual(pick_range(lines, 100), (105, 134))
        # The final part leaves its last stretch to the ending discussion.
        self.assertEqual(pick_range(lines, 0, final=True), (75, 103))
        self.assertIsNone(pick_range(lines[:40], 0, final=True))
        self.assertIsNone(pick_range(lines, 132))
        self.assertEqual([pick_limit(0, n - 1) for n in (5, 30, 48, 70, 300)], [1, 1, 2, 3, 3])
        # Lines are numbered from the part's first one; out-of-range and surplus picks are dropped.
        reply = '好的，我選這幾個：\n6｜太快了吧\n- 第 30 行：她明明看見了\n66｜超過範圍\n40|第三個\n50｜第四個'
        self.assertEqual(parse_picks(reply, 70, 75, 134, 3), [(75, '太快了吧'), (99, '她明明看見了'), (109, '第三個')])
        self.assertEqual(parse_picks(f'沒有特別想說的。\n{PASS}', 70, 75, 134, 3), [])
        self.assertEqual(parse_picks('1｜範圍外', 70, 75, 134, 3), [])
        with self.assertRaises(ValueError):
            parse_picks(BLOCK, 70, 75, 134, 3)
        # On the same line the guest speaks; a pick right after another stop is dropped.
        merged = merge_picks({'gpt': [(80, '甲'), (100, '乙')], 'claude': [(80, '丙'), (84, '丁'), (90, '戊')]})
        self.assertEqual([(p['index'], p['by'], p['why']) for p in merged],
                         [(80, 'gpt', '甲'), (90, 'claude', '戊'), (100, 'gpt', '乙')])
        # Whoever picked the line opens; the other may answer, and the opener may have a last word.
        self.assertEqual([w for w, _ in turns('quip', 'claude', 'gpt', opener='gpt', why='甲')], ['gpt', 'claude', 'gpt'])
        plan = turns('quip', 'claude', 'gpt', opener='claude', why='丙')
        self.assertEqual([w for w, _ in plan], ['claude', 'gpt', 'claude'])
        self.assertIn('丙', plan[0][1])
        self.assertTrue(all(PASS in task for _, task in plan[1:]))
        self.assertNotIn(PASS, plan[0][1])

    def test_ongoing_book_prepares_ending_in_its_last_chapter_once_settled(self):
        meta = self.ctx.library.root / 'book/meta.json'
        data = json.loads(meta.read_text(encoding='utf-8')); data['status'] = 'ongoing'
        meta.write_text(json.dumps(data), encoding='utf-8'); self.ctx.library._cache.clear()
        self.start(0, chat='ending_only')
        self.position(0, settled=True)
        self.assertNotIn('end', self.manager.records)
        self.position(2, settled=False)
        self.assertNotIn('end', self.manager.records)
        self.position(2, settled=True)
        self.assertEqual(self.manager.records['end']['status'], 'ready')

    def test_prefetches_every_quip_in_the_current_episode_and_the_final_episode_ending(self):
        parts = self.ctx.library.root / 'book/parts'
        for number, count in ((1, 36), (2, 36)):
            (parts / f'{number:02}.txt').write_text(f'# 第 {number} 章 | 第 {number} 章\n\n' + '\n\n'.join([BLOCK] * count),
                                                  encoding='utf-8')
        synthesize = self.broker.request.side_effect

        def hold_interlude_audio(path, *args, **kwargs):
            if 'together' not in path.parts:
                synthesize(path, *args, **kwargs)

        self.broker.request.side_effect = hold_interlude_audio
        self.start()
        data = self.client.get(self.base + '/book/segments?guest=gpt').json()
        # Two picks in 36 lines; the next 集 is neither picked nor written yet.
        self.assertEqual(data['chapter_chats'], ['q17', 'q35'])
        for ident in data['chapter_chats']:
            self.assertEqual(data['segments'][ident]['status'], 'ready')
            self.assertEqual(data['segments'][ident]['audio_turns'], 0)
        self.assertEqual(set(data['segments']), {'enter', 'q17', 'q35', 'end'})
        self.assertEqual(data['segments']['end']['status'], 'pending')
        self.assertFalse(data['preparing'])
        self.position(36)
        data = self.client.get(self.base + '/book/segments?guest=gpt').json()
        # The final part's last line belongs to the ending, so its one pick sits just before it.
        self.assertEqual(data['chapter_chats'], ['q70', 'end'])
        self.assertTrue(all(data['segments'][ident]['status'] == 'ready' for ident in data['chapter_chats']))
        self.assertFalse(self.manager.played)
        prompt = json.loads(FakeRunner.calls[-1][2])
        self.assertEqual(prompt['目前段落']['part'], 2)
        # The skipped first 集 is not recalled; the chats written ahead in this one are.
        ahead = [l['zh'] for l in self.manager.records['q70']['lines']]
        self.assertEqual([l['字幕'] for l in prompt['本書已播插話']], ahead[-12:])

    def test_one_episode_prefetches_every_chat_across_its_parts(self):
        parts = self.ctx.library.root / 'book/parts'
        for number, count in ((1, 36), (2, 36)):
            (parts / f'{number:02}.txt').write_text(f'# 第 {number} 章 | 第 {number} 章\n\n' + '\n\n'.join([BLOCK] * count),
                                                  encoding='utf-8')
        (parts.parent / 'batches.json').write_text(json.dumps({'starts': [1], 'parts': 2}), encoding='utf-8')
        self.start()
        data = self.client.get(self.base + '/book/segments?guest=gpt').json()
        self.assertEqual(data['chapter_chats'], ['q17', 'q35', 'q70', 'end'])
        self.assertTrue(all(data['segments'][ident]['status'] == 'ready' for ident in data['chapter_chats']))
        # Written ahead of playback, a later chat still knows the earlier ones it will follow.
        self.assertFalse(self.manager.played)
        self.assertTrue(json.loads(FakeRunner.calls[-1][2])['本書已播插話'])

    def test_switching_episodes_cancels_unfinished_work_from_the_old_episode(self):
        parts = self.ctx.library.root / 'book/parts'
        (parts / '01.txt').write_text('\n\n'.join([BLOCK] * 36), encoding='utf-8')
        gate, started = threading.Event(), threading.Event()
        self.addCleanup(gate.set)

        def slow_first_chapter(who, system, prompt):
            request = json.loads(prompt)
            if request['目前段落']['part'] == 1 and request['本回合任務'].startswith('第 1 回合'):
                started.set()
                gate.wait(3)

        FakeRunner.fail = slow_first_chapter
        self.client.post(self.base + '/visit', json={'guest': 'gpt', 'story_id': 'book'}).raise_for_status()
        self.wait()
        self.client.post(self.base + '/book/position', json={'index': 0, 'entered': True}).raise_for_status()
        self.assertTrue(started.wait(2))
        response = self.client.post(self.base + '/book/position', json={'index': 36})
        response.raise_for_status()
        self.assertEqual(response.json()['chapter_chats'], ['end'])
        gate.set()
        self.wait()
        self.assertEqual(set(self.script()['segments']), {'end'})

    def test_late_guest_admits_she_missed_the_story_instead_of_discussing_it(self):
        path = self.ctx.library.root / 'book/parts/03.txt'
        path.write_text('# 尾聲 | 尾聲\n\n' + '\n\n'.join([BLOCK] * 10) + '\n', encoding='utf-8')
        self.ctx.library._cache.clear()
        story = self.ctx.library.get('book')
        last = len(story.segments) - 1
        self.start(last - 1, chat='ending_only')
        record = self.manager.records['end']
        self.assertTrue(record['late'])
        self.assertEqual((record['status'], record['turns']), ('ready', 3))
        self.assertEqual([l['speaker'] for l in record['lines'] if l['turn_end']], ['claude', 'gpt', 'claude'])
        prompts = [json.loads(c[2]) for c in FakeRunner.calls]
        guest = next(p for p in prompts if '前面的劇情沒聽到' in p['本回合任務'])
        self.assertIn('很晚才進來', guest['客人在場狀態'])
        self.assertFalse(any('角色與選擇' in p['本回合任務'] for p in prompts))
        # Someone who heard most of the book still gets the full discussion.
        self.depart(); self.start(0, chat='ending_only')
        self.position(next(s.index for s in story.segments if s.part == story.segments[-1].part))
        self.assertNotIn('late', self.manager.records['end'])
        self.assertEqual(self.manager.records['end']['turns'], 11)

    def test_each_turn_uses_own_persona_provider_relation_without_memory(self):
        memory = self.ctx.library.root / '_talk/memory.md'; memory.parent.mkdir(exist_ok=True)
        memory.write_text('MEMORY_MUST_NOT_LEAK', encoding='utf-8')
        self.start()
        # Each picks her stops, then the guest opens, the host answers and the guest lets it rest.
        self.assertEqual([c[0] for c in FakeRunner.calls], ['gpt', 'claude', 'gpt', 'claude', 'gpt'])
        for who, system, prompt, env, voiced in FakeRunner.calls:
            other = 'gpt' if who == 'claude' else 'claude'
            self.assertIn(f'PERSONA_{who}', system)
            self.assertNotIn(f'PERSONA_{other}', system)
            self.assertIn(f'REL_{who}_{other}', system)
            self.assertNotIn(f'REL_{who}_grok', system)
            self.assertNotIn('MEMORY_MUST_NOT_LEAK', system + prompt)
            self.assertEqual(env['AI_CHARACTER'], who)
            self.assertTrue(voiced)
        self.assertEqual(self.script()['segments']['q1']['status'], 'ready')

    def test_every_turn_states_who_is_host_guest_and_whose_room(self):
        self.start()
        for who, system, prompt, *_ in FakeRunner.calls:
            role = json.loads(prompt)['你的身分']
            self.assertIn(role, system)
            self.assertIn('橙花書房', role)
            if who == 'claude':
                self.assertTrue(role.startswith('你是主人'))
                self.assertIn('GPT', role)
            else:
                self.assertTrue(role.startswith('你是客人'))
                self.assertIn('不是你的', role)
        said = [l['人物'] for c in FakeRunner.calls for l in json.loads(c[2]).get('本段已有回合', [])]
        self.assertTrue(said and all(name in ('Claude', 'GPT') for name in said))

    def test_mid_story_guest_only_gets_heard_content_host_gets_all(self):
        path = self.ctx.library.root / 'book/parts/01.txt'
        path.write_text('# 前半 | 前半章節\n\n[think]\nその理由は、まだ誰にも分からない。\nEARLY_SECRET\n\n'+SECOND, encoding='utf-8')
        self.start(1)
        guest_calls = [c for c in FakeRunner.calls if c[0] == 'gpt']
        host_calls = [c for c in FakeRunner.calls if c[0] == 'claude']
        self.assertNotIn('EARLY_SECRET', guest_calls[0][2])
        self.assertIn('EARLY_SECRET', host_calls[0][2])
        self.assertIn('我明白那種心情', guest_calls[0][2])
        # The same holds when they speak, not only when they pick.
        self.assertTrue(all('EARLY_SECRET' not in c[2] for c in guest_calls))
        self.assertIn('本段已有回合', host_calls[-1][2])
        self.assertIn('EARLY_SECRET', host_calls[-1][2])

    def test_guest_stays_present_when_a_new_part_begins(self):
        self.start(1)
        story = self.ctx.library.get('book')
        data = json.loads(self.manager.prompt(story, {'id': 'end', 'kind': 'ending', 'index': 2},
                                              dict(self.manager.visit), 'gpt', [], '測試'))
        # 已聽內容 holds only part 2, so the prompt has to say she has been here all along.
        self.assertNotIn('是否中途闖入', data)
        self.assertIn('早就入場', data['客人在場狀態'])
        self.assertIn('前半章節', data['客人在場狀態'])
        self.assertIn('不要問現在講到哪', data['客人在場狀態'])

    def test_guest_problem_uses_host_cowrite_with_both_personas(self):
        self.settings.bad.add('gpt')
        self.start()
        # One call picks for both, one writes the chat: both from the host's interface.
        self.assertEqual([c[0] for c in FakeRunner.calls], ['claude', 'claude'])
        for call in FakeRunner.calls:
            self.assertIn('PERSONA_claude', call[1])
            self.assertIn('PERSONA_gpt', call[1])
        self.assertEqual(self.script()['segments']['q1']['mode'], 'host')
        self.assertEqual(self.script()['plans']['1']['0']['points'][0]['by'], 'gpt')

    def test_guest_two_invalid_turns_then_host_completes_remaining(self):
        FakeRunner.fail = lambda who, *_: '壞的回覆' if who == 'gpt' else None
        self.start()
        # The same for her picks and for her opening remark: two tries, then the host's interface.
        self.assertEqual([c[0] for c in FakeRunner.calls], ['gpt', 'gpt', 'claude'] * 2)
        self.assertEqual(len(self.script()['segments']['q1']['lines']), 3)

    def test_setting_forces_single_host_call(self):
        self.settings.data['together_mode'] = 'host'
        self.start()
        self.assertEqual([c[0] for c in FakeRunner.calls], ['claude', 'claude'])
        self.assertEqual(self.script()['segments']['q1']['mode'], 'host')

    def test_cowritten_chat_ends_where_a_turn_is_let_pass(self):
        self.settings.data['together_mode'] = 'host'
        FakeRunner.fail = lambda who, system, prompt: None if PICKING in prompt else (
            f'<turn speaker="gpt">\n{BLOCK}\n</turn>\n<turn speaker="claude">\n{PASS}\n</turn>')
        self.start()
        record = self.manager.records['q1']
        self.assertEqual((record['status'], [l['speaker'] for l in record['lines']]), ('ready', ['gpt']))

    def test_validation_counts_lengths_chinese_english_choices_and_loose_text(self):
        self.assertEqual(len(validate_reply('discard this explanation\n\n'+BLOCK+'\n\nignore me')), 1)
        # The spec says 50; a line up to 65 is spoken as it is instead of costing a rewrite.
        self.assertEqual(len(validate_reply(BLOCK.replace('その選択には、別の理由があると思う。', 'あ' * 65))), 1)
        for raw in ('bad', '\n\n'.join([BLOCK] * 3), BLOCK.replace('その選択には、別の理由があると思う。', '短い。'),
                    BLOCK.replace('その選択には、別の理由があると思う。', 'あ' * 66),
                    BLOCK.replace('その選択には、別の理由があると思う。', 'お兄さんに話してみる喵。'),
                    BLOCK.replace('その選択には、別の理由があると思う。', 'これはClaudeの物語だよ。'),
                    BLOCK+'\n<choices>選項</choices>'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                validate_reply(raw)

    def test_bad_reply_retries_once_then_recovers(self):
        count = [0]
        def fail(*_):
            count[0] += 1
            return 'bad' if count[0] == 3 else None
        FakeRunner.fail = fail
        self.start()
        # The third call (after the two of the entrance) is the guest's picks: asked twice, then all goes on.
        self.assertEqual([c[0] for c in FakeRunner.calls], ['gpt', 'gpt', 'claude', 'gpt', 'claude', 'gpt'])
        self.assertEqual(self.manager.records['q1']['status'], 'ready')

    def test_host_two_failures_on_her_own_opening_abandons_segment(self):
        def fail(who, system, prompt):
            if PICKING in prompt:
                return '2｜這句我想說' if who == 'claude' else PASS
            return 'bad' if who == 'claude' else None
        FakeRunner.fail = fail
        with self.assertLogs('together', level='ERROR'):
            self.start()
        self.assertEqual([c[0] for c in FakeRunner.calls], ['gpt', 'claude', 'claude', 'claude'])
        self.assertEqual(self.manager.records['q1']['status'], 'failed')

    def test_cowrite_rejects_invalid_speaker_and_retries(self):
        self.settings.data['together_mode'] = 'host'
        FakeRunner.fail = lambda who, system, prompt: None if PICKING in prompt else '<turn speaker="grok">'+BLOCK+'</turn>'
        with self.assertLogs('together', level='ERROR'):
            self.start()
        self.assertEqual(len(FakeRunner.calls), 3)
        self.assertEqual(self.manager.records['q1']['status'], 'failed')

    def test_relisten_reuses_cache_and_audio(self):
        self.start(); calls = len(FakeRunner.calls)
        self.depart().raise_for_status()
        self.start()
        self.assertEqual(len(FakeRunner.calls), calls)
        self.assertEqual(self.manager.records['q1']['status'], 'ready')

    def test_relisten_accepts_a_cached_script_without_an_explicit_status(self):
        self.start(); calls = len(FakeRunner.calls)
        self.depart().raise_for_status()
        data = self.script()
        del data['segments']['q1']['status']
        del data['variants']['q1']['0']['status']
        self.manager.file(self.ctx.library.get('book'), 'gpt').write_text(json.dumps(data), encoding='utf-8')
        self.start()
        self.assertEqual(self.position(1)['segments']['q1']['status'], 'ready')
        self.assertEqual(len(FakeRunner.calls), calls)

    def test_editing_rules_persona_or_relations_rewrites_cached_chats(self):
        root = self.root
        edits = [root / '.claude/skills/ai-story/together-mode.md', root / 'characters/gpt/persona.md',
                 root / 'characters/claude/relations.md']
        self.start(); self.depart().raise_for_status()
        for path in edits:
            with self.subTest(path=path.name):
                calls = len(FakeRunner.calls)
                self.start(); self.depart().raise_for_status()
                self.assertEqual(len(FakeRunner.calls), calls, 'unchanged text reuses the cache')
                path.write_text(path.read_text(encoding='utf-8') + '\n追加', encoding='utf-8')
                self.start(); self.depart().raise_for_status()
                self.assertGreater(len(FakeRunner.calls), calls)

    def test_story_edit_invalidates_source_hash(self):
        self.start(); original = self.script()['segments']['q1']['source_hash']
        path = self.ctx.library.root / 'book/parts/01.txt'
        path.write_text(path.read_text(encoding='utf-8').replace('那個選擇', '這個決定'), encoding='utf-8')
        self.ctx.library._cache.clear()
        self.position(0)
        self.assertNotEqual(self.script()['segments']['q1']['source_hash'], original)
        # The edited part is picked over again and its chat rewritten.
        self.assertEqual([c[0] for c in FakeRunner.calls], ['gpt', 'claude', 'gpt', 'claude', 'gpt'] * 2)

    def test_heard_from_variants_are_saved_and_reusable(self):
        self.start(); self.depart()
        self.start(1)
        self.assertEqual(set(self.script()['variants']['q1']), {'0', '1'})
        calls = len(FakeRunner.calls)
        self.depart(); self.start(0)
        self.assertEqual(len(FakeRunner.calls), calls)
        self.assertEqual(self.manager.records['q1']['heard_from'], 0)

    def test_extension_invalidates_old_ending_and_schedules_next_remark(self):
        self.start(2)
        self.assertIn('end', self.script()['segments'])
        self.position(3, played='end')
        path = self.ctx.library.root / 'book/parts/03.txt'; path.write_text(BLOCK, encoding='utf-8')
        # The continuation is a later writing session: a 集 of its own.
        (path.parent.parent / 'batches.json').write_text(json.dumps({'starts': [1, 2, 3], 'parts': 3}), encoding='utf-8')
        self.ctx.library._cache.clear()
        self.position(2)
        data = self.script()
        self.assertNotIn('end', data['segments'])
        self.assertNotIn('end', data['variants'])
        # No longer the final part, its only line can be picked.
        self.assertIn('q2', data['segments'])
        self.position(3)
        self.assertEqual(self.manager.records['end']['status'], 'ready')

    def test_ending_alternates_eleven_staged_turns_with_host_first_and_last(self):
        self.start(2)
        record = self.manager.records['end']
        self.assertEqual((record['turns'], len(record['lines'])), (11, 22))
        speakers = [l['speaker'] for l in record['lines'] if l['turn_end']]
        self.assertEqual(speakers, ['claude' if i % 2 == 0 else 'gpt' for i in range(11)])
        tasks = [json.loads(c[2])['本回合任務'] for c in FakeRunner.calls if json.loads(c[2])['本回合任務'].startswith('第 ')]
        for stage, count in (('第一印象', 3), ('角色與選擇', 3), ('主題與餘韻', 3), ('收尾', 2)):
            self.assertEqual(sum(stage in t for t in tasks), count)
        status = self.client.get(self.base + '/book/segments?guest=gpt').json()['segments']['end']
        self.assertEqual(status['audio_turns'], 11)

    def test_ending_stream_publishes_four_turns_before_generation_finishes(self):
        gate = threading.Event(); reached = threading.Event()
        self.addCleanup(gate.set)
        original = FakeRunner.complete
        def delayed(runner, system, prompt, env, voiced=True):
            if '第 5 回合' in prompt:
                reached.set(); gate.wait(3)
            return original(runner, system, prompt, env, voiced)
        with patch.object(FakeRunner, 'complete', delayed):
            response = self.client.post(self.base + '/visit', json={'guest': 'gpt', 'story_id': 'book', 'index': 2})
            response.raise_for_status(); self.wait()
            self.client.post(self.base + '/book/position', json={'index': 2, 'entered': True}).raise_for_status()
            self.assertTrue(reached.wait(2))
            record = self.client.get(self.base + '/book/segments?guest=gpt').json()['segments']['end']
            self.assertEqual((record['status'], record['turns'], record['audio_turns']), ('writing', 4, 4))
            gate.set(); self.wait()

    def test_only_ending_preference_and_ongoing_wait_until_settled(self):
        self.start(chat='ending_only')
        self.assertEqual(set(self.manager.records), {'enter'})
        self.position(2)
        self.assertEqual(set(self.manager.records), {'enter', 'end'})
        self.stop()
        meta = self.ctx.library.root / 'book/meta.json'
        data = json.loads(meta.read_text(encoding='utf-8')); data['status'] = 'ongoing'
        meta.write_text(json.dumps(data), encoding='utf-8'); self.ctx.library._cache.clear()
        self.depart()
        self.start(2)
        self.assertEqual(set(self.manager.records), {'enter'})
        self.position(2, settled=True)
        self.assertIn('end', self.manager.records)

    def test_each_line_uses_speaker_output_profile_voice_and_soon_priority(self):
        from tts_engine import SOON
        self.start()
        for line in self.manager.records['q1']['lines']:
            speaker = self.app.state.players[line['speaker']].state.runtime
            path = self.manager.audio_path('book', line)
            self.assertEqual(path, Path(speaker.cfg['output_dir']) / 'together/claude/book' / speaker.engine.audio_profile / (line['key']+'.ogg'))
            calls = [c for c in self.broker.request.call_args_list if c.args[0] == path]
            self.assertTrue(calls)
            self.assertTrue(any(c.args[3] == SOON for c in calls))
            self.assertEqual(calls[-1].kwargs['character_id'], line['speaker'])
            self.assertEqual(calls[-1].kwargs['voice'], str(speaker.engine.voice))
            self.assertEqual(self.client.get(self.base + f"/book/audio/{line['speaker']}/{line['key']}").status_code, 200)

    def test_templates_fallbacks_greetings_labels_and_all_real_japanese_lines(self):
        for ident in IDS:
            greeting = load_greetings(ROOT / 'characters' / ident / 'greetings.json')['together']
            self.assertEqual(set(greeting), {'visit', 'welcome', 'visit_idle', 'welcome_idle', 'leave', 'farewell',
                                             'leave_idle', 'farewell_idle', 'visit_table', 'welcome_table',
                                             'leave_table', 'farewell_table', 'leave_trpg', 'farewell_trpg', 'wrap'})
            for action in greeting.values():
                for variants in action.values():
                    for emotion, ja, zh in variants:
                        self.assertIsNone(CHINESE_ONLY.search(ja))
                        self.assertFalse(any(c.isascii() and c.isalpha() for c in ja))
                        self.assertTrue(zh)
        path = Path(self.ctx.cfg['greetings_path'])
        path.write_text('{"together":{"visit":{},"welcome":null}}', encoding='utf-8')
        self.assertEqual(self.manager.template('claude', 'welcome', 'gpt')['ja'], DEFAULT_GREETINGS['together']['welcome']['default'][0][1])
        self.assertEqual(load_greetings(None)['together']['wrap'], DEFAULT_GREETINGS['together']['wrap'])
        self.assertEqual(relation_labels(Path(self.ctx.cfg['persona_path']).with_name('relations.md'))['gpt'], '標籤_gpt')
        self.assertNotIn('REL_claude_grok', relation(Path(self.ctx.cfg['persona_path']).with_name('relations.md'), 'gpt'))

    def test_api_rejects_self_unknown_guest_bad_speaker_key_position_and_second_guest(self):
        for guest in ('claude', 'missing', '../gpt', None):
            self.assertEqual(self.client.post(self.base + '/visit', json={'guest': guest, 'story_id': 'book'}).status_code, 400)
        self.start()
        self.assertEqual(self.client.post(self.base + '/visit', json={'guest': 'grok', 'story_id': 'book'}).status_code, 409)
        for speaker, key in (('grok', '0123456789ab'), ('gpt', 'ABCDEF123456'), ('gpt', 'bad'), ('missing', '0123456789ab')):
            self.assertEqual(self.client.get(self.base + f'/book/audio/{speaker}/{key}').status_code, 400)
        self.assertEqual(self.client.post(self.base + '/book/position', json={'index': -1}).status_code, 400)
        self.assertEqual(self.client.get(self.base + '/book/segments?guest=missing').status_code, 400)

    def test_leave_cancels_worker_and_returns_guest_then_host_without_late_cache_write(self):
        FakeRunner.blocked = threading.Event(); FakeRunner.entered = threading.Event()
        response = self.client.post(self.base + '/visit', json={'guest': 'gpt', 'story_id': 'book'})
        response.raise_for_status(); self.assertTrue(FakeRunner.entered.wait(2))
        response = self.depart(); response.raise_for_status()
        self.assertEqual(response.json()['status'], 'left')
        FakeRunner.blocked.set(); self.wait()
        self.assertIsNone(self.manager.visit)
        self.assertFalse((self.ctx.library.root / 'book/together/gpt.json').exists())

    def test_switch_book_cancels_and_resets_heard_from(self):
        self.start(1)
        shutil.copytree(self.ctx.library.root / 'book', self.ctx.library.root / 'another')
        self.client.post(self.base + '/another/position', json={'index': 0}).raise_for_status()
        self.wait()
        self.assertEqual(self.manager.visit['story_id'], 'another')
        self.assertEqual(self.manager.visit['heard_from'], 0)

    def test_guest_invited_to_an_idle_room_enters_without_a_book_and_stays_for_the_first_one(self):
        response = self.client.post(self.base + '/visit', json={'guest': 'gpt', 'story_id': None, 'chat': 'often'})
        response.raise_for_status(); self.wait()
        self.assertEqual((response.json()['status'], response.json()['story_id']), ('arriving', None))
        self.assertEqual([c[0] for c in FakeRunner.calls], ['gpt', 'claude'])
        for who, system, prompt, *_ in FakeRunner.calls:
            data = json.loads(prompt)
            self.assertNotIn('書名', data)
            self.assertIn('還沒開始', data['你的身分'])
            self.assertIn('還沒開始', system)
            self.assertNotIn('正在為使用者說故事', system.split('## 本回合人物')[1])
        enter = self.client.get(self.base + '/_room/segments?guest=gpt').json()['segments']['enter']
        self.assertEqual([line['speaker'] for line in enter['lines']], ['gpt', 'claude'])
        line = enter['lines'][0]
        self.assertEqual(self.client.get(self.base + f"/_room/audio/gpt/{line['key']}").status_code, 200)
        self.client.post(self.base + '/_room/position', json={'entered': True}).raise_for_status()
        self.client.post(self.base + '/_room/played', json={'segment': 'enter', 'line': 0}).raise_for_status()
        self.assertEqual((self.manager.visit['status'], self.manager.visit['story_id']), ('listening', None))
        # The first book she hears starts where the player opens it; she is not sent home.
        self.position(1)
        self.assertEqual((self.manager.visit['guest'], self.manager.visit['story_id'], self.manager.visit['heard_from']),
                         ('gpt', 'book', 1))
        self.assertEqual(self.manager.visit['status'], 'listening')

    def test_idle_room_goodbye_and_fallback_arrival_never_mention_a_story(self):
        self.settings.bad.add('gpt')
        with self.assertLogs('together', level='WARNING'):
            self.client.post(self.base + '/visit', json={'guest': 'gpt', 'story_id': None}).raise_for_status(); self.wait()
        enter = self.manager.records['enter']
        self.assertTrue(enter['fallback'])
        visit = load_greetings(self.root / 'characters/gpt/greetings.json')['together']['visit_idle']
        self.assertIn(enter['lines'][0]['ja'], [r[1] for r in visit.get('claude', visit['default'])])
        self.settings.bad.clear()
        self.client.post(self.base + '/_room/position', json={'entered': True}).raise_for_status()
        FakeRunner.calls.clear()
        self.assertEqual(self.client.request('DELETE', self.base + '/visit', json={'now': False}).json()['status'], 'leaving')
        self.wait()
        self.assertEqual([c[0] for c in FakeRunner.calls], ['gpt', 'claude'])
        self.assertIn('沒有一起聽故事', json.loads(FakeRunner.calls[0][2])['目前狀況'])
        leave = self.client.get(self.base + '/_room/segments?guest=gpt').json()['segments']['leave']
        self.assertTrue(all(line['ready'] for line in leave['lines']))

    def test_guest_invited_to_play_arrives_and_leaves_as_a_player_not_a_listener(self):
        self.client.post(self.base + '/visit', json={'guest': 'gpt', 'story_id': None, 'purpose': 'trpg'}).raise_for_status()
        self.wait()
        self.assertEqual([c[0] for c in FakeRunner.calls], ['gpt', 'claude'])
        for who, system, prompt, *_ in FakeRunner.calls:
            data = json.loads(prompt)
            self.assertIn('跑團', data['你的身分'])
            self.assertIn('還沒開團', data['你的身分'])
            self.assertIn('還沒開團', data['本回合任務'])
            self.assertIn('還沒開團', data['目前狀況'])
            for text in (data['你的身分'], data['目前狀況'], system.split('## 本回合人物')[1]):
                self.assertNotIn('說故事', text)
                self.assertNotIn('一起聽', text)
        self.client.post(self.base + '/_room/position', json={'entered': True}).raise_for_status()
        FakeRunner.calls.clear()
        self.assertEqual(self.client.request('DELETE', self.base + '/visit', json={'now': False}).json()['status'], 'leaving')
        self.wait()
        self.assertIn('還沒開團就要回去', json.loads(FakeRunner.calls[0][2])['目前狀況'])
        self.depart()
        # After a game of 三人跑團 the goodbye no longer says that none was played.
        self.client.post(self.base + '/visit', json={'guest': 'gpt', 'story_id': None, 'purpose': 'trpg'}).raise_for_status()
        self.wait()
        self.client.post(self.base + '/_room/position', json={'entered': True}).raise_for_status()
        self.manager.visit['party'] = True
        FakeRunner.calls.clear()
        self.client.request('DELETE', self.base + '/visit', json={'now': False}).raise_for_status()
        self.wait()
        self.assertNotIn('還沒開團', FakeRunner.calls[0][2])
        # An invitation made for a story is unchanged.
        self.depart()
        FakeRunner.calls.clear()
        self.client.post(self.base + '/visit', json={'guest': 'gpt', 'story_id': None}).raise_for_status()
        self.wait()
        self.assertIn('說故事', json.loads(FakeRunner.calls[0][2])['你的身分'])

    def table_note(self, at):
        path = self.ctx.autotrpg.dir / 'visit.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'guest': 'gpt', 'id': '20260101-table-000000', 'fresh': True, 'at': at,
                                    'game': {'標題': '霧裡的漁港', '進度': '跑到結局，也聊過感想了'}}), encoding='utf-8')
        return path

    def test_goodbye_after_a_game_at_the_table_is_about_the_game_not_the_book(self):
        self.start()
        note = self.table_note(time.time() + 60)
        FakeRunner.calls.clear()
        self.assertEqual(self.client.request('DELETE', self.base + '/visit', json={'now': False}).json()['status'], 'leaving')
        self.wait()
        self.assertEqual([c[0] for c in FakeRunner.calls], ['gpt', 'claude'])
        for who, system, prompt, *_ in FakeRunner.calls:
            data = json.loads(prompt)
            self.assertEqual(data['這次跑的團']['標題'], '霧裡的漁港')
            self.assertNotIn('書名', data)
            self.assertIn('測試故事', data['目前狀況'])
            self.assertIn('跑團', data['你的身分'])
            self.assertIn('這一團', data['本回合任務'])
            self.assertNotIn('正在為使用者說故事', system.split('## 本回合人物')[1])
        self.depart()
        self.assertFalse(note.exists())

    def test_goodbye_after_a_three_person_game_is_about_that_game_with_the_listener_at_the_table(self):
        self.client.post(self.base + '/visit', json={'guest': 'gpt', 'story_id': None, 'purpose': 'trpg'}).raise_for_status()
        self.wait()
        self.client.post(self.base + '/_room/position', json={'entered': True}).raise_for_status()
        self.manager.visit['party'] = True
        note = self.ctx.party.dir / 'visit.json'
        note.parent.mkdir(parents=True, exist_ok=True)
        note.write_text(json.dumps({'guest': 'gpt', 'id': '20260101-table-000000', 'fresh': True, 'at': time.time(),
                                    'game': {'標題': '霧裡的漁港', '進度': '跑到結局，也聊過感想了',
                                             '使用者的探索者': '阿明（醫生），由使用者自己扮演'}}), encoding='utf-8')
        FakeRunner.calls.clear()
        self.client.request('DELETE', self.base + '/visit', json={'now': False}).raise_for_status()
        self.wait()
        self.assertEqual([c[0] for c in FakeRunner.calls], ['gpt', 'claude'])
        for who, system, prompt, *_ in FakeRunner.calls:
            data = json.loads(prompt)
            self.assertEqual(data['這次跑的團']['標題'], '霧裡的漁港')
            self.assertIn('使用者各玩一位探索者', data['你的身分'])
            self.assertIn('使用者也在這一團裡', data['本回合任務'])
            for text in (data['你的身分'], data['目前狀況'], data['本回合任務'], system.split('## 本回合人物')[1]):
                self.assertNotIn('說故事', text.replace('不要說成是來聽她說故事的', '').replace('這次沒有聽主人說故事', ''))
                self.assertNotIn('一起聽', text)
                self.assertNotIn('旁邊聽', text)
        self.depart()
        self.assertFalse(note.exists())

    def test_a_book_told_after_the_game_keeps_the_goodbye_on_the_book(self):
        self.start()
        self.table_note(0)
        FakeRunner.calls.clear()
        self.client.request('DELETE', self.base + '/visit', json={'now': False}).raise_for_status()
        self.wait()
        data = json.loads(FakeRunner.calls[0][2])
        self.assertEqual((data['書名'], data['這次也跑了一團']['標題']), ('測試故事', '霧裡的漁港'))
        self.assertIn('還跑了一團', data['本回合任務'])
        self.assertNotIn('這次跑的團', data)

    def test_fixed_goodbye_after_a_game_uses_the_table_lines_and_a_new_visit_forgets_the_game(self):
        self.settings.data['live_greetings'] = False
        rows = lambda who, action, other: [r[1] for r in (lambda s: s.get(other, s['default']))(
            load_greetings(self.root / 'characters' / who / 'greetings.json')['together'][action])]
        self.client.post(self.base + '/visit', json={'guest': 'gpt', 'story_id': None}).raise_for_status()
        self.client.post(self.base + '/_room/position', json={'entered': True}).raise_for_status()
        note = self.table_note(time.time())
        self.client.request('DELETE', self.base + '/visit', json={'now': False}).raise_for_status()
        leave = self.manager.records['leave']['lines']
        self.assertIn(leave[0]['ja'], rows('gpt', 'leave_trpg', 'claude'))
        self.assertIn(leave[1]['ja'], rows('claude', 'farewell_trpg', 'gpt'))
        self.depart()
        # A game left over from a visit that never said goodbye is not the next visit's.
        self.table_note(time.time())
        self.client.post(self.base + '/visit', json={'guest': 'gpt', 'story_id': None}).raise_for_status()
        self.assertFalse(note.exists())

    def test_reopened_player_keeps_a_guest_who_never_heard_a_book(self):
        response = self.client.post(self.base + '/visit', json={
            'guest': 'gpt', 'story_id': None, 'idle': True, 'restore': True, 'status': 'listening'})
        response.raise_for_status()
        self.assertEqual((response.json()['status'], response.json()['story_id']), ('listening', None))
        self.assertNotIn('enter', self.manager.records)

    def test_delete_cascades_transcript_all_five_voices_and_queued_work(self):
        self.start()
        unrelated = []
        for ident in IDS:
            folder = self.root / f'characters/{ident}/output/together/claude/book/old-voice'
            folder.mkdir(parents=True, exist_ok=True); (folder / 'old.ogg').write_bytes(b'x')
            other = self.root / f'characters/{ident}/output/together/gpt/book/current/keep.ogg'
            other.parent.mkdir(parents=True); other.write_bytes(b'keep'); unrelated.append(other)
        self.broker.drop.reset_mock()
        self.client.delete('/c/claude/api/stories/book').raise_for_status()
        self.assertFalse((self.ctx.library.root / 'book').exists())
        for ident in IDS:
            folder = self.root / f'characters/{ident}/output/together/claude/book'
            self.assertFalse(folder.exists())
            self.broker.drop.assert_any_call(folder)
        self.assertTrue(all(p.is_file() for p in unrelated))
        self.assertTrue((self.root / 'characters/gpt/stories/book/meta.json').is_file())

    def test_refresh_restores_heard_range_without_replaying_entry(self):
        self.start(1)
        result = self.start(2, restore=True, heard_from=1)
        self.assertEqual(result['heard_from'], 1)
        self.assertEqual(result['lines'], [])

    def test_restore_without_a_saved_phase_or_while_leaving_does_not_revive(self):
        for extra in ({}, {'status': 'leaving'}):
            response = self.client.post(self.base + '/visit', json={
                'guest': 'gpt', 'story_id': 'book', 'index': 0, 'restore': True, **extra})
            self.assertEqual(response.status_code, 409)
            self.assertIsNone(self.manager.visit)

    def test_reopened_player_keeps_a_listening_guest_without_a_new_entrance(self):
        result = self.start(2, restore=True, heard_from=1, status='listening')
        self.assertEqual((result['status'], result['heard_from']), ('listening', 1))
        self.assertNotIn('enter', self.manager.records)
        self.assertEqual(self.manager.visit['status'], 'listening')

    def test_idle_restore_uses_the_closed_book_for_farewell_without_advancing_reading(self):
        story = self.ctx.library.get('book')
        write_progress(story.path, {'index': 2, 'total': 3, 'finished': True})
        with patch.object(self.manager, 'position', wraps=self.manager.position) as position:
            for _ in range(2):
                result = self.start(restore=True, idle=True, heard_from=1, status='listening')
                self.assertEqual((result['status'], result['index'], result['heard_from']), ('listening', 2, 1))
            position.assert_not_called()
        self.assertFalse(self.manager.records)
        self.assertFalse([c for c in FakeRunner.calls if '即時' in c[2]])

        response = self.client.request('DELETE', self.base + '/visit', json={'now': False})
        self.assertEqual(response.json()['status'], 'leaving')
        self.wait()
        leave = self.client.get(self.base + '/book/segments?guest=gpt').json()['segments']['leave']
        self.assertEqual([line['speaker'] for line in leave['lines']], ['gpt', 'claude'])
        self.assertTrue(all(line['ready'] for line in leave['lines']))
        self.assertEqual(self.depart().json()['status'], 'left')
        self.assertIsNone(self.manager.visit)

    def test_reopened_player_brings_a_guest_on_her_way_in_again(self):
        result = self.start(1, restore=True, heard_from=0, status='arriving')
        self.assertEqual((result['status'], result['heard_from']), ('arriving', 1))
        self.assertIn('enter', self.manager.records)
        self.assertTrue(self.manager.visit['mid_story'])

    def test_restore_does_not_replace_a_different_guest(self):
        self.start()
        response = self.client.post(self.base + '/visit', json={
            'guest': 'gemini', 'story_id': 'book', 'index': 0, 'restore': True, 'status': 'listening'})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.manager.visit['guest'], 'gpt')

    def test_live_departure_audio_is_temporary_and_can_be_replayed_after_leaving(self):
        self.start()
        response = self.client.request('DELETE', self.base + '/visit', json={'now': False})
        self.assertEqual(response.json()['status'], 'leaving')
        self.wait()
        lines = list(self.manager.records['leave']['lines'])
        self.depart()
        for line in lines:
            path = f"/book/audio/{line['speaker']}/{line['key']}"
            self.assertEqual(self.client.get(self.base + path).status_code, 200)
            self.assertIn('/output/chat/', self.manager.audio_path('book', line).as_posix())

    def test_same_guest_generation_is_serial_across_host_rooms(self):
        FakeRunner.blocked = threading.Event(); FakeRunner.entered = threading.Event()
        response = self.client.post(self.base + '/visit', json={'guest': 'gpt', 'story_id': 'book'})
        response.raise_for_status(); self.assertTrue(FakeRunner.entered.wait(2))
        other = self.app.state.players['deepseek'].state.runtime.together
        other.providers = self.settings
        self.addCleanup(other.stop)
        self.client.post('/c/deepseek/api/together/visit', json={'guest': 'gpt', 'story_id': 'book'}).raise_for_status()
        self.assertEqual(other.records['enter']['status'], 'pending')
        self.assertEqual(len(FakeRunner.calls), 1)
        self.manager.stop(); FakeRunner.blocked.set()
        self.wait(); other.worker.join(3)
        self.assertEqual(other.records['enter']['status'], 'ready')

    def test_prior_played_interludes_are_context_but_future_generated_ones_are_not(self):
        self.start()
        for i in range(2): self.manager.acknowledge('book', {'segment': 'q1', 'line': i})
        self.position(2, played='q1')
        prompts = [json.loads(c[2]) for c in FakeRunner.calls if '第一印象' in c[2]]
        self.assertTrue(prompts[0]['本書已播插話'])
        self.assertEqual(len(prompts[0]['本書已播插話']), 2)

    def test_discussion_of_the_book_recalls_only_the_chat_lines_that_were_played(self):
        self.ctx.cfg['discuss_prewarm'] = False
        # One 集: the book discussion keeps the chats of the 集 being talked about at hand.
        (self.ctx.library.root / 'book/batches.json').write_text(json.dumps({'starts': [1], 'parts': 2}), encoding='utf-8')
        self.ctx.library._cache.clear()
        self.start()
        self.manager.acknowledge('book', {'segment': 'q1', 'line': 0})
        self.manager.acknowledge('book', {'segment': 'q1', 'line': 0})
        heard = json.loads((self.ctx.library.root / 'book/together/_heard.json').read_text(encoding='utf-8'))['chats']
        self.assertEqual([(e['guest'], e['id'], e['kind'], e['index'], len(e['lines'])) for e in heard],
                         [('gpt', 'q1', 'quip', 1, 1)])
        # Not before the listener has heard up to the stop.
        self.progress(0)
        self.assertNotIn('你和客人說過的話', self.ctx.discuss.context('book'))
        self.progress(2, True)
        context = self.ctx.discuss.context('book')
        section = context.split('## 聽故事時你和客人說過的話')[1].split('\n## ')[0]
        name = self.manager.card('gpt')[0]
        self.assertIn(f'### 講到「前半章節」（第 2 句）時，和{name}\n', section)
        who = '你' if self.manager.records['q1']['lines'][0]['speaker'] == 'claude' else name
        self.assertIn(f'{who}：那個選擇還有另一個理由。', section)
        # The second line of the chat was written but never played.
        self.assertEqual(section.count('那個選擇還有另一個理由。'), 1)
        # Entrances and goodbyes are not kept.
        self.manager.acknowledge('book', {'segment': 'enter', 'line': 0})
        self.assertEqual(len(json.loads((self.ctx.library.root / 'book/together/_heard.json')
                                        .read_text(encoding='utf-8'))['chats']), 1)

    def test_chats_from_before_the_log_count_only_where_the_guest_sat_through_the_stop(self):
        self.start()
        log = self.ctx.library.root / 'book/together/_heard.json'
        self.assertIn('q1', self.script()['segments'])
        # The guest has only heard the first line: the chat prepared for the stop after it was not played.
        self.manager.backfill_heard()
        self.assertEqual(json.loads(log.read_text(encoding='utf-8')), {'chats': []})
        log.unlink()
        self.position(1)
        self.manager.backfill_heard()
        chats = json.loads(log.read_text(encoding='utf-8'))['chats']
        self.assertEqual([(e['guest'], e['id'], e['index']) for e in chats], [('gpt', 'q1', 1)])
        self.assertEqual(len(chats[0]['lines']), len(self.script()['segments']['q1']['lines']))
        # Once a book has its log, what is prepared later is never taken as played.
        log.write_text('{"chats": []}', encoding='utf-8')
        self.manager.backfill_heard()
        self.assertEqual(json.loads(log.read_text(encoding='utf-8')), {'chats': []})

    def test_settings_default_validation_and_persistence(self):
        settings = self.client.get('/api/ai-settings').json()
        self.assertEqual(settings['together_mode'], 'each')
        settings['together_mode'] = 'host'
        result = self.client.put('/api/ai-settings', json=settings)
        result.raise_for_status()
        self.assertEqual(result.json()['together_mode'], 'host')
        settings = result.json(); settings['together_mode'] = 'invalid'
        self.assertEqual(self.client.put('/api/ai-settings', json=settings).status_code, 400)
        settings = self.client.get('/api/ai-settings').json()
        self.assertIs(settings['live_greetings'], True)
        settings['live_greetings'] = False
        result = self.client.put('/api/ai-settings', json=settings)
        result.raise_for_status()
        self.assertIs(result.json()['live_greetings'], False)
        settings = result.json(); settings['live_greetings'] = 'off'
        self.assertEqual(self.client.put('/api/ai-settings', json=settings).status_code, 400)
        # The switch on the first settings page saves by itself and moves the revision on.
        before = self.client.get('/api/ai-settings').json()
        result = self.client.put('/api/ai-settings/live-greetings', json={'value': True})
        result.raise_for_status()
        self.assertEqual(result.json(), {'revision': before['revision'] + 1, 'live_greetings': True})
        self.assertIs(self.client.get('/api/ai-settings').json()['live_greetings'], True)
        self.assertEqual(self.client.put('/api/ai-settings/live-greetings', json={'value': 'off'}).status_code, 400)

    def test_prewritten_arrival_and_goodbye_lines_are_all_recorded_ahead_and_kept(self):
        self.broker.request.reset_mock()
        self.manager.prerecord_fixed()
        kept = self.ctx.FIXED_VOICE_DIR
        paths = {call.args[0] for call in self.broker.request.call_args_list}
        self.assertTrue(paths and all(path.parent == kept for path in paths))
        greetings = json.loads((self.root / 'characters/claude/greetings.json').read_text(encoding='utf-8'))['together']
        for action, section in greetings.items():
            for other in ('gpt', 'gemini'):
                for emotion, ja, _zh in section.get(other, section['default']):
                    self.assertIn(kept / f'{voice_key(ja, emotion)}.ogg', paths, (action, other))
        # Whatever the host then draws for an invitation is among them.
        self.settings.data['live_greetings'] = False
        self.client.post(self.base + '/visit', json={'guest': 'gpt', 'story_id': None}).raise_for_status()
        self.assertIn(self.manager.audio_path(None, self.manager.records['enter']['lines'][1]), paths)

    def test_fixed_greetings_setting_uses_prewritten_arrival_and_goodbye_without_any_provider_call(self):
        self.settings.data['live_greetings'] = False
        rows = lambda who, action, other: [r[1] for r in (lambda s: s.get(other, s['default']))(
            load_greetings(self.root / 'characters' / who / 'greetings.json')['together'][action])]
        # A book being told is walked into as a story, whatever the invitation was for.
        for story_id, purpose, idle in ((None, None, '_idle'), (None, 'trpg', '_table'), ('book', 'trpg', '')):
            scope = story_id or '_room'
            self.client.post(self.base + '/visit', json={'guest': 'gpt', 'story_id': story_id, 'purpose': purpose}).raise_for_status()
            enter = self.manager.records['enter']
            self.assertEqual((enter['status'], [l['speaker'] for l in enter['lines']]), ('ready', ['gpt', 'claude']))
            self.assertIsNone(self.manager.transition_timer)
            self.assertIn(enter['lines'][0]['ja'], rows('gpt', 'visit' + idle, 'claude'))
            self.assertIn(enter['lines'][1]['ja'], rows('claude', 'welcome' + idle, 'gpt'))
            # Their recordings go where they are kept, not with the chat audio cleared on restart.
            for line in enter['lines']:
                kept = self.manager.lookup(line['speaker']).FIXED_VOICE_DIR
                self.assertEqual(self.manager.audio_path(story_id, line), kept / f"{line['key']}.ogg")
            self.client.post(self.base + f'/{scope}/position', json={'entered': True}).raise_for_status()
            for i in range(2):
                self.client.post(self.base + f'/{scope}/played', json={'segment': 'enter', 'line': i}).raise_for_status()
            self.assertTrue(self.manager.records['enter']['fallback'])
            self.assertEqual(self.client.request('DELETE', self.base + '/visit', json={'now': False}).json()['status'], 'leaving')
            leave = self.client.get(self.base + f'/{scope}/segments?guest=gpt').json()['segments']['leave']
            self.assertTrue(all(line['ready'] for line in leave['lines']))
            self.assertIn(leave['lines'][0]['ja'], rows('gpt', 'leave' + idle, 'claude'))
            self.assertIn(leave['lines'][1]['ja'], rows('claude', 'farewell' + idle, 'gpt'))
            self.depart()
        self.assertFalse([c for c in FakeRunner.calls if '即時' in c[2]])

    def test_claude_one_shot_runner_has_no_tools_and_uses_talk_model(self):
        provider = {'kind': 'claude', 'id': 'claude', 'name': 'Claude', 'command': 'claude.exe', 'talk_model': 'sonnet'}
        process = cli_proc(json.dumps({'result': BLOCK}))
        with patch('provider_runner.ProviderSettings.executable', return_value='claude.exe'), patch('provider_runner.subprocess.Popen', return_value=process) as popen:
            self.assertEqual(ProviderRunner(provider).complete('SYSTEM', 'PROMPT', {}, voiced=True), BLOCK)
        command = popen.call_args.args[0]
        self.assertIn('--no-session-persistence', command)
        self.assertEqual(command[command.index('--tools') + 1], '')
        self.assertEqual(command[command.index('--model') + 1], 'sonnet')

    def live_invite(self, host='claude', guest='deepseek', index=0, admit=True):
        manager = self.app.state.players[host].state.runtime.together
        manager.providers = self.settings
        if manager is not self.manager:
            def stop_other():
                manager.stop()
                if manager.worker: manager.worker.join(4)
            self.addCleanup(stop_other)
        response = self.client.post(f'/c/{host}/api/together/visit', json={'guest': guest, 'story_id': 'book', 'index': index})
        response.raise_for_status()
        manager.worker.join(4)
        if admit:
            self.client.post(f'/c/{host}/api/together/book/position', json={'index': index, 'entered': True}).raise_for_status()
            if manager.worker: manager.worker.join(4)
        return manager, response.json()

    def use_gag(self, count=None, surrendered=False):
        for who in ('claude', 'deepseek'):
            shutil.copyfile(ROOT / f'characters/{who}/relations.md', self.root / f'characters/{who}/relations.md')
        self.gag_path = self.root / 'characters/claude/relations-state.json'
        if count is not None:
            self.gag_path.write_text(json.dumps({'gags': {'chan': {'count': count, 'surrendered': surrendered}}}), encoding='utf-8')
        # Whenever DeepSeek speaks; her picks and her optional last word stay the defaults.
        FakeRunner.fail = lambda who, system, prompt: (
            '[playful]\nクウちゃん、クウちゃん、お話を聞きに来ましたよぉ。\n克醬，克醬，我來聽故事囉。'
            if who == 'deepseek' and PICKING not in prompt and LAST_WORD not in prompt else None)

    def report(self, manager, segment, index):
        response = self.client.post(f'/c/{manager.host}/api/together/book/played', json={'segment': segment, 'line': index})
        response.raise_for_status()
        if manager.worker: manager.worker.join(4)
        return response.json()

    def test_live_enter_returns_arriving_immediately_and_does_not_stop_story(self):
        FakeRunner.blocked = threading.Event(); FakeRunner.entered = threading.Event()
        started = time.monotonic()
        response = self.client.post(self.base + '/visit', json={'guest': 'gpt', 'story_id': 'book', 'index': 1})
        self.assertLess(time.monotonic() - started, 1)
        self.assertEqual(response.json()['status'], 'arriving')
        self.assertEqual(response.json()['lines'], [])
        self.assertTrue(FakeRunner.entered.wait(2))
        self.client.post(self.base + '/book/position', json={'index': 2}).raise_for_status()
        self.assertEqual(self.manager.visit['status'], 'arriving')
        self.assertEqual(self.manager.visit['index'], 2)
        self.assertNotIn('end', self.manager.records)
        FakeRunner.blocked.set(); self.wait()
        self.client.post(self.base + '/book/position', json={'index': 2, 'entered': True}).raise_for_status()
        self.wait()
        self.assertEqual(self.manager.visit['heard_from'], 2)

    def test_live_entrance_and_leave_use_own_providers_and_current_context(self):
        manager, result = self.live_invite(guest='gpt', index=1, admit=False)
        calls = list(FakeRunner.calls)
        self.assertEqual([c[0] for c in calls], ['gpt', 'claude'])
        for who, system, prompt, *_ in calls:
            data = json.loads(prompt)
            self.assertIn(f'PERSONA_{who}', system)
            self.assertNotIn('PERSONA_'+('gpt' if who == 'claude' else 'claude'), system)
            self.assertEqual(data['書名'], '測試故事')
            self.assertTrue(data['現在時間'])
            self.assertTrue(data['是否中途闖入'])
            self.assertEqual(data['目前段落']['part'], 1)
        self.client.post(self.base + '/book/position', json={'index': 1, 'entered': True}).raise_for_status(); self.wait()
        self.report(manager, 'enter', 0)
        manager.visit['entered_at'] = time.monotonic() - 123
        FakeRunner.calls.clear()
        result = self.client.request('DELETE', self.base + '/visit', json={'now': False})
        self.assertEqual(result.json()['status'], 'leaving'); self.wait()
        self.assertEqual([c[0] for c in FakeRunner.calls], ['gpt', 'claude'])
        for call in FakeRunner.calls:
            data = json.loads(call[2])
            self.assertGreaterEqual(data['一起聽了幾秒'], 123)
            self.assertEqual(len(data['本書已播插話']), 1)
        lines = manager.records['leave']['lines']
        self.assertEqual(len([l for l in lines if l['speaker'] == 'claude']), 1)

    def test_silent_departure_does_not_generate_and_cancels_arrival(self):
        FakeRunner.blocked = threading.Event(); FakeRunner.entered = threading.Event()
        self.client.post(self.base + '/visit', json={'guest': 'gpt', 'story_id': 'book'}).raise_for_status()
        self.assertTrue(FakeRunner.entered.wait(2))
        calls = len(FakeRunner.calls)
        self.depart().raise_for_status()
        FakeRunner.blocked.set(); self.wait()
        self.assertIsNone(self.manager.visit)
        self.assertNotIn('leave', self.manager.records)
        self.assertEqual(len(FakeRunner.calls), calls)

    def test_arrival_failure_and_unavailable_provider_use_minimal_fallback(self):
        self.settings.bad.add('gpt')
        with self.assertLogs('together', level='WARNING'):
            manager, _ = self.live_invite(guest='gpt', admit=False)
        self.assertTrue(manager.records['enter']['fallback'])
        self.assertEqual(len(manager.records['enter']['lines']), 2)
        visit = load_greetings(self.root / 'characters/gpt/greetings.json')['together']['visit']
        self.assertIn(manager.records['enter']['lines'][0]['ja'], [r[1] for r in visit.get('claude', visit['default'])])

    def test_arrival_three_minute_deadline_and_leave_30_second_deadline_cover_audio(self):
        manager, _ = self.live_invite(guest='gpt')
        self.client.request('DELETE', self.base + '/visit', json={'now': False}).raise_for_status(); self.wait()
        for ident, seconds in (('leave', 30),):
            timer = manager.transition_timer
            self.assertEqual(timer.interval, seconds)
            for line in manager.records[ident]['lines']: manager.audio_path('book', line).unlink(missing_ok=True)
            timer.function(*timer.args)
            self.assertTrue(manager.records[ident]['fallback'])
        self.depart()
        manager, _ = self.live_invite(guest='gpt', admit=False)
        timer = manager.transition_timer
        self.assertEqual(timer.interval, 180)
        for line in manager.records['enter']['lines']: manager.audio_path('book', line).unlink(missing_ok=True)
        timer.function(*timer.args)
        self.assertTrue(manager.records['enter']['fallback'])
        self.assertEqual(manager.records['enter']['status'], 'ready')

    def test_invalid_leave_retries_then_falls_back_and_silent_second_click_cancels(self):
        self.start()
        FakeRunner.fail = lambda *_: '<choices>不合法</choices>'
        with self.assertLogs('together', level='WARNING'):
            self.client.request('DELETE', self.base + '/visit', json={'now': False}).raise_for_status(); self.wait()
        self.assertTrue(self.manager.records['leave']['fallback'])
        calls = len(FakeRunner.calls)
        self.depart()
        self.assertIsNone(self.manager.visit)
        self.assertEqual(len(FakeRunner.calls), calls)

    def test_ending_generates_backup_first_and_discards_it_after_all_turns(self):
        self.start(2)
        self.assertIn('心得備用收尾', json.loads(FakeRunner.calls[0][2])['本回合任務'])
        self.assertEqual(FakeRunner.calls[0][0], 'claude')
        self.assertNotIn('wrap', self.manager.records)
        self.assertNotIn('wrap', self.script()['segments'])
        self.assertEqual(self.client.get('/c/claude/api/together-wrap').status_code, 404)

    def test_failed_backup_uses_generic_wrap_before_streaming_turns(self):
        gate = threading.Event(); reached = threading.Event(); self.addCleanup(gate.set)
        def fail(who, system, prompt):
            if '心得備用收尾' in prompt: return 'bad'
            if '第 5 回合' in prompt: reached.set(); gate.wait(3)
        FakeRunner.fail = fail
        self.live_invite(guest='gpt', index=2, admit=False)
        self.client.post(self.base + '/book/position', json={'index': 2, 'entered': True}).raise_for_status()
        self.assertTrue(reached.wait(2))
        self.assertIn(self.manager.records['wrap']['lines'][0]['ja'], [r[1] for r in load_greetings(self.ctx.cfg['greetings_path'])['together']['wrap']['default']])
        gate.set(); self.wait()

    def test_gag_counts_only_reported_deepseek_lines_multiple_matches_and_dedupes(self):
        self.use_gag()
        manager, _ = self.live_invite()
        self.assertFalse(self.gag_path.exists())
        result = self.report(manager, 'enter', 0)
        self.assertFalse(result['duplicate'])
        self.assertEqual(read_gags(self.gag_path)['gags']['chan']['count'], 2)
        self.assertTrue(self.report(manager, 'enter', 0)['duplicate'])
        self.assertEqual(read_gags(self.gag_path)['gags']['chan']['count'], 2)
        self.report(manager, 'enter', 1)
        self.assertEqual(read_gags(self.gag_path)['gags']['chan']['count'], 2)
        # Unplayed, prefetched break lines contribute nothing.
        self.assertTrue(manager.records['q1']['lines'])
        self.assertEqual(read_gags(self.gag_path)['gags']['chan']['count'], 2)

    def test_gag_counts_reverse_host_room_across_books_and_visits(self):
        self.use_gag()
        manager, _ = self.live_invite(host='deepseek', guest='claude')
        self.report(manager, 'enter', 1)
        self.assertEqual(read_gags(self.gag_path)['gags']['chan']['count'], 2)
        self.assertFalse((self.root / 'characters/deepseek/relations-state.json').exists())
        self.client.request('DELETE', '/c/deepseek/api/together/visit', json={'now': True}).raise_for_status()
        manager, _ = self.live_invite()
        self.report(manager, 'enter', 0)
        self.assertEqual(read_gags(self.gag_path)['gags']['chan']['count'], 4)
        shutil.copytree(self.ctx.library.root / 'book', self.ctx.library.root / 'another')
        manager.position('another', {'index': 0}); self.wait()
        manager.acknowledge('another', {'segment': 'q1', 'line': 0}); self.wait()
        self.assertEqual(read_gags(self.gag_path)['gags']['chan']['count'], 6)

    def test_all_gag_stage_notes_and_once_self_are_selected_from_declaration(self):
        self.use_gag()
        for count, text in ((0, '一定要正式抗議'), (5, '一定要正式抗議'), (6, '抗議變短'),
                            (15, '抗議變短'), (16, '半放棄'), (29, '半放棄'), (30, '唯一一次的投降')):
            self.gag_path.write_text(json.dumps({'gags': {'chan': {'count': count, 'surrendered': False}}}), encoding='utf-8')
            self.assertIn(text, self.manager.gags.context('claude', 'deepseek')['notes'][0]['note'])
        self.gag_path.write_text(json.dumps({'gags': {'chan': {'count': 31, 'surrendered': True}}}), encoding='utf-8')
        self.assertIn('已經接受', self.manager.gags.context('claude', 'deepseek')['notes'][0]['note'])
        owner_note = self.manager.gags.context('claude', 'deepseek')['notes'][0]['稱呼方向']
        self.assertIn('克醬', owner_note)
        self.assertIn('不要用這個暱稱叫她', owner_note)
        self.assertIn('是你叫對方的暱稱', self.manager.gags.context('deepseek', 'claude')['notes'][0]['稱呼方向'])
        self.assertIn('不要每次都提', self.manager.gags.context('deepseek', 'claude')['notes'][0]['note'])

    def test_surrender_waits_for_claude_playback_and_partner_reaction_is_once(self):
        self.use_gag(29)
        manager, _ = self.live_invite()
        self.assertFalse(read_gags(self.gag_path)['gags']['chan']['surrendered'])
        self.report(manager, 'enter', 0)  # 31: replace the already prefetched Claude response.
        host = manager.records['enter']['lines'][1]
        self.assertEqual(host['gag_events'][0]['kind'], 'self')
        self.assertFalse(read_gags(self.gag_path)['gags']['chan']['surrendered'])
        self.report(manager, 'enter', 1)
        self.assertTrue(read_gags(self.gag_path)['gags']['chan']['surrendered'])
        first = manager.records['q1']['lines'][0]
        self.assertEqual(first['gag_events'][0]['kind'], 'partner')
        self.report(manager, 'q1', 0)
        self.assertFalse(read_gags(self.gag_path)['gags']['chan'].get('partner_pending', False))
        self.assertTrue(all(not l['gag_events'] for l in manager.records['q1']['lines'][1:]))
        self.assertNotIn('唯一一次的投降', manager.gags.context('claude', 'deepseek')['notes'][0]['note'])
        self.assertNotIn('投降反應一次', manager.gags.context('deepseek', 'claude')['notes'][0]['note'])

    def test_corrupt_gag_state_resets_and_other_pairs_are_unaffected(self):
        self.use_gag()
        for raw in ('broken', '[]', '{"gags":null}', '{"gags":{"chan":{"count":-1}}}'):
            self.gag_path.write_text(raw, encoding='utf-8')
            self.assertIn('一定要正式抗議', self.manager.gags.context('claude', 'deepseek')['notes'][0]['note'])
        self.assertEqual(self.manager.gags.context('claude', 'gpt')['notes'], [])
        self.assertEqual(self.manager.gags.context('deepseek', 'grok')['notes'], [])
        manager, _ = self.live_invite()
        self.report(manager, 'enter', 0)
        self.assertEqual(read_gags(self.gag_path)['gags']['chan']['count'], 2)

    def test_played_api_rejects_unknown_segment_and_invalid_line(self):
        self.start()
        for body in ({'segment': 'missing', 'line': 0}, {'segment': 'enter', 'line': -1},
                     {'segment': 'enter', 'line': True}, {'segment': 'enter', 'line': 100}, {'segment': [], 'line': 0}):
            self.assertEqual(self.client.post(self.base + '/book/played', json=body).status_code, 400)

    def test_arrival_timeout_stops_inflight_provider_and_late_output_cannot_replace_fallback(self):
        FakeRunner.blocked = threading.Event(); FakeRunner.entered = threading.Event()
        self.client.post(self.base + '/visit', json={'guest': 'gpt', 'story_id': 'book'}).raise_for_status()
        self.assertTrue(FakeRunner.entered.wait(2))
        record = self.manager.records['enter']
        timer = self.manager.transition_timer
        timer.function(*timer.args)
        fallback = copy.deepcopy(record['lines'])
        FakeRunner.blocked.set(); self.wait()
        self.assertEqual(record['lines'], fallback)
        self.assertTrue(record['fallback'])
        self.assertTrue(self.manager.cancelled.is_set())

    def test_surrender_needs_whole_turn_played_not_only_its_last_line(self):
        self.use_gag(30)
        manager, _ = self.live_invite()
        host_line = manager.records['enter']['lines'][1]
        first = {**host_line, 'turn_end': False}
        last = {**host_line, 'turn_end': True, 'key': '123456789abc'}
        manager.records['enter']['lines'] = [manager.records['enter']['lines'][0], first, last]
        self.report(manager, 'enter', 2)
        self.assertFalse(gag_state(read_gags(self.gag_path), 'chan')['surrendered'])

    def test_unchanged_stage_does_not_rewrite_prefetched_turns_and_threshold_does(self):
        self.use_gag(3)
        manager, _ = self.live_invite()
        calls = len(FakeRunner.calls)
        self.report(manager, 'enter', 0)  # 3 -> 5, same stage
        self.assertEqual(len(FakeRunner.calls), calls)
        self.report(manager, 'q1', 0)  # 5 -> 7, next stage
        self.assertGreater(len(FakeRunner.calls), calls)
        rewritten = [c for c in FakeRunner.calls[calls:] if c[0] == 'claude']
        self.assertIn('抗議變短', json.loads(rewritten[-1][2])['你和對方之間正在進行的梗'][0]['note'])

    def test_gag_stage_change_repairs_the_next_chat_without_regenerating_farther_chats(self):
        self.use_gag(5)
        parts = self.ctx.library.root / 'book/parts'
        (parts / '01.txt').write_text('\n\n'.join([BLOCK] * 36), encoding='utf-8')
        # Three picks in the 36 lines: after lines 12, 24 and 36.
        patcher = patch('together.PICK_EVERY', 12); patcher.start(); self.addCleanup(patcher.stop)
        manager, _ = self.live_invite()
        second = copy.deepcopy(manager.records['q23'])
        third = copy.deepcopy(manager.records['q35'])
        calls = len(FakeRunner.calls)

        # From Claude's answer on: her line, then DeepSeek's chance at a last word.
        self.report(manager, 'q11', 0)
        self.assertEqual([c[0] for c in FakeRunner.calls[calls:]], ['claude', 'deepseek'])
        self.assertEqual(manager.records['q23'], second)
        self.assertEqual(manager.records['q35'], third)

        self.position(manager.records['q11']['index'] + 1, played='q11')
        self.assertEqual([c[0] for c in FakeRunner.calls[calls:]], ['claude', 'deepseek'] * 2)
        self.assertEqual(manager.records['q23']['lines'][0], second['lines'][0])
        self.assertEqual(manager.records['q35'], third)

    def test_future_chats_do_not_prerecord_one_shot_gag_events(self):
        self.use_gag(30)
        parts = self.ctx.library.root / 'book/parts'
        (parts / '01.txt').write_text('\n\n'.join([BLOCK] * 36), encoding='utf-8')
        manager, _ = self.live_invite()
        events = [e for line in manager.records['q17']['lines'] for e in line['gag_events']]
        self.assertEqual([e['kind'] for e in events], ['self'])
        self.assertTrue(all(not line['gag_events'] for line in manager.records['q35']['lines']))

    def test_a_prerecorded_ending_assigns_a_pending_gag_event_to_one_turn(self):
        self.use_gag(30)
        manager, _ = self.live_invite(index=2)
        event_turns = {line['turn'] for line in manager.records['end']['lines'] if line['gag_events']}
        self.assertEqual(event_turns, {0})

    # ---- what each character remembers reading and hearing -------------------------------
    def progress(self, index, finished=False):
        self.client.post('/c/claude/api/stories/book/progress',
                         json={'index': index, 'total': 3, 'finished': finished, 'seq': time.time_ns()}).raise_for_status()

    def test_told_log_counts_each_finish_once_and_a_restart_makes_the_next_count(self):
        self.progress(0); self.progress(2); self.progress(2, True); self.progress(2, True)
        told = self.ctx.reading.told('book')
        self.assertEqual((told['times'], told['furthest'], told['title'], told['total']), (1, 2, '測試故事', 3))
        self.progress(0); self.progress(2, True)
        self.assertEqual(self.ctx.reading.told('book')['times'], 2)
        self.assertIsNone(self.app.state.players['gpt'].state.runtime.reading.told('book'))

    def test_mark_finished_needs_a_past_finish_and_does_not_count_as_one(self):
        url = '/c/claude/api/stories/book/finished'
        self.progress(1)
        self.assertEqual(self.client.post(url).status_code, 409)
        self.assertFalse(self.client.get('/c/claude/api/stories').json()[0]['told_times'])
        self.progress(2, True); self.progress(0); self.progress(1)
        self.assertEqual(self.client.get('/c/claude/api/stories').json()[0]['told_times'], 1)
        data = self.client.post(url).json()
        self.assertEqual((data['index'], data['total'], data['finished']), (2, 3, True))
        # A late report from before the reset does not move the book back to halfway.
        self.client.post('/c/claude/api/stories/book/progress',
                         json={'index': 1, 'total': 3, 'finished': False, 'seq': data['seq'] - 1}).raise_for_status()
        progress = self.client.get('/c/claude/api/stories').json()[0]['progress']
        self.assertEqual((progress['index'], progress['finished']), (2, True))
        self.assertEqual(self.ctx.reading.told('book')['times'], 1)
        self.assertEqual(self.client.post('/c/claude/api/stories/missing/finished').status_code, 404)

    def test_review_is_saved_in_halves_listed_on_the_shelf_and_shown_to_her(self):
        from reviews import review_note, shelf_reviews_note
        url = '/c/claude/api/stories/book/review'
        folder = self.ctx.library.root / 'book'
        self.assertIsNone(self.client.get('/c/claude/api/stories').json()[0]['review'])
        self.assertEqual(shelf_reviews_note(self.ctx.library.root), '')
        for bad in ({'stars': 3.2, 'text': ''}, {'stars': 5.5, 'text': ''}, {'stars': '4', 'text': ''},
                    {'stars': 4, 'text': '字' * 501}, {'stars': 4, 'text': 7}):
            self.assertEqual(self.client.put(url, json=bad).status_code, 400)
        saved = self.client.put(url, json={'stars': 3.5, 'text': ' 結尾很好 '}).json()['review']
        self.assertEqual((saved['stars'], saved['text']), (3.5, '結尾很好'))
        review = self.client.get('/c/claude/api/stories').json()[0]['review']
        self.assertEqual((review['stars'], review['text']), (3.5, '結尾很好'))
        for note in (shelf_reviews_note(self.ctx.library.root), review_note(folder)):
            self.assertIn('3.5 顆星', note)
            self.assertIn('結尾很好', note)
        self.assertIn('《測試故事》', shelf_reviews_note(self.ctx.library.root))
        # An adapted book names who wrote the original; a book of her own has no such note.
        self.assertNotIn('原作作者', shelf_reviews_note(self.ctx.library.root))
        meta = json.loads((folder / 'meta.json').read_text(encoding='utf-8'))
        (folder / 'meta.json').write_text(json.dumps({**meta, 'source': {'author': '草野なつめ'}}, ensure_ascii=False), encoding='utf-8')
        self.assertIn('《測試故事》（stories/book，原作作者 草野なつめ）', shelf_reviews_note(self.ctx.library.root))
        (folder / 'meta.json').write_text(json.dumps(meta, ensure_ascii=False), encoding='utf-8')
        story_chat = self.ctx.chat.mode('story')
        story_chat._refresh_prompt()
        self.assertIn('結尾很好', story_chat.prompt)
        # Words without stars are still a review; neither takes it away.
        self.client.put(url, json={'stars': 0, 'text': '只寫字'}).raise_for_status()
        self.assertIn('沒有打星', review_note(folder))
        self.assertIsNone(self.client.put(url, json={'stars': 0, 'text': ''}).json()['review'])
        self.assertFalse((folder / 'review.json').exists())
        self.assertEqual(self.client.put('/c/claude/api/stories/missing/review', json={'stars': 1}).status_code, 404)

    def test_reread_opening_is_the_same_fixed_line_only_for_a_book_told_before(self):
        runner = patch('provider_runner.ProviderRunner', FakeRunner)
        runner.start(); self.addCleanup(runner.stop)
        asked = len(FakeRunner.calls)
        url = '/c/claude/api/stories/book/reread'
        fixed = json.loads((self.root / 'characters/claude/greetings.json').read_text(encoding='utf-8'))['reread']
        self.assertEqual(self.client.post(url).json(), {'lines': []})
        self.progress(1)
        data = self.client.post(url).json()
        self.assertEqual([l['ja'] for l in data['lines']], [fixed['partial'][0][1]])
        # Kept apart from the chat lines, which are cleared with every start.
        self.assertEqual(self.ctx._voice_lines[data['lines'][0]['key']][2], self.ctx.FIXED_VOICE_DIR)
        self.assertNotEqual(self.ctx.FIXED_VOICE_DIR, self.ctx.VOICE_DIR)
        self.progress(2, True)
        for _ in range(3):
            data = self.client.post(url).json()
            self.assertEqual([l['ja'] for l in data['lines']], [fixed['done'][0][1]])
        self.assertEqual(len(FakeRunner.calls), asked)

    def test_guest_log_records_each_visit_and_the_next_entrance_knows_it(self):
        self.start()
        self.position(1)
        sessions = self.app.state.players['gpt'].state.runtime.reading.heard('claude', 'book')['sessions']
        self.assertEqual([(s['from'], s['to']) for s in sessions], [(0, 1)])
        self.depart().raise_for_status()
        calls = len(FakeRunner.calls)
        self.client.post(self.base + '/visit', json={'guest': 'gpt', 'story_id': 'book', 'index': 1, 'chat': 'often'}).raise_for_status()
        self.wait()
        enter = {who: json.loads(prompt) for who, _, prompt, *_ in FakeRunner.calls[calls:]}
        self.assertIn('之前來這裡聽過這本；', enter['gpt']['之前的紀錄'])
        self.assertNotRegex(enter['gpt']['之前的紀錄'], r'\d+ 次|最近一次')
        self.assertIn('這部分你上次聽過了', enter['gpt']['之前的紀錄'])
        self.assertIn('GPT之前來這裡聽過這本', enter['claude']['之前的紀錄'])
        self.assertIn('不要說這是第幾次', enter['claude']['之前的紀錄'])
        self.client.post(self.base + '/book/position', json={'index': 1, 'entered': True}).raise_for_status()
        self.wait()
        self.position(2)
        sessions = self.app.state.players['gpt'].state.runtime.reading.heard('claude', 'book')['sessions']
        self.assertEqual([(s['from'], s['to']) for s in sessions], [(0, 1), (1, 2)])
        # Once listening, the current visit is not reported back as an earlier one.
        self.assertEqual(len(self.manager.previous(self.ctx.library.get('book'), self.manager.visit)), 1)
        reading = self.client.get('/c/gpt/api/reading').json()
        self.assertEqual([(h['host_name'], h['title'], h['visits'], h['heard']) for h in reading['heard']],
                         [('Claude', '測試故事', 2, 3)])

    def test_guest_who_told_the_same_work_herself_knows_of_it_without_its_text(self):
        for who, title in (('claude', '主人版'), ('gpt', '客人版')):
            meta = self.root / f'characters/{who}/stories/book/meta.json'
            data = json.loads(meta.read_text(encoding='utf-8'))
            data.update(kind='syosetu', title=title, source={'ncode': 'n0001aa', 'chapters_covered': [1, 3]})
            meta.write_text(json.dumps(data), encoding='utf-8')
            self.app.state.players[who].state.runtime.library._cache.clear()
        told = lambda index, finished=False: self.client.post('/c/gpt/api/stories/book/progress', json={
            'index': index, 'total': 3, 'finished': finished, 'seq': time.time_ns()}).raise_for_status()
        spoken = lambda: {c[0]: json.loads(c[2]) for c in FakeRunner.calls if PICKING not in c[2] and LAST_WORD not in c[2]}
        # On her shelf but never told: nothing to remember.
        self.start()
        self.assertTrue(all('之前的紀錄' not in p for p in spoken().values()))
        first = self.script()['segments']['q1']['source_hash']
        self.depart(); FakeRunner.calls.clear()
        # She told a third of her own telling; the host's stop is two thirds into the work.
        told(0)
        # start() drops the arrival's prompts; they are kept here, the arrival being her first turn.
        self.client.post(self.base + '/visit', json={'guest': 'gpt', 'story_id': 'book', 'index': 0,
                                                     'chat': 'often'}).raise_for_status()
        self.wait()
        self.position(0, entered=True)
        notes = {who: p['之前的紀錄'] for who, p in spoken().items()}
        self.assertIn('你自己的書架上也有（你那邊的書名是《客人版》）', notes['gpt'])
        self.assertIn('還沒講完', notes['gpt'])
        self.assertIn('你自己那一版大概還沒講到', notes['gpt'])
        self.assertIn('不要引用或編造', notes['gpt'])
        # It is hers to bring up: the host is told of it only after the guest's turn to say so.
        prompts = [(c[0], json.loads(c[2]).get('之前的紀錄', '')) for c in FakeRunner.calls
                   if PICKING not in c[2] and LAST_WORD not in c[2]]
        asked = [i for i, (who, note) in enumerate(prompts) if who == 'gpt' and '這一回先順口帶一句' in note]
        known = [i for i, (who, note) in enumerate(prompts) if who == 'claude' and 'GPT自己的書架上也有' in note]
        self.assertEqual(len(asked), 1)
        self.assertTrue(known and min(known) > asked[0])
        self.assertIn('GPT自己的書架上也有這部作品', notes['claude'])
        self.assertIn('GPT自己大概還沒講到', notes['claude'])
        # Her own telling's words never reach either prompt; only the host's telling is quoted.
        self.assertNotRegex(notes['gpt'] + notes['claude'], r'第 ?\d+ ?話')
        second = self.script()['segments']['q1']['source_hash']
        self.assertNotEqual(second, first)
        # The same stops are kept: only what is said there is written again.
        self.assertFalse([c for c in FakeRunner.calls if PICKING in c[2]])
        self.depart(); FakeRunner.calls.clear()
        # Once she has told it to the end, she knows what comes next and must keep it to herself.
        told(2, True)
        self.start()
        notes = {who: p['之前的紀錄'] for who, p in spoken().items()}
        self.assertIn('從頭到尾講給使用者聽過', notes['gpt'])
        self.assertIn('大概已經講過了', notes['gpt'])
        self.assertIn('不能說出來', notes['gpt'])
        self.assertIn('GPT自己大概講過了', notes['claude'])
        self.assertNotEqual(self.script()['segments']['q1']['source_hash'], second)
        # An unchanged record reuses what was written.
        self.depart(); FakeRunner.calls.clear()
        self.start()
        self.assertFalse(FakeRunner.calls)

    def test_tellings_of_one_work_are_compared_by_how_far_into_it_they_are(self):
        from reading import own_note, own_telling, shelf_book, source_position
        story = copy.deepcopy(self.ctx.library.get('book'))
        self.assertIsNone(source_position(story, 0))
        story.meta = {**story.meta, 'kind': 'kakuyomu', 'source': {'work_id': '42', 'chapters_covered': [4, 9]}}
        self.assertEqual([source_position(story, i) for i in range(3)], [5.0, 7.0, 9.0])
        own = copy.deepcopy(story); own.meta = {**story.meta, 'title': '她的版本', 'source': {'work_id': '42', 'chapters_covered': [1, 6]}}
        self.assertIsNone(own_telling(own, None, story, 0))
        self.assertIsNone(own_telling(own, {'times': 0, 'furthest': -1}, story, 0))
        # Her telling ends at chapter 6: the host's first line (chapter 5) is behind it, the second is not.
        done = {'times': 1, 'furthest': 2}
        self.assertEqual([own_telling(own, done, story, i)['here'] for i in range(3)], ['told', 'new', 'new'])
        self.assertEqual(own_telling(own, {'times': 0, 'furthest': 0}, story, 0)['here'], 'new')
        own.meta['source'].pop('chapters_covered')
        unknown = own_telling(own, done, story, 0)
        self.assertEqual((unknown['here'], unknown['title'], unknown['finished']), (None, '她的版本', True))
        self.assertNotIn('大概', own_note(unknown, you=True))
        self.assertEqual(own_note(None, you=True), '')
        # Only a book made from a なろう／カクヨム work is the same book on another shelf.
        root = self.root / 'characters/gpt/stories'
        self.assertIsNone(shelf_book(root, 'original:book'))
        self.assertIsNone(shelf_book(root, 'syosetu:n0001aa'))

    def test_first_visit_has_no_history_and_restore_extends_the_same_stretch(self):
        calls = len(FakeRunner.calls)
        self.client.post(self.base + '/visit', json={'guest': 'gpt', 'story_id': 'book', 'index': 0, 'chat': 'often'}).raise_for_status()
        self.wait()
        self.assertTrue(all('之前的紀錄' not in json.loads(p) for _, _, p, *_ in FakeRunner.calls[calls:]))
        self.client.post(self.base + '/book/position', json={'index': 0, 'entered': True}).raise_for_status()
        self.wait()
        self.manager.stop(); self.manager.visit = None
        self.start(1, restore=True, heard_from=0, status='listening')
        log = self.app.state.players['gpt'].state.runtime.reading
        self.assertEqual([(s['from'], s['to']) for s in log.heard('claude', 'book')['sessions']], [(0, 1)])

    def test_delete_forgets_the_book_in_the_host_and_guest_logs(self):
        self.start()
        self.position(1)
        self.progress(1)
        gpt = self.app.state.players['gpt'].state.runtime.reading
        self.assertIsNotNone(gpt.heard('claude', 'book'))
        self.client.delete('/c/claude/api/stories/book').raise_for_status()
        self.assertIsNone(self.ctx.reading.told('book'))
        self.assertIsNone(gpt.heard('claude', 'book'))

    def test_a_missing_log_starts_from_the_shelf_progress_once(self):
        from reading import ReadingLog
        log = ReadingLog(self.root / 'fresh')
        book = self.ctx.library.get('book')
        log.seed([(book, {'index': 2, 'finished': True, 'updated': '2026-11-01T10:00:00'})])
        self.assertEqual({k: log.told('book')[k] for k in ('times', 'furthest', 'finished_on')}, {'times': 1, 'furthest': 2, 'finished_on': '2026-11-01 10:00'})
        log.seed([(book, {'index': 0, 'finished': False})])
        self.assertEqual(log.told('book')['times'], 1)
        self.assertTrue((self.ctx.library.root / '_talk/reading.json').is_file())

    def test_earlier_visits_reaching_the_entrance_count_as_known(self):
        from reading import coverage, known_from
        sessions = [{'from': 0, 'to': 100}, {'from': 300, 'to': 320}]
        self.assertEqual(coverage(sessions + [{'from': 105, 'to': 120}]), [[0, 120], [300, 320]])
        self.assertEqual(known_from(sessions, 108), 0)
        self.assertEqual(known_from(sessions, 200), 200)
        self.assertEqual(known_from(sessions, 310), 300)


if __name__ == '__main__':
    unittest.main()
