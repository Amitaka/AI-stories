"""Parts whose Japanese lines spell ordinary words in hiragana are sent back before recording."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from story import kana_issues, load_story  # noqa: E402

KANJI = '透明なまま、四人は近づきます。竜王母が杖をかざすと、光の玉が次々に飛びました。\n四人保持透明，慢慢靠近。龍王母舉起手杖，光球接連飛出。\n\n'
KANA = 'とうめいなまま、四人はちかづきます。りゅうおうぼがつえをかざすと、ひかりのたまがつぎつぎにとびました。\n四人保持透明，慢慢靠近。龍王母舉起手杖，光球接連飛出。\n\n'
NAMES = 'セイヤとリスタルテは、ダークハンドとフォームド・インフィニティの話を聞きました。闇の力を求める勇者です。\n聖哉和莉絲妲黛聽了黑暗之手與無限形態的事。追求闇之力的勇者。\n\n'


class KanaShare(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.character = Path(temp.name) / 'characters/claude'
        self.folder = self.character / 'stories/book'
        (self.folder / 'parts').mkdir(parents=True)
        self.meta({'title': '書', 'kind': 'original'})

    def meta(self, data):
        (self.folder / 'meta.json').write_text(json.dumps(data), encoding='utf-8')

    def part(self, number, text):
        (self.folder / f'parts/{number:02d}.txt').write_text(text, encoding='utf-8')

    def issues(self):
        return kana_issues(load_story(self.folder))

    def test_a_part_written_in_hiragana_is_sent_back_with_its_thinnest_lines(self):
        self.part(1, KANJI * 8)
        self.part(2, KANA * 8)
        issues = self.issues()
        self.assertEqual(len(issues), 1)
        self.assertIn('第 2 段的日文行', issues[0])
        self.assertIn('至少 17%', issues[0])
        self.assertIn('とうめいなまま', issues[0])

    def test_katakana_names_do_not_count_against_a_part(self):
        self.part(1, NAMES * 8)
        self.assertEqual(self.issues(), [])

    def test_a_short_part_is_not_judged(self):
        self.part(1, KANA * 2)
        self.assertEqual(self.issues(), [])

    def test_a_recorded_part_is_left_alone(self):
        self.part(1, KANA * 8)
        story = load_story(self.folder)
        audio = self.character / 'output/stories/book/irodori'
        audio.mkdir(parents=True)
        (audio / f'0000-{story.segments[0].key}.ogg').write_bytes(b'')
        self.assertEqual(self.issues(), [])

    def test_a_finished_book_that_is_only_played_back_is_not_checked(self):
        self.meta({'title': '書', 'kind': 'relay'})
        self.part(1, KANA * 8)
        self.assertEqual(self.issues(), [])


if __name__ == '__main__':
    unittest.main()
