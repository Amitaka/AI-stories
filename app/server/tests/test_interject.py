"""Cutting in mid-story: the host answers from what was told so far, alone in her room or with
a guest who answers from what she heard herself."""
import json
import shutil
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_together as shared
from test_together import BLOCK, FakeRunner
from interject import recall_request

REPLY = '[curious]\nそこ、気になるよね。\n那裡很讓人在意對吧。\n\n[smile]\nじゃあ、続きを読むね。\n那我接著講囉。'


def asked() -> list:
    return [c for c in FakeRunner.calls if '# 插話' in c[1]]


class InterjectTests(unittest.TestCase):
    # The five-character room of the together tests, without inheriting their cases.
    room, stop, progress, start, wait = (getattr(shared.TogetherTests, name)
                                         for name in ('setUp', 'stop', 'progress', 'start', 'wait'))

    def setUp(self):
        self.room()
        self.ctx.interject.providers = self.settings
        runner = patch('provider_runner.ProviderRunner', FakeRunner)
        runner.start(); self.addCleanup(runner.stop)
        FakeRunner.fail = lambda who, system, prompt: REPLY if '# 插話' in system else None
        self.url = '/c/claude/api/stories/book/interject'
        self.book = self.root / 'characters/claude/stories/book'

    def test_reply_is_written_from_what_was_told_and_kept_with_the_book(self):
        data = self.client.post(self.url, json={'index': 1, 'text': '這個人好可疑'}).json()
        self.assertTrue(data['live'])
        self.assertEqual([l['ja'] for l in data['lines']], ['そこ、気になるよね。', 'じゃあ、続きを読むね。'])
        for line in data['lines']:
            self.assertIn(line['key'], self.ctx._voice_lines)
        speaker, system, prompt, env, voiced = asked()[-1]
        self.assertEqual((speaker, env['AI_CHARACTER'], voiced), ('claude', 'claude', True))
        self.assertIn('PERSONA_claude', system)
        self.assertNotIn('PERSONA_gpt', system)
        # She knows who the others are to her when the listener names one.
        self.assertIn('REL_claude_gpt', system)
        self.assertIn('REL_claude_grok', system)
        self.assertNotIn('REL_gpt_claude', system)
        sent = json.loads(prompt)
        story = self.ctx.library.get('book')
        self.assertEqual(sent['使用者現在說'], '這個人好可疑')
        self.assertEqual(sent['被打斷時正在講的那一句'], story.segments[1].zh)
        # Nothing past the line she stopped on reaches the prompt.
        self.assertIn(story.segments[0].zh, sent['已經講過的內容'])
        self.assertNotIn('後半章節', prompt)
        self.assertNotIn('這本書之前的插話', sent)
        saved = json.loads((self.book / 'interject.json').read_text(encoding='utf-8'))
        self.assertEqual([(e['index'], e['user'], e['live']) for e in saved], [(1, '這個人好可疑', True)])
        self.client.post(self.url, json={'index': 2, 'text': '果然'}).raise_for_status()
        again = json.loads(asked()[-1][2])
        self.assertEqual(again['這本書之前的插話'][0]['使用者'], '這個人好可疑')
        self.assertIn('後半章節', again['已經講過的內容'])

    def test_a_reference_card_of_this_book_he_speaks_of_comes_in_full(self):
        from writing_memory import works_root
        work = works_root(self.ctx.cfg) / 'w1'
        (work / 'refs').mkdir(parents=True)
        (work / 'work.json').write_text(json.dumps({'title': '他的作品', 'scenes': [], 'refs': [{'id': 'book', 'owner': 'claude'}]}),
                                        encoding='utf-8')
        (work / 'refs/book.md').write_text('## 心理缺陷與道德缺陷（某作者）\nCARD_FLAW\n\n## 伏筆回收（某作者）\nCARD_OTHER\n', encoding='utf-8')
        self.client.post(self.url, json={'index': 1, 'text': '這個人好可疑'}).raise_for_status()
        self.assertNotIn('CARD_', asked()[-1][2])
        self.client.post(self.url, json={'index': 1, 'text': '心理缺陷跟道德缺陷差在哪'}).raise_for_status()
        sent = json.loads(asked()[-1][2])
        cards = next(v for k, v in sent.items() if k.startswith('提到的參考卡'))
        self.assertEqual(cards, '## 心理缺陷與道德缺陷（某作者）\nCARD_FLAW')
        # The cards are of the book on her shelf: another character telling hers gets none.
        self.assertEqual(self.app.state.players['gpt'].state.runtime.interject.ref_cards(
            self.ctx.library.get('book'), '心理缺陷跟道德缺陷差在哪'), '')

    def test_only_what_she_knows_of_the_user_comes_from_her_talk_notes(self):
        self.client.post(self.url, json={'index': 0, 'text': '嗯'}).raise_for_status()
        self.assertNotIn('你記得的使用者', asked()[-1][1])
        notes = self.root / 'characters/claude/stories/_talk/memory.md'
        notes.parent.mkdir(parents=True, exist_ok=True)
        notes.write_text('## 關於使用者\n- ABOUT_USER_NOTE\n\n## 最近發生的事\n- RECENT_NOTE\n\n'
                         '## 我們之間的梗或約定\n- GAG_NOTE', encoding='utf-8')
        self.client.post(self.url, json={'index': 1, 'text': '嗯'}).raise_for_status()
        system = asked()[-1][1]
        self.assertIn('你記得的使用者', system)
        self.assertIn('ABOUT_USER_NOTE', system)
        for other in ('RECENT_NOTE', 'GAG_NOTE'):
            self.assertNotIn(other, system)

    def test_she_knows_the_works_she_sits_over_with_him_and_no_one_elses(self):
        self.client.post(self.url, json={'index': 0, 'text': '嗯'}).raise_for_status()
        self.assertNotIn('## 你陪他寫的作品', asked()[-1][1])
        work = self.root / 'works/20261127-abcdef'
        work.mkdir(parents=True)
        (work / 'work.json').write_text(json.dumps({'title': '邪祟之王', 'scenes': ['s001']}), encoding='utf-8')
        for who, note in (('claude', 'DESK_NOTE_CLAUDE'), ('gpt', 'DESK_NOTE_GPT')):
            desk = self.root / f'characters/{who}/cowrite/20261127-abcdef'
            desk.mkdir(parents=True)
            (desk / 'talk.json').write_text(json.dumps({'s001': [{'at': '2026-11-27 21:00', 'user': '節奏'}]}), encoding='utf-8')
            (desk / 'notes.md').write_text(f'- {note}\n', encoding='utf-8')
        self.client.post(self.url, json={'index': 1, 'text': '這招我那部可以用嗎'}).raise_for_status()
        system = asked()[-1][1]
        for wanted in ('## 你陪他寫的作品', '《邪祟之王》', '寫了 1 場', 'DESK_NOTE_CLAUDE', '也不是現在講的這本'):
            self.assertIn(wanted, system)
        self.assertNotIn('DESK_NOTE_GPT', system)
        # With a guest listening, each of the two has her own desk in her own turn.
        self.with_guest(1)
        self.rest(self.client.post(self.url, json={'index': 1, 'text': '這招我那部可以用嗎', 'id': 'r1'}).json()['more'])
        hers = next(c[1] for c in reversed(asked()) if c[0] == 'gpt')
        self.assertIn('DESK_NOTE_GPT', hers)
        self.assertNotIn('DESK_NOTE_CLAUDE', hers)
        mine = next(c[1] for c in reversed(asked()) if c[0] == 'claude')
        self.assertIn('DESK_NOTE_CLAUDE', mine)
        self.assertNotIn('DESK_NOTE_GPT', mine)

    def test_a_replay_tells_her_how_far_he_heard_before_but_not_the_later_text(self):
        self.ctx.cfg['discuss_prewarm'] = False
        self.progress(0)
        self.client.post(self.url, json={'index': 0, 'text': '嗯'}).raise_for_status()
        self.assertNotIn('重聽', json.loads(asked()[-1][2]))
        self.progress(1)
        self.client.post(self.url, json={'index': 0, 'text': '嗯'}).raise_for_status()
        self.assertIn('聽到第 2 句', json.loads(asked()[-1][2])['重聽'])
        self.client.post(self.url, json={'index': 1, 'text': '嗯'}).raise_for_status()
        self.assertNotIn('重聽', json.loads(asked()[-1][2]))
        self.progress(2, True)
        self.progress(0)
        self.client.post(self.url, json={'index': 0, 'text': '誰是兇手'}).raise_for_status()
        sent = json.loads(asked()[-1][2])
        self.assertIn('從頭到尾', sent['重聽'])
        self.assertNotIn('後半章節', asked()[-1][2])

    def test_long_books_keep_the_newest_text_and_only_headings_of_the_rest(self):
        with patch('interject.TEXT_BUDGET', 1):
            self.client.post(self.url, json={'index': 2, 'text': '嗯'}).raise_for_status()
        sent = json.loads(asked()[-1][2])
        self.assertEqual(sent['更早講過的章節（只有標題）'], ['前半章節', '後半章節'])
        self.assertEqual(sent['已經講過的內容'], '')

    def test_not_available_while_a_guest_is_on_her_way_in_or_out(self):
        self.client.post(self.base + '/visit', json={'guest': 'gpt', 'story_id': 'book', 'index': 0, 'chat': 'often'}).raise_for_status()
        r = self.client.post(self.url, json={'index': 0, 'text': '等一下'})
        self.assertEqual(r.status_code, 409)
        self.assertIn('還沒坐下來', r.json()['detail'])
        self.wait()
        self.client.post(self.base + '/book/position', json={'index': 0, 'entered': True}).raise_for_status()
        self.wait()
        self.client.request('DELETE', self.base + '/visit', json={}).raise_for_status()
        r = self.client.post(self.url, json={'index': 0, 'text': '等一下'})
        self.assertEqual(r.status_code, 409)
        self.assertIn('正要回去', r.json()['detail'])
        self.assertEqual(asked(), [])
        self.assertFalse((self.book / 'interject.json').exists())

    def with_guest(self, index=0):
        """GPT is listening from line `index`; replies are the together tests' defaults: one
        block a turn, and the opener's last word is a pass."""
        FakeRunner.fail = None
        self.start(index)
        FakeRunner.calls.clear()

    def rest(self, ident):
        """Every turn after the first answer, as the player collects them."""
        batches = []
        while ident:
            data = self.client.post(self.url + '/more', json={'id': ident}).json()
            batches.append(data['lines'])
            ident = data['more']
        return batches

    def test_with_a_guest_the_host_answers_first_and_the_guest_may_add_a_line(self):
        self.with_guest(2)
        data = self.client.post(self.url, json={'index': 2, 'text': '這個人好可疑', 'id': 'r1'}).json()
        self.assertTrue(data['live'])
        self.assertEqual(data['more'], 'r1')
        self.assertEqual([l['speaker'] for l in data['lines']], ['claude'])
        batches = self.rest(data['more'])
        # GPT adds a line, Claude lets her last word pass.
        self.assertEqual([[l['speaker'] for l in b] for b in batches], [['gpt'], []])
        self.assertEqual([c[0] for c in asked()], ['claude', 'gpt', 'claude'])
        (_, host_system, host_prompt, host_env, _), (_, guest_system, guest_prompt, guest_env, _) = asked()[:2]
        self.assertIn('# 插話（有客人在）', host_system)
        # Each reads only her own persona and what the other is to her; nothing is co-written.
        for mine, theirs, system in (('claude', 'gpt', host_system), ('gpt', 'claude', guest_system)):
            self.assertIn(f'PERSONA_{mine}', system)
            self.assertIn(f'REL_{mine}_{theirs}', system)
            self.assertNotIn(f'PERSONA_{theirs}', system)
            self.assertNotIn(f'REL_{mine}_grok', system)
            self.assertNotIn('合寫模式', system)
        self.assertEqual((host_env['AI_CHARACTER'], guest_env['AI_CHARACTER']), ('claude', 'gpt'))
        host, guest = json.loads(host_prompt), json.loads(guest_prompt)
        self.assertTrue(host['你的身分'].startswith('你是主人'))
        self.assertTrue(guest['你的身分'].startswith('你是客人'))
        # The guest has only what was told after she came in; the host has all of it.
        earlier = self.ctx.library.get('book').segments[1].zh
        self.assertIn(earlier, host['已經講過的內容'])
        self.assertNotIn(earlier, guest_prompt)
        self.assertIn('第 3 句', guest['客人在場狀態'])
        self.assertEqual(guest['這次已經說的'], [{'人物': self.manager.card('claude')[0], '字幕': data['lines'][0]['zh']}])
        self.assertIn('只輸出 [pass]', guest['本回合任務'])
        # Her line is recorded in her own voice and served through the visit.
        key = batches[0][0]['key']
        self.assertEqual(self.client.get(f'{self.base}/book/audio/gpt/{key}').status_code, 200)
        saved = json.loads((self.book / 'interject.json').read_text(encoding='utf-8'))
        self.assertEqual([(e['guest'], [l['speaker'] for l in e['lines']]) for e in saved], [('gpt', ['claude', 'gpt'])])
        # The next remark: each is reminded of the last one in her own terms.
        data = self.client.post(self.url, json={'index': 2, 'text': '果然'}).json()
        self.rest(data['more'])
        again_host, again_guest = (json.loads(c[2])['這本書之前的插話'][0] for c in asked()[-3:-1])
        name = self.manager.card
        self.assertEqual((again_host['使用者'], again_host['你'], again_host[name('gpt')[0]]),
                         ('這個人好可疑', '那個選擇還有另一個理由。', '那個選擇還有另一個理由。'))
        self.assertEqual((again_guest['你'], again_guest[name('claude')[0]]),
                         ('那個選擇還有另一個理由。', '那個選擇還有另一個理由。'))

    def test_a_remark_that_names_the_guest_is_answered_by_her_first(self):
        self.with_guest()
        name = self.manager.card('gpt')[0]
        data = self.client.post(self.url, json={'index': 1, 'text': f'{name.lower()} 覺得呢'}).json()
        self.assertEqual([l['speaker'] for l in data['lines']], ['gpt'])
        self.assertIn('點了你的名', json.loads(asked()[0][2])['本回合任務'])
        self.assertEqual([[l['speaker'] for l in b] for b in self.rest(data['more'])], [['claude'], []])
        # Naming both leaves it to the host.
        host = self.manager.card('claude')[0]
        data = self.client.post(self.url, json={'index': 1, 'text': f'{host} 和 {name} 覺得呢'}).json()
        self.assertEqual(data['lines'][0]['speaker'], 'claude')
        self.rest(data['more'])

    def test_a_guest_whose_interface_fails_is_one_who_passes_and_nothing_is_co_written(self):
        self.with_guest()
        self.settings.bad.add('gpt')
        name = self.manager.card('gpt')[0]
        data = self.client.post(self.url, json={'index': 1, 'text': f'{name} 覺得呢'}).json()
        self.assertTrue(data['live'])
        self.assertEqual([l['speaker'] for l in data['lines']], ['claude'])
        self.assertEqual(self.rest(data['more']), [[]])
        self.assertEqual({c[0] for c in asked()}, {'claude'})
        self.assertFalse(any('合寫模式' in c[1] for c in FakeRunner.calls))
        # The host cannot answer either: her fixed line, and nobody is asked to add to it.
        self.settings.bad.add('claude')
        data = self.client.post(self.url, json={'index': 1, 'text': '還在嗎'}).json()
        self.assertEqual((data['live'], data['more'], data['lines'][0]['speaker']), (False, '', 'claude'))

    def test_going_back_to_the_story_stops_the_turns_still_being_written(self):
        self.with_guest()
        FakeRunner.fail = lambda who, system, prompt: None if who == 'claude' else gate.wait(3) and None
        gate = threading.Event()
        data = self.client.post(self.url, json={'index': 1, 'text': '嗯', 'id': 'r2'}).json()
        self.assertEqual(data['more'], 'r2')
        self.client.request('DELETE', self.url, json={'id': 'r2'}).raise_for_status()
        self.assertEqual(self.client.post(self.url + '/more', json={'id': 'r2'}).json(), {'lines': [], 'more': ''})
        gate.set()
        self.ctx.interject.follow['thread'].join(4)
        saved = json.loads((self.book / 'interject.json').read_text(encoding='utf-8'))
        self.assertEqual([l['speaker'] for l in saved[-1]['lines']], ['claude'])
        self.assertEqual(self.client.post(self.url + '/more', json={'id': 'unknown'}).json(), {'lines': [], 'more': ''})

    def test_no_remark_of_theirs_stops_the_story_right_after_the_listener_cut_in(self):
        self.with_guest()
        status = lambda: self.client.get(self.base + '/book/segments?guest=gpt').json()
        self.assertEqual(status()['chapter_chats'], ['q1'])
        data = self.client.post(self.url, json={'index': 0, 'text': '等一下'}).json()
        self.rest(data['more'])
        after = status()
        self.assertEqual(after['chapter_chats'], [])
        self.assertNotIn('q1', after['segments'])
        # What they said at a stop that played is in the prompt, so it is not said again.
        self.manager.cuts.clear()
        self.client.post(self.base + '/book/played', json={'segment': 'q1', 'line': 0}).raise_for_status()
        FakeRunner.calls.clear()
        self.rest(self.client.post(self.url, json={'index': 1, 'text': '嗯'}).json()['more'])
        self.assertEqual(json.loads(asked()[0][2])['這一集已經聊過的'],
                         [{'人物': self.manager.card('gpt')[0], '字幕': '那個選擇還有另一個理由。'}])

    def test_the_hosts_discussion_knows_what_the_guest_said_too(self):
        self.ctx.cfg['discuss_prewarm'] = False
        self.with_guest()
        self.rest(self.client.post(self.url, json={'index': 1, 'text': '我覺得他在說謊'}).json()['more'])
        self.progress(2, True)
        name = self.manager.card('gpt')[0]
        context = self.ctx.discuss.context('book')
        self.assertIn(f'使用者說：我覺得他在說謊／你回：那個選擇還有另一個理由。／{name} 說：那個選擇還有另一個理由。', context)
        # She is told whose line that is, and that the guest has no part in this talk.
        self.assertIn('當時來一起聽的客人接的話', context)

    def test_bad_requests_are_refused(self):
        for body in ({'index': 0, 'text': ' '}, {'index': 0, 'text': 'x' * 301}, {'index': 3, 'text': '嗯'},
                     {'index': -1, 'text': '嗯'}, {'index': '0', 'text': '嗯'}, {'index': 0}):
            self.assertEqual(self.client.post(self.url, json=body).status_code, 400, body)
        self.assertEqual(self.client.post('/c/claude/api/stories/missing/interject', json={'index': 0, 'text': '嗯'}).status_code, 404)
        self.assertEqual(asked(), [])

    def test_a_reply_out_of_format_is_rewritten_once_then_the_fallback_line_answers(self):
        replies = iter(['只有中文', REPLY])
        FakeRunner.fail = lambda who, system, prompt: next(replies)
        data = self.client.post(self.url, json={'index': 0, 'text': '嗯'}).json()
        self.assertTrue(data['live'])
        self.assertIn('上一次的輸出不合格', json.loads(asked()[-1][2]))
        FakeRunner.fail = lambda who, system, prompt: BLOCK + '\n<choices>好|不好</choices>'
        data = self.client.post(self.url, json={'index': 0, 'text': '再說一次'}).json()
        own = json.loads((self.root / 'characters/claude/greetings.json').read_text(encoding='utf-8'))['interject']
        self.assertFalse(data['live'])
        self.assertIn(data['lines'][0]['ja'], [row[1] for row in own])
        saved = json.loads((self.book / 'interject.json').read_text(encoding='utf-8'))
        self.assertEqual([e['live'] for e in saved], [True, False])
        self.settings.bad.add('claude')
        self.assertFalse(self.client.post(self.url, json={'index': 0, 'text': '還在嗎'}).json()['live'])

    def test_withdrawn_remark_stops_the_call_and_is_not_kept(self):
        FakeRunner.blocked, FakeRunner.entered = threading.Event(), threading.Event()
        result = {}
        worker = threading.Thread(target=lambda: result.update(
            r=self.client.post(self.url, json={'index': 0, 'text': '算了', 'id': 'a1'})))
        worker.start()
        self.assertTrue(FakeRunner.entered.wait(3))
        # The id of another remark does not stop this one.
        self.client.request('DELETE', self.url, json={'id': 'other'}).raise_for_status()
        self.assertFalse(self.ctx.interject.cancelled.is_set())
        self.client.request('DELETE', self.url, json={'id': 'a1'}).raise_for_status()
        FakeRunner.blocked.set()
        worker.join(5)
        self.assertEqual(result['r'].status_code, 409)
        self.assertFalse((self.book / 'interject.json').exists())

    def other_book(self):
        self.ctx.cfg['discuss_prewarm'] = False
        other = self.book.with_name('other')
        shutil.copytree(self.book, other)
        meta = json.loads((other / 'meta.json').read_text(encoding='utf-8'))
        (other / 'meta.json').write_text(json.dumps({**meta, 'title': '雨夜的書店'}), encoding='utf-8')
        (other / 'discuss').mkdir()
        (other / 'discuss/book.json').write_text(json.dumps({'hash': '', 'text': '## 故事\nOTHER_BOOK_MEMORY'}), encoding='utf-8')
        self.client.post('/c/claude/api/stories/other/progress',
                         json={'index': 2, 'total': 3, 'finished': True, 'seq': 1}).raise_for_status()

    def test_she_remembers_the_other_books_on_her_shelf_when_he_brings_one_up(self):
        self.other_book()
        self.client.post(self.url, json={'index': 1, 'text': '這個人好可疑'}).raise_for_status()
        _, system, prompt, _, _ = asked()[-1]
        # Every heard book has its card; the book being told has none.
        self.assertIn('## 書架上其他聽過的書', system)
        self.assertIn('《雨夜的書店》', system)
        self.assertIn('現在講的這本無關', system)
        self.assertNotIn('《測試故事》', system)
        self.assertNotIn('使用者提到的其他書（你的記憶）', json.loads(prompt))
        self.client.post(self.url, json={'index': 1, 'text': '跟雨夜的書店那本好像'}).raise_for_status()
        recalled = json.loads(asked()[-1][2])['使用者提到的其他書（你的記憶）']
        self.assertIn('OTHER_BOOK_MEMORY', recalled)
        self.assertIn('現在講的還是《測試故事》', recalled)

    def test_a_book_known_only_by_its_card_is_recalled_once_when_she_asks(self):
        self.other_book()
        def reply(who, system, prompt):
            return REPLY if '回想' in json.loads(prompt) else '<recall>《雨夜的書店》</recall>'
        FakeRunner.fail = reply
        data = self.client.post(self.url, json={'index': 1, 'text': '跟下雨那本好像'}).json()
        self.assertTrue(data['live'])
        first, second = (json.loads(c[2]) for c in asked()[-2:])
        self.assertNotIn('使用者提到的其他書（你的記憶）', first)
        self.assertIn('OTHER_BOOK_MEMORY', second['使用者提到的其他書（你的記憶）'])
        self.assertIn('不要再寫 <recall>', second['回想'])
        self.assertNotIn('上一次的輸出不合格', second)
        # A book not on her shelf: she is told so and answers with what she has.
        FakeRunner.calls.clear()
        FakeRunner.fail = lambda who, system, prompt: REPLY if '回想' in json.loads(prompt) else '<recall>不存在的書</recall>'
        self.assertTrue(self.client.post(self.url, json={'index': 1, 'text': '那本呢'}).json()['live'])
        sent = json.loads(asked()[-1][2])
        self.assertIn('書架上找不到《不存在的書》', sent['回想'])
        self.assertNotIn('使用者提到的其他書（你的記憶）', sent)
        # Asking again after recalling once is not answered with another round.
        FakeRunner.calls.clear()
        FakeRunner.fail = lambda who, system, prompt: '<recall>雨夜的書店</recall>'
        self.assertFalse(self.client.post(self.url, json={'index': 1, 'text': '再想想'}).json()['live'])
        self.assertEqual(len(asked()), 3)

    def test_recall_tags_are_read_and_taken_out_of_the_reply(self):
        self.assertEqual(recall_request('<recall>《甲》|乙</recall>'), (['甲', '乙'], ''))
        self.assertEqual(recall_request(REPLY), ([], REPLY))
        self.assertEqual(recall_request('<recall>甲</recall>\n\n' + REPLY), (['甲'], REPLY))
        self.assertEqual(recall_request('<recall></recall>'), ([], ''))

    def test_discussion_of_the_book_knows_what_was_said_along_the_way(self):
        self.ctx.cfg['discuss_prewarm'] = False
        self.client.post(self.url, json={'index': 1, 'text': '我覺得他在說謊'}).raise_for_status()
        self.progress(0)
        self.assertNotIn('我覺得他在說謊', self.ctx.discuss.context('book'))
        self.progress(2, True)
        context = self.ctx.discuss.context('book')
        self.assertIn('## 聽故事時使用者插過的話', context)
        self.assertNotIn('當時來一起聽的客人接的話', context)
        self.assertIn('使用者說：我覺得他在說謊／你回：那裡很讓人在意對吧。那我接著講囉。', context)


if __name__ == '__main__':
    unittest.main()
