"""Pictures of the original that a book shows while it is told."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from story import adopt_figures, figure_file, load_story, parse_part

PART = '''# 一 | 一

前の話。
前面的話。

[圖:ch_011_02.jpg]

[think]
図の話。
圖的話。

続き。
接著。

[圖：ch_011_03.png]

次の図。
下一張圖。

[圖:收]

図のあと。
圖之後。

[圖:ch_011_02.jpg]

また図。
又是圖。

---

場面が変わる。
換場景。
'''


class FigureTests(unittest.TestCase):
    def test_a_picture_stays_until_closed_replaced_or_the_scene_changes(self):
        segments, issues, _ = parse_part(PART, 1, 0)
        self.assertEqual(issues, [])
        self.assertEqual([s.figure for s in segments],
                         [None, 'ch_011_02.jpg', 'ch_011_02.jpg', 'ch_011_03.png', None, 'ch_011_02.jpg', None])
        # The tag is not a line of its own and does not disturb the emotion tag after it.
        self.assertEqual((segments[1].ja, segments[1].emotion), ('図の話。', 'think'))
        # A picture does not carry into the next part.
        later, _, _ = parse_part('# 二 | 二\n\n次。\n下一段。\n', 2, len(segments))
        self.assertIsNone(later[0].figure)

    def test_only_fetched_picture_names_are_accepted(self):
        for name in ('../meta.json', 'img/ch_011_02.jpg', 'cover.jpg', 'ch_011_02.svg', ''):
            with self.subTest(name=name):
                segments, issues, _ = parse_part(f'# 一 | 一\n\n[圖:{name}]\n\n話。\n話。\n', 1, 0)
                self.assertEqual(len(issues), 1)
                self.assertIsNone(segments[0].figure)

    def test_check_copies_named_pictures_into_the_book(self):
        with tempfile.TemporaryDirectory() as folder:
            library = Path(folder)
            book = library / 'book'
            (book / 'parts').mkdir(parents=True)
            (book / 'meta.json').write_text(json.dumps({
                'title': '書', 'kind': 'kakuyomu', 'source': {'work_id': '123'}}), encoding='utf-8')
            (book / 'parts/01.txt').write_text(PART, encoding='utf-8')
            fetched = library / '_sources/kakuyomu-123/img'
            fetched.mkdir(parents=True)
            (fetched / 'ch_011_02.jpg').write_bytes(b'two')
            (fetched / 'ch_011_09.jpg').write_bytes(b'unused')
            issues = adopt_figures(load_story(book))
            self.assertEqual(len(issues), 1)
            self.assertIn('[圖:ch_011_03.png]', issues[0])
            self.assertEqual([p.name for p in (book / 'img').iterdir()], ['ch_011_02.jpg'])
            (fetched / 'ch_011_03.png').write_bytes(b'three')
            self.assertEqual(adopt_figures(load_story(book)), [])
            # The book keeps its copies when the original is cleared or fetched again.
            (fetched / 'ch_011_02.jpg').write_bytes(b'changed')
            (fetched / 'ch_011_03.png').unlink()
            self.assertEqual(adopt_figures(load_story(book)), [])
            self.assertEqual(figure_file(book, 'ch_011_02.jpg').read_bytes(), b'two')
            for name in ('ch_011_09.jpg', '../meta.json', 'ch_011_02.jpg/..', None):
                self.assertIsNone(figure_file(book, name))

    def test_a_book_without_an_original_has_no_pictures(self):
        with tempfile.TemporaryDirectory() as folder:
            book = Path(folder) / 'book'
            (book / 'parts').mkdir(parents=True)
            (book / 'meta.json').write_text(json.dumps({'title': '書', 'kind': 'original'}), encoding='utf-8')
            (book / 'parts/01.txt').write_text(PART, encoding='utf-8')
            self.assertEqual(len(adopt_figures(load_story(book))), 2)


if __name__ == '__main__':
    unittest.main()
