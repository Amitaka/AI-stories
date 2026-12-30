"""一起寫故事: the manuscript is shared, what each character said about it is her own; nothing of
hers changes the text until it is adopted."""
import json
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_together as shared
from test_together import FakeRunner
from scenario_players import authors
from cowrite_text import players_note, glossary_rows, manuscript, parse_revision, parse_speech, parse_translation, spoken_text

TEXT = ('最終決戰\n四人在霧中摸索前進。水鏡走在最前面。\n「這陣霧一直在變化。」朝炎緊張的問。\n'
        '回憶\n白明是一名鄉下小鎮出生的孩子。\n')
SPEECH = '[think]\nここ、朝炎らしいと思うの。\n這裡很像朝炎。'
NOTE = '<note file="characters" title="朝炎">說話急，總是第一個衝出去。</note>'
GLOSSARY = ('# 術語表\n\n## 人物\n| 原文 | 日文稿 | 中文字幕 | 避免寫法 | 說明 |\n| --- | --- | --- | --- | --- |\n'
            '| 朝炎 | 朝炎（チョウエン） | 朝炎 | — | 淨炎家的戰士 |\n| 水鏡 | 水鏡（スイキョウ） | 水鏡 | — | 隊長 |\n\n'
            '## 地名\n| 原文 | 日文稿 | 中文字幕 | 避免寫法 | 說明 |\n| --- | --- | --- | --- | --- |\n\n'
            '## 術語\n| 原文 | 日文稿 | 中文字幕 | 避免寫法 | 說明 |\n| --- | --- | --- | --- | --- |\n')


def task_of(prompt: str) -> str:
    return json.loads(prompt)['本回合任務'].split('：')[0]


class Settings(shared.FakeSettings):
    """Talking goes to her talk interface, writing to the one she writes books with."""
    modes = []

    def resolve(self, character, mode):
        type(self).modes.append(mode)
        return {'id': character, 'kind': 'openai-compatible', 'name': character}


class ParserTests(unittest.TestCase):
    def test_translation_must_be_the_paragraph_cut_up(self):
        wanted = {'p00000001': '四人在霧中摸索前進。水鏡走在最前面。'}
        good = '<p id="p00000001">\n四人は霧の中を進んでいた。\n四人在霧中摸索前進。\n\n先頭は水鏡だ。\n水鏡走在最前面。\n</p>'
        self.assertEqual(parse_translation(good, wanted)['p00000001'],
                         [['四人は霧の中を進んでいた。', '四人在霧中摸索前進。'], ['先頭は水鏡だ。', '水鏡走在最前面。']])
        with self.assertRaisesRegex(ValueError, '和原文不一樣'):
            parse_translation(good.replace('水鏡走在最前面。', '水鏡帶著大家往前走，一路上小心翼翼。'), wanted)
        with self.assertRaisesRegex(ValueError, '少了'):
            parse_translation('', wanted)
        with self.assertRaisesRegex(ValueError, '成對'):
            parse_translation('<p id="p00000001">\n四人は進む。\n</p>', wanted)
        with self.assertRaisesRegex(ValueError, '英文字母'):
            parse_translation(good.replace('先頭は水鏡だ。', 'OKだ。'), wanted)

    def test_a_spelling_the_glossary_reads_keeps_its_letters(self):
        wanted = {'p00000001': '檔名標著「TT-05」。'}
        reply = '<p id="p00000001">\n名前は「TT-05」となっている。\n檔名標著「TT-05」。\n</p>'
        rows = glossary_rows('| 原文 | 日文稿 |\n| --- | --- |\n| TT-05 | TT-05（ティーティー・ゼロファイブ） |')
        self.assertEqual(parse_translation(reply, wanted, rows)['p00000001'], [['名前は「TT-05」となっている。', '檔名標著「TT-05」。']])
        self.assertEqual(spoken_text('名前は「TT-05」となっている。', rows), '名前は「ティーティー・ゼロファイブ」となっている。')
        with self.assertRaisesRegex(ValueError, '英文字母'):
            parse_translation(reply, wanted)
        with self.assertRaisesRegex(ValueError, '英文字母'):
            parse_translation(reply.replace('名前は', 'PCの名前は'), wanted, rows)

    def test_the_manuscript_leaves_a_space_after_a_mark_the_sentence_goes_on_from(self):
        self.assertEqual(manuscript([['「誰が調整したんだ？', ''], ['五年前のモデルじゃ無理だ」', '']]),
                         '「誰が調整したんだ？　五年前のモデルじゃ無理だ」')
        self.assertEqual(manuscript([['「まさか！？本当に？」', ''], ['彼は笑った。', '']]), '「まさか！？　本当に？」彼は笑った。')
        self.assertEqual(manuscript([['「帰らないの？」', '']]), '「帰らないの？」')

    def test_revision_is_paragraphs_without_ids(self):
        self.assertEqual(parse_revision(SPEECH + '\n\n<revision>\n第一段。\n\n第二段。\n</revision>'), ['第一段。', '第二段。'])
        with self.assertRaises(ValueError):
            parse_revision(SPEECH)
        with self.assertRaises(ValueError):
            parse_revision('<revision>\np00000001 第一段。\n</revision>')

    def test_a_line_somewhat_long_is_spoken_not_asked_for_again(self):
        said = lambda n: parse_speech('[calm]\n' + 'あ' * n + '\n這一句比較長。', '你說的話', most=2)
        self.assertEqual(len(said(92)[0]['ja']), 92)
        with self.assertRaisesRegex(ValueError, '121 字'):
            said(121)

    def test_names_are_said_by_their_reading(self):
        rows = glossary_rows(GLOSSARY)
        self.assertEqual([(r['zh'], r['ja'], r['reading']) for r in rows],
                         [('朝炎', '朝炎', 'チョウエン'), ('水鏡', '水鏡', 'スイキョウ')])
        self.assertEqual(spoken_text('朝炎は水鏡を見た。', rows), 'チョウエンはスイキョウを見た。')


