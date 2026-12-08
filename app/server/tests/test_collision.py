"""撞書: after she offers a book another character has told, the player tells her so and she
answers in a line; she knows nothing of the other shelves before that."""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from booklist import collision_note, collisions
from chat_hub import ChatHub
from collided import Collided

PROJECT = Path(__file__).resolve().parents[3]
OFFER = ('找到兩本。\n<books>\n*沼男的選擇｜カクヨム・連載中・122話｜還算本人嗎？｜https://kakuyomu.jp/works/123/episodes/1\n'
         '骨纏｜カクヨム・連載中・13話｜怪談報告｜https://kakuyomu.jp/works/456\n'
         '雨夜的燈塔｜原創・怪談｜只剩一個人守著的燈。\n</books>\n<choices>換一批</choices>')


class CollisionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        shutil.copytree(PROJECT / '.claude', self.root / '.claude')
        self.rooms = []
        for ident in ('gpt', 'claude', 'grok'):
            stories = self.root / 'characters' / ident / 'stories'
            stories.mkdir(parents=True)
            self.rooms.append({'id': ident, 'name': ident.upper(), 'stories': stories})
        home = self.root / 'characters' / 'gpt'
        (home / 'persona.md').write_text('PERSONA_GPT', encoding='utf-8')
        (home / 'relations.md').write_text('前言\n\n## claude\nABOUT_CLAUDE\n\n## grok\nABOUT_GROK\n', encoding='utf-8')
        self.book('claude', 'told', {'title': '沼男', 'kind': 'kakuyomu', 'source': {'work_id': '123', 'chapters_covered': [1, 12]}},
                  {'index': 9, 'finished': True}, {'stars': 4, 'text': '結尾很好'})
        with patch('chat.find_claude', return_value='claude.exe'):
            self.hub = ChatHub(self.root, {'character_id': 'gpt', 'stories_dir': self.rooms[0]['stories'],
                                           'persona_path': str(home / 'persona.md')})
        self.hub.shelves = lambda: self.rooms
        self.story = self.hub.mode('story')
        self.notes = []

    def book(self, who, folder, meta, progress=None, review=None):
        path = self.root / 'characters' / who / 'stories' / folder
        path.mkdir()
        for name, data in (('meta.json', meta), ('progress.json', progress), ('review.json', review)):
            if data:
                (path / name).write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')

    def turn(self, offer=OFFER, answer='原來她也挑了這本。', stop=False):
        """A request she answers with `offer`; whatever the player then tells her she answers with `answer`."""
        replies = [offer, answer]

        def run(text):
            self.notes.append(text)
            self.story._say(replies[len(self.notes) - 1] if len(self.notes) <= 2 else answer)
            if stop:
                self.story.stop()
            with self.hub.cond:
                self.story.busy = False

        self.notes.clear()
        with patch.object(self.story, '_run', side_effect=run):
            self.story._turn('推薦幾本')
        return self.notes[1:]

    def test_she_is_told_after_offering_a_book_from_another_shelf(self):
        (note,) = self.turn()
        self.assertIn('不是使用者打的字', note)
        self.assertIn('- 《沼男的選擇》：CLAUDE 講過（講到原作第 12 話）；使用者在她那邊聽完了；'
                      '他給她那一版 4 顆星（滿分 5），簡評：「結尾很好」', note)
        self.assertNotIn('骨纏', note)
        self.assertNotIn('雨夜', note)
        # Who that character is to her, and nobody else.
        self.assertIn('### claude\nABOUT_CLAUDE', note)
        self.assertNotIn('ABOUT_GROK', note)
        self.assertNotIn('前言', note)
        offer, aside = [e for e in self.story.log if e['type'] == 'hinata'][-2:]
        self.assertEqual((len(offer['books']), offer.get('aside')), (3, None))
        self.assertEqual((aside['text'], aside['aside'], aside['collided']), ('原來她也挑了這本。', True, ['kakuyomu:123']))
        self.assertFalse(self.story.busy)
        self.assertIsNone(self.story._aside)
        # The same book offered again is not news, in this conversation or the next.
        self.assertEqual(self.turn(), [])
        self.story.reset()
        self.assertEqual(self.turn(), [])

    def test_the_books_she_ran_into_ride_with_her_later_requests(self):
        self.assertNotIn('你撞過的書', self.story._remembered())
        self.turn()
        kept = Collided(self.rooms[0]['stories'])
        self.assertEqual([(r['id'], r['title'], r['who']) for r in kept.items()], [('kakuyomu:123', '沼男的選擇', ['CLAUDE'])])
        self.story.reset()
        note = self.story._prompt('推薦幾本')
        self.assertIn('## 你撞過的書', note)
        self.assertIn('- 《沼男的選擇》：CLAUDE講過；', note)
        # Only what she ran into: the rating and the rest of that shelf stay where they were.
        self.assertNotIn('結尾很好', note)
        self.assertNotIn('你撞過的書', self.hub.mode('talk')._remembered())
        # Once it is on her own shelf it is her book; clearing the list lets her run into it again.
        self.book('gpt', 'mine', {'title': '沼男', 'kind': 'kakuyomu', 'source': {'work_id': '123'}})
        self.assertEqual(kept.items(), [])
        shutil.rmtree(self.rooms[0]['stories'] / 'mine')
        self.assertEqual(len(kept.items()), 1)
        kept.clear()
        self.assertEqual(len(self.turn()), 1)

    def asked(self, text):
        self.story._asking = text
        try:
            return self.story._prompt(text)
        finally:
            self.story._asking = ''

    def test_asking_for_a_book_told_elsewhere_brings_who_told_it(self):
        # 共用書單's 請她講這本 and a pasted link both name the work by its address.
        for text in ('我想聽《沼男》 https://kakuyomu.jp/works/123', 'https://kakuyomu.jp/works/123/episodes/4 想聽這部'):
            prompt = self.asked(text)
            self.assertIn('## 這本別人講過', prompt)
            self.assertIn('- 《沼男》：CLAUDE 講過（講到原作第 12 話）；使用者在她那邊聽完了；'
                          '他給她那一版 4 顆星（滿分 5），簡評：「結尾很好」', prompt)
            self.assertIn('### claude\nABOUT_CLAUDE', prompt)
            self.assertNotIn('ABOUT_GROK', prompt)
        # A card she offered is picked by its title alone.
        self.story._say(OFFER)
        self.assertIn('- 《沼男的選擇》：CLAUDE 講過', self.asked('我想聽《沼男的選擇》'))
        for text in ('我想聽《骨纏》', '我想聽《雨夜的燈塔》', '換一批', 'https://kakuyomu.jp/works/456 想聽這部'):
            self.assertNotIn('這本別人講過', self.asked(text), text)
        # Only the message that asks carries it, and only in 點故事.
        self.assertNotIn('這本別人講過', self.story._prompt('我想聽《沼男的選擇》'))
        # Her own shelf has it: nothing to say.
        self.book('gpt', 'mine', {'title': '沼男', 'kind': 'kakuyomu', 'source': {'work_id': '123'}})
        self.assertNotIn('這本別人講過', self.asked('https://kakuyomu.jp/works/123 的後面也想聽'))

    def test_the_turn_tells_her_what_was_asked_only_while_it_runs(self):
        seen = []

        def run(text):
            seen.append(self.story._asking)
            with self.hub.cond:
                self.story.busy = False

        with patch.object(self.story, '_run', side_effect=run):
            self.story._turn('我想聽《沼男》 https://kakuyomu.jp/works/123')
        self.assertEqual((seen, self.story._asking), (['我想聽《沼男》 https://kakuyomu.jp/works/123'], ''))

    def test_nothing_is_said_without_a_book_told_elsewhere(self):
        self.assertEqual(self.turn(offer='好，我找找。'), [])
        self.assertEqual(self.turn(offer='<books>\n骨纏｜カクヨム｜怪談｜https://kakuyomu.jp/works/456\n</books>'), [])
        # Her own shelf has it too: she knows the book already.
        self.book('gpt', 'mine', {'title': '沼男', 'kind': 'kakuyomu', 'source': {'work_id': '123'}})
        self.assertEqual(self.turn(), [])

    def test_a_stopped_turn_or_missing_shelves_end_there(self):
        self.assertEqual(self.turn(stop=True), [])
        self.hub.shelves = lambda: 1 / 0
        with self.assertLogs('chat', 'ERROR'):
            self.assertEqual(self.turn(), [])
        self.assertFalse(self.story.busy)

    def test_every_holder_is_named_with_the_rating_of_her_telling(self):
        self.book('grok', 'again', {'title': '沼男', 'kind': 'kakuyomu', 'source': {'work_id': '123'}}, {'index': 2})
        found = collisions(self.rooms, 'gpt', [{'title': '沼男的選擇', 'url': 'https://kakuyomu.jp/works/123'}] * 2)
        self.assertEqual([(f['key'], [h['id'] for h in f['holders']]) for f in found], [('kakuyomu:123', ['claude', 'grok'])])
        note = collision_note(found)
        self.assertIn('GROK 講過；使用者在她那邊聽到一半；他沒有打星', note)
        self.assertNotIn('你眼中的她們', note)
        self.assertEqual(collisions(self.rooms, 'gpt', [{'title': '沼男', 'url': 'https://kakuyomu.jp/works/123'}], {'kakuyomu:123'}), [])


if __name__ == '__main__':
    unittest.main()
