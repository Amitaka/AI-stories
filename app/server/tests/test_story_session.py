"""點故事 between books: the small talk just before rides along, and a finished book's
conversation is put away (and can be brought back) when the next request is about another."""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import chat
from chat_hub import ChatHub
from story_session import CARRY_HOURS, chat_tail, same_book

PROJECT = Path(__file__).resolve().parents[3]


def said(who, text, event, when):
    return {'type': who, 'text': text, 'memory_event': event,
            'memory_date': time.strftime('%Y-%m-%d', time.localtime(when)),
            'at': time.strftime('%H:%M', time.localtime(when))}


class ChatTailTests(unittest.TestCase):
    def test_recent_small_talk_rides_along_and_a_resumed_session_gets_only_new_lines(self):
        now = time.time()
        log = [said('user', '最近想聽惡役千金的なろう', 1, now - 600),
               {'type': 'hinata', 'text': '那我挑一本給你', 'memory_event': 2,
                'memory_date': time.strftime('%Y-%m-%d'), 'at': time.strftime('%H:%M', time.localtime(now - 540)),
                'lines': [{'ja': 'じゃあ選んであげる', 'zh': '那我挑一本給你'}]}]
        tail, latest = chat_tail(log, None, True, now)
        self.assertIn('## 剛才閒聊時聊到的', tail)
        self.assertIn('使用者：最近想聽惡役千金的なろう', tail)
        self.assertIn('你：那我挑一本給你', tail)
        self.assertNotIn('じゃあ', tail)
        self.assertEqual(latest, 2)
        self.assertEqual(chat_tail(log, 2, False, now), ('', 2))
        log.append(said('user', '要短一點的', 3, now - 60))
        tail, latest = chat_tail(log, 2, False, now)
        self.assertIn('要短一點的', tail)
        self.assertNotIn('惡役千金', tail)
        self.assertEqual(latest, 3)
        # A new session gets the recent lines again, even those an older session had.
        self.assertIn('惡役千金', chat_tail(log, 3, True, now)[0])

    def test_old_talk_or_talk_where_the_listener_said_nothing_brings_nothing(self):
        now = time.time()
        old = [said('user', '昨天的事', 1, now - CARRY_HOURS * 3600 - 120)]
        self.assertEqual(chat_tail(old, None, True, now), ('', 1))
        hers = [said('hinata', '你在嗎', 1, now - 60)]
        self.assertEqual(chat_tail(hers, None, True, now)[0], '')
        self.assertEqual(chat_tail([], None, True, now), ('', None))


class SameBookTests(unittest.TestCase):
    def test_what_keeps_the_conversation_on_the_book_just_written(self):
        titles = ['神之眼與銀之針', '神の眼と銀の鍼']
        for text in ('繼續', '想聽後續', '下一集', '第 3 集重寫一下', '這本的主角叫什麼', '剛才那本再寫長一點',
                     '神之眼與銀寫得很好', '神の眼と銀の鍼のつづき', '想聽《神之眼與銀之針》(stories/a) 的後續',
                     '好，就這樣'):
            self.assertTrue(same_book(text, 'a', titles, ['好，就這樣']), text)
        for text in ('想聽一本なろう的惡役千金', '推薦下一本', '來個恐怖短篇', '換別的', '我想聽《沼男》',
                     '有沒有輕鬆一點的', '想聽《別本》(stories/b) 的後續'):
            self.assertFalse(same_book(text, 'a', titles, []), text)
        # A remark on how she told it, or a wish for every book, asks for no other book.
        for text in ('原文舉例的作品名不要省略', '戰鬥場面太長了', '以後講別的書也不要省略作品名',
                     '下次推薦的時候多放幾本カクヨム', '謝謝，講得很好'):
            self.assertTrue(same_book(text, 'a', titles, []), text)

    def test_a_pasted_link_says_which_book_whatever_else_it_says(self):
        titles = ['右園死兒報告', '右園死児報告']
        for text in ('https://kakuyomu.jp/works/1177354054880681711 想聽這部',
                     '想聽這本的後續 https://kakuyomu.jp/works/1177354054880681711',
                     'https://ncode.syosetu.com/n7339cl/ 繼續'):
            self.assertFalse(same_book(text, 'a', titles, [], '16818093081705564239'), text)
        for text in ('https://kakuyomu.jp/works/16818093081705564239 的後面也想聽',
                     'https://kakuyomu.jp/works/16818093081705564239/episodes/1 這段再講一次'):
            self.assertTrue(same_book(text, 'a', titles, [], '16818093081705564239'), text)
        self.assertTrue(same_book('https://ncode.syosetu.com/N7339CL/ 繼續', 'b', ['黑衣的王女'], [], 'n7339cl'))


class FoldTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        shutil.copytree(PROJECT / '.claude', self.root / '.claude')
        self.stories = self.root / 'characters' / 'gpt' / 'stories'
        book = self.stories / 'a'
        book.mkdir(parents=True)
        (book / 'meta.json').write_text(json.dumps({'title': '神之眼與銀之針', 'title_ja': '神の眼と銀の鍼'},
                                                   ensure_ascii=False), encoding='utf-8')
        self.hub = self.make_hub()
        self.story = self.hub.mode('story')

    def make_hub(self):
        with patch('chat.find_claude', return_value='claude.exe'):
            return ChatHub(self.root, {'character_id': 'gpt', 'stories_dir': self.stories})

    def send(self, text, mode=None, **kwargs):
        mode = mode or self.story
        with patch.object(chat.threading, 'Thread'):
            result = mode.send(text, **kwargs)
        with self.hub.cond:
            mode.busy = False
        return result

    def write_the_book(self):
        self.send('想聽カクヨム的《神の眼と銀の鍼》')
        self.story._push({'type': 'library', 'story': 'a'})
        self.story._say('寫好了，放上書架了。')
        self.story.session_id = 'book-a'
        self.story._save_state()

    def users(self, mode=None):
        return [e['text'] for e in (mode or self.story).log if e['type'] == 'user']

    def test_a_request_for_another_book_starts_clean_and_remembers_the_last_one(self):
        self.write_the_book()
        self.assertEqual(self.story.book, 'a')
        self.assertEqual(self.send('想聽一本なろう的惡役千金'), {'ok': True})
        self.assertIsNone(self.story.session_id)
        self.assertEqual([e['type'] for e in self.story.log], ['fold', 'user'])
        self.assertIn('《神之眼與銀之針》那段對話先收起來了', self.story.log[0]['text'])
        self.assertTrue((self.story.dir / 'folded' / 'history.json').exists())
        self.assertEqual(json.loads((self.story.dir / 'folded' / 'session.json').read_text(encoding='utf-8'))['session_id'],
                         'book-a')
        prompt = self.story._prompt('想聽一本なろう的惡役千金')
        self.assertIn('上一段點故事的對話講的是《神之眼與銀之針》(stories/a)', prompt)
        self.assertNotIn('本人物已保存的先前對話', prompt)
        # It survives a restart, fold note included.
        again = self.make_hub().mode('story')
        self.assertEqual([e['type'] for e in again.log], ['fold', 'user'])
        self.assertEqual(again.previous_book, {'id': 'a', 'title': '神之眼與銀之針'})

    def test_a_conversation_without_the_shelved_book_written_down_goes_by_the_folder_asked_for(self):
        # Written before the book was recorded: only the 「聽後續」 message names it.
        self.send('推薦幾本')
        self.send('我聽完《神之眼與銀之針》(stories/a) 了，想繼續聽後續')
        self.story._say('全部寫好了。')
        self.story.session_id = 'old'
        self.assertIsNone(self.story.book)
        self.send('有沒有甚麼在網路平台推薦的故事呢')
        self.assertIsNone(self.story.session_id)
        self.assertEqual(self.story.previous_book, {'id': 'a', 'title': '神之眼與銀之針'})
        self.assertEqual(json.loads((self.story.dir / 'folded' / 'session.json').read_text(encoding='utf-8'))['book'], 'a')
        # A folder of a book that is gone names nothing.
        self.story.reset()
        self.send('想聽《不在了》(stories/gone) 的後續')
        self.send('換別的')
        self.assertNotIn('fold', [e['type'] for e in self.story.log])

    def test_checking_a_kakuyomu_book_puts_it_on_the_shelf_and_a_link_to_another_folds(self):
        # A カクヨム book's folder names the site, as the source reading commands do.
        book = self.stories / '20261119-kakuyomu-16818093081705564239'
        book.mkdir()
        (book / 'meta.json').write_text(json.dumps({
            'title': '右園死兒報告', 'title_ja': '右園死児報告',
            'source': {'site': 'kakuyomu', 'work_id': '16818093081705564239',
                       'url': 'https://kakuyomu.jp/works/16818093081705564239'}}, ensure_ascii=False), encoding='utf-8')
        self.send('右園死児報告：命名即災禍的報告書')
        self.story._tool('Bash', {'command': 'tools/ai-story kakuyomu fetch 16818093081705564239 --from 1 --to 58'})
        self.assertIsNone(self.story.book)
        self.story._tool('Bash', {'command': 'cd "J:/Indie game/AI-storys"; tools/ai-story check '
                                             '20261119-kakuyomu-16818093081705564239 --pregen'})
        self.assertEqual(self.story.book, '20261119-kakuyomu-16818093081705564239')
        self.story._say('全部寫完了，整本已經放在書架上。')
        self.story.session_id = 'report'
        self.send('https://kakuyomu.jp/works/16818093081705564239 這本的後面也想聽')
        self.assertEqual(self.story.session_id, 'report')
        self.send('https://kakuyomu.jp/works/1177354054880681711 想聽這部')
        self.assertIsNone(self.story.session_id)
        self.assertEqual(self.story.previous_book['title'], '右園死兒報告')

    def test_going_on_with_the_book_or_answering_her_stays(self):
        self.write_the_book()
        self.story._say('要接著聽嗎？\n<choices>好，接著寫|先不用</choices>')
        for text in ('好，接著寫', '繼續', '神之眼與銀之針的主角叫什麼'):
            self.send(text)
            self.assertEqual(self.story.session_id, 'book-a', text)
        self.assertFalse((self.story.dir / 'folded').exists())
        self.assertNotIn('fold', [e['type'] for e in self.story.log])

    def test_asking_for_the_next_part_from_the_shelf_starts_clean(self):
        more = '我聽完《神之眼與銀之針》(stories/a) 了，想繼續聽後續'
        # Nothing written here yet: the request stays where it is.
        self.send('推薦幾本')
        self.story.session_id = 'picking'
        self.send(more, fresh=True)
        self.assertEqual(self.story.session_id, 'picking')
        self.assertNotIn('fold', [e['type'] for e in self.story.log])
        self.story.reset()
        # The conversation that wrote a part is put away; the request is the new one's first line.
        self.write_the_book()
        self.send(more, fresh=True)
        self.assertIsNone(self.story.session_id)
        self.assertIsNone(self.story.book)
        self.assertEqual([e['type'] for e in self.story.log], ['fold', 'user'])
        self.assertEqual(self.users(), [more])
        self.assertIn('(stories/a)', self.story._prompt(more))
        # Asked again before the part is written (it failed): no second fold.
        self.send(more, fresh=True)
        self.assertEqual(len(self.users()), 2)
        # 接回去 sends it to the old conversation, which keeps it.
        self.story.reset()
        self.write_the_book()
        self.send(more, fresh=True)
        with patch.object(chat.threading, 'Thread'):
            self.assertEqual(self.story.unfold(), {'ok': True})
        with self.hub.cond:
            self.story.busy = False
        self.assertEqual(self.story.session_id, 'book-a')
        self.assertEqual(self.users(), ['想聽カクヨム的《神の眼と銀の鍼》', more])

    def test_nothing_folds_before_a_book_is_written(self):
        self.send('推薦幾本')
        self.story.session_id = 'picking'
        self.send('第二本好了')
        self.send('換成恐怖的')
        self.assertEqual(self.story.session_id, 'picking')
        self.assertEqual(len(self.users()), 3)

    def test_bring_it_back_sends_what_was_asked_to_the_old_conversation(self):
        self.write_the_book()
        self.send('想聽一本なろう的惡役千金', length=15)
        self.story.session_id = 'new-one'
        with patch.object(chat.threading, 'Thread') as thread:
            self.assertEqual(self.story.unfold(15), {'ok': True})
        with self.hub.cond:
            self.story.busy = False
        self.assertEqual(thread.call_args.kwargs['args'], ('想聽一本なろう的惡役千金',))
        self.assertEqual(self.story.session_id, 'book-a')
        self.assertEqual(self.story.book, 'a')
        self.assertEqual(self.users(), ['想聽カクヨム的《神の眼と銀の鍼》', '想聽一本なろう的惡役千金'])
        self.assertNotIn('fold', [e['type'] for e in self.story.log])
        self.assertFalse((self.story.dir / 'folded').exists())
        self.assertEqual(self.story.unfold(), {'ok': False, 'reason': 'gone'})
        self.assertFalse(any(e.get('restored') for e in self.story.log))

    def test_a_second_message_in_the_new_conversation_lets_the_old_one_go(self):
        self.write_the_book()
        self.send('想聽一本なろう的惡役千金')
        self.story._say('好，我找找。')
        self.send('要短一點的')
        self.assertFalse((self.story.dir / 'folded').exists())
        self.assertEqual(self.story.unfold(), {'ok': False, 'reason': 'gone'})
        self.write_the_book()
        self.story.reset()
        self.assertIsNone(self.story.book)
        self.assertIsNone(self.story.previous_book)

    def test_story_requests_bring_the_small_talk_just_before(self):
        talk = self.hub.mode('talk')
        talk._push({'type': 'user', 'text': '等一下想聽恐怖的短篇'})
        talk._say('[smile]\nいいね\n好啊，等等去點故事吧')
        prompt = self.story._prompt('幫我挑一本')
        self.assertIn('## 剛才閒聊時聊到的', prompt)
        self.assertIn('使用者：等一下想聽恐怖的短篇', prompt)
        self.assertIn('你：好啊，等等去點故事吧', prompt)
        self.assertNotIn('恐怖', self.story.prompt)
        self.story.session_id = 'resumed'
        self.assertNotIn('剛才閒聊', self.story._prompt('再一本'))
        talk._push({'type': 'user', 'text': '還是溫馨的好了'})
        resumed = self.story._prompt('換一本')
        self.assertIn('還是溫馨的好了', resumed)
        self.assertNotIn('恐怖的短篇', resumed)
        # What it was given survives a restart.
        self.assertNotIn('剛才閒聊', self.make_hub().mode('story')._prompt('嗯'))

    def closed_book_talk(self, tail, ended=None):
        from discuss import Discussed
        Discussed(self.stories).finished('a', '神之眼與銀之針', tail)
        if ended is not None:
            path = self.stories / '_talk' / 'just-discussed.json'
            row = json.loads(path.read_text(encoding='utf-8'))
            path.write_text(json.dumps(dict(row, ended=ended), ensure_ascii=False), encoding='utf-8')

    def test_story_requests_bring_how_the_book_talk_just_closed_ended(self):
        self.closed_book_talk([{'who': 'hinata', 'text': '下次想聽什麼？'},
                               {'who': 'user', 'text': '想換個題材，來點輕鬆的日常'}])
        prompt = self.story._prompt('幫我挑一本')
        self.assertIn('## 剛才讀後討論聊完的書', prompt)
        self.assertIn('《神之眼與銀之針》(stories/a)', prompt)
        self.assertIn('使用者：想換個題材，來點輕鬆的日常', prompt)
        self.assertIn('你：下次想聽什麼？', prompt)
        # A resumed session has it already, even after a restart; a newer closing comes again.
        self.story.session_id = 'resumed'
        self.story._save_state()
        self.assertNotIn('讀後討論', self.make_hub().mode('story')._prompt('再一本'))
        self.closed_book_talk([{'who': 'user', 'text': '還是想聽後續'}], ended=time.time() + 5)
        again = self.story._prompt('好')
        self.assertIn('還是想聽後續', again)
        self.assertNotIn('輕鬆的日常', again)
        # A new session gets it again.
        self.story.session_id = None
        self.assertIn('還是想聽後續', self.story._prompt('好'))

    def test_an_old_book_talk_or_one_where_the_listener_said_nothing_brings_nothing(self):
        self.closed_book_talk([{'who': 'user', 'text': '想換題材'}], ended=time.time() - CARRY_HOURS * 3600 - 60)
        self.assertNotIn('讀後討論', self.story._prompt('幫我挑一本'))
        from story_session import discuss_tail
        row = {'story_id': 'a', 'title': 'x', 'ended': time.time(), 'tail': [{'who': 'hinata', 'text': '你在嗎'}]}
        self.assertEqual(discuss_tail(row, None, True)[0], '')
        self.assertEqual(discuss_tail(None, None, True), ('', None))


if __name__ == '__main__':
    unittest.main()
