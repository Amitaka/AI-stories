"""CPU tests for chat modes (點故事 / 閒聊 / 跑團). Run with unittest discover -s app/server/tests."""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import chat  # noqa: E402
import greetings  # noqa: E402
from chat_hub import ChatHub  # noqa: E402
from reply_format import drop_work_notes, parse_reply, voice_key  # noqa: E402
from story import Library, Segment  # noqa: E402

SKILL = HERE.parents[1] / '.claude' / 'skills' / 'ai-story'


class ParseReplyTests(unittest.TestCase):
    def test_voiced_blocks_become_spoken_lines(self):
        text = ('[smile]\nおつかれさま。\n辛苦了。\n\n[curious] ねえ、何を描いてるの？\n欸，你在畫什麼？\n\n'
                '<choices>人物|風景</choices>\n<title>雨夜</title>')
        e = parse_reply(text, voiced=True)
        self.assertEqual([l['emotion'] for l in e['lines']], ['smile', 'curious'])
        self.assertEqual(e['lines'][1]['ja'], 'ねえ、何を描いてるの？')
        self.assertEqual(e['text'], '辛苦了。\n欸，你在畫什麼？')
        self.assertEqual(e['choices'], ['人物', '風景'])
        self.assertEqual(e['title'], '雨夜')
        self.assertEqual(e['emotion'], 'smile')

    def test_emotion_carries_over_and_key_matches_story_segments(self):
        e = parse_reply('[sad]\nそっか。\n這樣啊。\n\nでも大丈夫。\n不過沒事的。', voiced=True)
        line = e['lines'][1]
        self.assertEqual(line['emotion'], 'sad')
        self.assertEqual(line['key'], Segment(0, 1, line['ja'], line['zh'], 'sad', 0).key)
        self.assertEqual(line['key'], voice_key(line['ja'], 'sad'))

    def test_blocks_without_blank_lines_are_paired(self):
        text = ('石は器のようなものだと思いますわ。\n我覺得那顆石頭比較像容器。\n'
                '[think]\n本体は石ではないのかしら。どう思う？\n它的本體也許不是石頭。你怎麼看？\n'
                '<choices>本體是寂寞|石頭最可怕</choices>')
        e = parse_reply(text, voiced=True)
        self.assertEqual([l['ja'] for l in e['lines']], ['石は器のようなものだと思いますわ。', '本体は石ではないのかしら。どう思う？'])
        self.assertEqual([l['emotion'] for l in e['lines']], ['neutral', 'think'])
        self.assertEqual(e['text'], '我覺得那顆石頭比較像容器。\n它的本體也許不是石頭。你怎麼看？')
        self.assertEqual(e['choices'], ['本體是寂寞', '石頭最可怕'])

    def test_blank_line_between_every_row_still_pairs(self):
        text = ('[smile]\n\nなるほど、その読み方は好きですわ。\n\n原來如此，這種讀法我喜歡。\n\n'
                'だとしたら、誰だと思う？\n\n這樣的話，你覺得是誰？')
        e = parse_reply(text, voiced=True)
        self.assertEqual([l['zh'] for l in e['lines']], ['原來如此，這種讀法我喜歡。', '這樣的話，你覺得是誰？'])
        self.assertEqual([l['emotion'] for l in e['lines']], ['smile', 'smile'])

    def test_two_row_block_pairs_even_with_kana_in_subtitle(self):
        e = parse_reply('[smile]\nマサルの話ね。\n講マサル的事吧。', voiced=True)
        self.assertEqual(len(e['lines']), 1)

    def test_subtitle_naming_a_site_in_kana_stays_a_subtitle(self):
        ja = ['そうですわね。わたくしが朗読できるのは、カクヨムとなろうに載っている分だけですもの。',
              '「ミネルヴァの梟」の文庫版を惜しんでいたときと、同じ壁ですわね。',
              'それに、この「猫と私」も、ちびすけとの出会いは書籍版の書き下ろしだけ。続きは紙の向こう側ですわ。']
        zh = ['說得也是。我能念的，只有放在カクヨム和なろう上的部分。',
              '跟你之前可惜《密涅瓦的貓頭鷹》文庫版讀不到，是同一道牆呢。',
              '而且這本《貓與我》，奇比助怎麼來的也只寫在書籍版裡。後續都在紙本那一頭了。']
        # A blank line between every row, and with the tag on its own row above each pair.
        for text in ('[think]\n\n' + '\n\n'.join(f'{j}\n\n{z}' for j, z in zip(ja, zh)),
                     '\n\n'.join(f'[think]\n{j}\n{z}' for j, z in zip(ja, zh)),
                     '\n'.join(f'{j}\n{z}' for j, z in zip(ja, zh))):
            e = parse_reply(text, voiced=True)
            self.assertEqual([l['ja'] for l in e['lines']], ja)
            self.assertEqual([l['zh'] for l in e['lines']], zh)

    def test_pair_whose_subtitle_names_a_site_in_kana_is_not_dropped(self):
        text = ('[think]\n\n角川の専属作家、というわけではなさそうですわ。\n\n應該不是角川的專屬作家。\n\n'
                'そもそもカクヨムはカドカワのサイトですもの。\n\n再說カクヨム本來就是 KADOKAWA 的網站。')
        e = parse_reply(text, voiced=True)
        self.assertEqual([l['zh'] for l in e['lines']], ['應該不是角川的專屬作家。', '再說カクヨム本來就是 KADOKAWA 的網站。'])

    def test_story_chat_drops_japanese_written_above_its_chinese(self):
        ja = 'クトゥルフ神話の知識を、ご自分のゲームに使うためですのね。最初の一段ができたら書架に置いておきますわね。'
        zh = '為了你的獨立遊戲來學克蘇魯體系嗎？第一段寫好會先放上書架。'
        for text in (f'[think]\n{ja}\n\n{zh}', f'[think]\n{ja}\n{zh}'):
            e = parse_reply(text, voiced=False)
            self.assertEqual(e['text'], zh)
            self.assertEqual(e['emotion'], 'think')
        # A site named in kana is still her Chinese, and Japanese alone is all there is to show.
        site = '我去カクヨム和なろう找找看。'
        self.assertEqual(parse_reply(site, voiced=False)['text'], site)
        self.assertEqual(parse_reply(ja, voiced=False)['text'], ja)

    def test_chinese_only_reply_is_shown_without_voice(self):
        e = parse_reply('[happy]好啊，我們來聊天！', voiced=True)
        self.assertEqual(e['lines'], [])
        self.assertEqual(e['text'], '好啊，我們來聊天！')

    def test_loose_text_next_to_blocks_is_dropped(self):
        e = parse_reply('怎么写 — keep format strictly.\n\n[happy]\nいいね！\n好耶！', voiced=True)
        self.assertEqual(e['text'], '好耶！')
        self.assertEqual(len(e['lines']), 1)

    def test_english_thinking_with_a_kana_word_is_not_spoken(self):
        text = ('[think]\nChatGPT\'s Japanese nickname "チャッピー" is widely known. Japanese line can\'t '
                'contain English letters.\nAlso as Claude persona... fun irony. Keep it brief, then steer back.\n'
                'ふふ、日本ではチャットジーピーティーをチャッピーと呼ぶ方が多いんですのよ。\n'
                '呵，在日本，很多人都把ChatGPT叫成「恰比」喔。')
        e = parse_reply(text, voiced=True)
        self.assertEqual([l['zh'] for l in e['lines']], ['呵，在日本，很多人都把ChatGPT叫成「恰比」喔。'])
        self.assertEqual(e['text'], '呵，在日本，很多人都把ChatGPT叫成「恰比」喔。')

    def test_english_work_notes_quoting_the_book_are_dropped(self):
        for note in ('Add ダメがね to glossary and check.', 'Use 「茜」 for consistency.',
                     "Now write part 73, then validate it's fine."):
            self.assertEqual(drop_work_notes(note), '', note)
        mixed = 'Use 「茜」 for consistency.\n\n袴田在醫院醒來的那一段寫好了。\n\nCheck glossary.'
        self.assertEqual(drop_work_notes(mixed), '袴田在醫院醒來的那一段寫好了。')

    def test_her_chinese_with_names_and_choices_is_kept(self):
        for said in ('我是Claude，今天想聽什麼？', '讀完 kakuyomu 上那篇了，下一段寫《ダメがね》的番外。',
                     '[happy]好耶！<choices>甲|乙</choices>', 'ChatGPT 跟 Gemini 都推薦過這本書。',
                     '這篇在 https://kakuyomu.jp/works/1177354054880681711 上。'):
            self.assertEqual(drop_work_notes(said), said)

    def test_story_mode_keeps_plain_text(self):
        e = parse_reply('[happy]好耶！<choices>甲|乙</choices>', voiced=False)
        self.assertEqual(e, {'type': 'hinata', 'choices': ['甲', '乙'], 'emotion': 'happy', 'text': '好耶！'})

    def test_story_candidates_become_cards(self):
        e = parse_reply('[think]找到三本，我會選沼澤人那本。\n<books>\n'
                        '*《沼男的選擇》｜カクヨム・連載中・122話｜全部繼承了，那還算本人嗎？｜https://kakuyomu.jp/works/123\n'
                        '- **康德在現代日本醒來**|なろう・已完結・25話|康德和大學生輪流當敘事者。\n'
                        '雨夜的燈塔｜只剩一個人守著的燈。\n\n</books>', voiced=False)
        self.assertEqual((e['text'], e['emotion'], e['choices']), ('找到三本，我會選沼澤人那本。', 'think', []))
        self.assertEqual(e['books'], [
            {'title': '沼男的選擇', 'meta': 'カクヨム・連載中・122話', 'hook': '全部繼承了，那還算本人嗎？',
             'url': 'https://kakuyomu.jp/works/123', 'pick': True},
            {'title': '康德在現代日本醒來', 'meta': 'なろう・已完結・25話', 'hook': '康德和大學生輪流當敘事者。', 'url': '', 'pick': False},
            {'title': '雨夜的燈塔', 'meta': '', 'hook': '只剩一個人守著的燈。', 'url': '', 'pick': False}])
        # An address anywhere else is not kept, and does not become the line about the book.
        other = parse_reply('<books>\n甲｜原創｜一句。｜https://example.com/x\n</books>', voiced=False)['books'][0]
        self.assertEqual((other['hook'], other['url']), ('一句。', ''))
        self.assertNotIn('books', parse_reply('好耶！', voiced=False))

    def test_simplified_subtitles_become_traditional(self):
        # A model slipping into simplified Chinese, part of the line or all of it.
        e = parse_reply('[calm]\n見えなくなるまで数えるね。\n我數到他看不见为止，然后绕到商店后面去看看。\n\n'
                        '<choices>继续|回头</choices>\n<title>夏天的风</title>', voiced=True)
        self.assertEqual(e['lines'][0]['zh'], '我數到他看不見為止，然後繞到商店後面去看看。')
        self.assertEqual(e['lines'][0]['ja'], '見えなくなるまで数えるね。')
        self.assertEqual(e['text'], '我數到他看不見為止，然後繞到商店後面去看看。')
        self.assertEqual((e['choices'], e['title']), (['繼續', '回頭'], '夏天的風'))

    def test_traditional_subtitles_are_left_alone(self):
        # 后, 里, 干, 只, 台 are written the same in other traditional words; without a
        # simplified-only character the line is not touched.
        zh = '皇后在三公里外的台灣，只說了一句：「乾杯。」'
        e = parse_reply(f'[smile]\n乾杯って言ったの。\n{zh}', voiced=True)
        self.assertEqual(e['lines'][0]['zh'], zh)


