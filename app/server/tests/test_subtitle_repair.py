"""A voiced reply that dropped its Chinese rows gets subtitles from a separate call."""
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import chat
from chat_hub import ChatHub

PROJECT = Path(__file__).resolve().parents[3]
BROKEN = ('[think]\nええ、まだ終わっていませんわ。\n\n[smile]\n続きは本棚からどうぞ。あなたは何が気になるかしら。\n'
          '<choices>正宗能好好道謝嗎|聊聊米多里那邊</choices>')
REPAIRED = ('[think]\nええ、まだ終わっていませんわ。\n嗯，還沒有完結喔。\n\n'
            '[smile]\n続きは本棚からどうぞ。あなたは何が気になるかしら。\n後續請從書架聽吧。你最在意什麼呢？')
JA = ('同感ですわ。あれは作者の意見書ですもの。', '彼女は人というより、作者の代弁役ですわね。',
      'ただ、拾いたいところが二つだけありますわ。')
ZH = ('我同意。那像作者的意見書。', '她比起一個人，更像作者的代言人。', '不過有兩個地方我想撿起來。')
# Every Japanese line first, the subtitles together under the last one.
APART = (f'[think]\n{JA[0]}\n\n[neutral]\n{JA[1]}\n\n[smile]\n{JA[2]}\n' + '\n'.join(ZH)
         + '\n\n<choices>那兩處也只是點綴|換聊那句聲明</choices>')
PAIRED = f'[think]\n{JA[0]}\n{ZH[0]}\n\n[neutral]\n{JA[1]}\n{ZH[1]}\n\n[smile]\n{JA[2]}\n{ZH[2]}'


class SubtitleRepairTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        shutil.copytree(PROJECT / '.claude', self.root / '.claude')
        with patch('chat.find_claude', return_value='claude.exe'):
            self.hub = ChatHub(self.root, {'character_id': 'gpt',
                                           'stories_dir': self.root / 'characters' / 'gpt' / 'stories'})
        self.talk = self.hub.mode('talk')

    def last_reply(self):
        return [e for e in self.talk.log if e['type'] == 'hinata'][-1]

    def test_japanese_only_reply_gets_subtitles_and_keeps_choices(self):
        with patch.object(self.talk, '_memory_complete', return_value=REPAIRED) as complete:
            self.talk._say(BROKEN)
        self.assertEqual(complete.call_args[0][0], chat.SUBTITLE_SYSTEM)
        self.assertNotIn('<choices>', complete.call_args[0][1])
        event = self.last_reply()
        self.assertEqual([l['zh'] for l in event['lines']], ['嗯，還沒有完結喔。', '後續請從書架聽吧。你最在意什麼呢？'])
        self.assertEqual([l['emotion'] for l in event['lines']], ['think', 'smile'])
        self.assertEqual(event['choices'], ['正宗能好好道謝嗎', '聊聊米多里那邊'])
        self.assertNotIn('まだ', event['text'])

    def test_resumed_session_is_reminded_once(self):
        self.talk.session_id = 'session'
        with patch.object(self.talk, '_memory_complete', return_value=REPAIRED):
            self.talk._say(BROKEN)
        self.assertIn(chat.FORMAT_REMINDER, self.talk._prompt('好'))
        self.assertNotIn(chat.FORMAT_REMINDER, self.talk._prompt('好'))

    def test_repair_that_rewrites_or_drops_her_lines_is_not_used(self):
        rewritten = REPAIRED.replace('まだ終わっていませんわ', 'もう終わりましたわ')
        dropped = REPAIRED.split('\n\n')[0]
        kana_subtitle = REPAIRED.replace('嗯，還沒有完結喔。', 'まだ終わっていません')
        for text in (rewritten, dropped, kana_subtitle, ''):
            with self.subTest(text=text), patch.object(self.talk, '_memory_complete', return_value=text), patch('chat.log'):
                self.talk._say(BROKEN)
                self.assertEqual(self.last_reply()['lines'], [])
        with patch.object(self.talk, '_memory_complete', side_effect=RuntimeError('offline')), patch('chat.log'):
            self.talk._say(BROKEN)
        self.assertEqual(self.last_reply()['lines'], [])

    def test_repair_that_copies_her_kanji_in_chinese_forms_keeps_her_own_lines(self):
        broken = '[think]\n片岸さんたちは記録するだけですわ。\n\n[smile]\nでも唐原さんの回は別ですの。'
        copied = ('[think]\n片岸さんたちは記錄するだけですわ。\n片岸他們只是負責記錄。\n\n'
                  '[smile]\nでも唐原さんの回は別ですの。\n不過唐原那幾集不一樣。')
        with patch.object(self.talk, '_memory_complete', return_value=copied) as complete:
            self.talk._say(broken)
        self.assertEqual(complete.call_count, 1)
        event = self.last_reply()
        self.assertEqual([(l['emotion'], l['ja'], l['zh']) for l in event['lines']],
                         [('think', '片岸さんたちは記録するだけですわ。', '片岸他們只是負責記錄。'),
                          ('smile', 'でも唐原さんの回は別ですの。', '不過唐原那幾集不一樣。')])

    def test_unusable_repair_is_asked_for_once_more(self):
        stray = '曆 (Bot) | Assistant Persona\n淡淡的，話不多'
        with patch.object(self.talk, '_memory_complete', side_effect=[stray, REPAIRED]) as complete, patch('chat.log'):
            self.talk._say(BROKEN)
        self.assertEqual(complete.call_count, 2)
        self.assertEqual(len(self.last_reply()['lines']), 2)
        with patch.object(self.talk, '_memory_complete', return_value=stray) as complete, patch('chat.log'):
            self.talk._say(BROKEN)
        self.assertEqual(complete.call_count, chat.SUBTITLE_TRIES)
        self.assertEqual(self.last_reply()['lines'], [])

    def test_repair_wrapped_in_a_made_up_tag_is_used_without_it(self):
        with patch.object(self.talk, '_memory_complete', return_value=f'<sublime>{REPAIRED}</sublime>'):
            self.talk._say(BROKEN)
        event = self.last_reply()
        self.assertEqual([l['zh'] for l in event['lines']], ['嗯，還沒有完結喔。', '後續請從書架聽吧。你最在意什麼呢？'])
        self.assertNotIn('sublime', event['text'])

    def test_subtitles_written_after_all_the_lines_pair_up_by_position(self):
        with patch.object(self.talk, '_memory_complete') as complete, patch('chat.log'):
            self.talk._say(APART)
        complete.assert_not_called()
        event = self.last_reply()
        self.assertEqual([(l['emotion'], l['ja'][:4], l['zh'][:4]) for l in event['lines']],
                         [('think', '同感です', '我同意。'), ('neutral', '彼女は人', '她比起一'), ('smile', 'ただ、拾', '不過有兩')])
        self.assertEqual(event['text'].count('\n'), 2)
        self.assertEqual(event['choices'], ['那兩處也只是點綴', '換聊那句聲明'])
        self.assertTrue(self.talk._format_slip)
        # The same with a blank line before the subtitles.
        spaced = APART.replace('ですわ。\n我同意', 'ですわ。\n\n我同意')
        self.assertEqual(chat.parse_reply(spaced, True)['lines'], event['lines'])

    def test_subtitles_apart_and_one_short_are_asked_for_again_instead_of_guessed(self):
        short = APART.replace('我同意。那像作者的意見書。\n', '')
        with patch('reply_format.log'):
            self.assertEqual(chat.parse_reply(short, True)['lines'], [])
        with patch.object(self.talk, '_memory_complete', return_value=PAIRED) as complete, patch('chat.log'), \
                patch('reply_format.log'):
            self.talk._say(short)
        self.assertNotIn('我', complete.call_args[0][1])
        event = self.last_reply()
        self.assertEqual([l['zh'][:4] for l in event['lines']], ['我同意。', '她比起一', '不過有兩'])
        self.assertEqual(event['choices'], ['那兩處也只是點綴', '換聊那句聲明'])

    def test_a_line_without_its_subtitle_before_ordinary_blocks_is_not_taken_for_that_layout(self):
        reply = ('[think]\nええ、まだ終わっていませんわ。\n\n[smile]\n続きは本棚からどうぞ。\n後續請從書架聽吧。\n\n'
                 'あなたは何が気になるかしら。\n你最在意什麼呢？')
        self.assertIsNone(chat.split_layout(reply))
        self.assertIsNone(chat.split_layout(PAIRED))
        self.assertEqual(len(chat.parse_reply(PAIRED, True)['lines']), 3)

    def test_subtitle_written_above_each_line_is_paired_the_right_way_round(self):
        swapped = (f'[think]\n{ZH[0]}\n{JA[0]}\n\n[neutral]\n{ZH[1]}\n{JA[1]}\n\n[smile]\n{ZH[2]}\n{JA[2]}\n\n'
                   '<choices>那兩處也只是點綴|換聊那句聲明</choices>')
        with patch.object(self.talk, '_memory_complete') as complete, patch('chat.log'):
            self.talk._say(swapped)
        complete.assert_not_called()
        event = self.last_reply()
        self.assertEqual([(l['emotion'], l['ja'], l['zh']) for l in event['lines']],
                         list(zip(('think', 'neutral', 'smile'), JA, ZH)))
        self.assertEqual(event['text'], '\n'.join(ZH))
        self.assertEqual(event['choices'], ['那兩處也只是點綴', '換聊那句聲明'])
        self.assertTrue(self.talk._format_slip)
        # As it was saved before it could be read: no tags, no blank lines.
        saved = '\n'.join(f'{zh}\n{ja}' for zh, ja in zip(ZH, JA))
        self.assertEqual([l['ja'] for l in chat.parse_reply(saved, True)['lines']], list(JA))
        self.assertIsNone(chat.swapped_layout(PAIRED))
        self.assertIsNone(chat.swapped_layout(f'{ZH[0]}\n{JA[0]}\n{ZH[1]}'))

    def test_unrepaired_reply_shows_only_its_chinese_rows(self):
        mixed = f'[think]\n{ZH[0]}\n{JA[0]}\n\n[smile]\n{JA[1]}'
        with patch.object(self.talk, '_memory_complete', side_effect=RuntimeError('offline')), patch('chat.log'):
            self.talk._say(mixed)
        self.assertEqual(self.last_reply()['text'], ZH[0])

    def test_story_chat_in_japanese_is_shown_in_chinese_and_reminded_once(self):
        story = self.hub.mode('story')
        story.session_id = 'session'
        ja = '九回分ぜんぶ読み終えました。今、鈴森くんの特集回から書き始めています。'
        zh = '九回份都讀完了。現在從鈴森的特集那一回開始寫。'
        with patch.object(story, '_memory_complete', return_value=f'{ja}\n{zh}') as complete, patch('chat.log'):
            story._say(f'[think]\n{ja}')
            self.assertEqual(story.log[-1]['text'], zh)
            self.assertIn(chat.CHINESE_REMINDER, story._prompt('好'))
            self.assertNotIn(chat.CHINESE_REMINDER, story._prompt('好'))
            story._say('第一段放上書架了，這本在カクヨム上還沒完結。')
        self.assertEqual(complete.call_count, 1)
        # No Chinese to be had: her own words are shown rather than nothing.
        with patch.object(story, '_memory_complete', side_effect=RuntimeError('offline')), patch('chat.log'):
            story._say(ja)
        self.assertEqual(story.log[-1]['text'], ja)

    def test_story_chat_drops_a_paragraph_explaining_the_reply(self):
        story = self.hub.mode('story')
        said = '想學編劇的話，這本拿來當教材正好。我先讀原文，第一段寫好就放上書架。'
        with patch('chat.log'):
            story._say(f'開頭這段一句話是 Claude 用她的角色口吻在聊天框裡說的，所以是繁體中文加上角色語氣。\n\n{said}')
            self.assertEqual(story.log[-1]['text'], said)
            story._say(f'我是用 Claude 的角色口吻回這句進度的：\n\n{said}')
            self.assertEqual(story.log[-1]['text'], said)
            # Nothing else to show: her words stay.
            story._say('這位主角的角色語氣很有趣，我馬上開始寫。')
        self.assertEqual(story.log[-1]['text'], '這位主角的角色語氣很有趣，我馬上開始寫。')

    def test_well_formed_reply_is_not_repaired(self):
        with patch.object(self.talk, '_memory_complete') as complete:
            self.talk._say('[smile]\nおかえり、今日もお疲れさま。\n歡迎回來，今天也辛苦了。')
        complete.assert_not_called()
        self.assertFalse(self.talk._format_slip)


if __name__ == '__main__':
    unittest.main()