class CowriteTests(unittest.TestCase):
    room, stop = shared.TogetherTests.setUp, shared.TogetherTests.stop

    def setUp(self):
        self.room()
        self.settings = Settings()
        Settings.modes = []
        for ident in shared.IDS:
            self.app.state.players[ident].state.runtime.cowrite.providers = self.settings
        runner = patch('provider_runner.ProviderRunner', FakeRunner)
        runner.start(); self.addCleanup(runner.stop)
        self.replies = {}
        FakeRunner.fail = lambda who, system, prompt: self.reply(prompt) if '# 一起寫故事' in system else None
        self.api = '/c/claude/api/cowrite'
        self.work = self.client.post(f'{self.api}/works', json={'title': '邪祟之王', 'target': ['ja', 'zh']}).json()['id']
        up = self.client.post(f'{self.api}/works/{self.work}/sources?name=draft.txt', content=TEXT.encode('utf-8')).json()
        self.assertEqual([c['text'] for c in up['candidates']], ['最終決戰', '回憶'])
        self.scenes = self.client.post(f'{self.api}/works/{self.work}/sources/import',
                                       json={'name': 'draft.txt', 'headings': up['candidates']}).json()['scenes']
        self.first = self.scene(self.scenes[0])

    def scene(self, ident, who='claude'):
        return self.client.get(f'/c/{who}/api/cowrite/works/{self.work}/scenes/{ident}').json()

    def reply(self, prompt):
        task = task_of(prompt)
        if task in self.replies:
            value = self.replies[task]
            return value(json.loads(prompt)) if callable(value) else value
        if task == '日文版本':
            return self.translation(json.loads(prompt))
        return SPEECH

    @staticmethod
    def translation(sent, spoil=''):
        out = []
        for row in sent['要譯的段落']:
            ident, zh = row.split(' ', 1)
            out.append(f'<p id="{ident}">\n朝炎は霧の中にいた。\n{spoil or zh}\n</p>')
        return '\n'.join(out)

    def asked(self, task):
        return [c for c in FakeRunner.calls if '# 一起寫故事' in c[1] and task_of(c[2]) == task]

    def say(self, body, scene=None, who='claude'):
        return self.client.post(f'/c/{who}/api/cowrite/works/{self.work}/scenes/{scene or self.scenes[0]}/say', json=body)

    def edit(self, body):
        r = self.client.post(f'{self.api}/works/{self.work}/scenes/{self.scenes[0]}/edit', json=body)
        r.raise_for_status()
        return r.json()['scene']

    def test_import_made_two_scenes_shared_by_every_character(self):
        self.assertEqual([p['zh'] for p in self.first['scene']['paragraphs']],
                         ['四人在霧中摸索前進。水鏡走在最前面。', '「這陣霧一直在變化。」朝炎緊張的問。'])
        self.assertEqual(self.scene(self.scenes[0], 'gpt')['scene']['paragraphs'], self.first['scene']['paragraphs'])
        listed = self.client.get('/c/gpt/api/cowrite/works').json()['works']
        self.assertEqual([(w['title'], w['scenes'], w['paragraphs']) for w in listed], [('邪祟之王', 2, 3)])

    def test_volumes_are_started_renamed_and_merged_from_the_desk(self):
        url = f'{self.api}/works/{self.work}'
        volumes = lambda: [(v['title'], v['scenes']) for v in self.client.get(url).json()['volumes']]
        self.assertEqual(volumes(), [('draft', 2)])
        made = self.client.post(f'{url}/volumes', json={'scene': self.scenes[1], 'title': '第二卷'}).json()['volumes']
        self.assertEqual([(v['title'], v['first']) for v in made], [('draft', self.scenes[0]), ('第二卷', self.scenes[1])])
        self.assertEqual(self.client.post(f'{url}/volumes', json={'scene': self.scenes[1], 'title': '再一卷'}).status_code, 400)
        self.client.put(f'{url}/volumes/{made[1]["id"]}', json={'title': '下卷'}).raise_for_status()
        self.client.post(f'{url}/sources?name=more.txt', content='後來的事。'.encode('utf-8')).raise_for_status()
        self.client.post(f'{url}/sources/import', json={'name': 'more.txt', 'volume': made[0]['id']}).raise_for_status()
        self.assertEqual(volumes(), [('draft', 2), ('下卷', 1)])
        self.assertEqual(self.client.get('/c/gpt/api/cowrite/works').json()['works'][0]['volumes'], 2)
        self.assertEqual(self.client.delete(f'{url}/volumes/{made[0]["id"]}').status_code, 400)
        self.client.delete(f'{url}/volumes/{made[1]["id"]}').raise_for_status()
        self.assertEqual(volumes(), [('draft', 3)])
        self.assertEqual(self.client.delete(f'{url}/volumes/{made[1]["id"]}').status_code, 404)

    def test_a_deleted_scene_is_gone_for_everyone_with_her_talk_about_it(self):
        url = f'{self.api}/works/{self.work}'
        self.say({'text': '這一場如何'}).raise_for_status()
        self.say({'text': '那這一場呢'}, scene=self.scenes[1]).raise_for_status()
        self.assertEqual(self.client.delete(f'{url}/scenes/{self.scenes[0]}').json(), {'scenes': [self.scenes[1]]})
        self.assertEqual(self.client.get(f'/c/gpt/api/cowrite/works/{self.work}/scenes/{self.scenes[0]}').status_code, 404)
        self.assertEqual([(v['title'], v['first']) for v in self.client.get(url).json()['volumes']], [('draft', self.scenes[1])])
        talk = json.loads((self.root / 'characters/claude/cowrite' / self.work / 'talk.json').read_text(encoding='utf-8'))
        self.assertEqual((self.scenes[0] in talk, len(talk[self.scenes[1]])), (False, 1))
        self.assertEqual(self.client.delete(f'{url}/scenes/{self.scenes[0]}').status_code, 404)

    def test_a_scene_is_moved_up_and_down_from_the_desk(self):
        url = f'{self.api}/works/{self.work}/scenes'
        first, second = self.scenes
        self.assertEqual(self.client.post(f'{url}/{second}/move', json={'to': 'up'}).json(), {'scenes': [second, first]})
        self.assertEqual(self.client.get(f'/c/gpt/api/cowrite/works/{self.work}').json()['volumes'][0]['first'], second)
        self.assertEqual(self.client.post(f'{url}/{second}/move', json={'to': 'up'}).status_code, 400)
        self.assertEqual(self.client.post(f'{url}/{second}/move', json={'to': 'sideways'}).status_code, 400)
        self.assertEqual(self.client.post(f'{url}/s099/move', json={'to': 'down'}).status_code, 404)

    def test_a_deleted_work_is_gone_with_what_every_character_kept_about_it(self):
        self.say({'text': '這一場如何'}).raise_for_status()
        self.say({'text': '妳覺得呢'}, who='gpt').raise_for_status()
        other = self.client.post(f'{self.api}/works', json={'title': '另一部', 'target': ['zh']}).json()['id']
        kept = [self.root / f'characters/{who}/cowrite' / self.work for who in ('claude', 'gpt')]
        self.assertTrue(all(folder.is_dir() for folder in kept))
        left = self.client.delete(f'/c/gpt/api/cowrite/works/{self.work}').json()['works']
        self.assertEqual([w['id'] for w in left], [other])
        self.assertFalse(any(folder.exists() for folder in kept) or (self.root / 'works' / self.work).exists())
        self.assertEqual(self.client.get(f'{self.api}/works/{self.work}').status_code, 404)
        self.assertEqual(self.client.delete(f'{self.api}/works/{self.work}').status_code, 404)
        self.assertEqual(self.client.delete(f'{self.api}/works/characters').status_code, 400)
        self.assertEqual(self.client.get(f'{self.api}/works').json()['last'], other)

    def test_she_answers_from_her_own_persona_and_the_scene(self):
        self.client.put(f'{self.api}/works/{self.work}/bible/characters.md',
                        json={'text': '## 朝炎\n淨炎家的戰士。\n\n## 瑟西\n不在這一場。\n'}).raise_for_status()
        ids = [self.first['scene']['paragraphs'][1]['id']]
        data = self.say({'text': '朝炎這句會不會太急', 'ids': ids}).json()
        self.assertTrue(data['live'])
        self.assertEqual([l['zh'] for l in data['lines']], ['這裡很像朝炎。'])
        for line in data['lines']:
            self.assertIn(line['key'], self.ctx._voice_lines)
        speaker, system, prompt, env, voiced = self.asked('聊')[-1]
        self.assertEqual((speaker, env['AI_CHARACTER'], voiced), ('claude', 'claude', True))
        self.assertEqual(Settings.modes[-1], 'talk')
        self.assertIn('PERSONA_claude', system)
        self.assertNotIn('PERSONA_gpt', system)
        sent = json.loads(prompt)
        self.assertEqual((sent['使用者現在說'], sent['選取的段落']), ('朝炎這句會不會太急', ids))
        self.assertIn('朝炎緊張的問', ''.join(sent['目前場景']['段落']))
        # A short bible is handed to her whole, the entries the scene does not name as well.
        self.assertIn('淨炎家的戰士', sent['設定集目前記下的']['角色'])
        self.assertIn('不在這一場', sent['設定集目前記下的']['角色'])
        self.assertNotIn('設定', sent)
        self.say({'text': '那下一句呢'}).raise_for_status()
        self.assertEqual(json.loads(self.asked('聊')[-1][2])['這一場聊過的'][0]['使用者'], '朝炎這句會不會太急')
        # One too long for that: only the entries whose names appear in the scene, and the outline.
        self.client.put(f'{self.api}/works/{self.work}/bible/characters.md',
                        json={'text': '## 朝炎\n淨炎家的戰士。\n\n## 瑟西\n不在這一場。' + '很長的設定。' * 1600 + '\n'}).raise_for_status()
        self.client.put(f'{self.api}/works/{self.work}/bible/outline.md', json={'text': '## 結尾\n霧散了。\n'}).raise_for_status()
        self.say({'text': '再下一句呢'}).raise_for_status()
        sent = json.loads(self.asked('聊')[-1][2])
        self.assertIn('淨炎家的戰士', sent['設定'])
        self.assertNotIn('不在這一場', sent['設定'])
        self.assertNotIn('設定集目前記下的', sent)
        self.assertIn('霧散了', sent['大綱'])
        # The paragraphs she speaks of are pointed at, for the page to turn to: only ones of this scene.
        first = self.first['scene']['paragraphs'][0]['id']
        self.replies['聊'] = SPEECH + f'\n\n<at id="{first}"/>\n<at id="p00000000"/>\n<at id="{first}"/>'
        pointed = self.say({'text': '哪裡該補'}).json()
        self.assertEqual((pointed['points'], '<at' in pointed['lines'][-1]['zh']), ([first], False))
        self.assertEqual(self.scene(self.scenes[0])['talk'][-1]['points'], [first])
        self.replies['聊'] = SPEECH
        self.assertNotIn('points', self.say({'text': '好'}).json())

    def test_each_character_keeps_her_own_talk(self):
        self.say({'text': '這一場如何'}).raise_for_status()
        self.assertEqual(len(self.scene(self.scenes[0])['talk']), 1)
        self.assertEqual(self.scene(self.scenes[0], 'gpt')['talk'], [])
        self.say({'text': '妳覺得呢'}, who='gpt').raise_for_status()
        speaker, system, prompt, *_ = self.asked('聊')[-1]
        self.assertEqual(speaker, 'gpt')
        self.assertIn('PERSONA_gpt', system)
        self.assertNotIn('這一場聊過的', json.loads(prompt))
        self.assertTrue((self.root / 'characters/gpt/cowrite' / self.work / 'talk.json').is_file())

    def test_a_note_reaches_the_bible_only_when_accepted(self):
        self.replies['聊'] = SPEECH + '\n\n' + NOTE
        data = self.say({'text': '朝炎就是急性子，定了'}).json()
        self.assertEqual([(n['file'], n['title']) for n in data['notes']], [('characters', '朝炎')])
        bible = lambda: self.client.get(f'{self.api}/works/{self.work}/bible').json()['files']['characters.md']
        self.assertEqual(bible(), '')
        self.client.post(f'{self.api}/works/{self.work}/notes/{data["notes"][0]["id"]}').raise_for_status()
        self.assertIn('## 朝炎', bible())
        self.assertIn('總是第一個衝出去', bible())
        self.assertEqual(self.client.post(f'{self.api}/works/{self.work}/notes/{data["notes"][0]["id"]}').status_code, 404)

    def test_a_revision_changes_nothing_until_adopted(self):
        first = self.first['scene']['paragraphs'][1]
        self.replies['改一版'] = SPEECH + '\n\n<revision>\n「這陣霧一直在變化。」\n\n朝炎的聲音繃得很緊。\n</revision>'
        data = self.say({'task': 'revise', 'text': '對話拆開', 'ids': [first['id']]}).json()
        self.assertEqual(data['texts'], ['「這陣霧一直在變化。」', '朝炎的聲音繃得很緊。'])
        speaker, system, prompt, env, voiced = self.asked('改一版')[-1]
        self.assertFalse(voiced)  # Written with the interface she writes books with.
        self.assertEqual(Settings.modes[-1], 'story')
        self.assertEqual(json.loads(prompt)['修改方向'], '對話拆開')
        self.assertEqual(self.scene(self.scenes[0])['scene']['paragraphs'][1]['zh'], first['zh'])
        scene = self.edit({'op': 'replace', 'ids': data['ids'], 'texts': data['texts'], 'hers': True})
        self.assertEqual([p['zh'] for p in scene['paragraphs'][1:]], data['texts'])
        self.assertEqual([(v['zh'], v['by']) for v in scene['paragraphs'][1]['versions']], [(first['zh'], 'claude')])
        self.assertEqual(self.say({'task': 'revise', 'ids': []}).status_code, 400)

    def test_an_off_format_reply_is_asked_again_then_given_up(self):
        answers = iter(['只有中文沒有日文', SPEECH])
        self.replies['聊'] = lambda sent: next(answers)
        self.assertTrue(self.say({'text': '嗯'}).json()['live'])
        self.assertIn('上一次的輸出不合格', json.loads(self.asked('聊')[-1][2]))
        self.replies['聊'] = '還是不對'
        data = self.say({'text': '再一次'}).json()
        self.assertEqual((data['live'], data['lines']), (False, []))
        self.assertEqual(len(self.scene(self.scenes[0])['talk']), 1)

    def read(self, ids):
        return self.client.post(f'{self.api}/works/{self.work}/scenes/{self.scenes[0]}/read', json={'ids': ids})

    def test_exporting_the_japanese_manuscript_translates_the_scene_titles(self):
        one, two = self.scenes
        self.replies['場景標題的日文'] = f'<t scene="{one}">最後の決戦</t>\n<t scene="{two}">这段回忆</t>\n<t scene="s999">余計</t>'
        result = self.client.post(f'{self.api}/works/{self.work}/export', json={'lang': 'ja'}).json()
        # The second title came back with a character only Chinese has: it stays Chinese and is named.
        self.assertEqual((result['files'], result['untitled']), (['001-最後の決戦.txt', '002-回憶.txt'], ['回憶']))
        sent = json.loads(self.asked('場景標題的日文')[-1][2])
        self.assertEqual([r['標題'] for r in sent['要譯的場景標題']], ['最終決戰', '回憶'])
        self.assertEqual(self.scene(one)['scene']['title_ja'], '最後の決戦')
        # Only what is still missing is asked for again; the Chinese manuscript asks for nothing.
        self.replies['場景標題的日文'] = f'<t scene="{two}">回想</t>'
        self.client.post(f'{self.api}/works/{self.work}/export', json={'lang': 'zh'})
        self.assertEqual(len(self.asked('場景標題的日文')), 1)
        result = self.client.post(f'{self.api}/works/{self.work}/export', json={'lang': 'ja'}).json()
        self.assertEqual([r['標題'] for r in json.loads(self.asked('場景標題的日文')[-1][2])['要譯的場景標題']], ['回憶'])
        self.assertEqual((result['files'], result['untitled']), (['001-最後の決戦.txt', '002-回想.txt'], []))
        self.client.post(f'{self.api}/works/{self.work}/export', json={'lang': 'ja'})
        self.assertEqual(len(self.asked('場景標題的日文')), 2)

    def test_she_writes_the_sheet_for_the_posting_form(self):
        url = f'{self.api}/works/{self.work}/submission'
        got = self.client.get(url).json()
        self.assertEqual((got['sheet'], got['limits']['catch'], 'ホラー' in got['genres']), (None, 35, True))
        good = ('<title>邪祟の王</title>\n<catch>最後の夜、王は目を覚ます。</catch>\n<intro>祓い屋の少年が王と向き合う。\n\n全2話。</intro>\n'
                '<genre>現代ファンタジー</genre>\n<rating>暴力描写有り</rating>\n<tags>退魔、バトル、退魔、AI本文利用</tags>\n<zh>書名：邪祟之王</zh>')
        # Too long a line beside the title is sent back once, with the reason.
        replies = iter([good.replace('最後の夜、', 'あ' * 30), good])
        self.replies['投稿資料'] = lambda sent: next(replies)
        sheet = self.client.post(url, json={'wish': '短一點'}).json()['sheet']
        self.assertEqual((sheet['title'], sheet['genre'], sheet['ratings'], sheet['tags']),
                         ('邪祟の王', '現代ファンタジー', ['暴力描写有り'], ['退魔', 'バトル']))
        first, second = (json.loads(c[2]) for c in self.asked('投稿資料'))
        self.assertEqual((first['作品']['書名'], first['他這次的要求'], [s['標題'] for s in first['各場景']]),
                         ('邪祟之王', '短一點', ['最終決戰', '回憶']))
        self.assertNotIn('上一次被退回的原因', first)
        self.assertIn('35', second['上一次被退回的原因'])
        # What she wrote is a draft: nothing is kept until he saves it.
        self.assertIsNone(self.client.get(url).json()['sheet'])
        # Twice wrong and he is told; the draft in his dialog goes along when he asks again.
        self.replies['投稿資料'] = good.replace('現代ファンタジー', '奇幻')
        self.assertEqual(self.client.post(url, json={'sheet': sheet}).status_code, 400)
        again = json.loads(self.asked('投稿資料')[-1][2])['現在的投稿資料（他想換一版時參考，不要照抄）']
        self.assertEqual((again['書名'], again['標籤']), ('邪祟の王', ['退魔', 'バトル']))
        mine = self.client.put(url, json={**sheet, 'catch': '王が目を覚ます夜。'}).json()['sheet']
        self.assertEqual(mine['catch'], '王が目を覚ます夜。')
        self.assertEqual(self.client.put(url, json={**sheet, 'catch': 'あ' * 36}).status_code, 400)
        self.assertEqual(self.client.get(url).json()['sheet'], mine)
        self.assertTrue(self.client.post(f'{self.api}/works/{self.work}/export', json={'lang': 'ja'}).json()['submission'])

    def test_the_sheet_is_talked_over_a_field_at_a_time(self):
        url = f'{self.api}/works/{self.work}/submission'
        draft = {'title': '邪祟の王', 'catch': '最後の夜、王は目を覚ます。', 'intro': '祓い屋の少年が王と向き合う。', 'genre': 'ホラー',
                 'ratings': [], 'tags': ['退魔']}
        say = lambda text: self.client.post(url + '/say', json={'text': text, 'sheet': draft})
        self.assertEqual(say('').status_code, 400)
        # A question gets an answer and no proposal; what is on his dialog is what she is shown.
        self.replies['聊投稿資料'] = SPEECH
        first = say('為什麼選這個類型').json()
        self.assertEqual((first['live'], first['sets'], first['lines'][0]['zh']), (True, [], '這裡很像朝炎。'))
        sent = json.loads(self.asked('聊投稿資料')[-1][2])
        self.assertEqual((sent['投稿資料現在的內容']['キャッチコピー'], sent['使用者現在說']), ('最後の夜、王は目を覚ます。', '為什麼選這個類型'))
        self.assertNotIn('投稿資料聊過的', sent)
        # Asked to change something, she proposes fields whole, several of one to choose from.
        self.replies['聊投稿資料'] = (SPEECH + '\n\n<set field="catch">王が目を覚ます夜。</set>\n<set field="catch">その夜、王は目を覚ました。</set>\n'
                                 '<set field="tags">退魔、短編、退魔</set>\n<set field="rating">なし</set>\n<set field="genre">現代ファンタジー</set>')
        got = say('一句話短一點，標籤加短編').json()
        self.assertEqual([(s['field'], s['value']) for s in got['sets']],
                         [('catch', '王が目を覚ます夜。'), ('catch', 'その夜、王は目を覚ました。'), ('tags', ['退魔', '短編']),
                          ('ratings', []), ('genre', '現代ファンタジー')])
        self.assertEqual(json.loads(self.asked('聊投稿資料')[-1][2])['投稿資料聊過的'][0]['使用者'], '為什麼選這個類型')
        # Nothing was kept of the sheet by talking; the talk itself is there when he comes back.
        back = self.client.get(url).json()
        self.assertEqual((back['sheet'], [r['user'] for r in back['talk']]), (None, ['為什麼選這個類型', '一句話短一點，標籤加短編']))
        # What the form would refuse is sent back with the reason, then given up on.
        self.replies['聊投稿資料'] = SPEECH + '\n\n<set field="catch">' + 'あ' * 36 + '</set>'
        refused = say('再長一點').json()
        self.assertEqual((refused['live'], '35' in refused['problem']), (False, True))
        self.assertIn('35', json.loads(self.asked('聊投稿資料')[-1][2])['上一次的輸出不合格'])
        self.assertEqual(len(self.client.get(url).json()['talk']), 2)

    def test_the_tags_are_looked_up_on_the_site_and_she_is_shown_how_they_stand(self):
        import kakuyomu_tags
        kakuyomu_tags._kept.clear()
        self.addCleanup(kakuyomu_tags._kept.clear)
        key = '<a href="/tags/x" itemprop="keywords"><span>{}</span></a>'
        pages = {'退魔': '<p id="tagCount">320作品</p>' + key.format('怪異') + key.format('退魔'),
                 'ホラー': '<p id="tagCount">50,000作品</p>' + key.format('怪談'), '短編': '<p id="tagCount">9,000作品</p>'}
        asked = []
        for name, value in (('fetch', lambda tag: (asked.append(tag), pages.get(tag))[1]), ('PAUSE', 0)):
            patcher = patch(f'kakuyomu_tags.{name}', value)
            patcher.start(); self.addCleanup(patcher.stop)
        url = f'{self.api}/works/{self.work}/submission'
        draft = {'title': '邪祟の王', 'catch': '最後の夜。', 'intro': '祓い屋の少年。', 'genre': 'ホラー', 'ratings': [], 'tags': ['退魔', '王の目覚め']}
        say = lambda: self.client.post(url + '/say', json={'text': '標籤照實際的換', 'sheet': draft}).json()
        self.replies['聊投稿資料'] = SPEECH + '\n\n<set field="tags">退魔、短編</set>'
        # Before he has had them looked up, nothing is fetched and she is told nothing of the site.
        self.assertNotIn('usage', say()['sets'][0])
        self.assertEqual(asked, [])
        self.assertFalse([k for k in json.loads(self.asked('聊投稿資料')[-1][2]) if k.startswith('卡庫優姆上的標籤用法')])
        got = self.client.post(url + '/tags', json={'tags': draft['tags'], 'genre': 'ホラー'}).json()
        self.assertEqual([(r['tag'], r['works'], r['near']) for r in got['tags']], [('退魔', 320, [['怪異', 1]]), ('王の目覚め', 0, [])])
        self.assertEqual((got['genre']['works'], got['genre']['near']), (50000, [['怪談', 1]]))
        # After: her prompt carries what was found, and the tags she proposes are looked up as well.
        after = say()
        sent = json.loads(self.asked('聊投稿資料')[-1][2])
        usage = next(v for k, v in sent.items() if k.startswith('卡庫優姆上的標籤用法'))
        self.assertEqual(usage, [{'標籤': '退魔', '作品數': 320, '常一起掛的': ['怪異']}, {'標籤': '王の目覚め', '作品數': 0, '常一起掛的': []},
                                 {'標籤': 'ホラー', '作品數': 50000, '常一起掛的': ['怪談']}])
        self.assertEqual([(r['tag'], r['works']) for r in after['sets'][0]['usage']], [('退魔', 320), ('短編', 9000)])
        self.assertEqual(asked, ['退魔', '王の目覚め', 'ホラー', '短編'])

    def test_names_are_settled_before_the_first_reading(self):
        ids = [p['id'] for p in self.first['scene']['paragraphs']]
        self.assertEqual(self.read(ids).json()['need'], 'glossary')
        self.assertEqual(self.asked('日文版本'), [])
        self.replies['名字的日文寫法'] = GLOSSARY
        self.assertIn('チョウエン', self.client.post(f'{self.api}/works/{self.work}/names', json={}).json()['glossary'])
        data = self.read(ids).json()
        self.assertEqual((data['rest'], [l['paragraph'] for l in data['lines']]), ([], ids))
        # The page shows the written name; the voice is given its reading.
        line = data['lines'][0]
        self.assertEqual(line['ja'], '朝炎は霧の中にいた。')
        self.assertEqual(self.ctx._voice_lines[line['key']][0], 'チョウエンは霧の中にいた。')
        self.assertIn(str(Path('output/cowrite') / self.work), str(self.ctx._voice_lines[line['key']][2]))
        self.assertEqual(line['zh'], self.first['scene']['paragraphs'][0]['zh'])
        self.assertIn('朝炎 → 朝炎（念作チョウエン）', json.dumps(json.loads(self.asked('日文版本')[-1][2]), ensure_ascii=False))

    def test_reading_translates_once_and_again_after_an_edit(self):
        self.client.post(f'{self.api}/works/{self.work}/names', json={'skip': True}).raise_for_status()
        ids = [p['id'] for p in self.first['scene']['paragraphs']]
        data = self.read(ids).json()
        self.assertEqual([p['ja_state'] for p in data['scene']['paragraphs']], ['fresh', 'fresh'])
        self.assertFalse(self.asked('日文版本')[-1][4])
        calls = len(self.asked('日文版本'))
        self.read(ids).raise_for_status()
        self.assertEqual(len(self.asked('日文版本')), calls)
        scene = self.edit({'op': 'replace', 'ids': ids[:1], 'texts': ['四人在濃霧中前進。']})
        self.assertEqual([p['ja_state'] for p in scene['paragraphs']], ['stale', 'fresh'])
        self.read(ids).raise_for_status()
        self.assertEqual(len(self.asked('日文版本')), calls + 1)
        self.assertEqual(json.loads(self.asked('日文版本')[-1][2])['要譯的段落'], [f'{ids[0]} 四人在濃霧中前進。'])

    def test_a_translation_that_rewrites_the_chinese_is_refused(self):
        self.client.post(f'{self.api}/works/{self.work}/names', json={'skip': True}).raise_for_status()
        self.replies['日文版本'] = lambda sent: self.translation(sent, spoil='完全不同的另一句中文字幕，跟原文無關。')
        ids = [p['id'] for p in self.first['scene']['paragraphs']]
        self.assertEqual(self.read(ids).status_code, 502)
        self.assertEqual(len(self.asked('日文版本')), 2)
        self.assertEqual([p['ja_state'] for p in self.scene(self.scenes[0])['scene']['paragraphs']], ['none', 'none'])

    def test_reading_the_bible_writes_entries_and_summaries(self):
        note = '白明：黑紅火。\n瑟西：咒鳥飛翔。'
        self.client.post(f'{self.api}/works/{self.work}/sources?name=settings.txt', content=note.encode('utf-8')).raise_for_status()
        self.client.post(f'{self.api}/works/{self.work}/sources/import', json={'name': 'settings.txt', 'kind': 'reference'}).raise_for_status()
        self.replies.update({
            '整理設定': '<entry file="characters" title="白明">靈術是黑紅火。</entry>\n<entry file="open" title="父親的名字">威廉與愛德蒙不一致。</entry>',
            '場景摘要': lambda sent: '\n'.join(f'<summary scene="{s["編號"]}">{s["標題"]}的摘要。</summary>' for s in sent['要摘要的場景']),
            '全書摘要': '全書摘要。' * 30,
            '名字的日文寫法': GLOSSARY,
        })
        self.client.post(f'{self.api}/works/{self.work}/bible/build').raise_for_status()
        for _ in range(100):
            job = self.client.get(f'{self.api}/works/{self.work}').json()['job']
            if job['state'] != 'running':
                break
            time.sleep(0.05)
        self.assertEqual((job['state'], job['problems']), ('done', []))
        data = self.client.get(f'{self.api}/works/{self.work}/bible').json()
        self.assertIn('## 白明\n靈術是黑紅火。', data['files']['characters.md'])
        self.assertIn('威廉與愛德蒙不一致', data['files']['open.md'])
        self.assertTrue(data['files']['summary.md'].startswith('全書摘要。'))
        self.assertIn('チョウエン', data['glossary'])
        self.assertEqual(self.scene(self.scenes[1])['scene']['summary'], '回憶的摘要。')
        self.assertIn('白明：黑紅火。', json.loads(self.asked('整理設定')[-1][2])['設定資料'])
        # A second reading does not go through the same notes or scenes again.
        calls = len(FakeRunner.calls)
        self.client.post(f'{self.api}/works/{self.work}/bible/build').raise_for_status()
        for _ in range(100):
            if self.client.get(f'{self.api}/works/{self.work}').json()['job']['state'] != 'running':
                break
            time.sleep(0.05)
        self.assertEqual([task_of(c[2]) for c in FakeRunner.calls[calls:]], ['全書摘要'])

    def test_an_open_question_is_settled_only_when_he_says_so(self):
        put = lambda name, text: self.client.put(f'{self.api}/works/{self.work}/bible/{name}', json={'text': text}).raise_for_status()
        put('characters.md', '## 朝炎\n淨火家的戰士。說話急。\n\n## 瑟西\n不相干。\n')
        put('open.md', '前言：第二卷以後是早期構想。\n\n## 淨火與淨炎\n朝炎的條目寫「淨火」，正文寫「淨炎」。\n\n## 另一條\n還沒決定。\n')
        items = lambda: self.client.get(f'{self.api}/works/{self.work}/open').json()['items']
        self.assertEqual([i['title'] for i in items()], ['淨火與淨炎', '另一條'])
        self.assertEqual(self.client.get(f'{self.api}/works/{self.work}').json()['open'], 2)
        say = lambda text: self.client.post(f'{self.api}/works/{self.work}/open/say', json={'title': '淨火與淨炎', 'text': text})
        # Opening it: she lays the question out, with how the manuscript itself writes it.
        first = say('').json()
        self.assertEqual((first['live'], first['fixes']), (True, []))
        speaker, system, prompt, env, voiced = self.asked('待確認')[-1]
        sent = json.loads(prompt)
        self.assertEqual(sent['待確認的這一條']['標題'], '淨火與淨炎')
        self.assertEqual([(e['file'], e['title']) for e in sent['相關的設定條目（可以用 <fix> 改寫）']], [('characters', '朝炎')])
        usage = next(v for k, v in sent.items() if k.startswith('正文裡的用法'))
        self.assertEqual(usage, {'淨火': '正文裡出現 0 次', '淨炎': '正文裡出現 0 次'})
        self.assertIn('PERSONA_claude', system)
        # He decides: her fix is shown beside what is there now, and nothing is written yet.
        self.replies['待確認'] = SPEECH + '\n\n<fix file="characters" title="朝炎">\n淨炎家的戰士。說話急。\n</fix>'
        data = say('用淨炎').json()
        self.assertEqual([(f['file'], f['title'], f['before'], f['body']) for f in data['fixes']],
                         [('characters', '朝炎', '淨火家的戰士。說話急。', '淨炎家的戰士。說話急。')])
        self.assertEqual(json.loads(self.asked('待確認')[-1][2])['這一條聊過的'][0]['你'], '這裡很像朝炎。')
        bible = lambda: self.client.get(f'{self.api}/works/{self.work}/bible').json()['files']
        self.assertIn('淨火家', bible()['characters.md'])
        self.assertEqual(len(items()[0]['talk']), 2)
        # Coming back to the question later, her proposal is still there to be applied.
        self.assertEqual([f['id'] for f in items()[0]['fixes']], [data['fixes'][0]['id']])
        self.assertEqual(items()[1]['fixes'], [])
        # A fix of hers is not a note: it cannot be slipped in through the note route.
        self.assertEqual(self.client.post(f'{self.api}/works/{self.work}/notes/{data["fixes"][0]["id"]}').status_code, 404)
        settle = lambda title, fixes: self.client.post(f'{self.api}/works/{self.work}/open/settle', json={'title': title, 'fixes': fixes})
        self.assertEqual(settle('另一條', [data['fixes'][0]['id']]).status_code, 404)
        self.assertEqual(settle('淨火與淨炎', [data['fixes'][0]['id']]).json()['left'], 1)
        self.assertEqual(bible()['characters.md'], '## 朝炎\n淨炎家的戰士。說話急。\n\n## 瑟西\n不相干。\n')
        self.assertEqual(bible()['open.md'], '前言：第二卷以後是早期構想。\n\n## 另一條\n還沒決定。\n')
        # Closing one without changing anything, and a fix aimed at a page she may not rewrite.
        self.replies['待確認'] = SPEECH + '\n\n<fix file="open" title="另一條">改掉。</fix>'
        refused = self.client.post(f'{self.api}/works/{self.work}/open/say', json={'title': '另一條', 'text': '隨便'}).json()
        self.assertFalse(refused['live'])
        self.assertEqual(settle('另一條', []).json()['left'], 0)
        self.assertEqual(say('還在嗎').status_code, 404)

    def test_settling_replaces_a_wording_through_the_manuscript_except_where_left_out(self):
        put = lambda name, text: self.client.put(f'{self.api}/works/{self.work}/bible/{name}', json={'text': text}).raise_for_status()
        put('world.md', '## 霧\n水鏡能破除迷霧。\n')
        put('open.md', '## 霧的寫法\n正文寫「迷霧」也寫「霧」。\n')
        self.replies['待確認'] = SPEECH + '\n\n<replace from="水鏡" to="水鏡隊長"/>\n<replace from="不存在" to="別的"/>'
        data = self.client.post(f'{self.api}/works/{self.work}/open/say', json={'title': '霧的寫法', 'text': '照你說的'}).json()
        self.assertEqual([(s['from'], s['to'], len(s['hits'])) for s in data['replaces']], [('水鏡', '水鏡隊長', 2), ('不存在', '別的', 0)])
        first = self.first['scene']['paragraphs'][0]
        hits = data['replaces'][0]['hits']
        self.assertEqual([(h['scene'], h['id'], h['count']) for h in hits], [(self.scenes[0], first['id'], 1), ('bible:world', '霧', 1)])
        self.assertEqual((hits[0]['before'], hits[0]['after']), ('四人在霧中摸索前進。', '走在最前面。'))
        # Nothing is replaced until he says so, and the proposal is still there when he comes back.
        self.assertEqual(self.scene(self.scenes[0])['scene']['paragraphs'][0]['zh'], first['zh'])
        again = self.client.get(f'{self.api}/works/{self.work}/open').json()['items'][0]['replaces']
        self.assertEqual([(s['id'], len(s['hits'])) for s in again], [(s['id'], len(s['hits'])) for s in data['replaces']])
        settle = lambda body: self.client.post(f'{self.api}/works/{self.work}/open/settle', json={'title': '霧的寫法', **body})
        # A replacement is not a fix: it cannot be passed off as one.
        self.assertEqual(settle({'fixes': [data['replaces'][0]['id']]}).status_code, 404)
        done = settle({'fixes': [], 'replaces': [{'id': data['replaces'][0]['id'], 'skip': ['bible:world/霧']}]}).json()
        self.assertEqual((done['changed'], done['left']), (1, 0))
        changed = self.scene(self.scenes[0])['scene']['paragraphs'][0]
        self.assertEqual(changed['zh'], '四人在霧中摸索前進。水鏡隊長走在最前面。')
        self.assertEqual([(v['zh'], v['by']) for v in changed['versions']], [(first['zh'], 'claude')])
        self.assertIn('水鏡能破除迷霧', self.client.get(f'{self.api}/works/{self.work}/bible').json()['files']['world.md'])

    def test_his_own_find_and_replace_asks_her_nothing(self):
        url = f'{self.api}/works/{self.work}/wording'
        calls = len(FakeRunner.calls)
        hits = self.client.post(url + '/find', json={'from': '水鏡'}).json()['hits']
        first = self.first['scene']['paragraphs'][0]
        self.assertEqual([(h['scene'], h['id']) for h in hits], [(self.scenes[0], first['id'])])
        self.assertEqual(self.client.post(url, json={'from': '水', 'to': '火'}).status_code, 400)
        self.assertEqual(self.client.post(url, json={'from': '水鏡', 'to': '水鏡'}).status_code, 400)
        self.assertEqual(self.client.post(url, json={'from': '水鏡', 'to': '明鏡', 'skip': [f'{self.scenes[0]}/{first["id"]}']}).json()['changed'], 0)
        self.assertEqual(self.client.post(url, json={'from': '水鏡', 'to': '明鏡'}).json()['changed'], 1)
        changed = self.scene(self.scenes[0])['scene']['paragraphs'][0]
        self.assertEqual((changed['zh'], changed['versions'][-1]['by']), ('四人在霧中摸索前進。明鏡走在最前面。', 'user'))
        # A wording in the name of an entry is found and replaced too; a name another entry has is left.
        bible = f'{self.api}/works/{self.work}/bible'
        self.client.put(f'{bible}/world.md', json={'text': '## 合宿所的那個東西\n住在合宿所。\n\n## 合宿所\n在山腰。\n\n## 舊山屋\n空的。\n'}).raise_for_status()
        hits = self.client.post(url + '/find', json={'from': '合宿所'}).json()['hits']
        self.assertEqual([(h['scene'], h['id']) for h in hits], [('bible:world', '合宿所的那個東西'), ('bible-name:world', '合宿所的那個東西'),
                                                                 ('bible-name:world', '合宿所')])
        self.assertEqual(self.client.post(url, json={'from': '合宿所', 'to': '舊山屋'}).json()['changed'], 2)
        world = self.client.get(bible).json()['files']['world.md']
        self.assertIn('## 舊山屋的那個東西\n住在舊山屋。', world)
        self.assertIn('## 合宿所\n在山腰。', world)
        self.assertEqual(len(FakeRunner.calls), calls)

    def test_his_find_and_replace_can_be_kept_to_one_scene(self):
        url = f'{self.api}/works/{self.work}/wording'
        self.client.put(f'{self.api}/works/{self.work}/bible/world.md', json={'text': '## 霧\n水鏡能破除迷霧。\n'}).raise_for_status()
        find = lambda scene: self.client.post(url + '/find', json={'from': '水鏡', 'scene': scene})
        first = self.first['scene']['paragraphs'][0]
        self.assertEqual([h['scene'] for h in find('').json()['hits']], [self.scenes[0], 'bible:world'])
        self.assertEqual([(h['scene'], h['id']) for h in find(self.scenes[0]).json()['hits']], [(self.scenes[0], first['id'])])
        self.assertEqual(find(self.scenes[1]).json()['hits'], [])
        self.assertEqual(find('nowhere').status_code, 404)
        swap = lambda scene: self.client.post(url, json={'from': '水鏡', 'to': '明鏡', 'scene': scene})
        self.assertEqual(swap(self.scenes[1]).json()['changed'], 0)
        self.assertEqual(swap(self.scenes[0]).json()['changed'], 1)
        self.assertEqual(self.scene(self.scenes[0])['scene']['paragraphs'][0]['zh'], '四人在霧中摸索前進。明鏡走在最前面。')
        # The bible is not part of a scene: it still says what it said.
        self.assertIn('水鏡能破除迷霧', self.client.get(f'{self.api}/works/{self.work}/bible').json()['files']['world.md'])

    def wait(self):
        for _ in range(100):
            job = self.client.get(f'{self.api}/works/{self.work}').json()['job']
            if job['state'] != 'running':
                return job
            time.sleep(0.05)
        return job

    def test_a_book_he_heard_becomes_cards_she_is_given_when_he_names_one(self):
        url = f'{self.api}/works/{self.work}/refs'
        progress = lambda index: self.client.post('/c/claude/api/stories/book/progress',
                                                  json={'index': index, 'total': 3, 'finished': False}).raise_for_status()
        # A book he has not heard any of cannot be referred to.
        self.assertEqual(self.client.get(url).json()['shelf'], [])
        self.assertEqual(self.client.post(url, json={'story': 'book'}).status_code, 400)
        self.assertEqual(self.client.post(url, json={'story': 'nothing'}).status_code, 404)
        progress(1)
        self.assertEqual([b['id'] for b in self.client.get(url).json()['shelf']], ['book'])
        self.client.post(url, json={'story': 'book'}).raise_for_status()
        self.assertEqual(self.client.post(url, json={'story': 'book'}).status_code, 400)
        ref = self.client.get(url).json()['refs'][0]
        self.assertEqual((ref['title'], ref['owner'], ref['cards'], ref['waiting'], ref['unheard']),
                         ('測試故事', 'claude', 0, True, True))
        self.replies['參考卡'] = ('<card title="米·戈（猶格斯真菌）">是什麼：來自猶格斯的甲殼真菌生物。\n弱點：照片拍不到牠。</card>'
                               '<card title="黃衣之王">一部讀了會發瘋的劇本。</card>')
        self.client.post(f'{url}/book/build').raise_for_status()
        self.assertEqual(self.wait()['state'], 'done')
        sent = json.loads(self.asked('參考卡')[-1][2])
        story = self.ctx.library.get('book')
        # Only what he has heard is gone through, with the interface she writes with.
        self.assertEqual(sent['這一段的內容'].count('\n') + 1, 2 + sum(1 for s in story.segments[:2] if s.heading))
        self.assertEqual(sent['參考書']['書名'], '測試故事')
        self.assertFalse(self.asked('參考卡')[-1][4])
        ref = self.client.get(url).json()['refs'][0]
        self.assertEqual((ref['cards'], ref['upto'], ref['waiting']), (2, 2, False))
        self.assertIn('## 米·戈（猶格斯真菌）\n是什麼', ref['text'])
        self.assertEqual(self.client.post(f'{url}/book/build').status_code, 400)
        # The cards are the work's: another character sees them, but the book is not on her shelf.
        other = self.client.get(f'/c/gpt/api/cowrite/works/{self.work}/refs').json()['refs'][0]
        self.assertEqual((other['cards'], other['here']), (2, False))
        self.assertEqual(self.client.post(f'/c/gpt/api/cowrite/works/{self.work}/refs/book/build').status_code, 400)
        # Nothing in the scene names it: the card comes along because he does, and stays for the next line.
        self.say({'text': '這一場想放猶格斯真菌進來'}).raise_for_status()
        sent = json.loads(self.asked('聊')[-1][2])
        cards = next(v for k, v in sent.items() if k.startswith('參考資料'))
        self.assertEqual((cards[0]['書'], len(cards[0]['卡片'])), ('測試故事', 1))
        self.assertIn('照片拍不到牠', cards[0]['卡片'][0])
        self.assertEqual(next(v for k, v in sent.items() if k.startswith('參考書有哪些卡片')),
                         {'測試故事': ['米·戈（猶格斯真菌）', '黃衣之王']})
        self.say({'text': '牠的弱點呢'}).raise_for_status()
        self.assertTrue(any(k.startswith('參考資料') for k in json.loads(self.asked('聊')[-1][2])))
        # Hearing more of the book leaves more to be gone through; cards of a title are continued.
        progress(2)
        self.replies['參考卡'] = '<card title="黃衣之王">作者是誰沒有人知道。</card>'
        self.client.post(f'{url}/book/build').raise_for_status()
        self.assertEqual(self.wait()['state'], 'done')
        text = self.client.get(url).json()['refs'][0]['text']
        self.assertEqual(text.count('## 黃衣之王'), 1)
        self.assertIn('一部讀了會發瘋的劇本。\n\n作者是誰沒有人知道。', text)
        # He edits the cards himself, and takes the book away again.
        self.client.put(f'{url}/book', json={'text': '## 米·戈\n我自己改的。\n'}).raise_for_status()
        self.assertEqual(self.client.get(url).json()['refs'][0]['cards'], 1)
        upto = self.client.get(url).json()['refs'][0]['upto']
        self.client.delete(f'{url}/book').raise_for_status()
        seen = self.client.get(url).json()
        self.assertEqual((seen['refs'], [(k['id'], k['title'], k['cards']) for k in seen['shelved']], [b['id'] for b in seen['shelf']]),
                         ([], [('book', '測試故事', 1)], ['book']))
        self.say({'text': '米·戈呢'}).raise_for_status()
        self.assertFalse(any(k.startswith('參考') for k in json.loads(self.asked('聊')[-1][2])))
        # Taken away, the cards are handed to no one but kept: hung again, the book is as it was.
        self.client.post(url, json={'story': 'book'}).raise_for_status()
        seen = self.client.get(url).json()
        self.assertEqual((seen['refs'][0]['text'], seen['refs'][0]['upto'], seen['refs'][0]['waiting'], seen['shelved']),
                         ('## 米·戈\n我自己改的。\n', upto, False, []))
        # Deleting them for good is asked for apart, of a book that is off the work.
        self.assertEqual(self.client.delete(f'{url}/book/kept').status_code, 404)
        self.client.delete(f'{url}/book').raise_for_status()
        self.client.delete(f'{url}/book/kept').raise_for_status()
        self.assertEqual(self.client.get(url).json()['shelved'], [])
        self.assertFalse((self.root / 'works' / self.work / 'refs/book.md').exists())
        self.client.post(url, json={'story': 'book'}).raise_for_status()
        self.assertEqual((self.client.get(url).json()['refs'][0]['cards'], self.client.get(url).json()['refs'][0]['upto']), (0, 0))

    def test_the_way_a_book_is_written_becomes_cards_she_is_handed_once_he_keeps_them(self):
        url = f'{self.api}/works/{self.work}/refs'
        self.client.post('/c/claude/api/stories/book/progress', json={'index': 2, 'total': 3, 'finished': True}).raise_for_status()
        self.client.post(url, json={'story': 'book'}).raise_for_status()
        parts = [p['part'] for p in self.client.get(url).json()['refs'][0]['parts']]
        self.assertGreaterEqual(len(parts), 2)
        # A part or two is not enough to tell a habit from a chance, and what he has not heard is not his to pick.
        for bad in ([parts[0]], [parts[0], 99], 'x'):
            self.assertEqual(self.client.post(f'{url}/book/style', json={'parts': bad}).status_code, 400)
        self.replies['拆寫法'] = '<study>' + '讀者以為他要拔劍，他卻先道歉；鋪了三段才收，落差來自旁人的誤會。' * 3 + '</study>'
        self.replies['寫法卡'] = ('<card title="認真才好笑">是什麼：主角照著錯的前提把事情做到最好。\n什麼會弄壞它：讓他自己吐槽。</card>'
                               '<card title="感人的一拍">是什麼：誤會在那一刻剛好是真的。</card>')
        self.client.post(f'{url}/book/style', json={'parts': parts[:2], 'liked': '節奏很妙，好笑又感人'}).raise_for_status()
        self.assertEqual(self.wait()['state'], 'done')
        self.assertEqual(len(self.asked('拆寫法')), 2)
        study = json.loads(self.asked('拆寫法')[0][2])
        self.assertEqual((study['參考書']['書名'], study['他說這本書好在哪']), ('測試故事', '節奏很妙，好笑又感人'))
        self.assertTrue(study['這一場']['你講給他聽的版本'])
        self.assertFalse(self.asked('拆寫法')[0][4])
        sent = json.loads(self.asked('寫法卡')[-1][2])
        self.assertEqual((len(sent['逐場拆解']), '已經有的卡片' in sent), (2, False))
        book, style = self.client.get(url).json()['refs']
        self.assertEqual((style['id'], style['kind'], style['of'], style['title'], style['cards'], style['draft']),
                         ('compass-book', 'style', 'book', '寫法：測試故事', 2, True))
        self.assertEqual(book['cards'], 0)
        # Her draft is not in use until he has gone over it and kept it.
        compass = lambda: [v for k, v in json.loads(self.asked('聊')[-1][2]).items() if k.startswith('他想寫的故事')]
        self.say({'text': '這一場想寫得好笑一點'}).raise_for_status()
        self.assertEqual(compass(), [])
        self.client.put(f'{url}/compass-book', json={'text': style['text'] + '## 禁忌\n不解釋笑點。\n'}).raise_for_status()
        self.assertNotIn('draft', self.client.get(url).json()['refs'][1])
        self.say({'text': '這一場想寫得好笑一點'}).raise_for_status()
        self.assertEqual((compass()[0][0]['書'], len(compass()[0][0]['卡片'])), ('寫法：測試故事', 3))
        # Made again, she is shown what he kept, and what she writes waits for him once more.
        self.client.post(f'{url}/book/style', json={'parts': parts[:2]}).raise_for_status()
        self.assertEqual(self.wait()['state'], 'done')
        self.assertIn('不解釋笑點', json.loads(self.asked('寫法卡')[-1][2])['已經有的卡片'])
        self.assertTrue(self.client.get(url).json()['refs'][1]['draft'])
        # Cards are made of a book, not of cards; once made they are his direction, the book hung or not.
        self.assertEqual(self.client.post(f'{url}/compass-book/style', json={'parts': parts[:2]}).status_code, 400)
        self.client.delete(f'{url}/book').raise_for_status()
        seen = self.client.get(url).json()
        self.assertEqual(([(r['id'], r['cards']) for r in seen['refs']], seen['shelved']), ([('compass-book', 2)], []))
        # Taken off on their own they are kept, and hung again as they were without the book.
        self.client.delete(f'{url}/compass-book').raise_for_status()
        seen = self.client.get(url).json()
        self.assertEqual((seen['refs'], [(k['id'], k['kind'], k['cards']) for k in seen['shelved']]), ([], [('compass-book', 'style', 2)]))
        self.assertEqual(self.client.post(url, json={'kept': 'book'}).status_code, 404)
        self.client.post(url, json={'kept': 'compass-book'}).raise_for_status()
        seen = self.client.get(url).json()
        self.assertEqual(([(r['id'], r.get('draft')) for r in seen['refs']], seen['shelved']), ([('compass-book', True)], []))

    def test_she_looks_up_the_cards_she_wants_instead_of_asking_him_to_name_them(self):
        url = f'{self.api}/works/{self.work}/refs'
        self.client.post('/c/claude/api/stories/book/progress', json={'index': 1, 'total': 3, 'finished': False}).raise_for_status()
        self.client.post(url, json={'story': 'book'}).raise_for_status()
        self.client.put(f'{url}/book', json={'text': '## 幻夢境\n做夢的人去的地方，諾登斯會邀人進去。\n\n'
                                                     '## 諾登斯（Nodens）\n大深淵之主，對人類友善。\n\n'
                                                     '## 哈斯塔\n黃衣之王。\n\n## 克圖格亞\n活火焰。\n'}).raise_for_status()
        refs = lambda sent: [c.split('\n')[0] for book in next((v for k, v in sent.items() if k.startswith('參考資料')), [])
                             for c in book['卡片']]
        # A card he names brings along the cards it names itself.
        self.say({'text': '幻夢境是怎樣的地方'}).raise_for_status()
        sent = json.loads(self.asked('聊')[-1][2])
        self.assertEqual(refs(sent), ['## 幻夢境', '## 諾登斯（Nodens）'])
        self.assertEqual(len(next(v for k, v in sent.items() if k.startswith('參考書有哪些卡片'))['測試故事']), 4)
        # One she wants and was not given she asks for: she is asked again with it, and he hears only that reply.
        self.replies['聊'] = lambda sent: (SPEECH if '查卡的結果' in sent
                                          else '<lookup name="哈斯塔"/><lookup name="不存在的神"/>')
        calls = len(self.asked('聊'))
        data = self.say({'text': '還有哪個神合適'}).json()
        self.assertEqual((data['live'], len(self.asked('聊')) - calls), (True, 2))
        sent = json.loads(self.asked('聊')[-1][2])
        self.assertEqual(refs(sent)[0], '## 哈斯塔')
        self.assertIn('「哈斯塔」已經放進', sent['查卡的結果'])
        self.assertIn('「不存在的神」沒有這張卡', sent['查卡的結果'])
        # Asking a second time in the same reply is not answered with a third call.
        self.replies['聊'] = '<lookup name="克圖格亞"/>'
        calls = len(self.asked('聊'))
        self.assertFalse(self.say({'text': '再一個'}).json()['live'])
        self.assertEqual(len(self.asked('聊')) - calls, 3)
        # A name she used herself keeps its card in her hands for the next reply.
        self.replies['聊'] = '[smile]\nクトゥグアはどうかしら。\n克圖格亞怎麼樣？'
        self.say({'text': '你推薦誰'}, scene=self.scenes[1]).raise_for_status()
        self.replies['聊'] = SPEECH
        self.say({'text': '說說看'}, scene=self.scenes[1]).raise_for_status()
        self.assertIn('## 克圖格亞', refs(json.loads(self.asked('聊')[-1][2])))

    def test_a_collection_of_cards_is_hung_without_a_book_and_she_is_given_the_card_he_names(self):
        url = f'{self.api}/works/{self.work}/refs'
        shelf = self.app.state.players['claude'].state.runtime.cowrite.works.compendia_dir
        shelf.mkdir(parents=True, exist_ok=True)
        (shelf / 'mythos.md').write_text('# 神話圖鑑\n\n## 修格斯（ショゴス）\n外觀：黑色原生質。\n', encoding='utf-8')
        self.assertEqual(self.client.get(url).json()['compendia'], [{'id': 'mythos', 'title': '神話圖鑑', 'cards': 1}])
        self.assertEqual(self.client.post(url, json={'compendium': 'nothing'}).status_code, 404)
        self.client.post(url, json={'compendium': 'mythos'}).raise_for_status()
        self.assertEqual(self.client.post(url, json={'compendium': 'mythos'}).status_code, 400)
        seen = self.client.get(url).json()
        ref = seen['refs'][0]
        self.assertEqual((seen['compendia'], ref['kind'], ref['title'], ref['cards'], ref['fresh'], ref['here'], ref['waiting'], ref['note']),
                         ([], 'compendium', '神話圖鑑', 1, 0, False, False, {}))
        # There is nothing for her to go through, and the cards that come later are brought in by him.
        self.assertEqual(self.client.post(f'{url}/mythos/build').status_code, 400)
        (shelf / 'mythos.md').write_text('# 神話圖鑑\n\n## 修格斯（ショゴス）\n外觀：黑色原生質。\n\n## 深潛者\n外觀：魚頭。\n', encoding='utf-8')
        self.assertEqual(self.client.get(url).json()['refs'][0]['fresh'], 1)
        self.assertEqual(self.client.post(f'{url}/mythos/sync').json(), {'added': 1})
        # Another of them has the cards too, and the one he names is in her prompt.
        self.assertEqual(self.client.get(f'/c/gemini/api/cowrite/works/{self.work}/refs').json()['refs'][0]['cards'], 2)
        self.say({'text': '這裡想放一隻深潛者'}).raise_for_status()
        sent = json.loads(self.asked('聊')[-1][2])
        # Hung after a book that fills the list of names, the collection is still listed whole.
        desk = self.app.state.players['claude'].state.runtime.cowrite
        desk.works.remove_ref(self.work, 'mythos')
        desk.works.add_ref(self.work, 'lecture', '講座', '作者', 'gpt', 'GPT')
        desk.works.add_cards(self.work, 'lecture', [('冰山', '只寫露出水面的。'), ('伏筆', '先埋再收。')], 9)
        desk.works.add_compendium(self.work, 'mythos')
        with patch.object(sys.modules[type(desk).__module__], 'CATALOGUE', 1):
            self.assertEqual(desk.catalogue(self.work), {'神話圖鑑': ['修格斯（ショゴス）'], '講座': ['冰山']})
        self.assertEqual(desk.catalogue(self.work), {'神話圖鑑': ['修格斯（ショゴス）', '深潛者'], '講座': ['冰山', '伏筆']})
        self.assertEqual(next(v for k, v in sent.items() if k.startswith('參考資料')), [{'書': '神話圖鑑', '作者': '', '卡片': ['## 深潛者\n外觀：魚頭。']}])

    def test_a_book_hung_on_the_work_brings_what_he_thought_of_it_without_any_cards(self):
        from reviews import write_review
        url = f'{self.api}/works/{self.work}/refs'
        self.client.post('/c/claude/api/stories/book/progress', json={'index': 1, 'total': 3, 'finished': False}).raise_for_status()
        story = self.ctx.library.get('book')
        write_review(story.path, 4.5, '氣氛很好')
        (story.path / 'discuss').mkdir(exist_ok=True)
        (story.path / 'discuss/notes.md').write_text('## 一句話總結\n可怕的是氣氛，不是設定。\n\n## 使用者的感想\n- 神一亮血條就不恐怖了。\n\n'
                                                     '## 我的看法\n- 這一節是她自己的，不帶。\n', encoding='utf-8')
        books = lambda sent: next((v for k, v in sent.items() if k.startswith('掛在這部作品上的書')), None)
        self.say({'text': '想寫恐怖的'}).raise_for_status()
        self.assertIsNone(books(json.loads(self.asked('聊')[-1][2])))
        self.client.post(url, json={'story': 'book'}).raise_for_status()
        # No cards were made: what her shelf knows of the book comes along all the same.
        self.say({'text': '想寫恐怖的'}).raise_for_status()
        sent = json.loads(self.asked('聊')[-1][2])
        note = books(sent)[0]
        self.assertEqual((note['書'], note['一句話總結'], note['他的感想']), ('測試故事', '可怕的是氣氛，不是設定。', '- 神一亮血條就不恐怖了。'))
        self.assertIn('4.5 顆星', note['他的評價'])
        self.assertIn('氣氛很好', note['他的評價'])
        self.assertNotIn('她自己的', json.dumps(sent, ensure_ascii=False))
        self.assertFalse(any(k.startswith('參考') for k in sent))
        # The page shows him what she is given; a draft and the talk about the whole work carry it too.
        self.assertEqual(self.client.get(url).json()['refs'][0]['note']['他的感想'], '- 神一亮血條就不恐怖了。')
        self.replies['起草'] = SPEECH + '\n\n<draft>\n霧很濃。\n</draft>'
        self.client.post(f'{self.api}/works/{self.work}/scenes/{self.scenes[0]}/say', json={'task': 'draft'}).raise_for_status()
        self.assertEqual(books(json.loads(self.asked('起草')[-1][2]))[0]['書'], '測試故事')
        self.client.post(f'{self.api}/works/{self.work}/idea/say', json={'text': '接下來呢'}).raise_for_status()
        self.assertEqual(books(json.loads(self.asked('故事設計')[-1][2]))[0]['書'], '測試故事')
        # The book is on her shelf: another character is not given what he said of it there.
        self.say({'text': '想寫恐怖的'}, who='gpt').raise_for_status()
        self.assertIsNone(books(json.loads(self.asked('聊')[-1][2])))
        self.assertEqual(self.client.get(f'/c/gpt/api/cowrite/works/{self.work}/refs').json()['refs'][0]['note'], {})

    def test_she_remembers_his_reading_here_as_her_small_talk_does(self):
        from discuss import Discussed
        from reviews import write_review
        system = lambda: self.asked('聊')[-1][1]
        # A book he has not opened is not something they went through together.
        self.say({'text': '上次那本書'}).raise_for_status()
        self.assertNotIn('## 他最近聽的書', system())
        self.client.post('/c/claude/api/stories/book/progress', json={'index': 1, 'total': 3, 'finished': False}).raise_for_status()
        story = self.ctx.library.get('book')
        write_review(story.path, 4, '氣氛很好')
        Discussed(self.ctx.library.root).update('book', '測試故事', '## 一句話總結\n可怕的是氣氛，不是設定。\n')
        # Nothing is hung on the work: she knows the book all the same, in every reply here.
        self.say({'text': '上次那本書'}).raise_for_status()
        for wanted in ('## 他最近聽的書', '《測試故事》', '還沒聽完', '## 使用者對書架上的書的評價', '氣氛很好',
                       '## 最近一起聊過的書', '可怕的是氣氛，不是設定。'):
            self.assertIn(wanted, system())
        self.assertFalse(any(k.startswith('掛在') for k in json.loads(self.asked('聊')[-1][2])))
        # It is her own shelf she remembers: another character has not heard it with him.
        self.say({'text': '上次那本書'}, who='gpt').raise_for_status()
        self.assertNotIn('氣氛很好', system())

    def test_her_small_talk_knows_the_works_she_sits_over_with_him(self):
        talk = self.ctx.chat.mode('talk')
        # A work on the shelf of works that she has not talked over is not hers to bring up.
        self.assertNotIn('你陪他寫的作品', talk._remembered())
        self.say({'text': '這一場的節奏會不會太慢'}).raise_for_status()
        self.replies['整理筆記'] = '- 他希望朝炎的對白再急一點。\n- 結局還沒決定要不要讓白明活下來。'
        self.ctx.cowrite.update_notes(self.work)
        remembered = talk._remembered()
        for wanted in ('## 你陪他寫的作品', '《邪祟之王》', '寫了 2 場', '上次停在〈最終決戰〉', time.strftime('%Y-%m-%d') + ' 聊過',
                       '他希望朝炎的對白再急一點。'):
            self.assertIn(wanted, remembered)
        # The manuscript itself stays at the desk.
        self.assertNotIn('四人在霧中摸索前進', remembered)
        # Her desk is her own: another character has not sat over this work, and other rooms hear nothing of it.
        self.assertNotIn('你陪他寫的作品', self.app.state.players['gpt'].state.runtime.chat.mode('talk')._remembered())
        self.assertNotIn('你陪他寫的作品', self.ctx.chat.mode('story')._remembered())
        self.client.delete(f'{self.api}/works/{self.work}').raise_for_status()
        self.assertNotIn('你陪他寫的作品', talk._remembered())

    def test_what_he_says_of_himself_at_the_desk_reaches_her_talk_memory(self):
        from talk_memory import SYSTEM
        memory = self.ctx.chat.mode('talk').memory
        kept = '## 關於使用者\n- 平日晚上才有空寫稿。\n\n## 最近發生的事\n（暫無）\n\n## 我們之間的梗或約定\n（暫無）'
        written = lambda who, system, prompt: (kept if system.startswith(SYSTEM) else
                                               self.reply(prompt) if '# 一起寫故事' in system else None)
        FakeRunner.fail = written
        self.say({'text': '我平日要上班，只有晚上能寫'}).raise_for_status()
        # Most stretches say nothing of him: her notes are written and the talk memory is not asked.
        self.replies['整理筆記'] = '- 他希望朝炎的對白再急一點，句子短、不要解釋心情。'
        self.ctx.cowrite.update_notes(self.work)
        self.assertEqual(memory.read(), '')
        self.assertFalse([c for c in FakeRunner.calls if c[1].startswith(SYSTEM)])
        self.replies['整理筆記'] = '- 他希望朝炎的對白再急一點，句子短、不要解釋心情。\n<about>\n2026-11-20：平日要上班，只有晚上能寫。\n沒有日期的一句。\n</about>'
        self.ctx.cowrite.update_notes(self.work)
        self.assertEqual(self.ctx.cowrite.notes(self.work), '- 他希望朝炎的對白再急一點，句子短、不要解釋心情。')
        self.assertEqual(memory.read(), kept)
        call = [c for c in FakeRunner.calls if c[1].startswith(SYSTEM)][-1]
        self.assertIn('創作桌（一起寫《邪祟之王》）', call[1])
        self.assertIn('[2026-11-20] 使用者：平日要上班，只有晚上能寫。', call[2])
        self.assertIn(f'[{time.strftime("%Y-%m-%d")}] 使用者：沒有日期的一句。', call[2])
        self.assertEqual(Settings.modes[-1], 'talk')
        # What her notes call was shown: the newest rows to tell of, dated.
        sent = json.loads(self.asked('整理筆記')[-1][2])
        self.assertEqual(sent['新的對話'][0]['日期'], time.strftime('%Y-%m-%d'))
        self.assertNotIn('先前整理過', sent['新的對話'][0])
        # It is her memory alone that takes it.
        self.assertEqual(self.app.state.players['gpt'].state.runtime.chat.mode('talk').memory.read(), '')

    def test_he_reads_edits_and_clears_her_notes_on_the_work(self):
        url = f'{self.api}/works/{self.work}/notes'
        self.assertEqual(self.client.get(url).json()['text'], '')
        self.assertEqual(self.client.put(url, json={'text': '  - 朝炎的對白要急。\n'}).json(), {'text': '- 朝炎的對白要急。'})
        self.assertEqual(self.client.get(url).json()['text'], '- 朝炎的對白要急。')
        # They are hers alone: another character sitting over the same work has her own.
        self.assertEqual(self.client.get(f'/c/gpt/api/cowrite/works/{self.work}/notes').json()['text'], '')
        self.assertEqual(self.client.put(url, json={'text': '字' * 2501}).status_code, 400)
        self.assertEqual(self.client.put(url, json={'text': 5}).status_code, 400)
        self.assertEqual(self.client.get(f'{self.api}/works/20200101-abcdef/notes').status_code, 404)
        # What he saves while she is rewriting them stays as he left it.
        self.say({'text': '這一場的節奏會不會太慢'}).raise_for_status()
        desk = self.ctx.cowrite
        ask = desk.ask

        def slow(*args, **kwargs):
            self.client.put(url, json={'text': '- 他自己改的。'}).raise_for_status()
            return '- 她整理出來的一條，夠長的一條筆記，夠二十個字。'
        desk.ask = slow
        try:
            desk.update_notes(self.work)
        finally:
            desk.ask = ask
        self.assertEqual(desk.notes(self.work), '- 他自己改的。')
        self.assertEqual(self.client.delete(url).json(), {'text': ''})
        self.assertEqual(desk.notes(self.work), '')
        self.assertFalse((desk.folder(self.work) / 'notes.md').exists())

    def test_a_book_talk_knows_the_works_the_book_is_hung_on(self):
        from writing_memory import hung_note
        self.assertEqual(hung_note(self.ctx.cfg, 'book'), '')
        self.client.post('/c/claude/api/stories/book/progress', json={'index': 1, 'total': 3, 'finished': False}).raise_for_status()
        self.client.post(f'{self.api}/works/{self.work}/refs', json={'story': 'book'}).raise_for_status()
        note = hung_note(self.ctx.cfg, 'book')
        self.assertIn('## 這本書是他的參考書', note)
        self.assertIn('《邪祟之王》（寫了 2 場）', note)
        self.assertNotIn('參考卡：', note)
        self.assertNotIn('筆記：', note)
        # What she made of the book at the desk, and her own notes on the work, come along; the cards' text does not.
        self.ctx.cfg['works'].add_cards(self.work, 'book', [('霧鬼（霧中人）', 'CARD_BODY')], 1)
        self.client.put(f'{self.api}/works/{self.work}/notes', json={'text': '- 他想借這本的霧。'}).raise_for_status()
        (self.app.state.players['gpt'].state.runtime.cowrite.folder(self.work)).mkdir(parents=True, exist_ok=True)
        (self.app.state.players['gpt'].state.runtime.cowrite.folder(self.work) / 'notes.md').write_text('- GPT_DESK_NOTE\n', encoding='utf-8')
        note = hung_note(self.ctx.cfg, 'book')
        for wanted in ('從這本書整理的參考卡：霧鬼（霧中人）', '你對這部作品的筆記：', '他想借這本的霧。'):
            self.assertIn(wanted, note)
        for other in ('CARD_BODY', 'GPT_DESK_NOTE'):
            self.assertNotIn(other, note)
        # The book is on her shelf: the same folder name on another's shelf is another book.
        self.assertEqual(hung_note(self.app.state.players['gpt'].state.runtime.cfg, 'book'), '')
        self.assertEqual(hung_note(self.ctx.cfg, 'other'), '')

    def test_a_part_she_made_no_cards_of_is_gone_through_again(self):
        url = f'{self.api}/works/{self.work}/refs'
        self.client.post('/c/claude/api/stories/book/progress', json={'index': 2, 'total': 3, 'finished': True}).raise_for_status()
        self.client.post(url, json={'story': 'book'}).raise_for_status()
        self.replies['參考卡'] = '我覺得這一段很有趣。'
        self.client.post(f'{url}/book/build').raise_for_status()
        self.assertEqual(self.wait()['state'], 'error')
        self.assertEqual(self.client.get(url).json()['refs'][0]['upto'], 0)
        self.replies['參考卡'] = '<none/>'
        self.client.post(f'{url}/book/build').raise_for_status()
        self.assertEqual(self.wait()['state'], 'done')
        ref = self.client.get(url).json()['refs'][0]
        self.assertEqual((ref['upto'], ref['cards'], ref['waiting'], ref['unheard']),
                         (len(self.ctx.library.get('book').segments), 0, False, False))

    def test_a_story_is_thought_up_from_nothing_and_its_first_scene_written_here(self):
        work = self.client.post(f'{self.api}/works', json={'title': '雪山', 'target': ['zh']}).json()['id']
        url = f'{self.api}/works/{work}'
        view = self.client.get(f'{url}/idea').json()
        self.assertEqual((view['talk'], view['outline'], view['pages']['characters']), ([], '', []))
        # With nothing said yet she opens the talk herself, and proposes no note.
        self.replies['故事設計開場'] = SPEECH + '\n\n' + NOTE
        data = self.client.post(f'{url}/idea/say', json={}).json()
        self.assertEqual((data['live'], data['notes']), (True, []))
        speaker, system, prompt, env, voiced = self.asked('故事設計開場')[-1]
        sent = json.loads(prompt)
        self.assertEqual((Settings.modes[-1], sent['設定集目前記下的'], sent['作品']['已經寫了幾場']), ('talk', '（還什麼都沒有記）', 0))
        self.assertNotIn('目前場景', sent)
        self.assertIn('PERSONA_claude', system)
        # What he settles is a note of hers, in the bible only once he accepts it.
        self.replies['故事設計'] = SPEECH + '\n\n<note file="outline" title="開頭">老獵人在雪地上發現不像人的腳印。</note>'
        data = self.client.post(f'{url}/idea/say', json={'text': '開頭就是老獵人看到腳印'}).json()
        self.assertEqual([(n['file'], n['title']) for n in data['notes']], [('outline', '開頭')])
        self.assertEqual(self.client.get(f'{url}/idea').json()['outline'], '')
        self.client.post(f'{url}/notes/{data["notes"][0]["id"]}').raise_for_status()
        view = self.client.get(f'{url}/idea').json()
        self.assertIn('## 開頭\n老獵人在雪地上發現不像人的腳印。', view['outline'])
        self.assertEqual((view['pages']['outline'], [r['user'] for r in view['talk']]), (['開頭'], ['', '開頭就是老獵人看到腳印']))
        # The next reply is given all that is written down, and what was said.
        self.client.post(f'{url}/idea/say', json={'text': '主角叫什麼好'}).raise_for_status()
        sent = json.loads(self.asked('故事設計')[-1][2])
        self.assertIn('老獵人在雪地上發現不像人的腳印', sent['設定集目前記下的']['大綱'])
        self.assertEqual(sent['聊過的'][-1]['使用者'], '開頭就是老獵人看到腳印')
        # Her talk about the work is her own, like the talk about a scene.
        self.assertEqual(self.client.get(f'/c/gpt/api/cowrite/works/{work}/idea').json()['talk'], [])
        # A scene with nothing in it is opened on the desk and written into.
        self.assertEqual(self.client.post(f'{url}/scenes', json={'title': ''}).status_code, 400)
        scene = self.client.post(f'{url}/scenes', json={'title': '山屋'}).json()['scene']
        made = self.client.post(f'{url}/scenes/{scene}/edit', json={'op': 'insert', 'id': '', 'text': '雪下了一整夜。'}).json()['scene']
        self.assertEqual(([p['zh'] for p in made['paragraphs']], made['title']), (['雪下了一整夜。'], '山屋'))
        got = self.client.get(url).json()
        self.assertEqual(([s['title'] for s in got['scenes']], [v['scenes'] for v in got['volumes']]), (['山屋'], [1]))
        self.assertEqual(json.loads(self.asked('故事設計')[-1][2])['作品']['已經寫了幾場'], 0)

    def test_host_and_guest_each_take_a_side_unseen_then_answer_each_other(self):
        work = self.client.post(f'{self.api}/works', json={'title': '雪山', 'target': ['zh']}).json()['id']
        url = f'{self.api}/works/{work}'
        both = lambda: self.client.post(f'{url}/idea/both', json={'text': '搭檔該不該死'})
        # Nobody else is in the room: there is no second view to hear.
        self.assertEqual((both().status_code, self.asked('各說各的')), (400, []))
        self.assertEqual(self.client.post(f'{url}/idea/both', json={'text': ''}).status_code, 400)
        self.client.post('/c/claude/api/together/visit', json={
            'guest': 'gpt', 'story_id': None, 'idle': True, 'restore': True, 'status': 'listening'}).raise_for_status()
        said = {('claude', '各說各的'): '[think]\n相棒はここで死ぬべきだと思うの。\n我覺得搭檔該死在這裡。\n\n'
                                    '<note file="outline" title="轉折">搭檔死在山屋。</note>',
                ('gpt', '各說各的'): '[smile]\n生かしておいた方が面白いよ。\n讓他活著比較有趣。\n\n'
                                 '<note file="outline" title="轉折">搭檔活著下山。</note>',
                ('claude', '回應對方'): '[think]\n生きていたら賭け金が消えるわ。\n他活著的話賭注就沒了。\n\n'
                                    '<note file="outline" title="轉折">搭檔死在山屋，死前把路告訴他。</note>\n'
                                    '<note file="characters" title="搭檔">死在山屋。</note>',
                ('gpt', '回應對方'): '[awkward]\nたしかに賭け金は消えるね。\n賭注確實會不見。\n\n<concede/>'}
        FakeRunner.fail = lambda who, system, prompt: said.get((who, task_of(prompt))) if '# 一起寫故事' in system else None
        data = both().json()
        self.assertTrue(data['live'])
        self.assertEqual([(l['speaker'], l['zh']) for l in data['lines']],
                         [('claude', '我覺得搭檔該死在這裡。'), ('gpt', '讓他活著比較有趣。'),
                          ('claude', '他活著的話賭注就沒了。'), ('gpt', '賭注確實會不見。')])
        # What each would write down is where she ended up: the cards of her second round, or her first one when that left none.
        self.assertEqual([(s['speaker'], s['stand'], s['rebut'], s['conceded'], [(n['file'], n['body']) for n in s['notes']]) for s in data['sides']],
                         [('claude', '我覺得搭檔該死在這裡。', '他活著的話賭注就沒了。', False,
                           [('outline', '搭檔死在山屋，死前把路告訴他。'), ('characters', '死在山屋。')]),
                          ('gpt', '讓他活著比較有趣。', '賭注確實會不見。', True, [('outline', '搭檔活著下山。')])])
        # The first round is written blind, each from her own persona and what the other is to her.
        stands = {c[0]: c for c in self.asked('各說各的')}
        self.assertEqual(set(stands), {'claude', 'gpt'})
        for who, other in (('claude', 'gpt'), ('gpt', 'claude')):
            _, system, prompt, _, _ = stands[who]
            sent = json.loads(prompt)
            self.assertIn(f'PERSONA_{who}', system)
            self.assertNotIn(f'PERSONA_{other}', system)
            self.assertIn('你是主人' if who == 'claude' else '你是客人', system)
            self.assertEqual(sent['議題（使用者同時問你們兩個）'], '搭檔該不該死')
            self.assertNotIn('讓他活著' if who == 'claude' else '該死在這裡', prompt)
        # The second round shows each what the other said.
        sent = json.loads(next(c for c in self.asked('回應對方') if c[0] == 'gpt')[2])
        self.assertEqual((sent['你剛才說的'], [v for k, v in sent.items() if k.startswith('對方')]),
                         ('讓他活著比較有趣。', ['我覺得搭檔該死在這裡。']))
        # Nothing is written until he takes a side; the guest's card is taken at the host's desk too.
        self.assertEqual(self.client.get(f'{url}/idea').json()['outline'], '')
        self.client.post(f'{url}/notes/{data["sides"][1]["notes"][0]["id"]}').raise_for_status()
        self.assertIn('搭檔活著下山。', self.client.get(f'{url}/idea').json()['outline'])
        # Left undecided, the question goes to the open ones with where each of them stood.
        self.client.post(f'{url}/notes/{data["open"]["id"]}').raise_for_status()
        kept = self.client.get(f'{url}/bible').json()['files']['open.md']
        self.assertRegex(kept, r'## 搭檔該不該死\n搭檔該不該死\n.+：我覺得搭檔該死在這裡。\n.+：讓他活著比較有趣。')
        # Each keeps the exchange as her own talk, and is told later who said what.
        for who in ('claude', 'gpt'):
            row = self.client.get(f'/c/{who}/api/cowrite/works/{work}/idea').json()['talk'][-1]
            self.assertEqual((row['kind'], row['user'], [l['speaker'] for l in row['lines']]),
                             ('debate', '搭檔該不該死', ['claude', 'gpt', 'claude', 'gpt']))
        self.assertEqual(self.client.get(f'/c/gemini/api/cowrite/works/{work}/idea').json()['talk'], [])
        FakeRunner.fail = lambda who, system, prompt: SPEECH if '# 一起寫故事' in system else None
        self.client.post(f'{url}/idea/say', json={'text': '那就這樣'}).raise_for_status()
        earlier = json.loads(self.asked('故事設計')[-1][2])['聊過的'][-1]
        self.assertEqual(earlier['你'], '我覺得搭檔該死在這裡。他活著的話賭注就沒了。')
        self.assertEqual([v for k, v in earlier.items() if '當時也在場' in k], ['讓他活著比較有趣。賭注確實會不見。'])
        # One who could not take a side leaves nothing kept and nothing to pick from.
        FakeRunner.fail = lambda who, system, prompt: ('壞掉的輸出' if who == 'gpt' else said[('claude', '各說各的')]) if '# 一起寫故事' in system else None
        data = both().json()
        self.assertEqual((data['live'], len(self.client.get(f'{url}/idea').json()['talk'])), (False, 2))

    def test_host_and_guest_each_write_the_same_stretch_unseen_and_he_takes_one(self):
        work = self.client.post(f'{self.api}/works', json={'title': '夢', 'target': ['zh']}).json()['id']
        url = f'{self.api}/works/{work}'
        scene = self.client.post(f'{url}/scenes', json={'title': '醒來的地方'}).json()['scene']
        say = lambda **body: self.client.post(f'{url}/scenes/{scene}/say', json={'both': True, **body})
        rows = lambda: self.client.get(f'{url}/scenes/{scene}').json()['scene']['paragraphs']
        # Nobody else is in the room: there is no second version to read.
        self.assertEqual((say(task='draft').status_code, self.asked('起草')), (400, []))
        # What he and the host say over the scene before the guest sits down, and after.
        chat = lambda text: self.client.post(f'{url}/scenes/{scene}/say', json={'text': text}).raise_for_status()
        FakeRunner.fail = lambda who, system, prompt: '[think]\nそうね。\n好，就這樣定。' if '# 一起寫故事' in system else None
        chat('主角叫阿澄')
        self.client.post('/c/claude/api/together/visit', json={
            'guest': 'gpt', 'story_id': None, 'idle': True, 'restore': True, 'status': 'listening'}).raise_for_status()
        chat('天空改成紫色')
        self.assertEqual(say(task='say', text='嗨').status_code, 400)
        wrote = {('claude', '起草'): '[think]\n空から書いたわ。\n我從天空寫起。\n\n<draft>\n天空是紫色的。\n</draft>',
                 ('gpt', '起草'): '[smile]\n声から書いたよ。\n我從聲音寫起。\n\n<draft>\n有人在叫他的名字。\n\n他睜開眼睛。\n</draft>',
                 ('claude', '改一版'): '[think]\n短くしたわ。\n我改短了。\n\n<revision>\n天是紫的。\n</revision>',
                 ('gpt', '改一版'): '[smile]\n音を足したよ。\n我加了聲音。\n\n<revision>\n紫色的天空嗡嗡作響。\n</revision>'}
        FakeRunner.fail = lambda who, system, prompt: wrote.get((who, task_of(prompt))) if '# 一起寫故事' in system else None
        data = say(task='draft', text='主角醒來').json()
        self.assertEqual((data['live'], data['draft'], data['missing']), (True, True, []))
        self.assertEqual([(v['speaker'], v['texts'], v['said']) for v in data['versions']],
                         [('claude', ['天空是紫色的。'], '我從天空寫起。'), ('gpt', ['有人在叫他的名字。', '他睜開眼睛。'], '我從聲音寫起。')])
        self.assertEqual([l['speaker'] for l in data['lines']], ['claude', 'gpt'])
        # Each writes with her own writing interface, from her own persona, told the other is writing too.
        calls = {c[0]: c for c in self.asked('起草')}
        self.assertEqual(set(calls), {'claude', 'gpt'})
        for who, other in (('claude', 'gpt'), ('gpt', 'claude')):
            _, system, prompt, _, voiced = calls[who]
            sent = json.loads(prompt)
            self.assertIn(f'PERSONA_{who}', system)
            self.assertNotIn(f'PERSONA_{other}', system)
            self.assertIn('你是主人' if who == 'claude' else '你是客人', system)
            self.assertEqual((sent['他要這一段寫什麼'], voiced), ('主角醒來', False))
            self.assertIn('兩人各寫一版', sent['本回合任務'])
        # The guest is given what was said over the scene since she sat down, and only that; the
        # host has it as her own talk.
        heard = [v for k, v in json.loads(calls['gpt'][2]).items() if '聽到的' in k]
        self.assertEqual([[r['使用者'] for r in rows] for rows in heard], [['天空改成紫色']])
        self.assertIn('好，就這樣定。', heard[0][0].values())
        self.assertNotIn('這一場聊過的', json.loads(calls['gpt'][2]))
        host = json.loads(calls['claude'][2])
        self.assertEqual(([r['使用者'] for r in host['這一場聊過的']], [k for k in host if '聽到的' in k]),
                         (['主角叫阿澄', '天空改成紫色'], []))
        self.assertEqual(Settings.modes[-2:], ['story', 'story'])
        # The manuscript waits for him; the guest's version goes in under her own name.
        self.assertEqual(rows(), [])
        edit = lambda **body: self.client.post(f'{url}/scenes/{scene}/edit', json=body)
        self.assertEqual(edit(op='append', texts=['x'], by='nobody').status_code, 400)
        edit(op='append', texts=data['versions'][1]['texts'], by='gpt').raise_for_status()
        self.assertEqual([p['zh'] for p in rows()], ['有人在叫他的名字。', '他睜開眼睛。'])
        self.assertIn('gpt', json.dumps(self.client.get(f'{url}/scenes/{scene}').json()))
        # Another round gives each her own last version, and both keep who said what.
        say(task='draft', previous={'claude': ['天空是紫色的。'], 'gpt': ['有人在叫他的名字。']}).raise_for_status()
        sent = {c[0]: json.loads(c[2]) for c in self.asked('起草')[-2:]}
        self.assertEqual((sent['claude']['上一版'], sent['gpt']['上一版']), (['天空是紫色的。'], ['有人在叫他的名字。']))
        self.assertEqual([v for k, v in sent['gpt']['這一場聊過的'][-1].items() if '當時也在場' in k], ['我從天空寫起。'])
        self.assertEqual(sent['gpt']['這一場聊過的'][-1]['你'], '我從聲音寫起。')
        # The same for a revision of the paragraphs he picked.
        first = rows()[0]['id']
        self.assertEqual(say(task='revise').status_code, 400)
        data = say(task='revise', ids=[first], text='更短').json()
        self.assertEqual((data['draft'], data['ids'], [v['texts'] for v in data['versions']]),
                         (False, [first], [['天是紫的。'], ['紫色的天空嗡嗡作響。']]))
        self.assertEqual({json.loads(c[2])['修改方向'] for c in self.asked('改一版')}, {'更短'})
        edit(op='replace', ids=[first], texts=data['versions'][0]['texts'], by='claude').raise_for_status()
        self.assertEqual(rows()[0]['zh'], '天是紫的。')
        # One of them failing leaves the other's version to read; both failing leaves nothing.
        FakeRunner.fail = lambda who, system, prompt: ('壞掉的輸出' if who == 'gpt' else wrote[('claude', '起草')]) if '# 一起寫故事' in system else None
        data = say(task='draft').json()
        self.assertEqual((data['live'], [v['speaker'] for v in data['versions']], len(data['missing'])), (True, ['claude'], 1))
        FakeRunner.fail = lambda who, system, prompt: '壞掉的輸出' if '# 一起寫故事' in system else None
        self.assertFalse(say(task='draft').json()['live'])

    def test_he_sets_how_she_leads_the_design_and_writes_its_rows_himself(self):
        work = self.client.post(f'{self.api}/works', json={'title': '雪山', 'target': ['zh'], 'length': 'short'}).json()['id']
        url = f'{self.api}/works/{work}'
        say = lambda **body: self.client.post(f'{url}/idea/say', json=body)
        sent = lambda: json.loads(self.asked('故事設計')[-1][2])
        five = ''.join(f'\n<note file="world" title="第{i}件">雪山上的第{i}件事。</note>' for i in range(5))
        # Left to herself she asks as she always has: nothing is said of how to lead, and two cards at most.
        self.replies['故事設計'] = SPEECH + '\n' + five
        self.assertEqual(len(say(text='想到很多').json()['notes']), 2)
        self.assertNotIn('引導方式', sent())
        # Told to take down what he says, she is told so and may bring four cards.
        self.assertEqual(len(say(text='再來一批', lead='listen').json()['notes']), 4)
        self.assertTrue(sent()['引導方式'].startswith('我說她記'))
        # Asked to say what she would do, she brings what her way would write down: three cards.
        self.assertEqual(len(say(text='妳會怎麼做', lead='toss').json()['notes']), 3)
        self.assertTrue(sent()['引導方式'].startswith('她先說她的'))
        # Three blocks at most, however she leads.
        self.replies['故事設計'] = '\n\n'.join([SPEECH] * 3)
        self.assertEqual(len(say(text='再說一次', lead='toss').json()['lines']), 3)
        self.replies['故事設計'] = '\n\n'.join([SPEECH] * 5)
        self.assertFalse(say(text='再說一次', lead='toss').json()['live'])
        self.assertFalse(say(text='再說一次').json()['live'])
        # A subtitle that says more than the line she speaks would leave her voice stopping halfway.
        self.replies['故事設計'] = ('[think]\n最後の扉は開ける方法がないの。\n最後那道門怎麼樣都打不開。那就讓他說「沒有門就不能回去嗎」，'
                                '接著推開她，自己醒過來。這樣他的成長就不是變乖，而是同一股狂勁換了一個方向。')
        got = say(text='第三個呢', lead='toss').json()
        self.assertFalse(got['live'])
        self.assertIn('中文字幕說的比日文多', got['problem'])
        self.assertIn('中文字幕說的比日文多', sent()['上一次的輸出不合格'])
        self.replies['故事設計'] = SPEECH
        self.assertEqual(say(text='喂', lead='loud').status_code, 400)
        # A row he writes himself is in the bible at once, and in what she is given next.
        row = lambda file, title, text, **more: self.client.put(f'{url}/design/row', json={'file': file, 'title': title, 'text': text, **more})
        got = row('core', '概念', '老獵人要在暴風雪停之前下山。').json()
        self.assertEqual(got['core'][0]['body'], '老獵人要在暴風雪停之前下山。')
        row('core', '概念', '老獵人要在天亮之前下山。').raise_for_status()
        files = lambda: self.client.get(f'{url}/bible').json()['files']
        self.assertEqual(files()['core.md'], '## 概念\n老獵人要在天亮之前下山。\n')
        say(text='接著想').raise_for_status()
        self.assertEqual(sent()['故事核心']['概念'], '老獵人要在天亮之前下山。')
        # Emptied, the row is unsettled again; only the fixed rows and characters who are there are his to write here.
        self.assertEqual(row('core', '概念', '  ').json()['core'][0]['body'], '')
        self.assertEqual(files()['core.md'].strip(), '')
        for file, title, text in (('core', '隨便', '不算'), ('core', '主題', '不再是這一頁的列'), ('beats', '鉤子', '節拍不再是一頁'), ('world', '雪山', '不算'),
                                  ('characters', '老獵人', ''), ('characters', '', '沒有名稱'), ('core', '賭注', '一行\n## 另一條')):
            self.assertEqual(row(file, title, text).status_code, 400, (file, title))
        self.client.put(f'{url}/bible/characters.md', json={'text': '## 老獵人\n六十歲。\n'}).raise_for_status()
        got = row('characters', '老獵人', '六十歲。\n謊言：靠自己最安全。').json()
        self.assertEqual([(a['name'], a['have'], a['body']) for a in got['arcs']], [('老獵人', {'謊言': '靠自己最安全。'}, '六十歲。\n謊言：靠自己最安全。')])
        # A character is his to add and to take out here as well: a new name adds one, and emptied it is gone.
        got = row('characters', '搭檔', '死在山屋的那個人。').json()
        self.assertEqual([a['name'] for a in got['arcs']], ['老獵人', '搭檔'])
        self.assertEqual([a['name'] for a in row('characters', '搭檔', '').json()['arcs']], ['老獵人'])
        self.assertEqual(files()['characters.md'], '## 老獵人\n六十歲。\n謊言：靠自己最安全。\n')
        self.assertEqual(row('characters', '沒有這個人', '不算', rename='新名字').status_code, 400)
        # The outline is the one line of time: he adds an entry, marks it as a beat, moves it, and empties it away.
        self.client.put(url, json={'length': 'short'}).raise_for_status()
        row('outline', '結尾', '他一個人走進村子。').raise_for_status()
        row('outline', '開頭', '暴風雪困住了山屋。').raise_for_status()
        self.assertEqual([r['title'] for r in row('outline', '開頭', '', move=-1).json()['line'] if r['kind'] == 'entry'], ['開頭', '結尾'])
        self.assertEqual(files()['outline.md'], '## 開頭\n暴風雪困住了山屋。\n\n## 結尾\n他一個人走進村子。\n')
        row('outline', '結尾', '他一個人走進村子。', beat='高潮與餘韻').raise_for_status()
        # A new entry that carries a beat goes ahead of the first entry marked as a later one.
        got = row('outline', '腳印', '腳印是他自己的。', beat='中點逆轉').json()
        self.assertEqual(files()['outline.md'], '## 開頭\n暴風雪困住了山屋。\n\n## 腳印\n節拍：中點逆轉\n腳印是他自己的。\n\n## 結尾\n節拍：高潮與餘韻\n他一個人走進村子。\n')
        self.assertEqual([(r['kind'], r['title'], r['beat'], r['body']) for r in got['line']],
                         [('entry', '開頭', '', '暴風雪困住了山屋。'), ('slot', '鉤子與觸發', '鉤子與觸發', ''), ('slot', '第一轉折', '第一轉折', ''),
                          ('entry', '腳印', '中點逆轉', '腳印是他自己的。'), ('slot', '低谷', '低谷', ''), ('entry', '結尾', '高潮與餘韻', '他一個人走進村子。')])
        self.assertEqual([(b['title'], b['entry']) for b in got['beats'] if b['entry']], [('中點逆轉', '腳印'), ('高潮與餘韻', '結尾')])
        self.assertEqual([r['beat'] for r in row('outline', '腳印', '腳印是他自己的。', beat='').json()['line'] if r['title'] == '腳印'], [''])
        self.assertNotIn('腳印', [r['title'] for r in row('outline', '腳印', '').json()['line']])
        for title, text, more in (('開頭', '不算', {'beat': '中點'}), ('', '沒有名稱', {}), ('沒有這一條', '', {'move': 1}), ('開頭', '不算', {'move': 2})):
            self.assertEqual(row('outline', title, text, **more).status_code, 400, (title, more))
        # An entry takes a new name where it stands, with its beat; a new one goes ahead of the entry he points at.
        row('outline', '結尾', '他一個人走進村子，沒有回頭。', beat='高潮與餘韻', rename='下山').raise_for_status()
        self.assertEqual(files()['outline.md'], '## 開頭\n暴風雪困住了山屋。\n\n## 下山\n節拍：高潮與餘韻\n他一個人走進村子，沒有回頭。\n')
        got = row('outline', '斷糧', '第三天，罐頭吃完了。', before='下山').json()
        self.assertEqual([r['title'] for r in got['line'] if r['kind'] == 'entry'], ['開頭', '斷糧', '下山'])
        # Where he says it goes comes before where its beat would put it.
        got = row('outline', '雪崩', '退路沒了。', beat='低谷', before='開頭').json()
        self.assertEqual([r['title'] for r in got['line'] if r['kind'] == 'entry'], ['雪崩', '開頭', '斷糧', '下山'])
        for title, text, more in (('斷糧', '不算', {'rename': '下山'}), ('沒有這一條', '不算', {'rename': '新名稱'}), ('斷糧', '不算', {'rename': '兩行\n名稱'}),
                                  ('新的', '不算', {'before': '沒有這一條'}), ('新的', '不算', {'after': '沒有這一條'})):
            self.assertEqual(row('outline', title, text, **more).status_code, 400, (title, more))
        self.assertEqual(row('core', '概念', '不算', rename='賭注').status_code, 400)
        # Or right behind the one he points at: behind the last it ends the outline, whatever beat it carries.
        got = row('outline', '餘震', '雪還在滑。', after='雪崩').json()
        self.assertEqual([r['title'] for r in got['line'] if r['kind'] == 'entry'], ['雪崩', '餘震', '開頭', '斷糧', '下山'])
        got = row('outline', '春天', '雪融了。', beat='鉤子與觸發', after='下山').json()
        self.assertEqual([r['title'] for r in got['line'] if r['kind'] == 'entry'], ['雪崩', '餘震', '開頭', '斷糧', '下山', '春天'])
        for title in ('餘震', '春天'):
            row('outline', title, '').raise_for_status()
        # A character takes a new name on the design page too: the entry stays, under the name he gave it.
        got = row('characters', '老獵人', '六十歲。\n謊言：靠自己最安全。', rename='阿勇').json()
        self.assertEqual([a['name'] for a in got['arcs']], ['阿勇'])
        self.assertEqual(files()['characters.md'], '## 阿勇\n六十歲。\n謊言：靠自己最安全。\n')
        self.assertEqual(row('characters', '阿勇', '六十歲。', before='阿勇').status_code, 400)
        self.assertEqual([r['title'] for r in self.client.get(f'{url}/idea').json()['design']['line'] if r['kind'] == 'entry'], ['雪崩', '開頭', '斷糧', '下山'])

    def test_the_story_is_designed_on_its_heart_its_characters_and_an_outline_that_carries_the_beats(self):
        self.assertEqual(self.client.post(f'{self.api}/works', json={'title': '雪', 'target': ['zh'], 'length': 'epic'}).status_code, 400)
        work = self.client.post(f'{self.api}/works', json={'title': '雪山', 'target': ['zh']}).json()['id']
        url = f'{self.api}/works/{work}'
        design = lambda: self.client.get(f'{url}/idea').json()['design']
        # No length chosen yet: the heart of the story is there to fill, and there are no beats to mark.
        first = design()
        self.assertEqual(([c['title'] for c in first['core']], first['length'], first['beats'], first['line']), (['概念', '賭注'], '', [], []))
        self.replies['故事設計'] = SPEECH
        self.client.post(f'{url}/idea/say', json={'text': '想寫雪山'}).raise_for_status()
        sent = json.loads(self.asked('故事設計')[-1][2])
        self.assertTrue(sent['故事核心']['賭注'].startswith('（還沒定）'))
        self.assertIn('還沒選篇幅', sent['篇幅與節拍'])
        # A length gives it its beats, each with where it falls in the counts he writes to.
        self.assertEqual(self.client.put(url, json={'length': 'novella'}).status_code, 400)
        self.client.put(url, json={'length': 'short'}).raise_for_status()
        self.assertEqual([b['title'] for b in design()['beats']], ['鉤子與觸發', '第一轉折', '中點逆轉', '低谷', '高潮與餘韻'])
        self.client.put(url, json={'length': 'long'}).raise_for_status()
        beats = {b['title']: b for b in design()['beats']}
        self.assertEqual((len(beats), beats['鉤子']['where'], beats['第一情節點']['where'], beats['收尾']['where']),
                         (10, '開頭', '約第 9 話（日文 25,000 字、中文約 16,200 字前後）', '約第 34 話（日文 100,000 字、中文約 65,000 字前後）'))
        # What he settles she proposes under the fixed names of the story's heart; a beat is a
        # line in an entry of the outline, and the beat sheet is no longer a page to write on.
        files = lambda: self.client.get(f'{url}/bible').json()['files']
        self.client.put(f'{url}/bible/outline.md', json={'text': '## 結尾\n節拍：收尾\n他帶著搭檔的獵槍下山。\n'}).raise_for_status()
        self.client.put(f'{url}/bible/core.md', json={'text': '## 主題\n真相：人不能獨自下山。\n'}).raise_for_status()
        self.client.put(f'{url}/bible/beats.md', json={'text': '## 鉤子\n情節：雪地上只有一行腳印。\n弧線：他不信任任何人。\n'}).raise_for_status()
        self.replies['故事設計'] = (SPEECH + '\n\n<note file="core" title="賭注">天亮前沒下山，兩個人都會凍死。</note>'
                                + '\n<note file="core" title="主題">不再收。</note>\n<note file="beats" title="中點">不再收。</note>'
                                + '\n<note file="outline" title="腳印">節拍：中點\n發現腳印是同伴的。</note>')
        notes = self.client.post(f'{url}/idea/say', json={'text': '賭注就是這個'}).json()['notes']
        self.assertEqual([(n['file'], n['title']) for n in notes], [('core', '賭注'), ('outline', '腳印')])
        for note in notes:
            self.client.post(f'{url}/notes/{note["id"]}').raise_for_status()
        # Taken, the entry goes where its beat falls: ahead of the ending, not after it.
        self.assertEqual(files()['outline.md'], '## 腳印\n節拍：中點\n發現腳印是同伴的。\n\n## 結尾\n節拍：收尾\n他帶著搭檔的獵槍下山。\n')
        self.client.put(f'{url}/bible/characters.md', json={'text': '## 老獵人\n六十歲。\n謊言：靠自己最安全。\n- 想要：一個人把獵物帶下山\n需要：不算一欄。\n\n## 路人\n賣茶的。\n'}).raise_for_status()
        got = design()
        self.assertEqual(([c['body'] for c in got['core']], got['kept']), (['', '天亮前沒下山，兩個人都會凍死。'], {'主題': '真相：人不能獨自下山。'}))
        self.assertEqual([(a['name'], a['have']) for a in got['arcs']], [('老獵人', {'想要': '一個人把獵物帶下山', '謊言': '靠自己最安全。'}), ('路人', {})])
        self.assertEqual(([r['title'] for r in got['line'] if r['kind'] == 'entry'], len(got['line']), got['line'][0].get('old')),
                         (['腳印', '結尾'], 10, '情節：雪地上只有一行腳印。\n弧線：他不信任任何人。'))
        self.assertEqual([r['title'] for r in got['line']].index('腳印'), 4)
        # She holds the story's heart and the outline whole, so a change of mind is a rewrite of the entry.
        self.replies['故事設計'] = SPEECH + '\n\n<fix file="outline" title="腳印">節拍：中點\n發現腳印是自己的。</fix>'
        fix = self.client.post(f'{url}/idea/say', json={'text': '腳印改成他自己的'}).json()['notes'][0]
        sent = json.loads(self.asked('故事設計')[-1][2])
        self.assertEqual((sent['故事核心']['主題'], sent['主要角色的想要、謊言、真相']),
                         ('真相：人不能獨自下山。', {'老獵人': {'想要': '一個人把獵物帶下山', '謊言': '靠自己最安全。'}}))
        beats = {b['節拍']: b for b in sent['篇幅與節拍']['節拍']}
        self.assertEqual((beats['中點']['大綱裡是'], beats['鉤子']['大綱裡是'], beats['鉤子']['以前的節拍表記的'], '以前的節拍表記的' in beats['高潮']),
                         ('「腳印」這一條', '（還沒有哪一條標成這一拍）', '情節：雪地上只有一行腳印。\n弧線：他不信任任何人。', False))
        self.client.post(f'{url}/notes/{fix["id"]}').raise_for_status()
        self.assertIn('## 腳印\n節拍：中點\n發現腳印是自己的。', files()['outline.md'])
        # A scene's talk and a draft are given what is settled, and nothing of what is not.
        scene = self.client.post(f'{url}/scenes', json={'title': '山屋'}).json()['scene']
        self.replies['起草'] = SPEECH + '\n\n<draft>\n雪下了一整夜。\n</draft>'
        self.client.post(f'{url}/scenes/{scene}/say', json={'task': 'draft'}).raise_for_status()
        sent = json.loads(self.asked('起草')[-1][2])
        self.assertEqual((list(sent['故事核心']), len(sent['節拍']['節拍'])), (['賭注', '主題'], 3))
        self.assertEqual(sent['節拍']['節拍'][1], '中點（50%，約第 17 話（日文 50,000 字、中文約 32,500 字前後））：大綱的「腳印」。發現腳印是自己的。')
        self.assertNotIn('這一場的節拍', sent['這一場'])
        # He marks what a scene is for: its beat, and the hook its last lines leave the reader on.
        edit = lambda ident, body: self.client.post(f'{url}/scenes/{ident}/edit', json=body)
        self.assertEqual(edit(scene, {'op': 'plan', 'beat': '隨便一拍'}).status_code, 400)
        self.assertEqual(edit(scene, {'op': 'plan', 'hook': '字' * 201}).status_code, 400)
        made = edit(scene, {'op': 'plan', 'beat': '鉤子', 'hook': '  門外有人敲了三下。 '}).json()['scene']
        self.assertEqual((made['beat'], made['hook']), ('鉤子', '門外有人敲了三下。'))
        self.assertEqual(edit(scene, {'op': 'plan', 'beat': ''}).json()['scene']['hook'], '門外有人敲了三下。')
        edit(scene, {'op': 'plan', 'beat': '鉤子'}).raise_for_status()
        self.client.post(f'{url}/scenes/{scene}/say', json={'task': 'draft'}).raise_for_status()
        here = json.loads(self.asked('起草')[-1][2])['這一場']
        self.assertTrue(here['這一場的節拍'].startswith('鉤子（全書約 0% 處）'))
        self.assertEqual([v for k, v in here.items() if k.startswith('這一話的引子')], ['門外有人敲了三下。'])
        # The beats are measured where their scenes begin: untranslated text by the usual ratio.
        edit(scene, {'op': 'insert', 'id': '', 'text': '雪' * 6500}).raise_for_status()
        late = self.client.post(f'{url}/scenes', json={'title': '下山'}).json()['scene']
        edit(late, {'op': 'insert', 'id': '', 'text': '風' * 650}).raise_for_status()
        edit(late, {'op': 'plan', 'beat': '觸發事件'}).raise_for_status()
        got = self.client.get(f'{url}/design').json()
        beats = {b['title']: b for b in got['beats']}
        self.assertEqual(got['meter'], {'ja': 11000, 'zh': 7150, 'ratio': 1.54, 'measured': False, 'goal': 100000, 'over': False})
        self.assertEqual([(beats[n]['scene_title'], beats[n]['actual'], beats[n]['actual_ja'], beats[n]['drift']) for n in ('鉤子', '觸發事件')],
                         [('山屋', 0, 0, ''), ('下山', 10, 10000, '')])
        self.assertNotIn('actual', beats['中點'])
        # A beat far from its place is said to be so, to him and to her; a short story has a limit.
        edit(late, {'op': 'plan', 'beat': '中點'}).raise_for_status()
        self.assertEqual(self.client.get(f'{url}/design').json()['beats'][4]['drift'], 'early')
        self.replies['故事設計'] = SPEECH
        self.client.post(f'{url}/idea/say', json={'text': '進度如何'}).raise_for_status()
        sent = json.loads(self.asked('故事設計')[-1][2])['篇幅與節拍']
        self.assertIn('日文約 11,000 字', sent['目前寫了'])
        self.assertEqual(next(b for b in sent['節拍'] if b['節拍'] == '中點')['稿子裡現在落在'],
                         '10%（「下山」這一場開頭，日文約 10,000 字處），比預定的早')
        # A short story runs to about 20,000: it has outgrown the form only well past that.
        self.client.put(url, json={'length': 'short'}).raise_for_status()
        meter = self.client.get(f'{url}/design').json()['meter']
        self.assertEqual((meter['goal'], meter['over']), (20000, False))
        edit(late, {'op': 'insert', 'id': '', 'text': '風' * 9750}).raise_for_status()
        meter = self.client.get(f'{url}/design').json()['meter']
        self.assertEqual((meter['ja'], meter['over']), (26000, True))

    def test_she_goes_through_the_design_and_what_does_not_fit_becomes_open_questions(self):
        work = self.client.post(f'{self.api}/works', json={'title': '雪山', 'target': ['zh'], 'length': 'long'}).json()['id']
        url = f'{self.api}/works/{work}'
        check = lambda: self.client.post(f'{url}/idea/say', json={'task': 'check'})
        # With nothing designed yet there is nothing to go through, and she is not asked.
        self.assertEqual((check().status_code, self.asked('檢查結構')), (400, []))
        self.client.put(f'{url}/bible/core.md', json={'text': '## 主題\n謊言：靠自己最安全。真相：人不能獨自下山。\n'}).raise_for_status()
        self.client.put(f'{url}/bible/characters.md', json={'text': '## 老獵人\n謊言：別人都會拖累他。\n'}).raise_for_status()
        self.client.put(f'{url}/bible/open.md', json={'text': '## 搭檔的名字\n還沒取。\n'}).raise_for_status()
        scene = self.client.post(f'{url}/scenes', json={'title': '山屋'}).json()['scene']
        self.client.post(f'{url}/scenes/{scene}/edit', json={'op': 'plan', 'beat': '中點'}).raise_for_status()
        # Only open questions are taken from her: the design is his, and one already asked is not asked again.
        self.replies['檢查結構'] = (SPEECH + '\n\n<note file="open" title="兩個謊言不是同一個">主題寫靠自己最安全，弧線寫別人會拖累他。</note>'
                                + '\n<note file="open" title="搭檔的名字">還沒取。</note>\n<note file="core" title="主題">她自己改的。</note>'
                                + '\n<fix file="core" title="主題">她自己改的。</fix>')
        data = check().json()
        self.assertEqual((data['live'], [(n['file'], n['title']) for n in data['notes']]), (True, [('open', '兩個謊言不是同一個')]))
        speaker, system, prompt, env, voiced = self.asked('檢查結構')[-1]
        sent = json.loads(prompt)
        self.assertEqual((speaker, voiced, sent['故事核心']['主題'], sent['主要角色的想要、謊言、真相'], sent['場景清單'], sent['待確認已經有的條目（不要再提一次）']),
                         ('claude', False, '謊言：靠自己最安全。真相：人不能獨自下山。', {'老獵人': {'謊言': '別人都會拖累他。'}}, ['山屋〔標成：中點〕'], ['搭檔的名字']))
        self.assertIn('別人都會拖累他', sent['設定集目前記下的']['角色'])
        files = lambda: self.client.get(f'{url}/bible').json()['files']
        self.assertNotIn('兩個謊言', files()['open.md'])
        self.client.post(f'{url}/notes/{data["notes"][0]["id"]}').raise_for_status()
        self.assertIn('## 兩個謊言不是同一個\n主題寫靠自己最安全', files()['open.md'])
        self.assertNotIn('她自己改的', files()['core.md'])
        self.assertEqual(self.client.get(f'{url}/idea').json()['talk'][-1]['kind'], 'check')

    def test_she_proposes_rewriting_an_entry_she_was_given_and_he_applies_it(self):
        work = self.client.post(f'{self.api}/works', json={'title': '夢', 'target': ['zh']}).json()['id']
        url = f'{self.api}/works/{work}'
        self.client.put(f'{url}/bible/world.md', json={'text': '## 時間的流動\n主角回不去。\n夢裡沒有白天。\n'}).raise_for_status()
        world = lambda: self.client.get(f'{url}/bible').json()['files']['world.md']
        fix = lambda title, body: SPEECH + f'\n\n<fix file="world" title="{title}">{body}</fix>'
        say = lambda: self.client.post(f'{url}/idea/say', json={'text': '改成每天早上會醒來'}).json()
        # The whole entry as it would read; the bible is untouched until he applies it.
        self.replies['故事設計'] = fix('時間的流動', '每天早上會醒來。\n夢裡沒有白天。')
        note = say()['notes'][0]
        self.assertEqual((note['file'], note['title'], note['before']), ('world', '時間的流動', '主角回不去。\n夢裡沒有白天。'))
        self.assertIn('主角回不去', world())
        self.client.post(f'{url}/notes/{note["id"]}').raise_for_status()
        self.assertEqual(world().count('## 時間的流動'), 1)
        self.assertIn('## 時間的流動\n每天早上會醒來。\n夢裡沒有白天。', world())
        self.assertNotIn('主角回不去', world())
        # An entry he changed after she proposed is left as he wrote it.
        note = (self.replies.__setitem__('故事設計', fix('時間的流動', '醒來是隔天。')), say())[1]['notes'][0]
        self.client.put(f'{url}/bible/world.md', json={'text': '## 時間的流動\n我自己改的。\n'}).raise_for_status()
        self.assertEqual(self.client.post(f'{url}/notes/{note["id"]}').status_code, 400)
        self.assertIn('我自己改的', world())
        # One that is not there cannot be rewritten: she is asked to write the reply again.
        self.replies['故事設計'] = fix('沒有這一條', '什麼都好。')
        calls = len(self.asked('故事設計'))
        self.assertFalse(say()['live'])
        self.assertEqual(len(self.asked('故事設計')) - calls, 2)
        self.assertIn('只能改已經有的條目', json.loads(self.asked('故事設計')[-1][2])['上一次的輸出不合格'])
        # In a scene, a short bible is hers whole: the outline the scene never names as well.
        self.client.put(f'{self.api}/works/{self.work}/bible/outline.md', json={'text': '## 開頭\n和朋友鬧翻。\n被開除。\n'}).raise_for_status()
        # An entry can be called by another name: alone, with what it says left as it is and
        # no need of its text in hand, or along with a rewrite.
        self.client.put(f'{url}/bible/world.md', json={'text': '## 合宿所的那個東西\n沒有臉。\n\n## 舊山屋\n在山腰。\n'}).raise_for_status()
        self.replies['故事設計'] = SPEECH + '\n\n<fix file="world" title="合宿所的那個東西" rename="舊山屋的那個東西"></fix>'
        note = say()['notes'][0]
        self.assertEqual((note['title'], note['rename'], note['body'], note['before']), ('合宿所的那個東西', '舊山屋的那個東西', '沒有臉。', '沒有臉。'))
        self.client.post(f'{url}/notes/{note["id"]}').raise_for_status()
        self.assertEqual(world(), '## 舊山屋的那個東西\n沒有臉。\n\n## 舊山屋\n在山腰。\n')
        self.replies['故事設計'] = SPEECH + '\n\n<fix file="world" title="舊山屋的那個東西" rename="山屋的東西">沒有臉，也沒有影子。</fix>'
        note = say()['notes'][0]
        self.client.post(f'{url}/notes/{note["id"]}').raise_for_status()
        self.assertIn('## 山屋的東西\n沒有臉，也沒有影子。', world())
        # An entry can be put somewhere else on its page, a new one put in the middle, and one taken out.
        text = lambda: self.client.get(f'{url}/bible').json()['files']['outline.md']
        names = lambda: [line[3:] for line in text().splitlines() if line.startswith('## ')]
        take = lambda note: self.client.post(f'{url}/notes/{note["id"]}')
        self.client.put(f'{url}/bible/outline.md', json={'text': '## 甲\n一。\n\n## 乙\n二。\n\n## 丙\n三。\n'}).raise_for_status()
        self.replies['故事設計'] = SPEECH + ('\n\n<note file="outline" title="丁" after="甲">四。</note>'
                                         '\n<fix file="outline" title="丙" before="甲"></fix>')
        moved, added = self.client.post(f'{url}/idea/say', json={'text': '排一下'}).json()['notes']
        self.assertEqual((moved['move'], moved['body'], added['move']), ({'before': '甲'}, '三。', {'after': '甲'}))
        take(added).raise_for_status()
        self.assertEqual(names(), ['甲', '丁', '乙', '丙'])
        take(moved).raise_for_status()
        self.assertEqual((names(), text().count('三。')), (['丙', '甲', '丁', '乙'], 1))
        # Standing there already, there is nothing to propose.
        self.replies['故事設計'] = SPEECH + '\n\n<fix file="outline" title="丙" before="甲"></fix>'
        self.assertEqual(say()['notes'], [])
        self.replies['故事設計'] = SPEECH + '\n\n<fix remove="yes" title="丁" file="outline"></fix>'
        gone = say()['notes'][0]
        self.assertEqual((gone['drop'], gone['before']), (True, '四。'))
        take(gone).raise_for_status()
        self.assertEqual(names(), ['丙', '甲', '乙'])
        # One he changed since she proposed is not taken out.
        gone = (self.replies.__setitem__('故事設計', SPEECH + '\n\n<fix file="outline" title="乙" remove="yes"></fix>'), say())[1]['notes'][0]
        self.client.put(f'{url}/bible/outline.md', json={'text': '## 丙\n三。\n\n## 乙\n我改過。\n'}).raise_for_status()
        self.assertEqual(take(gone).status_code, 400)
        self.assertEqual(names(), ['丙', '乙'])
        for tag in ('<fix file="outline" title="乙" before="沒有"></fix>', '<fix file="outline" title="乙" before="乙"></fix>',
                    '<fix file="outline" title="乙" before="丙" after="丙"></fix>', '<fix file="outline" title="乙" remove="yes">留著。</fix>',
                    '<fix file="core" title="概念" remove="yes"></fix>'):
            self.replies['故事設計'] = SPEECH + '\n\n' + tag
            self.assertFalse(say()['live'], tag)
        # Not to a name another entry has, not an entry that is not there, not the story's heart.
        for tag in ('<fix file="world" title="山屋的東西" rename="舊山屋"></fix>',
                    '<fix file="world" title="沒有這一條" rename="新的"></fix>',
                    '<fix file="core" title="概念" rename="點子"></fix>',
                    '<fix file="world" title="山屋的東西" rename="山屋的東西"></fix>'):
            self.replies['故事設計'] = SPEECH + '\n\n' + tag
            self.assertFalse(say()['live'], tag)
        self.replies['聊'] = SPEECH + '\n\n<fix file="outline" title="開頭">被開除。</fix>'
        note = self.say({'text': '朋友吵架那段刪掉'}).json()['notes'][0]
        self.assertEqual((note['file'], note['before'], note['body']), ('outline', '和朋友鬧翻。\n被開除。', '被開除。'))
        # With one too long to be given whole, only the entries the scene brought along are.
        self.client.put(f'{self.api}/works/{self.work}/bible/characters.md',
                        json={'text': '## 水鏡\n隊長。\n\n## 白明\n怕冷。' + '很長的設定。' * 1600 + '\n'}).raise_for_status()
        self.replies['聊'] = SPEECH + '\n\n<fix file="characters" title="水鏡">副隊長。</fix>'
        note = self.say({'text': '他其實是副隊長'}).json()['notes'][0]
        self.assertEqual((note['title'], note['before'], note['body']), ('水鏡', '隊長。', '副隊長。'))
        self.replies['聊'] = SPEECH + '\n\n<fix file="characters" title="白明">怕熱。</fix>'
        self.assertFalse(self.say({'text': '還有一個人'}).json()['live'])
        self.assertIn('不在你手上', json.loads(self.asked('聊')[-1][2])['上一次的輸出不合格'])

    def test_a_scene_he_wrote_is_gone_through_against_the_bible(self):
        url = f'{self.api}/works/{self.work}'
        self.client.put(f'{url}/bible/characters.md', json={'text': '## 水鏡\n隊長。\n走在最後面。\n'}).raise_for_status()
        self.replies['對照設定集'] = (SPEECH + '\n\n<fix file="characters" title="水鏡">隊長。\n走在最前面。</fix>'
                                 '<note file="characters" title="水鏡">隊長。</note>'
                                 '<note file="world" title="霧">四人在霧中前進。</note>'
                                 '<note file="open" title="人數">正文寫四人，設定集沒有寫隊伍幾個人。</note>')
        data = self.say({'task': 'sync'}).json()
        speaker, system, prompt, env, voiced = self.asked('對照設定集')[-1]
        sent = json.loads(prompt)
        # She writes with the interface she writes books with, from the scene and all that is written down.
        self.assertEqual((Settings.modes[-1], voiced), ('story', False))
        self.assertIn('水鏡走在最前面', sent['這一場的正文'])
        self.assertIn('走在最後面', sent['設定集目前記下的']['角色'])
        # A rewrite, what is new, and what is unsure; a note on the entry she rewrites is left out.
        self.assertEqual([(n['file'], n['title'], 'before' in n) for n in data['notes']],
                         [('characters', '水鏡', True), ('world', '霧', False), ('open', '人數', False)])
        bible = lambda: self.client.get(f'{url}/bible').json()['files']
        self.assertIn('走在最後面', bible()['characters.md'])
        for note in data['notes']:
            self.client.post(f'{url}/notes/{note["id"]}').raise_for_status()
        files = bible()
        self.assertIn('## 水鏡\n隊長。\n走在最前面。', files['characters.md'])
        self.assertIn('## 霧\n四人在霧中前進。', files['world.md'])
        self.assertIn('## 人數', files['open.md'])
        self.assertEqual(self.scene(self.scenes[0])['talk'][-1]['user'], '（對照設定集）')
        # What an entry already says is not proposed again.
        self.replies['對照設定集'] = SPEECH + '\n\n<note file="world" title="霧">四人在霧中前進。</note>'
        self.assertEqual(self.say({'task': 'sync'}).json()['notes'], [])

    def test_she_drafts_a_stretch_of_a_scene_and_it_is_his_once_he_takes_it(self):
        work = self.client.post(f'{self.api}/works', json={'title': '夢', 'target': ['zh']}).json()['id']
        url = f'{self.api}/works/{work}'
        self.client.put(f'{url}/bible/outline.md', json={'text': '## 開頭\n主角睡著後進入幻夢境。\n'}).raise_for_status()
        scene = self.client.post(f'{url}/scenes', json={'title': '醒來的地方'}).json()['scene']
        draft = lambda body: self.client.post(f'{url}/scenes/{scene}/say', json={'task': 'draft', **body}).json()
        paragraphs = lambda: [p['zh'] for p in self.client.get(f'{url}/scenes/{scene}').json()['scene']['paragraphs']]
        self.replies['起草'] = SPEECH + '\n\n<draft>\n天空是紫色的。\n\n「你終於來了。」\n</draft>'
        data = draft({'text': '主角醒來'})
        speaker, system, prompt, env, voiced = self.asked('起草')[-1]
        sent = json.loads(prompt)
        # Written with the interface she writes books with, from the outline and what he asked for.
        self.assertEqual((Settings.modes[-1], voiced), ('story', False))
        self.assertIn('主角睡著後進入幻夢境', sent['設定集目前記下的']['大綱'])
        self.assertEqual((sent['他要這一段寫什麼'], sent['這一場已經寫的（草稿接在這後面）']), ('主角醒來', '（這一場還是空的，從頭寫起）'))
        self.assertNotIn('這一場聊過的', sent)
        # A line is a paragraph; the manuscript is untouched until he takes the draft.
        self.assertEqual((data['draft'], data['texts']), (True, ['天空是紫色的。', '「你終於來了。」']))
        self.assertEqual(paragraphs(), [])
        self.client.post(f'{url}/scenes/{scene}/edit', json={'op': 'append', 'texts': data['texts'], 'hers': True}).raise_for_status()
        self.assertEqual(paragraphs(), data['texts'])
        # The next one goes on from what is there, and another version is given the last one.
        self.replies['起草'] = SPEECH + '\n\n<draft>\n少年沒有笑。\n</draft>'
        again = draft({'previous': ['舊的草稿。']})
        sent = json.loads(self.asked('起草')[-1][2])
        self.assertTrue(sent['這一場已經寫的（草稿接在這後面）'].endswith('「你終於來了。」'))
        self.assertEqual((sent['上一版'], sent['他要這一段寫什麼'][:7]), (['舊的草稿。'], '（他沒有指定：'))
        # What was said in this scene comes along: what they settled a minute ago is in neither
        # the bible nor her notes yet.
        self.assertEqual([r['使用者'] for r in sent['這一場聊過的']], ['主角醒來'])
        self.client.post(f'{url}/scenes/{scene}/edit', json={'op': 'append', 'texts': again['texts']}).raise_for_status()
        self.assertEqual(paragraphs()[-1], '少年沒有笑。')
        # A scene after it is given how this one ends; a draft that is not prose is sent back.
        second = self.client.post(f'{url}/scenes', json={'title': '貓之城'}).json()['scene']
        self.replies['起草'] = SPEECH + '\n\n<draft>\n# 第二場\n- 條列\n</draft>'
        calls = len(self.asked('起草'))
        self.assertFalse(self.client.post(f'{url}/scenes/{second}/say', json={'task': 'draft'}).json()['live'])
        self.assertEqual(len(self.asked('起草')) - calls, 2)
        self.assertIn('少年沒有笑', json.loads(self.asked('起草')[-1][2])['前一場的結尾'])

    def test_a_scenario_is_written_to_its_own_rules_and_goes_to_the_table(self):
        made = self.client.post(f'{self.api}/works', json={'title': '霧之館', 'kind': 'scenario'}).json()
        url = f'{self.api}/works/{made["id"]}'
        work = self.client.get(url).json()
        self.assertEqual((work['kind'], work.get('players'), len(work['scenes'])), ('scenario', None, 7))
        # Its heart is the truth and the danger, and a person in it is what she knows and hides.
        design = self.client.get(f'{url}/design').json()
        self.assertEqual(([r['title'] for r in design['core']], design['arc_fields']), (['真相', '危險'], ['知道', '隱瞞', '態度']))
        self.client.put(f'{url}/design/row', json={'file': 'core', 'title': '真相', 'text': '管理員是犯人。'}).raise_for_status()
        self.assertEqual(self.client.put(f'{url}/design/row', json={'file': 'core', 'title': '概念', 'text': '不行'}).status_code, 400)
        self.client.put(f'{url}/design/row', json={'file': 'characters', 'title': '管理員', 'text': '知道：火是誰放的\n隱瞞：鑰匙在他身上'}).raise_for_status()
        self.assertEqual(self.client.get(f'{url}/design').json()['arcs'][0]['have'], {'知道': '火是誰放的', '隱瞞': '鑰匙在他身上'})
        # Too short to play: nothing goes to the shelf.
        table = lambda: self.client.post(f'{url}/table')
        self.assertIn('還沒決定', table().json()['detail'])
        self.assertEqual(self.client.put(url, json={'players': {'min': 3, 'max': 2}}).status_code, 400)
        self.assertEqual(self.client.put(url, json={'players': {'min': 1, 'max': 4}}).json()['players'], {'min': 1, 'max': 4})
        self.client.put(url, json={'players': {'min': 2, 'max': 2}}).raise_for_status()
        self.assertIn('太短', table().json()['detail'])
        self.assertIn('還沒決定', players_note(None))
        self.assertIn('1～4 位', players_note({'min': 1, 'max': 4}))
        # A draft of a part is notes for the keeper: its lines may be a list, never a heading.
        scene = work['scenes'][3]['id']
        body = ['- 樣子：' + '霧很濃。' * 60, '- 危險：聆聽失敗，SAN 0/1d3。' + '走廊很長。' * 60]
        self.replies['起草'] = SPEECH + '\n\n<draft>\n' + '\n'.join(body) + '\n</draft>'
        data = self.client.post(f'{url}/scenes/{scene}/say', json={'task': 'draft'}).json()
        self.assertEqual(data['texts'], body)
        sent = json.loads(self.asked('起草')[-1][2])
        note = sent['這部作品是跑團劇本']
        self.assertEqual(note['探索者'], '2 位')
        self.assertIn('作品是跑團劇本時', note['規則'])
        self.assertIn('兩位探索者的版本', note['劇本的寫法（主持人自己寫劇本時的規格）'])
        self.assertEqual(sent['劇本的核心'], {'真相': '管理員是犯人。'})
        self.assertNotIn('節拍', sent)
        self.replies['起草'] = SPEECH + '\n\n<draft>\n# 場景\n霧很濃。\n</draft>'
        self.assertFalse(self.client.post(f'{url}/scenes/{scene}/say', json={'task': 'draft'}).json()['live'])
        self.client.post(f'{url}/scenes/{scene}/edit', json={'op': 'append', 'texts': body, 'hers': True}).raise_for_status()
        # A revision keeps a line a paragraph.
        ids = [p['id'] for p in self.client.get(f'{url}/scenes/{scene}').json()['scene']['paragraphs']]
        self.replies['改一版'] = SPEECH + '\n\n<revision>\n- 樣子：霧。\n- 危險：無。\n</revision>'
        self.assertEqual(self.client.post(f'{url}/scenes/{scene}/say', json={'task': 'revise', 'ids': ids[:1]}).json()['texts'],
                         ['- 樣子：霧。', '- 危險：無。'])
        # Checked as a scenario, with all of it in hand.
        # What she finds says which part it sits in, for him to be taken there: a part that is not there says nothing.
        self.replies['檢查劇本'] = SPEECH + ('\n\n<note file="open" title="線索只有一處" part="場景">鑰匙只在管理員身上拿得到。</note>'
                                         '\n<note file="open" title="結局太硬" part="沒有這一節">只有一種結局。</note>')
        checked = self.client.post(f'{url}/idea/say', json={'task': 'check'}).json()
        self.assertEqual([(n['title'], n.get('part'), n.get('scene')) for n in checked['notes']],
                         [('線索只有一處', '場景', scene), ('結局太硬', None, None)])
        # Kept as an open question, it still says which part it sits in.
        self.client.post(f'{url}/notes/{checked["notes"][0]["id"]}').raise_for_status()
        kept = self.client.get(f'{url}/open').json()['items']
        self.assertEqual([(i['title'], i['body']) for i in kept], [('線索只有一處', '鑰匙只在管理員身上拿得到。\n改的地方：場景')])
        # The next check is told what was brought up and is no longer waiting, and may find nothing.
        self.replies['檢查劇本'] = SPEECH
        again = self.client.post(f'{url}/idea/say', json={'task': 'check'}).json()
        self.assertEqual(again['notes'], [])
        sent = json.loads(self.asked('檢查劇本')[-1][2])
        self.assertEqual(sent['待確認已經有的條目（不要再提一次）'], ['線索只有一處'])
        self.assertEqual(sent['之前檢查提過、他已經處理或決定不管的（不要換個說法再提）'], ['結局太硬：只有一種結局。'])
        self.assertIn('## 場景\n- 樣子：', json.loads(self.asked('檢查劇本')[-1][2])['這部作品是跑團劇本']['劇本目前的內容'])
        # On the 跑團 shelf of every character, written for two, saying who wrote it: she drafted it here.
        put = table().json()
        self.assertEqual((put['players'], put['shelves'], len(put['authors'])), ({'min': 2, 'max': 2}, len(shared.IDS), 1))
        ident = f'cowrite-{made["id"]}'
        for who in shared.IDS:
            path = self.ctx.library.root.parent.parent / who / 'stories' / '_trpg' / 'scenarios' / ident / 'scenario.json'
            record = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual((record['source'], record['title'], record['authors'], record['work']),
                             ('cowrite', '霧之館', ['claude'], made['id']))
            self.assertEqual((record['players']['min'], record['players']['max'], record['players']['secret']), (2, 2, False))
            self.assertTrue(record['text'].startswith('# 霧之館\n\n## 場景\n- 樣子：'))
        # Put there again it keeps the plays and takes the new text and title.
        path.write_text(json.dumps({**record, 'plays': 3}, ensure_ascii=False), encoding='utf-8')
        self.client.put(url, json={'title': '霧之館・改'}).raise_for_status()
        table().raise_for_status()
        record = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual((record['plays'], record['title']), (3, '霧之館・改'))
        # Who counts is his to say, among those who were at the desk: one he unticks may play,
        # stays unticked the next time, and nobody who was not there can be named.
        view = lambda: self.client.get(f'{url}/table').json()
        self.assertEqual((view()['placed'], [(w['id'], w['on']) for w in view()['writers']]), (True, [('claude', True)]))
        put = self.client.post(f'{url}/table', json={'authors': ['gpt']}).json()
        self.assertEqual((put['authors'], len(put['excused'])), ([], 1))
        record = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual((record['authors'], record['excused'], record['credit']['author']), ([], ['claude'], '使用者'))
        self.assertEqual([(w['id'], w['on']) for w in view()['writers']], [('claude', False)])
        self.assertEqual(authors(record, self.ctx.library.root.parent.parent), [])
        self.assertEqual(self.client.get(f'{self.api}/works/{self.work}/table').status_code, 400)
        # A story is not a scenario.
        self.assertEqual(self.client.post(f'{self.api}/works/{self.work}/table').status_code, 400)

    def test_a_game_script_is_written_to_its_own_rules_and_stays_off_the_table(self):
        made = self.client.post(f'{self.api}/works', json={'title': '地獄酒吧', 'kind': 'game'}).json()
        url = f'{self.api}/works/{made["id"]}'
        work = self.client.get(url).json()
        self.assertEqual((work['kind'], work['target'], [s['title'] for s in work['scenes']]),
                         ('game', ['zh'], ['玩法核心', '登場人物', '箱庭', '物品與能力', '進度鏈', '插入場景', '台詞', '結局']))
        # Its heart is how a round goes and what it is about; a person is what she wants, hides and turns into.
        design = self.client.get(f'{url}/design').json()
        self.assertEqual(([r['title'] for r in design['core']], design['arc_fields']), (['玩法', '真相'], ['想要', '隱瞞', '轉變']))
        self.client.put(f'{url}/design/row', json={'file': 'core', 'title': '玩法', 'text': '輪流喝，先倒的輸。'}).raise_for_status()
        self.assertEqual(self.client.put(f'{url}/design/row', json={'file': 'core', 'title': '危險', 'text': '不行'}).status_code, 400)
        # A draft of a part is notes: a row of a table is a line, and no heading.
        scene = work['scenes'][3]['id']
        body = ['- 舊懷錶｜地點：吧台後面｜開放：第二階段｜效果：酒量 +2｜透露：' + '錶蓋裡刻著名字。' * 40 + '｜對手：不笑了']
        self.replies['起草'] = SPEECH + '\n\n<draft>\n' + body[0] + '\n</draft>'
        self.assertEqual(self.client.post(f'{url}/scenes/{scene}/say', json={'task': 'draft'}).json()['texts'], body)
        sent = json.loads(self.asked('起草')[-1][2])
        self.assertIn('作品是遊戲劇本時', sent['這部作品是遊戲劇本']['規則'])
        self.assertNotIn('這部作品是跑團劇本', sent)
        self.assertEqual(sent['劇本的核心'], {'玩法': '輪流喝，先倒的輸。'})
        self.client.post(f'{url}/scenes/{scene}/edit', json={'op': 'append', 'texts': body, 'hers': True}).raise_for_status()
        # Checked as a game, with all of it in hand.
        self.replies['檢查遊戲劇本'] = SPEECH + '\n\n<note file="open" title="懷錶拿不到" part="物品與能力">酒窖太晚開。</note>'
        checked = self.client.post(f'{url}/idea/say', json={'task': 'check'}).json()
        self.assertEqual([(n['title'], n.get('scene')) for n in checked['notes']], [('懷錶拿不到', scene)])
        self.assertIn('## 物品與能力\n- 舊懷錶', json.loads(self.asked('檢查遊戲劇本')[-1][2])['這部作品是遊戲劇本']['劇本目前的內容'])
        # No investigators, no table, no pixiv.
        self.assertEqual(self.client.put(url, json={'players': {'min': 1, 'max': 1}}).status_code, 400)
        self.assertEqual(self.client.post(f'{url}/table').status_code, 400)
        self.assertEqual(self.client.get(f'{url}/pixiv').status_code, 400)
        # It goes out as data for the engine too: a row of a table is a name and its fields, the rest is notes.
        lines = work['scenes'][6]['id']
        self.client.post(f'{url}/scenes/{lines}/edit', json={'op': 'append', 'texts': [
            '台詞照事件排。', '- 玩家贏一輪｜階段：第一階段｜條件：無｜誰：女老闆｜台詞：再來一杯？',
            '- 玩家贏一輪｜階段：第二階段｜條件：（還沒定）｜誰：女老闆｜台詞：你從哪裡拿到的：那個。', '- 只是一條筆記']}).raise_for_status()
        out = self.client.post(f'{url}/export', json={'lang': 'zh'}).json()
        self.assertEqual((out['data']['rows'], out['data']['undecided']), ({'物品與能力': 1, '台詞': 2}, 1))
        data = json.loads(Path(out['data']['path']).read_text(encoding='utf-8'))
        self.assertEqual((data['title'], [s['title'] for s in data['sections']][6], data['sections'][6]['notes']), ('地獄酒吧', '台詞', ['台詞照事件排。', '- 只是一條筆記']))
        self.assertEqual(data['sections'][6]['rows'][1], {'name': '玩家贏一輪', 'fields': {'階段': '第二階段', '條件': '（還沒定）', '誰': '女老闆', '台詞': '你從哪裡拿到的：那個。'}})
        self.assertEqual(data['sections'][3]['rows'][0]['fields']['效果'], '酒量 +2')
        # Given a place in his game's project, the data is written there as well each time; a folder alone gets a file name.
        project = Path(self.ctx.library.root.parent.parent)
        self.assertEqual(self.client.put(url, json={'data_file': 'data/game.json'}).status_code, 400)
        self.assertEqual(self.client.put(url, json={'data_file': str(project / 'none' / 'game.json')}).status_code, 400)
        self.assertEqual(self.client.put(url, json={'data_file': str(project / 'game.txt')}).status_code, 400)
        self.assertEqual(self.client.put(url, json={'data_file': f'"{project}"'}).json()['data_file'], str(project / 'game_data.json'))
        out = self.client.post(f'{url}/export', json={'lang': 'zh'}).json()
        self.assertEqual((out['data']['copy'], 'text' in out['data']), (str(project / 'game_data.json'), False))
        self.assertEqual(json.loads((project / 'game_data.json').read_text(encoding='utf-8')), data)
        self.assertNotIn('data_file', self.client.put(url, json={'data_file': ''}).json())
        self.assertNotIn('copy', self.client.post(f'{url}/export', json={'lang': 'zh'}).json()['data'])
        self.assertEqual(self.client.put(f'{self.api}/works/{self.work}', json={'data_file': str(project)}).status_code, 400)
        # A story goes out as before, with no data.
        self.assertNotIn('data', self.client.post(f'{self.api}/works/{self.work}/export', json={'lang': 'zh'}).json())

    def test_a_scenario_goes_out_in_japanese_for_pixiv(self):
        made = self.client.post(f'{self.api}/works', json={'title': '霧之館', 'kind': 'scenario'}).json()
        url = f'{self.api}/works/{made["id"]}'
        self.assertEqual(self.client.get(f'{self.api}/works/{self.work}/pixiv').status_code, 400)
        scenes = self.client.get(url).json()['scenes']
        put = lambda n, texts: self.client.post(f'{url}/scenes/{scenes[n]["id"]}/edit', json={'op': 'append', 'texts': texts}).raise_for_status()
        put(0, ['探索者受邀到霧中的洋館。'])
        put(3, ['場景一：玄關', '- 觀察判定成功：地毯下有鑰匙。失敗：什麼也沒有。', '- 聆聽判定，失敗 SAN 0/1d3。', '- 觀察判定：牆上的畫歪了。'])
        extra = self.client.post(f'{url}/scenes', json={'title': '附錄'}).json()['scene']
        self.client.post(f'{url}/scenes/{extra}/edit', json={'op': 'append', 'texts': ['館的平面圖。']}).raise_for_status()
        view = self.client.get(f'{url}/pixiv').json()
        self.assertEqual((view['sheet'], view['players'], view['skills']['6'][0]), (None, None, '目星'))
        self.assertEqual([(p['title'], p['fresh']) for p in view['parts']], [('給玩家的導入', False), ('場景', False), ('附錄', False)])
        # Her draft is only the fields that are hers; one the form would refuse goes back once.
        draft = ('<title>【CoCシナリオ】霧の館</title>\n<intro>霧の中の洋館に招かれた。</intro>\n<stage>現代日本</stage>\n'
                 '<style>クローズド</style>\n<time>ボイセ2時間</time>\n<tags>クトゥルフ神話TRPG、CoCシナリオ</tags>\n<zh>標題：霧之館</zh>')
        answers = [draft.replace('招かれた', '招かれた們'), draft]
        self.replies['pixiv 投稿資料'] = lambda sent: answers.pop(0)
        sheet = self.client.post(f'{url}/pixiv', json={}).json()['sheet']
        self.assertEqual((sheet['title'], sheet['tags'], sheet['style']), ('【CoCシナリオ】霧の館', ['クトゥルフ神話TRPG', 'CoCシナリオ'], 'クローズド'))
        sent = json.loads(self.asked('pixiv 投稿資料')[-1][2])
        self.assertIn('只屬於中文', sent['上一次被退回的原因'])
        self.assertIn('## 場景\n場景一', sent['這部作品是跑團劇本']['劇本目前的內容'])
        # Kept without his declarations, it does not go out before he makes them.
        sheet = {**sheet, 'skills': '目星、聞き耳', 'edition': '6', 'terms': ['remix', 'noclaim'], 'ai': ''}
        self.assertEqual(self.client.put(f'{url}/pixiv', json={**sheet, 'tags': ['a b']}).status_code, 400)
        self.client.put(f'{url}/pixiv', json=sheet).raise_for_status()
        export = lambda: self.client.post(f'{url}/pixiv/export')
        self.assertIn('AI生成作品', export().json()['detail'])
        self.client.put(f'{url}/pixiv', json={**sheet, 'ai': 'yes'}).raise_for_status()
        self.assertIn('還沒決定', export().json()['detail'])
        self.client.put(url, json={'players': {'min': 1, 'max': 2}}).raise_for_status()
        self.assertIn('還沒有日文版', export().json()['detail'])
        # A part goes into Japanese a line for a line, under the rulebook's names for the skills.
        lines = ['場面一：玄関', '- 〈目星〉に成功：絨毯の下に鍵がある。失敗：何もない。', '- 〈聞き耳〉、失敗でSANチェック（0/1d3）。', '- 〈目星〉：壁の絵が傾いている。']
        answers = ['<ja>\n' + '\n'.join(lines[:3]) + '\n</ja>', '<ja>\n' + '\n'.join(lines).replace('〈目星〉に', '觀察に') + '\n</ja>',
                   '<ja>\n' + '\n'.join(lines) + '\n</ja>']
        self.replies['劇本的日文版'] = lambda sent: answers.pop(0)
        part = lambda n: self.client.post(f'{url}/pixiv/parts/{scenes[n]["id"]}', json={'edition': '6'})
        self.assertIn('沒有譯好', part(3).json()['detail'])
        self.assertTrue(part(3).json()['fresh'])
        sent = json.loads(self.asked('劇本的日文版')[-1][2])
        self.assertIn('觀察 → 目星', sent['技能與能力的日文名稱（照這張表，不自己譯）'])
        self.assertEqual((sent['這一節']['要譯的行'][0], '標題也要譯' in sent['這一節']), ('場景一：玄關', False))
        self.assertIn('投稿到 pixiv：日文版', sent['這部作品是跑團劇本']['規則'])
        self.replies['劇本的日文版'] = '<ja>\n探索者は霧の中の洋館に招かれる。\n</ja>'
        self.assertTrue(part(0).json()['fresh'])
        # A part he named himself has its title translated with it.
        self.replies['劇本的日文版'] = '<ja>\n館の見取り図。\n</ja>'
        self.assertEqual(self.client.post(f'{url}/pixiv/parts/{extra}', json={'edition': '6'}).status_code, 400)
        self.replies['劇本的日文版'] = '<ja>\n館の見取り図。\n</ja>\n<t>付録</t>'
        self.assertTrue(self.client.post(f'{url}/pixiv/parts/{extra}', json={'edition': '6'}).json()['fresh'])
        others = json.loads(self.asked('劇本的日文版')[-1][2])['其他節已經譯好的日文（同一個東西用同一個寫法）']
        self.assertEqual([(o['標題'], o['日文'].splitlines()[0]) for o in others], [('給玩家的導入', '探索者は霧の中の洋館に招かれる。'), ('場景', '場面一：玄関')])
        out = export().json()
        self.assertEqual((out['files'], out['missing']), (['本文.txt', '投稿資料.txt'], []))
        folder = Path(out['folder'])
        text = (folder / '本文.txt').read_text(encoding='utf-8')
        self.assertTrue(text.startswith('【CoCシナリオ】霧の館\n\n[chapter:はじめに]\n■概要\n舞台：現代日本\n形式：クローズド\n推奨人数：1～2人\n'))
        self.assertIn('[chapter:あらすじ]\n探索者は霧の中の洋館に招かれる。\n\n※ここから先はKP向け', text)
        self.assertIn('[newpage]\n[chapter:本編]\n場面一：玄関\n・〈目星〉に成功', text)
        self.assertIn('[chapter:付録]\n館の見取り図。', text)
        self.assertTrue(text.rstrip().endswith('「クトゥルフ神話TRPG」「新クトゥルフ神話TRPG」'))
        kept = (folder / '投稿資料.txt').read_text(encoding='utf-8')
        self.assertIn('【キャプション】\n霧の中の洋館に招かれた。\n\n■概要', kept)
        self.assertIn('・自作発言・無断転載・再配布はご遠慮ください。', kept)
        self.assertIn('【AI生成作品】\nはい', kept)
        # Written on, or wanted in another edition's names, a part is to be translated again and is left out.
        put(3, ['- 通往二樓。'])
        self.assertEqual([p['fresh'] for p in self.client.get(f'{url}/pixiv').json()['parts']], [True, False, True])
        self.assertEqual(export().json()['missing'], ['場景'])
        self.client.put(f'{url}/pixiv', json={**sheet, 'ai': 'yes', 'edition': '7'}).raise_for_status()
        self.assertEqual([p['fresh'] for p in self.client.get(f'{url}/pixiv').json()['parts']], [False, False, False])

    def test_a_finished_game_of_the_scenario_is_looked_back_on_once(self):
        made = self.client.post(f'{self.api}/works', json={'title': '霧之館', 'kind': 'scenario'}).json()
        url = f'{self.api}/works/{made["id"]}'
        self.assertEqual(self.client.get(f'{self.api}/works/{self.work}/plays').status_code, 400)
        self.assertEqual(self.client.get(f'{url}/plays').json()['plays'], [])
        scene = self.client.get(url).json()['scenes'][3]['id']
        self.client.post(f'{url}/scenes/{scene}/edit', json={'op': 'insert', 'id': '', 'text': '鑰匙在管理員身上。'}).raise_for_status()
        # A game that reached its ending at another character's table, and one that did not.
        game = {'id': '20261205-table-144736', 'host': 'gpt', 'guest': 'gemini', 'second': 'claude', 'created': '2026-12-05', 'stage': 'done',
                'outcome': '黛西：失蹤', 'fates': {'guest': '失蹤', 'user': '生還'}, 'memo': '鑰匙沒人拿到。',
                'scenario': {'kept': f'cowrite-{made["id"]}', 'text': '舊的劇本'},
                'sheet': {'name': '黛西', 'occupation': '記者', 'hp': 0, 'hp_max': 10, 'san': 40, 'san_max': 65},
                'user_sheet': {'name': '絲黛拉', 'occupation': '學生', 'hp': 8, 'hp_max': 12, 'san': 60, 'san_max': 65},
                'turns': [{'speaker': 'gpt', 'kind': 'opening', 'episode': 1, 'lines': [{'ja': 'x', 'zh': '山屋到了。'}]},
                          {'speaker': 'gemini', 'kind': 'act', 'episode': 1, 'lines': [{'ja': 'x', 'zh': '黛西去找管理員。'}]},
                          {'speaker': 'gpt', 'kind': 'keep', 'episode': 1, 'lines': [{'dice': True, 'ja': '', 'zh': '🎲 說服（60）→ 93　失敗（黛西）'}]},
                          {'speaker': 'claude', 'kind': 'talk', 'episode': 1, 'lines': [{'ja': 'x', 'zh': '鑰匙到底在哪裡。'}]}]}
        folder = self.ctx.library.root.parent.parent / 'gpt' / 'stories' / '_trpg' / 'trio'
        (folder / 'records').mkdir(parents=True)
        (folder / 'records' / f'{game["id"]}.json').write_text(json.dumps(game, ensure_ascii=False), encoding='utf-8')
        (folder / 'state.json').write_text(json.dumps({**game, 'id': '20261206-table-000000', 'outcome': ''}, ensure_ascii=False), encoding='utf-8')
        play, = self.client.get(f'{url}/plays').json()['plays']
        self.assertEqual((play['table'], play['changed'], play['reviewed'], [(s['name'], s['fate']) for s in play['seats']]),
                         ('AI 三人跑團', True, None, [('黛西', '失蹤'), ('絲黛拉', '生還')]))
        review = lambda key=play['key']: self.client.post(f'{url}/plays/review', json={'key': key})
        self.assertEqual(review('gpt/trio/nothing').status_code, 404)
        self.replies['檢討一團'] = SPEECH + '\n\n<note file="open" title="鑰匙沒人拿到" part="場景">黛西說服 60 擲出 93 失敗後沒有第二條路。</note>'
        first = review().json()
        self.assertEqual([(n['title'], n.get('scene')) for n in first['notes']], [('鑰匙沒人拿到', scene)])
        sent = json.loads(self.asked('檢討一團')[-1][2])
        self.assertEqual(sent['這一團']['紀錄'], '主持人｜山屋到了。\n黛西｜黛西去找管理員。\n（擲骰）🎲 說服（60）→ 93　失敗（黛西）\n'
                                          '―― 結局之後，大家聊這一團的感想 ――\n絲黛拉｜鑰匙到底在哪裡。')
        self.assertEqual((sent['這一團']['主持人最後的筆記'], sent['這一團']['探索者'][0]['結束時的 HP']), ('鑰匙沒人拿到。', '0/10'))
        self.assertIn('改之前的版本', sent['這一團']['注意'])
        self.assertIn('鑰匙在管理員身上', sent['這部作品是跑團劇本']['劇本目前的內容'])
        # Asked again, she is not: what she said then is shown, with the card he has not kept.
        again = review().json()
        self.assertEqual((len(self.asked('檢討一團')), again['again'], [n['title'] for n in again['notes']], [l['zh'] for l in again['lines']]),
                         (1, True, ['鑰匙沒人拿到'], [l['zh'] for l in first['lines']]))
        self.assertTrue(self.client.get(f'{url}/plays').json()['plays'][0]['reviewed']['at'])
        # Kept, it is his open question, and is not offered a third time; a check is told of it.
        self.client.post(f'{url}/notes/{again["notes"][0]["id"]}').raise_for_status()
        self.assertEqual(review().json()['notes'], [])
        self.client.put(f'{url}/bible/open.md', json={'text': ''}).raise_for_status()
        self.assertEqual(review().json()['notes'], [])
        self.replies['檢查劇本'] = SPEECH
        self.client.post(f'{url}/idea/say', json={'task': 'check'}).raise_for_status()
        self.assertEqual(json.loads(self.asked('檢查劇本')[-1][2])['之前檢查提過、他已經處理或決定不管的（不要換個說法再提）'],
                         ['鑰匙沒人拿到：黛西說服 60 擲出 93 失敗後沒有第二條路。'])

    def test_the_work_is_handed_to_her_as_the_original_of_a_book_she_retells(self):
        self.client.put(f'{self.api}/works/{self.work}/bible/glossary.md', json={'text': GLOSSARY}).raise_for_status()
        tell = lambda **body: self.client.post(f'{self.api}/works/{self.work}/tell', json=body)
        shelf = [s['id'] for s in self.ctx.library.list()]
        self.assertEqual(tell(writer='nobody').status_code, 400)
        made = tell(writer='gemini').json()
        folder = self.ctx.library.root / '_sources' / f'cowrite-{self.work}'
        self.assertEqual((made['chapters'], made['title']), (2, '邪祟之王'))
        self.assertIn(f'stories/_sources/cowrite-{self.work}/', made['request'])
        self.assertIn('《邪祟之王》', made['request'])
        manifest = json.loads((folder / 'meta.json').read_text(encoding='utf-8'))
        self.assertEqual((manifest['site'], manifest['work_id'], manifest['writer'], manifest['fetched_range']),
                         ('cowrite', self.work, 'gemini', {'from': 1, 'to': 2}))
        self.assertEqual([f['file'] for f in manifest['files']], ['ch_001.txt', 'ch_002.txt'])
        first = (folder / 'ch_001.txt').read_text(encoding='utf-8')
        self.assertTrue(first.startswith('# 第1話　最終決戰'))
        self.assertIn('四人在霧中摸索前進。', first)
        self.assertTrue((folder / 'names.md').exists())
        self.assertEqual(self.client.get(f'{self.api}/works/{self.work}').json()['writer'], 'gemini')
        # No Japanese version is needed, and nothing is on the shelf until she has written it.
        self.assertEqual([s['id'] for s in self.ctx.library.list()], shelf)
        # Handed over again it replaces what was there: a chapter that is gone leaves no file.
        (folder / 'ch_009.txt').write_text('舊的', encoding='utf-8')
        again = tell().json()
        self.assertEqual((again['writer'], sorted(p.name for p in folder.glob('ch_*.txt'))),
                         (manifest['author'], ['ch_001.txt', 'ch_002.txt']))


if __name__ == '__main__':
    unittest.main()