class HubTests(unittest.TestCase):
    def test_kakuyomu_native_and_bash_status_and_starter(self):
        story = self.hub.mode('story')
        self.assertIn('想聽カクヨム的小說', greetings.DEFAULT_GREETINGS['story']['choices'])
        with patch.object(story, '_status') as status:
            for action, key in (('search', 'search'), ('fetch', 'fetch'), ('info', 'novel')):
                story._story_tool_progress('kakuyomu', {'args': [action, '123']})
                status.assert_called_with(key, '')
                story._tool('Bash', {'command': f'tools/ai-story kakuyomu {action} 123'})
                status.assert_called_with(key, '')

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        shutil.copytree(SKILL, self.root / '.claude' / 'skills' / 'ai-story')
        self.voiced: list[tuple[list, bool]] = []
        with patch.object(chat, 'find_claude', return_value='claude.exe'):
            self.hub = ChatHub(self.root, {}, on_voice=lambda lines, q: self.voiced.append((lines, q)))

    def test_every_mode_greets_and_snapshot_covers_all_modes(self):
        reply = self.hub.poll(0)
        self.assertTrue(reply['snapshot'])
        self.assertEqual([e['mode'] for e in reply['events']], ['story', 'talk', 'trpg'])
        # Greetings of the voiced modes are known lines, but not recorded until someone asks.
        self.assertEqual([q for _, q in self.voiced], [False, False])
        quiet = self.hub.poll(reply['cursor'], timeout=0)
        self.assertFalse(quiet['snapshot'])
        self.assertEqual(quiet['events'], [])


    def test_history_survives_restart(self):
        self.hub.mode('talk')._push({'type': 'user', 'text': '晚安'})
        with patch.object(chat, 'find_claude', return_value='claude.exe'):
            again = ChatHub(self.root, {})
        talk = [e for e in again.poll(0)['events'] if e['mode'] == 'talk']
        self.assertEqual([e['type'] for e in talk], ['hinata', 'user'])

    def test_talk_runs_with_web_search_only_and_story_mode_keeps_its_allow_list(self):
        talk = self.hub.mode('talk')._command()
        self.assertEqual(talk[talk.index('--tools') + 1], 'WebSearch')
        self.assertEqual(talk[talk.index('--allowedTools') + 1], 'WebSearch')
        self.assertIn('--system-prompt', talk)
        system = talk[talk.index('--system-prompt') + 1]
        self.assertIn('角色書位置', system)  # persona.md is part of it
        self.assertIn('與說書人閒聊', system)
        story = self.hub.mode('story')._command()
        self.assertIn('--allowedTools', story)
        self.assertNotIn('--tools', story)
        self.assertIn('--strict-mcp-config', story)
        self.assertIn('--strict-mcp-config', talk)

    def test_missing_cli_session_retries_once_without_losing_local_history(self):
        mode = self.hub.mode('talk')
        mode.session_id = 'missing'
        mode.busy = True
        mode._push({'type': 'user', 'text': '保留這段對話'})
        mode._push({'type': 'user', 'text': '請繼續'})
        first = Mock()
        first.stdout = iter([json.dumps({'type':'result','is_error':True,'subtype':'error_during_execution',
                                        'errors':['No conversation found with session ID: missing']})])
        first.returncode = 1
        second = Mock()
        second.stdout = iter([json.dumps({'type':'system','subtype':'init','session_id':'fresh'}),
                              json.dumps({'type':'assistant','message':{'model':'test','content':[
                                  {'type':'text','text':'[smile]\nもちろん。\n當然可以。'}]}}),
                              json.dumps({'type':'result','is_error':False})])
        second.returncode = 0
        with patch.object(chat.subprocess, 'Popen', side_effect=[first, second]) as spawn:
            mode._run('請繼續')
        self.assertEqual(spawn.call_count,2)
        self.assertIn('--resume',spawn.call_args_list[0].args[0])
        self.assertNotIn('--resume',spawn.call_args_list[1].args[0])
        self.assertIn('保留這段對話',second.stdin.write.call_args.args[0])
        self.assertFalse(any(e['type']=='error' for e in mode.log))
        self.assertTrue(any(e.get('text')=='保留這段對話' for e in mode.log))
        self.assertEqual(mode.session_id,'fresh')
        self.assertFalse(mode.busy)

    def test_unspoken_text_around_a_search_is_dropped_when_she_answers_in_blocks(self):
        def run(texts):
            mode = self.hub.mode('talk')
            mode.busy = True
            proc = Mock()
            proc.returncode = 0
            proc.stdout = iter([json.dumps({'type': 'assistant', 'message': {'model': 'test', 'content': [
                {'type': 'text', 'text': t}]}}) for t in texts] + [json.dumps({'type': 'result', 'is_error': False})])
            before = len(mode.log)
            with patch.object(chat.subprocess, 'Popen', return_value=proc):
                mode._run('電影版怎麼樣？')
            return [e for e in mode.log[before:] if e['type'] == 'hinata']
        said = run(['The film 近畿 was adapted. Let me search.',
                    '[think]\n映画は賛否両論みたいですわ。\n電影版好像評價兩極。\n\nSources:\n- [eiga.com](https://eiga.com/)'])
        self.assertEqual(len(said), 1)
        self.assertEqual(said[0]['text'], '電影版好像評價兩極。')
        said = run(['只有中文的回答，沒有語音區塊。'])
        self.assertEqual([e['text'] for e in said], ['只有中文的回答，沒有語音區塊。'])

    def test_fresh_voiced_conversation_tells_claude_what_the_character_said_first(self):
        prompt = self.hub.mode('talk')._prompt('會說話的貓')
        self.assertIn('使用者：會說話的貓', prompt)
        self.assertIn('<choices>', prompt)
        self.assertTrue(prompt.endswith('使用者：會說話的貓'))


class TimeOfDayTests(unittest.TestCase):
    def test_time_note(self):
        import time
        t = time.strptime('2026-11-04 15:07', '%Y-%m-%d %H:%M')
        self.assertEqual(greetings.now_note(t), '（現在時間：11月4日 星期三 下午 3:07）')
        t = time.strptime('2026-11-04 01:30', '%Y-%m-%d %H:%M')
        self.assertIn('深夜 1:30', greetings.now_note(t))

    def test_greetings_follow_the_time_of_day(self):
        self.assertEqual([greetings.day_part(h) for h in (6, 15, 19, 23, 0, 1, 4)],
                         ['morning', 'afternoon', 'evening', 'evening', 'evening', 'night', 'night'])
        afternoon = parse_reply(greetings.talk_greeting('afternoon'), voiced=True)
        self.assertTrue(afternoon['lines'][0]['ja'].startswith('こんにちは'))
        self.assertNotIn('晚安', greetings.story_greeting('afternoon'))
        self.assertNotIn('今晚', greetings.story_greeting('afternoon'))

    def test_each_character_has_its_own_complete_greetings(self):
        from story import EMOTIONS
        folders = sorted(p.parent for p in (HERE.parents[1] / 'characters').glob('*/character.json'))
        seen = {}
        for folder in folders:
            raw = json.loads((folder / 'greetings.json').read_text(encoding='utf-8'))
            self.assertIn('想聽カクヨム的小說', raw['story']['choices'])
            self.assertLessEqual(len(raw['story']['choices']), 5)
            self.assertNotIn('なろう', raw['status']['search'])
            g = greetings.load_greetings(folder / 'greetings.json')
            for part in ('morning', 'afternoon', 'evening', 'night'):
                self.assertIn(part, raw['story'], folder.name)
                self.assertIn(part, raw['talk'], folder.name)
                talk = parse_reply(greetings.talk_greeting(part, g), voiced=True)
                self.assertEqual(len(talk['lines']), len(raw['talk'][part]), (folder.name, part))
                self.assertEqual(talk['choices'], raw['talk']['choices'])
                story = parse_reply(greetings.story_greeting(part, g), voiced=False)
                self.assertEqual(story['choices'], raw['story']['choices'])
            for lines in (raw['talk'][p] for p in ('morning', 'afternoon', 'evening', 'night')):
                for emotion, ja, _ in lines:
                    self.assertIn(emotion, EMOTIONS, folder.name)
                    self.assertRegex(ja, '[぀-ヿ]', folder.name)
            self.assertIn(raw['story']['emotion'], EMOTIONS)
            self.assertEqual(set(raw['ending']), set(greetings.DEFAULT_GREETINGS['ending']), folder.name)
            self.assertEqual(greetings.title_line(g), raw['title'], folder.name)
            self.assertRegex(raw['title'][0], '[぀-ヿ]', folder.name)
            seen[folder.name] = (raw['title'][0], raw['title'][1],
                                 raw['story']['afternoon'], raw['talk']['afternoon'][0][1],
                                 *(raw['ending'][k] for k in sorted(raw['ending'])))
            self.assertEqual(set(raw['status']), set(greetings.DEFAULT_GREETINGS['status']), folder.name)
            self.assertIn('{n}', raw['status']['write'], folder.name)
            seen[folder.name] += tuple(raw['status'][k] for k in sorted(raw['status']))
        # No two characters open any mode, close any story, or report tool progress with the same words.
        for i in range(len(next(iter(seen.values())))):
            openings = [v[i] for v in seen.values()]
            self.assertEqual(len(set(openings)), len(openings), i)

    def test_tool_progress_uses_the_character_status_lines(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        shutil.copytree(SKILL, root / '.claude' / 'skills' / 'ai-story')
        path = root / 'greetings.json'
        path.write_text(json.dumps({'status': {'write': '第 {n} 段，寫著呢。', 'search': '撈小說中。'}}), encoding='utf-8')
        with patch.object(chat, 'find_claude', return_value='claude.exe'):
            hub = ChatHub(root, {'greetings_path': str(path), 'character_name': '阿魚'})
        story = hub.mode('story')
        cursor = hub.poll(0)['cursor']
        story._tool('Write', {'file_path': 'stories/20261105-x/parts/03.txt'})
        story._tool('Bash', {'command': 'tools/ai-story syosetu search 島'})
        story._tool('Read', {'file_path': 'stories/20261105-x/glossary.md'})
        status = [e['text'] for e in hub.poll(cursor, timeout=0)['events'] if e['type'] == 'status']
        # Missing keys fall back to the generic line, with the character's name.
        self.assertEqual(status, ['第 3 段，寫著呢。', '撈小說中。', '阿魚在翻資料…'])

    def test_hub_uses_the_character_greetings_and_refreshes_unanswered_ones(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        shutil.copytree(SKILL, root / '.claude' / 'skills' / 'ai-story')
        path = root / 'greetings.json'
        path.write_text(json.dumps({'talk': {part: [['happy', 'こんにちは。', '你好。']] for part in ('morning', 'afternoon', 'evening', 'night')}}), encoding='utf-8')
        with patch.object(chat, 'find_claude', return_value='claude.exe'):
            hub = ChatHub(root, {'greetings_path': str(path)})
        self.assertEqual(hub.mode('talk').log[0]['lines'][0]['ja'], 'こんにちは。')
        self.assertEqual(hub.mode('talk').log[0]['choices'], chat.TALK_CHOICES)
        # A saved greeting nobody answered is replaced when the character's lines change.
        path.write_text(json.dumps({'talk': {part: [['smile', '新しいあいさつ。', '新的招呼。']] for part in ('morning', 'afternoon', 'evening', 'night')}}), encoding='utf-8')
        with patch.object(chat, 'find_claude', return_value='claude.exe'):
            hub = ChatHub(root, {'greetings_path': str(path)})
        self.assertEqual(hub.mode('talk').log[0]['lines'][0]['ja'], '新しいあいさつ。')

    def test_started_chat_with_the_generic_opening_gets_the_character_one(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        shutil.copytree(SKILL, root / '.claude' / 'skills' / 'ai-story')
        old = parse_reply(greetings.talk_greeting('morning'), voiced=True)
        talk = root / 'stories' / '_talk'
        talk.mkdir(parents=True)
        (talk / 'history.json').write_text(json.dumps([old, {'type': 'user', 'text': '早'}]), encoding='utf-8')
        path = root / 'greetings.json'
        path.write_text(json.dumps({'talk': {'morning': [['smile', 'おはよう、あなた。', '早安，你。']]}}), encoding='utf-8')
        with patch.object(chat, 'find_claude', return_value='claude.exe'):
            hub = ChatHub(root, {'greetings_path': str(path)})
        log = hub.mode('talk').log
        self.assertEqual(log[0]['text'], '早安，你。')
        self.assertEqual(log[0]['choices'], old['choices'])
        self.assertEqual(log[1]['text'], '早')
        saved = json.loads((talk / 'history.json').read_text(encoding='utf-8'))
        self.assertEqual(saved[0]['lines'][0]['ja'], 'おはよう、あなた。')

    def test_every_message_to_claude_carries_the_time(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        shutil.copytree(SKILL, root / '.claude' / 'skills' / 'ai-story')
        with patch.object(chat, 'find_claude', return_value='claude.exe'):
            hub = ChatHub(root, {})
        for name in ('story', 'talk'):
            mode = hub.mode(name)
            self.assertTrue(mode._prompt('嗨').startswith('（現在時間：'), name)
            mode.session_id = 'resumed'
            self.assertTrue(mode._prompt('嗨').startswith('（現在時間：'), name)

    def test_story_request_carries_the_picked_length(self):
        self.assertEqual([chat.story_length(v) for v in (5, '15', 30, 60, 20, 999, 0, None, 'x')],
                         [5, 15, 30, 60, 15, 60, None, None, None])
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        shutil.copytree(SKILL, root / '.claude' / 'skills' / 'ai-story')
        with patch.object(chat, 'find_claude', return_value='claude.exe'):
            hub = ChatHub(root, {})
        for name, length, expected in (('story', 15, '（故事長度：約 15 分鐘'), ('story', None, None),
                                       ('talk', 15, None)):
            mode = hub.mode(name)
            with patch.object(chat.threading, 'Thread'):
                self.assertTrue(mode.send('講個故事', length)['ok'])
            prompt = mode._prompt('講個故事')
            self.assertTrue(prompt.startswith('（現在時間：'))
            if expected:
                self.assertIn(expected, prompt)
            else:
                self.assertNotIn('故事長度', prompt)
            with hub.cond:
                mode.busy = False


if __name__ == '__main__':
    unittest.main()
