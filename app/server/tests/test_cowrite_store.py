import io
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cowrite_store import BIBLE_FILES, MAX_SOURCE_BYTES, VERSIONS, Works, WorkError
import cowrite_store
from cowrite_store import candidate_headings, read_source, text_hash
from storage import atomic_json


def docx_bytes() -> bytes:
    xml = '''<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
      <w:body>
        <w:p><w:r><w:t> 瑟</w:t></w:r><w:r><w:t>西</w:t><w:tab/><w:t>來了</w:t>
          <w:br/><w:t>第二行</w:t><w:cr/><w:t>第三行 </w:t></w:r></w:p>
        <w:p><w:r><w:t> </w:t></w:r></w:p>
        <w:tbl><w:tr><w:tc><w:p><w:r><w:t>表格</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
        <w:p><w:r><w:footnoteReference w:id="1"/><w:t>最後</w:t></w:r></w:p>
      </w:body>
    </w:document>'''
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as docx:
        docx.writestr('word/document.xml', xml)
        docx.writestr('word/comments.xml', '註解')
        docx.writestr('word/footnotes.xml', '註腳')
        docx.writestr('word/header1.xml', '頁首')
    return buffer.getvalue()


class SourceTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_txt_with_bom_and_docx_body(self):
        txt = self.root / '稿.TXT'
        txt.write_bytes('  第一行\r\n\r\n 第二行 \n\t第三行\n'.encode('utf-8-sig'))
        self.assertEqual(read_source(txt), ['第一行', '第二行', '第三行'])
        docx = self.root / '稿.docx'
        docx.write_bytes(docx_bytes())
        self.assertEqual(read_source(docx), ['瑟西 來了', '第二行', '第三行', '表格', '最後'])

    def test_invalid_source_formats(self):
        for name, data in [('bad.txt', b'\xff'), ('bad.docx', b'not a zip'), ('bad.md', b'hi')]:
            with self.subTest(name=name), self.assertRaises(WorkError):
                path = self.root / name
                path.write_bytes(data)
                read_source(path)
        path = self.root / 'broken.docx'
        with zipfile.ZipFile(path, 'w') as docx:
            docx.writestr('word/document.xml', '<broken')
        with self.assertRaises(WorkError):
            read_source(path)

    def test_candidate_headings(self):
        valid = ['第一章', '字' * 20, '夜路★', '  日出  ']
        invalid = (['字' * 21, '', '  ', '】', '***', '★ ★']
                   + ['句尾' + char for char in '。！？!?…」』）)，,、：:']
                   + [char + '句首' for char in '「『（('])
        self.assertEqual(candidate_headings(valid + invalid + ['終章']), [0, 1, 2, 3, len(valid + invalid)])

    def test_text_hash(self):
        self.assertEqual(text_hash('abc'), 'a9993e364706')
        self.assertNotEqual(text_hash('稿'), text_hash('稿 '))


class WorksTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / 'works'
        self.works = Works(self.root)
        self.work = self.works.create('  故事  ', ['zh', 'ja'])['id']
        self.folder = self.root / self.work

    def import_text(self, text, name='稿.txt', headings=None):
        self.works.add_source(self.work, name, text.encode('utf-8'))
        return self.works.import_scenes(self.work, name, headings or [])

    def paragraphs(self, scene):
        return self.works.scene(self.work, scene)['paragraphs']

    def titles(self):
        return [row['title'] for row in self.works.get(self.work)['scenes']]

    def test_a_scenario_starts_with_its_parts_and_reads_as_one_text(self):
        made = self.works.create('霧之館', ['ja'], 'long', 'scenario')
        work = self.works.get(made['id'])
        # Written in Chinese for the keeper, with no length to hold it to; a blank scene for each part.
        self.assertEqual((work['kind'], work.get('players'), work['target'], work.get('length')), ('scenario', None, ['zh'], None))
        self.assertEqual([s['title'] for s in work['scenes']],
                         ['給玩家的導入', '真相', '登場人物', '場景', '線索鏈', '結局', '主持提醒'])
        self.assertEqual(self.works.scenario_text(made['id']), '')
        first, truth = (s['id'] for s in work['scenes'][:2])
        self.works.append(made['id'], truth, ['管理員是犯人。', '- 他想把館燒掉。'], 'user')
        self.works.append(made['id'], first, ['兩人收到一封信。'], 'user')
        # A part with nothing written is left out; a paragraph is a line.
        self.assertEqual(self.works.scenario_text(made['id']),
                         '# 霧之館\n\n## 給玩家的導入\n兩人收到一封信。\n\n## 真相\n管理員是犯人。\n- 他想把館燒掉。\n')
        self.assertEqual(sorted(row.get('kind') or '' for row in self.works.list()), ['', 'scenario'])
        with self.assertRaises(WorkError):
            self.works.create('不行', ['zh'], '', 'novel')
        # How many it is for is settled while it is written: a number, a range, or not yet again.
        self.assertEqual(self.works.update(made['id'], players={'min': 1, 'max': 4})['players'], {'min': 1, 'max': 4})
        self.assertEqual(self.works.update(made['id'], title='霧之館・改')['players'], {'min': 1, 'max': 4})
        self.assertNotIn('players', self.works.update(made['id'], players={}))
        for bad in ({'min': 2, 'max': 1}, {'min': 0, 'max': 1}, {'min': 1, 'max': 7}, {'min': '1', 'max': 2}, [1]):
            with self.assertRaises(WorkError):
                self.works.update(made['id'], players=bad)
        with self.assertRaises(WorkError):
            self.works.update(self.work, players={'min': 1, 'max': 1})

    def test_paragraphs_that_stand_together_are_taken_out_at_once_and_can_be_put_back(self):
        made = self.works.create('刪', ['zh'])
        scene = self.works.new_scene(made['id'], '一')
        ids = [p['id'] for p in self.works.append(made['id'], scene, ['甲', '乙', '丙', '丁'], 'user')['paragraphs']]
        with self.assertRaises(WorkError):
            self.works.remove_span(made['id'], scene, [ids[0], ids[3]])
        left = self.works.remove_span(made['id'], scene, ids[1:3])
        self.assertEqual(([p['zh'] for p in left['paragraphs']], [p['zh'] for p in left['removed']]), (['甲', '丁'], ['乙', '丙']))
        back = self.works.restore_removed(made['id'], scene, ids[1])
        self.assertEqual([p['zh'] for p in back['paragraphs']], ['甲', '乙', '丁'])

    def test_create_update_get_and_list(self):
        self.assertRegex(self.work, r'^\d{8}-[0-9a-f]{6}$')
        self.assertEqual(self.works.get(self.work)['target'], ['ja', 'zh'])
        self.assertEqual(self.works.get(self.work)['title'], '故事')
        self.assertEqual(self.works.get(self.work)['next_scene'], 1)
        self.assertEqual(list((self.folder / 'bible').iterdir()), [])
        self.assertEqual(self.works.bible(self.work, 'summary.md'), '')
        for title, target in [(' ', ['ja']), ('過' * 81, ['ja']), ('作品', []), ('作品', ['en'])]:
            with self.subTest(title=title, target=target), self.assertRaises(WorkError):
                self.works.create(title, target)

        ident, = self.import_text('原稿第一段\n原稿第二段')
        first, _ = self.paragraphs(ident)
        self.assertTrue(self.works.set_ja(self.work, ident, first['id'], '翻訳', text_hash(first['zh'])))
        changed = self.works.rename_scene(self.work, ident, '  新場景　')
        self.assertEqual(changed['title'], '新場景')
        self.works.set_summary(self.work, ident, '場景摘要')
        broken = self.root / '19000101-aaaaaa'
        broken.mkdir()
        (broken / 'work.json').write_bytes(b'{')
        other = self.works.create('另一部', ['zh'])
        with patch('cowrite_store.time.strftime', return_value='2099-01-01 00:00:00'):
            changed = self.works.update(self.work, title='  新書名  ', target=['zh'])
        self.assertEqual(changed['scenes'], [{'id': ident, 'title': '新場景', 'summary': '場景摘要',
                                              'paragraphs': 2, 'translated': 1, 'zh': 10, 'ja': 2, 'zh_ja': 5}])
        # Spaces and line breaks are not counted; punctuation is.
        self.assertEqual(cowrite_store._lengths({'paragraphs': [{'zh': '　他說： 好。\n', 'ja': '', 'ja_of': ''}]}),
                         {'zh': 5, 'ja': 0, 'zh_ja': 0})
        self.assertEqual(changed, self.works.get(self.work))
        first, second = self.works.list()
        self.assertEqual(first, {'id': self.work, 'title': '新書名', 'target': ['zh'],
                                 'created': changed['created'], 'updated': '2099-01-01 00:00:00',
                                 'scenes': 1, 'volumes': 1, 'paragraphs': 2, 'translated': 1})
        self.assertEqual(second['id'], other['id'])

    def test_source_upload_preserves_bytes_and_kind(self):
        data = docx_bytes()
        result = self.works.add_source(self.work, r'local\原稿.docx', data)
        self.assertEqual(result, {'name': '原稿.docx', 'kind': '', 'lines': 5,
                                  'candidates': [{'line': i, 'text': line} for i, line in enumerate(
                                      ['瑟西 來了', '第二行', '第三行', '表格', '最後'])],
                                  'preview': ['瑟西 來了', '第二行', '第三行', '表格', '最後']})
        self.assertEqual((self.folder / 'source' / '原稿.docx').read_bytes(), data)
        self.works.mark_reference(self.work, '原稿.docx')
        self.assertEqual(self.works.add_source(self.work, '原稿.docx', data)['kind'], 'reference')
        with self.assertRaises(WorkError):
            self.works.add_source(self.work, '原稿.docx', b'not a docx')
        self.assertEqual((self.folder / 'source' / '原稿.docx').read_bytes(), data)
        txt = ' 開頭\r\n\r\n第二段\r\n'.encode('utf-8-sig')
        self.works.add_source(self.work, '正文.txt', txt)
        self.assertEqual((self.folder / 'source' / '正文.txt').read_bytes(), txt)
        self.assertEqual(self.works.source_lines(self.work, '正文.txt'), ['開頭', '第二段'])
        self.assertEqual(self.works.source_text(self.work, '正文.txt'), '開頭\n第二段')
        self.assertEqual(self.works.sources(self.work), [{'name': '原稿.docx', 'kind': 'reference', 'lines': 5},
                                                         {'name': '正文.txt', 'kind': '', 'lines': 2}])
        with self.assertRaises(WorkError):
            self.works.add_source(self.work, '大檔.txt', b'x' * (MAX_SOURCE_BYTES + 1))

    def test_import_scenes_with_headings_and_preamble(self):
        scenes = self.import_text('獨白。\n第一場\n正文一。\n第二場\n第三場\n正文三。', headings=[
            {'line': 4, 'title': '  尾聲　'}, {'line': 3, 'title': ''}, {'line': 1},
        ])
        self.assertEqual(scenes, ['s001', 's002', 's003', 's004'])
        self.assertEqual(self.titles(), ['稿', '第一場', '第二場', '尾聲'])
        self.assertEqual([[p['zh'] for p in self.paragraphs(ident)] for ident in scenes],
                         [['獨白。'], ['正文一。'], [], ['正文三。']])
        self.assertEqual(self.works.sources(self.work)[0]['kind'], 'text')

    def test_import_without_headings_including_empty_document(self):
        first, = self.import_text('第一行\n\n第二行')
        empty, = self.import_text('\n  ', '空白.txt')
        self.assertEqual(self.titles(), ['稿', '空白'])
        self.assertEqual([p['zh'] for p in self.paragraphs(first)], ['第一行', '第二行'])
        self.assertEqual(self.paragraphs(empty), [])

    def test_invalid_headings_leave_source_and_scenes_alone(self):
        self.works.add_source(self.work, '稿.txt', b'first\nsecond')
        for headings in ([{'line': -1}], [{'line': 2}], [{'line': True}], [{'line': 0}, {'line': 0}],
                         [{'line': 1, 'title': '字' * 61}], [{'line': 1, 'title': 4}]):
            with self.subTest(headings=headings), self.assertRaises(WorkError):
                self.works.import_scenes(self.work, '稿.txt', headings)
        self.assertEqual(self.works.get(self.work)['next_scene'], 1)
        self.assertEqual(self.works.sources(self.work)[0]['kind'], '')
        self.assertEqual(self.titles(), [])

    def test_reimport_replaces_in_place_with_new_ids(self):
        lead, = self.import_text('序幕', '序.txt')
        old = self.import_text('一\n段落甲\n二\n段落乙', headings=[{'line': 0}, {'line': 2}])
        tail, = self.import_text('後記', '後.txt')
        self.works.reorder_scenes(self.work, [lead, old[0], tail, old[1]])
        with self.assertRaises(WorkError):
            self.works.import_scenes(self.work, '稿.txt', [])
        self.assertEqual(self.titles(), ['序', '一', '後', '二'])
        refreshed = self.works.add_source(self.work, '稿.txt', '全新稿件'.encode('utf-8'))
        self.assertEqual(refreshed['kind'], 'text')
        new, = self.works.import_scenes(self.work, '稿.txt', [], replace=True)
        self.assertEqual(new, 's005')
        self.assertEqual([row['id'] for row in self.works.get(self.work)['scenes']], [lead, new, tail])
        self.assertEqual([p['zh'] for p in self.paragraphs(new)], ['全新稿件'])
        for ident in old:
            with self.assertRaises(KeyError):
                self.works.scene(self.work, ident)
            self.assertFalse((self.folder / 'scenes' / f'{ident}.json').exists())

    def volumes(self):
        return [(row['title'], row['scenes']) for row in self.works.get(self.work)['volumes']]

    def source(self, name, text):
        self.works.add_source(self.work, name, text.encode('utf-8'))

    def test_volumes_follow_imports_and_can_be_started_renamed_and_merged(self):
        self.assertEqual(self.works.get(self.work)['volumes'], [])
        a, b = self.import_text('一\n甲\n二\n乙', '第一卷.txt', [{'line': 0}, {'line': 2}])
        self.assertEqual(self.volumes(), [('第一卷', 2)])
        c, = self.import_text('丙', '續.txt')
        self.assertEqual(self.volumes(), [('第一卷', 3)])
        self.source('第二卷.txt', '丁')
        d, = self.works.import_scenes(self.work, '第二卷.txt', [], volume='new', volume_title=' 下卷 ')
        self.source('補.txt', '戊')
        e, = self.works.import_scenes(self.work, '補.txt', [], volume='v01')
        self.assertEqual([row['id'] for row in self.works.get(self.work)['scenes']], [a, b, c, e, d])
        self.assertEqual(self.volumes(), [('第一卷', 4), ('下卷', 1)])
        self.assertEqual(self.works.list()[0]['volumes'], 2)
        self.source('錯.txt', '己')
        with self.assertRaises(WorkError):
            self.works.import_scenes(self.work, '錯.txt', [], volume='v09')

        rows = self.works.start_volume(self.work, b, '中卷')
        self.assertEqual([(row['id'], row['title'], row['first'], row['scenes']) for row in rows],
                         [('v01', '第一卷', a, 1), ('v03', '中卷', b, 3), ('v02', '下卷', d, 1)])
        for scene in (a, b):
            with self.assertRaises(WorkError):
                self.works.start_volume(self.work, scene, '重複')
        with self.assertRaises(WorkError):
            self.works.start_volume(self.work, c, '  ')
        new = self.works.split_scene(self.work, c, self.works.insert_after(self.work, c, None, '前', 'user')
                                     ['paragraphs'][1]['id'], '切出來')
        self.assertEqual(self.volumes(), [('第一卷', 1), ('中卷', 4), ('下卷', 1)])
        self.assertEqual(self.works.rename_volume(self.work, 'v03', ' 二 ')[1]['title'], '二')
        self.works.merge_volume(self.work, 'v03')
        self.assertEqual(self.volumes(), [('第一卷', 5), ('下卷', 1)])
        with self.assertRaises(WorkError):
            self.works.merge_volume(self.work, 'v01')
        with self.assertRaises(KeyError):
            self.works.merge_volume(self.work, 'v03')

        self.source('第二卷.txt', '頭\n丁\n尾\n庚')
        self.works.import_scenes(self.work, '第二卷.txt', [{'line': 0}, {'line': 2}], replace=True)
        self.assertEqual(self.volumes(), [('第一卷', 5), ('下卷', 2)])
        result = self.works.export(self.work, 'zh')
        self.assertEqual(result['files'], ['01-第一卷/001-一.txt', '01-第一卷/002-二.txt', '01-第一卷/003-續.txt',
                                           '01-第一卷/004-切出來.txt', '01-第一卷/005-補.txt',
                                           '02-下卷/001-頭.txt', '02-下卷/002-尾.txt'])
        self.assertEqual((Path(result['folder']) / '02-下卷' / '002-尾.txt').read_text(encoding='utf-8'), '尾\n\n庚\n')
        combined = (self.folder / 'export' / '故事.txt').read_text(encoding='utf-8')
        self.assertTrue(combined.startswith('第一卷\n\n\n一\n\n甲\n\n\n二'))
        self.assertIn('補\n\n戊\n\n\n下卷\n\n\n頭\n\n丁\n\n\n尾\n\n庚\n', combined)
        self.assertEqual(new, 's006')

    def test_a_deleted_scene_takes_its_files_and_hands_its_volume_on(self):
        a, b, c = self.import_text('一\n甲\n二\n乙\n三\n丙', '第一卷.txt', [{'line': 0}, {'line': 2}, {'line': 4}])
        self.works.start_volume(self.work, c, '下卷')
        lines = self.folder / 'lines' / f'{a}.json'
        lines.parent.mkdir()
        lines.write_text('{}', encoding='utf-8')
        # The volume that opened with the scene opens with the one after it.
        self.assertEqual(self.works.delete_scene(self.work, a), [b, c])
        self.assertEqual([(v['title'], v['first'], v['scenes']) for v in self.works.get(self.work)['volumes']],
                         [('第一卷', b, 1), ('下卷', c, 1)])
        self.assertFalse(lines.exists() or (self.folder / 'scenes' / f'{a}.json').exists())
        with self.assertRaises(KeyError):
            self.works.delete_scene(self.work, a)
        # A volume whose only scene goes is gone; the next volume is not swallowed by it.
        self.works.delete_scene(self.work, b)
        self.assertEqual(self.volumes(), [('下卷', 1)])
        self.works.delete_scene(self.work, c)
        self.assertEqual((self.works.get(self.work)['scenes'], self.works.get(self.work)['volumes']), ([], []))
        self.assertEqual(self.works.new_scene(self.work, '重新開始'), 's004')

    def test_an_empty_scene_goes_in_after_the_one_named_and_stays_in_its_volume(self):
        a, b = self.import_text('一\n甲\n二\n乙', '第一卷.txt', [{'line': 0}, {'line': 2}])
        self.works.start_volume(self.work, b, '下卷')
        new = self.works.new_scene(self.work, ' 插進來 ', a)
        last = self.works.new_scene(self.work, '最後')
        self.assertEqual([row['id'] for row in self.works.get(self.work)['scenes']], [a, new, b, last])
        self.assertEqual(self.volumes(), [('第一卷', 2), ('下卷', 2)])
        self.assertEqual((self.titles()[1], self.paragraphs(new)), ('插進來', []))
        with self.assertRaises(KeyError):
            self.works.new_scene(self.work, '沒有這場', 's099')
        with self.assertRaises(WorkError):
            self.works.new_scene(self.work, '壞編號', '../x')
        self.assertEqual(self.works.get(self.work)['next_scene'], 5)

    def test_a_scene_moves_one_place_and_crosses_into_the_next_volume_at_the_edge(self):
        a, b, c = self.import_text('一\n甲\n二\n乙\n三\n丙', '第一卷.txt', [{'line': 0}, {'line': 2}, {'line': 4}])
        self.works.start_volume(self.work, c, '下卷')
        order = lambda: [row['id'] for row in self.works.get(self.work)['scenes']]
        firsts = lambda: [(v['title'], v['first'], v['scenes']) for v in self.works.get(self.work)['volumes']]
        # Inside a volume the two scenes change places, and the volume opens with whichever is first now.
        self.assertEqual(self.works.move_scene(self.work, b, True), [b, a, c])
        self.assertEqual(firsts(), [('第一卷', b, 2), ('下卷', c, 1)])
        # At the edge it stays put in the manuscript and joins the other volume.
        self.works.move_scene(self.work, a, False)
        self.assertEqual((order(), firsts()), ([b, a, c], [('第一卷', b, 1), ('下卷', a, 2)]))
        self.works.move_scene(self.work, a, True)
        self.assertEqual((order(), firsts()), ([b, a, c], [('第一卷', b, 2), ('下卷', c, 1)]))
        # The only scene of a volume takes the volume with it when it leaves.
        self.works.move_scene(self.work, c, True)
        self.assertEqual((order(), firsts()), ([b, a, c], [('第一卷', b, 3)]))
        self.works.move_scene(self.work, c, True)
        self.assertEqual(order(), [b, c, a])
        for scene, up in ((b, True), (a, False)):
            with self.assertRaises(WorkError):
                self.works.move_scene(self.work, scene, up)
        with self.assertRaises(KeyError):
            self.works.move_scene(self.work, 's099', True)
        self.assertEqual(self.paragraphs(c)[0]['zh'], '丙')

    def test_work_from_before_volumes_is_one_volume_named_after_its_manuscript(self):
        self.source('設定.txt', '設定')
        self.works.mark_reference(self.work, '設定.txt')
        scene, = self.import_text('甲')
        path = self.folder / 'work.json'
        work = json.loads(path.read_text(encoding='utf-8'))
        del work['volumes']
        atomic_json(path, work, indent=1)
        self.assertEqual(self.works.get(self.work)['volumes'],
                         [{'id': 'v01', 'title': '稿', 'first': scene, 'scenes': 1}])
        self.assertEqual(self.works.export(self.work, 'zh')['files'], ['001-稿.txt'])

    def test_replace_span_edit_split_merge_and_order_validation(self):
        scene, = self.import_text('原文\n第二段\n第三段')
        first, second, third = [p['id'] for p in self.paragraphs(scene)]
        edit = self.works.replace_span(self.work, scene, [first], ['  修改　'], 'user')
        paragraph = edit['paragraphs'][0]
        self.assertEqual(paragraph['id'], first)
        self.assertEqual(paragraph['zh'], '修改')
        revision, = paragraph['versions']
        self.assertEqual((revision['zh'], revision['by']), ('原文', 'user'))
        self.assertRegex(revision['at'], r'^\d{4}-\d\d-\d\d \d\d:\d\d$')
        self.assertEqual(self.works.replace_span(self.work, scene, [first], ['修改'], 'user'), edit)

        split = self.works.replace_span(self.work, scene, [first], ['拆開前', '拆開後'], 'sersi')
        inserted = split['paragraphs'][1]
        self.assertRegex(inserted['id'], r'^p[0-9a-f]{8}$')
        self.assertEqual((inserted['zh'], inserted['ja_state'], inserted['versions']), ('拆開後', 'none', []))
        for ids in ([first, second], [second, inserted['id']], [first, first]):
            with self.subTest(ids=ids), self.assertRaises(WorkError):
                self.works.replace_span(self.work, scene, ids, ['合併'], 'user')
        self.assertEqual(self.works.scene(self.work, scene), split)

        merged = self.works.replace_span(self.work, scene, [inserted['id'], second], ['合併'], 'user')
        self.assertEqual([(p['id'], p['zh']) for p in merged['paragraphs']],
                         [(first, '拆開前'), (inserted['id'], '合併'), (third, '第三段')])
        self.assertEqual([(p['id'], p['after']) for p in merged['removed']], [(second, inserted['id'])])

    def test_translation_race_and_restore_version(self):
        scene, = self.import_text('原文')
        paragraph, = self.paragraphs(scene)
        ident = paragraph['id']
        original_hash = text_hash('原文')
        self.assertTrue(self.works.set_ja(self.work, scene, ident, '最初の訳', original_hash))
        self.assertEqual(self.paragraphs(scene)[0]['ja_state'], 'fresh')
        self.assertEqual(self.works.get(self.work)['scenes'][0]['translated'], 1)
        updated = self.works.replace_span(self.work, scene, [ident], ['新版'], 'user')['paragraphs'][0]
        self.assertEqual((updated['ja'], updated['ja_of'], updated['ja_state']), ('最初の訳', original_hash, 'stale'))
        self.assertFalse(self.works.set_ja(self.work, scene, ident, '遅れた訳', original_hash))
        self.assertEqual(self.paragraphs(scene)[0], updated)
        self.assertEqual(self.works.list()[0]['translated'], 0)
        restored = self.works.restore_version(self.work, scene, ident, 0, 'sersi')['paragraphs'][0]
        self.assertEqual((restored['zh'], restored['ja_state']), ('原文', 'fresh'))
        self.assertEqual([(v['zh'], v['by']) for v in restored['versions']], [('原文', 'user'), ('新版', 'sersi')])
        path = self.folder / 'scenes' / f'{scene}.json'
        disk = json.loads(path.read_text(encoding='utf-8'))
        self.assertNotIn('ja_state', disk['paragraphs'][0])
        for index in (-1, 2, True):
            with self.subTest(index=index), self.assertRaises(WorkError):
                self.works.restore_version(self.work, scene, ident, index, 'user')

    def test_version_cap(self):
        scene, = self.import_text('0')
        ident = self.paragraphs(scene)[0]['id']
        for number in range(1, 14):
            self.works.replace_span(self.work, scene, [ident], [str(number)], 'user')
        self.assertEqual(VERSIONS, 10)
        paragraph = self.paragraphs(scene)[0]
        self.assertEqual(paragraph['zh'], '13')
        self.assertEqual([v['zh'] for v in paragraph['versions']], [str(n) for n in range(3, 13)])

    def test_insert_remove_and_restore_with_or_without_predecessor(self):
        scene, = self.import_text('第一段\n第二段\n第三段')
        first, second, third = [p['id'] for p in self.paragraphs(scene)]
        inserted = self.works.insert_after(self.work, scene, None, '  開場  ', 'user')['paragraphs'][0]
        self.assertEqual(inserted['zh'], '開場')
        result = self.works.remove(self.work, scene, second)
        self.assertEqual(result['removed'][0]['after'], first)
        self.assertEqual([p['id'] for p in result['paragraphs']], [inserted['id'], first, third])
        restored = self.works.restore_removed(self.work, scene, second)
        self.assertEqual([p['id'] for p in restored['paragraphs']], [inserted['id'], first, second, third])
        self.assertEqual(restored['removed'], [])
        self.assertNotIn('after', restored['paragraphs'][2])
        self.works.remove(self.work, scene, second)
        self.works.remove(self.work, scene, first)
        self.works.remove(self.work, scene, inserted['id'])
        restored = self.works.restore_removed(self.work, scene, second)
        self.assertEqual([p['id'] for p in restored['paragraphs']], [third, second])
        restored = self.works.restore_removed(self.work, scene, inserted['id'])
        self.assertEqual([p['id'] for p in restored['paragraphs']], [third, second, inserted['id']])

    def test_removed_cap_keeps_newest_fifty(self):
        scene, = self.import_text('\n'.join(map(str, range(53))))
        ids = [p['id'] for p in self.paragraphs(scene)]
        result = self.works.replace_span(self.work, scene, ids, ['合併稿'], 'user')
        self.assertEqual([p['id'] for p in result['removed']], ids[-50:])

    def test_a_scene_can_be_sent_back_for_translation(self):
        scene, = self.import_text('一\n二')
        first, second = self.paragraphs(scene)
        self.assertTrue(self.works.set_ja(self.work, scene, first['id'], '一つ', text_hash('一')))
        view = self.works.expire_ja(self.work, scene)
        self.assertEqual([(p['ja'], p['ja_state']) for p in view['paragraphs']], [('一つ', 'stale'), ('', 'none')])
        self.assertEqual(self.works.get(self.work)['scenes'][0]['translated'], 0)
        self.assertTrue(self.works.set_ja(self.work, scene, first['id'], 'ひとつ', text_hash('一')))
        self.assertEqual(self.paragraphs(scene)[0]['ja_state'], 'fresh')
        self.assertTrue(self.works.set_ja(self.work, scene, second['id'], '二つ', text_hash('二')))
        view = self.works.expire_ja(self.work, scene, [second['id'], 'p00000000'])
        self.assertEqual([p['ja_state'] for p in view['paragraphs']], ['fresh', 'stale'])
        self.assertEqual([p['ja_state'] for p in self.works.expire_ja(self.work, scene, [])['paragraphs']], ['fresh', 'stale'])
        with self.assertRaises(KeyError):
            self.works.expire_ja(self.work, 's999')

    def test_the_posting_sheet_keeps_to_the_limits_of_the_form(self):
        self.import_text('開頭\n一')
        self.assertIsNone(self.works.submission(self.work))
        self.assertEqual(self.works.export(self.work, 'ja')['submission'], '')
        with self.assertRaises(WorkError):
            self.works.export_submission(self.work)
        sheet = {'title': ' チクタクさん ', 'catch': '古いパソコンが返事をした。', 'intro': '一行目\n二行目', 'genre': 'ホラー',
                 'ratings': ['暴力描写有り', '残酷描写有り'], 'tags': ['AI', '現代ホラー'], 'zh': '書名：滴答人'}
        kept = self.works.write_submission(self.work, sheet)
        self.assertEqual((kept['title'], kept['ratings']), ('チクタクさん', ['残酷描写有り', '暴力描写有り']))
        self.assertEqual(self.works.submission(self.work), kept)
        for wrong in ({'catch': 'あ' * 36}, {'genre': '恐怖'}, {'ratings': ['R18']}, {'tags': ['あ'] * 2},
                      {'tags': [str(n) for n in range(9)]}, {'tags': ['あ' * 21]}, {'tags': ['現代 ホラー']}, {'title': ''}):
            with self.assertRaises(WorkError, msg=wrong):
                self.works.write_submission(self.work, {**sheet, **wrong})
        self.assertEqual(self.works.submission(self.work), kept)
        # It can be written out on its own, with no manuscript exported.
        alone = Path(self.works.export_submission(self.work))
        self.assertEqual((alone.name, alone.parent.name), ('投稿資料.txt', 'export'))
        self.assertIn('【小説タイトル】\nチクタクさん\n', alone.read_text(encoding='utf-8'))
        # It goes out beside the Japanese manuscript, a field under each of the form's own labels.
        result = self.works.export(self.work, 'ja')
        text = Path(result['submission']).read_text(encoding='utf-8')
        self.assertEqual(Path(result['submission']).parent, Path(result['folder']).parent)
        self.assertIn('【キャッチコピー】\n古いパソコンが返事をした。\n', text)
        self.assertIn('【タグ】\nAI\n現代ホラー\n', text)
        self.assertEqual(self.works.export(self.work, 'zh')['submission'], '')
        # How far an AI wrote it is declared as a tag of its own, which counts among the eight.
        self.assertEqual(kept['ai'], '')
        seven = [str(n) for n in range(7)]
        for wrong in ({'ai': 'AI利用'}, {'ai': 'AI本文利用', 'tags': seven + ['8']}, {'tags': ['AI補助利用']}):
            with self.assertRaises(WorkError, msg=wrong):
                self.works.write_submission(self.work, {**sheet, **wrong})
        self.works.write_submission(self.work, {**sheet, 'ai': 'AI本文利用', 'tags': seven})
        text = Path(self.works.export(self.work, 'ja')['submission']).read_text(encoding='utf-8')
        self.assertIn('\n6\nAI本文利用\n', text)

    def test_the_japanese_manuscript_goes_under_japanese_titles(self):
        first, second = self.import_text('開頭\n一\n結尾\n二', headings=[{'line': 0}, {'line': 2}])
        self.assertEqual([r['id'] for r in self.works.untitled(self.work)], [first, second])
        self.assertTrue(self.works.set_title_ja(self.work, first, ' 始まり ', text_hash('開頭')))
        self.assertEqual(self.works.scene(self.work, first)['title_ja'], '始まり')
        self.assertEqual([r['id'] for r in self.works.untitled(self.work)], [second])
        result = self.works.export(self.work, 'ja')
        self.assertEqual((result['files'], result['untitled']), (['001-始まり.txt', '002-結尾.txt'], ['結尾']))
        self.assertTrue((Path(result['folder']) / '001-始まり.txt').read_text(encoding='utf-8').startswith('始まり\n'))
        zh = self.works.export(self.work, 'zh')
        self.assertEqual((zh['files'], zh['untitled']), (['001-開頭.txt', '002-結尾.txt'], []))
        # A new title, or the scene sent back for translation, leaves the old Japanese title behind.
        self.works.rename_scene(self.work, first, '序幕')
        self.assertEqual(self.works.scene(self.work, first)['title_ja'], '')
        self.assertFalse(self.works.set_title_ja(self.work, first, '始まり', text_hash('開頭')))
        self.assertTrue(self.works.set_title_ja(self.work, first, '序幕', text_hash('序幕')))
        self.works.expire_ja(self.work, first, [])
        self.assertEqual(self.works.scene(self.work, first)['title_ja'], '序幕')
        self.works.expire_ja(self.work, first)
        self.assertEqual([r['id'] for r in self.works.untitled(self.work)], [first, second])
        # He can write it himself, and take it away again to have it translated.
        self.assertEqual(self.works.write_title_ja(self.work, second, ' 終幕 ')['title_ja'], '終幕')
        self.assertEqual(self.works.export(self.work, 'ja')['untitled'], ['序幕'])
        self.assertEqual(self.works.write_title_ja(self.work, second, '  ')['title_ja'], '')
        self.assertEqual([r['id'] for r in self.works.untitled(self.work)], [first, second])
        for bad in (None, '字' * 61):
            with self.subTest(bad=bad), self.assertRaises(WorkError):
                self.works.write_title_ja(self.work, second, bad)

    def test_split_scene_and_reorder(self):
        scene, = self.import_text('一\n二\n三')
        end, = self.import_text('結尾', '結尾.txt')
        original = self.paragraphs(scene)
        self.works.set_summary(self.work, scene, '場景摘要')
        self.works.set_ja(self.work, scene, original[1]['id'], '二つ', text_hash('二'))
        with self.assertRaises(WorkError):
            self.works.split_scene(self.work, scene, original[0]['id'], '開頭')
        new = self.works.split_scene(self.work, scene, original[1]['id'], '  後半  ')
        self.assertEqual(new, 's003')
        self.assertEqual(self.titles(), ['稿', '後半', '結尾'])
        previous = self.works.scene(self.work, scene)
        self.assertEqual(previous['paragraphs'], original[:1])
        self.assertEqual(previous['summary'], '場景摘要')
        following = self.works.scene(self.work, new)
        self.assertEqual([p['id'] for p in following['paragraphs']], [p['id'] for p in original[1:]])
        self.assertEqual(following['paragraphs'][0]['ja_state'], 'fresh')
        self.assertEqual((following['source'], following['summary']), ('稿.txt', ''))
        for order in ([scene, new], [scene, end, end], [scene, end, 's099'], [scene, end, '../x']):
            with self.subTest(order=order), self.assertRaises(WorkError):
                self.works.reorder_scenes(self.work, order)
        self.assertEqual(self.works.reorder_scenes(self.work, [end, new, scene]), [end, new, scene])
        self.assertEqual(self.titles(), ['結尾', '後半', '稿'])

    def test_bible_entries_append_and_alias_relevance(self):
        self.assertEqual(BIBLE_FILES, ('summary.md', 'characters.md', 'world.md', 'timeline.md', 'outline.md', 'open.md',
                                       'core.md', 'beats.md'))
        characters = '前言\n## 瑟西·羅文·盧斯文（瑟西）\n原有設定。\n\n## 伊蕾／小蕾、蕾\n城主。\n'
        self.works.write_bible(self.work, 'characters.md', characters)
        self.works.add_entry(self.work, 'characters.md', '瑟西·羅文·盧斯文（瑟西）', '補充設定。')
        self.works.add_entry(self.work, 'characters.md', '賽恩 / 老賽', '隊長。')
        self.works.add_entry(self.work, 'world.md', '望海城（港城）', '靠海。')
        self.assertEqual(self.works.entries(self.work, 'characters.md'), [
            {'title': '瑟西·羅文·盧斯文（瑟西）', 'names': ['瑟西·羅文·盧斯文', '瑟西'],
             'body': '原有設定。\n\n補充設定。'},
            {'title': '伊蕾／小蕾、蕾', 'names': ['伊蕾', '小蕾'], 'body': '城主。'},
            {'title': '賽恩 / 老賽', 'names': ['賽恩', '老賽'], 'body': '隊長。'},
        ])
        self.assertTrue(self.works.bible(self.work, 'characters.md').startswith('前言\n'))
        match = '## 瑟西·羅文·盧斯文（瑟西）\n原有設定。\n\n補充設定。'
        self.assertEqual(self.works.relevant(self.work, '港城裡遇見瑟西'), match + '\n\n## 望海城（港城）\n靠海。')
        self.assertEqual(self.works.relevant(self.work, '港城裡遇見瑟西', limit=len(match)), match)
        self.assertEqual(self.works.relevant(self.work, '港城裡遇見瑟西', limit=len(match) - 1), '')
        with self.assertRaises(WorkError):
            self.works.add_entry(self.work, 'summary.md', '摘要', '不能用這個方法。')
        with self.assertRaises(WorkError):
            self.works.write_bible(self.work, 'world.md', '字' * 400_001)
        self.assertEqual(self.works.glossary(self.work), '')
        self.works.write_glossary(self.work, '# 術語\n港城 / 港町\n')
        self.assertEqual(self.works.glossary(self.work), '# 術語\n港城 / 港町\n')

    def test_export_zh_and_ja(self):
        scene, empty = self.import_text('第一場\n新譯\n未譯\n原稿\n終場', headings=[{'line': 0}, {'line': 4}])
        self.works.update(self.work, title='全/書')
        title = '開/頭?:' + '字' * 45 + '\t尾'
        self.works.rename_scene(self.work, scene, title)
        first, second, third = self.paragraphs(scene)
        self.works.set_ja(self.work, scene, first['id'], '新しい訳\r\n続き', text_hash(first['zh']))
        self.works.set_ja(self.work, scene, third['id'], '前の訳', text_hash(third['zh']))
        self.works.replace_span(self.work, scene, [third['id']], ['改稿'], 'user')

        result = self.works.export(self.work, 'zh')
        zh_folder = Path(result['folder'])
        self.assertEqual(zh_folder, self.folder / 'export' / 'zh')
        self.assertTrue(zh_folder.is_absolute())
        self.assertEqual(result['files'], ['001-開_頭__' + '字' * 35 + '.txt', '002-終場.txt'])
        self.assertEqual(result['missing'], [])
        zh = f'{title}\n\n新譯\n\n未譯\n\n改稿'
        self.assertEqual((zh_folder / result['files'][0]).read_bytes(), (zh + '\n').encode('utf-8'))
        self.assertEqual((zh_folder / result['files'][1]).read_bytes(), '終場\n\n'.encode('utf-8'))
        combined = self.folder / 'export' / '全_書.txt'
        self.assertEqual(combined.read_bytes(), (zh + '\n\n\n終場\n').encode('utf-8'))

        result = self.works.export(self.work, 'ja')
        ja_folder = Path(result['folder'])
        self.assertEqual(ja_folder, self.folder / 'export' / 'ja')
        self.assertEqual(result['missing'], [
            {'scene': scene, 'title': title, 'paragraph': second['id'], 'state': 'none'},
            {'scene': scene, 'title': title, 'paragraph': third['id'], 'state': 'stale'},
        ])
        self.assertEqual((ja_folder / result['files'][0]).read_bytes(),
                         f'{title}\n\n新しい訳\n続き\n'.encode('utf-8'))
        self.assertTrue((ja_folder / '002-終場.txt').exists())
        (ja_folder / '舊檔.txt').write_bytes(b'old')
        self.works.reorder_scenes(self.work, [empty, scene])
        updated = self.works.export(self.work, 'ja')
        self.assertEqual(updated['files'][0], '001-終場.txt')
        self.assertEqual(sorted(path.name for path in ja_folder.iterdir()), updated['files'])
        self.assertEqual(len(list(zh_folder.iterdir())), 2)
        self.assertTrue(combined.exists())

    def test_bad_ids_and_names_and_missing_entities(self):
        scene, = self.import_text('原稿')
        for value in ('../x', 'a/b', '', r'a\b', r'C:\x', '/x'):
            with self.subTest(value=value):
                for call in (lambda: self.works.get(value), lambda: self.works.scene(self.work, value),
                             lambda: self.works.source_lines(self.work, value),
                             lambda: self.works.bible(self.work, value),
                             lambda: self.works.remove(self.work, scene, value)):
                    with self.assertRaises(WorkError):
                        call()
        for filename in ('../x.txt', r'C:\稿.txt', '/稿.txt', '', '資料夾/'):
            with self.subTest(filename=filename), self.assertRaises(WorkError):
                self.works.add_source(self.work, filename, b'')
        for call in (lambda: self.works.get('19000101-ffffff'), lambda: self.works.scene(self.work, 's999'),
                     lambda: self.works.source_lines(self.work, '不存在.txt'),
                     lambda: self.works.remove(self.work, scene, 'p00000000')):
            with self.assertRaises(KeyError):
                call()

    def test_concurrent_inserts_are_not_lost(self):
        scene, = self.import_text('原稿')

        def insert(number):
            self.works.insert_after(self.work, scene, None, f'插入 {number}', 'user')

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(insert, range(12)))
        paragraphs = self.paragraphs(scene)
        self.assertEqual(len({p['id'] for p in paragraphs}), 13)
        self.assertEqual({p['zh'] for p in paragraphs}, {'原稿'} | {f'插入 {n}' for n in range(12)})

    def test_failed_metadata_write_restores_scene_source_and_export(self):
        scene, = self.import_text('開場\n原稿')
        original = self.works.scene(self.work, scene)
        export = self.works.export(self.work, 'zh')
        self.works.rename_scene(self.work, scene, '新標題')

        def fail_metadata(path, data, indent=None):
            if path.name == 'work.json':
                raise OSError('metadata write failed')
            atomic_json(path, data, indent=indent)

        with patch('cowrite_store.atomic_json', side_effect=fail_metadata):
            with self.assertRaises(OSError):
                self.works.split_scene(self.work, scene, original['paragraphs'][1]['id'], '後半')
            with self.assertRaises(OSError):
                self.works.import_scenes(self.work, '稿.txt', [], replace=True)
            with self.assertRaises(OSError):
                self.works.add_source(self.work, '稿.txt', b'new text')
            with self.assertRaises(OSError):
                self.works.export(self.work, 'zh')

        self.assertEqual(self.paragraphs(scene), original['paragraphs'])
        self.assertEqual(self.works.get(self.work)['next_scene'], 2)
        self.assertFalse((self.folder / 'scenes' / 's002.json').exists())
        self.assertEqual(self.works.source_lines(self.work, '稿.txt'), ['開場', '原稿'])
        self.assertEqual([file.name for file in Path(export['folder']).iterdir()], export['files'])
        self.assertEqual((self.folder / 'export' / '故事.txt').read_bytes(), '稿\n\n開場\n\n原稿\n'.encode('utf-8'))


class EntryEditTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.works = Works(Path(temporary.name) / 'works')
        self.work = self.works.create('故事', ['zh'])['id']
        self.works.write_bible(self.work, 'characters.md', '前言\n\n## 威廉\n舊的內容。\n\n## 瑟西\n咒鳥。\n')

    def test_a_book_marked_so_is_hung_on_every_new_work_with_the_fullest_cards(self):
        refs = lambda work: [(r['id'], r['owner'], r['upto']) for r in self.works.refs(work)]
        self.works.add_ref(self.work, 'lecture', '講座', '作者', 'claude', 'Claude')
        self.works.add_cards(self.work, 'lecture', [('冰山', '只寫露出水面的。')], 40)
        self.assertEqual((self.works.default_refs(), refs(self.works.create('之前', ['zh'])['id'])), ([], []))
        with self.assertRaises(KeyError):
            self.works.set_default_ref(self.work, 'nothing', True)
        self.works.set_default_ref(self.work, 'lecture', True)
        self.works.set_default_ref(self.work, 'lecture', True)
        self.assertEqual(self.works.default_refs(), [{'id': 'lecture', 'owner': 'claude'}])
        # A new work starts with the book as it is hung, and a copy of its cards.
        second = self.works.create('第二部', ['zh'])['id']
        self.assertEqual((refs(second), [c['title'] for c in self.works.ref_cards(second, 'lecture')]), ([('lecture', 'claude', 40)], ['冰山']))
        # The copy is its own: cards added there stay there, and of two works the further one is taken.
        self.works.add_cards(second, 'lecture', [('伏筆', '先埋再收。')], 90)
        self.assertEqual(len(self.works.ref_cards(self.work, 'lecture')), 1)
        third = self.works.create('第三部', ['zh'])['id']
        self.assertEqual((refs(third), len(self.works.ref_cards(third, 'lecture'))), ([('lecture', 'claude', 90)], 2))
        # Taken off one work it is still on the others, and the list of works is not disturbed.
        self.works.remove_ref(third, 'lecture')
        self.assertEqual((refs(third), refs(second), len(self.works.list())), ([], [('lecture', 'claude', 90)], 4))
        # Unmarked, the next work starts bare; another character's book of the same name is another book.
        self.works.set_default_ref(second, 'lecture', False)
        self.assertEqual((self.works.default_refs(), refs(self.works.create('第四部', ['zh'])['id'])), ([], []))

    def test_a_collection_of_cards_is_hung_as_a_copy_and_gains_the_new_ones_when_asked(self):
        shelf = self.works.compendia_dir
        self.assertEqual((shelf, self.works.compendia()), (self.works.root.parent / 'reference' / 'compendia', []))
        shelf.mkdir(parents=True)
        (shelf / 'mythos.md').write_text('# 神話圖鑑\n\n## 修格斯（ショゴス）\n外觀：黑色原生質。\n', encoding='utf-8')
        (shelf / 'empty.md').write_text('# 還沒有卡片\n', encoding='utf-8')
        self.assertEqual(self.works.compendia(), [{'id': 'mythos', 'title': '神話圖鑑', 'cards': 1}])
        with self.assertRaises(KeyError):
            self.works.add_compendium(self.work, 'empty')
        row = self.works.add_compendium(self.work, 'mythos')
        self.assertEqual((row['title'], row['owner'], row['kind']), ('神話圖鑑', '', 'compendium'))
        with self.assertRaises(WorkError):
            self.works.add_compendium(self.work, 'mythos')
        # She is handed the card when a name it goes by is used.
        cards, _ = self.works.relevant_refs(self.work, ['牠像ショゴス一樣'])
        self.assertEqual((cards[0]['書'], cards[0]['卡片']), ('神話圖鑑', ['## 修格斯（ショゴス）\n外觀：黑色原生質。']))
        # The copy is the work's own: what he changes stays, and only cards he has none of come in.
        self.works.write_ref(self.work, 'mythos', '## 修格斯（ショゴス）\n外觀：我改過的。\n')
        self.assertEqual((self.works.fresh_cards(self.work, 'mythos'), self.works.sync_compendium(self.work, 'mythos')), (0, 0))
        (shelf / 'mythos.md').write_text('# 神話圖鑑\n\n## 修格斯（ショゴス）\n外觀：黑色原生質。\n\n## 深潛者\n外觀：魚頭。\n', encoding='utf-8')
        self.assertEqual((self.works.fresh_cards(self.work, 'mythos'), self.works.sync_compendium(self.work, 'mythos')), (1, 1))
        self.assertEqual([(c['title'], c['body']) for c in self.works.ref_cards(self.work, 'mythos')],
                         [('修格斯（ショゴス）', '外觀：我改過的。'), ('深潛者', '外觀：魚頭。')])
        # A book is not a collection; and marked so, the collection starts every new work with its cards.
        self.works.add_ref(self.work, 'lecture', '講座', '作者', 'claude', 'Claude')
        with self.assertRaises(WorkError):
            self.works.sync_compendium(self.work, 'lecture')
        self.works.set_default_ref(self.work, 'mythos', True)
        # Its card comes before a book's card of the same name, whichever was hung first, and is
        # the one kept when there is room for only one.
        third = self.works.create('先掛書', ['zh'])['id']
        self.works.remove_ref(third, 'mythos')
        self.works.add_ref(third, 'lecture', '講座', '作者', 'claude', 'Claude')
        self.works.add_cards(third, 'lecture', [('深潛者', '作者的解讀。')], 9)
        self.works.add_compendium(third, 'mythos')
        self.assertEqual([c['書'] for c in self.works.relevant_refs(third, ['深潛者上岸'])[0]], ['神話圖鑑', '講座'])
        self.assertEqual([c['書'] for c in self.works.relevant_refs(third, ['深潛者上岸'], limit=16)[0]], ['神話圖鑑'])
        # A collection named as a compass is his direction: handed over whole with nothing said of
        # it, apart from the cards that are looked up, and a card past the budget is left out.
        (shelf / 'compass-kind.md').write_text('# 我想寫的故事\n\n## 核心體驗\n正當的狂暴。\n\n## 禁忌\n突然不玩了。\n', encoding='utf-8')
        self.assertEqual(self.works.compass(third), [])
        self.works.add_compendium(third, 'compass-kind')
        self.assertEqual(self.works.compass(third), [{'書': '我想寫的故事', '卡片': ['## 核心體驗\n正當的狂暴。', '## 禁忌\n突然不玩了。']}])
        self.assertEqual(self.works.compass(third, limit=16)[0]['卡片'], ['## 核心體驗\n正當的狂暴。'])
        self.assertEqual([c['書'] for c in self.works.relevant_refs(third, ['核心體驗和深潛者'])[0]], ['神話圖鑑', '講座'])
        self.works.remove_ref(third, 'compass-kind')
        self.works.remove_ref(third, 'lecture')
        second =self.works.create('第二部', ['zh'])['id']
        self.assertEqual(([r['kind'] for r in self.works.refs(second)], len(self.works.ref_cards(second, 'mythos'))), (['compendium'], 2))
        # With no work left that has it, the next one is given the collection's own cards; a
        # collection that is gone is not hung.
        for work in (self.work, second, third):
            self.works.remove_ref(work, 'mythos')
        fourth = self.works.create('第四部', ['zh'])['id']
        self.assertEqual([(r['id'], r['title'], r['owner'], r['kind']) for r in self.works.refs(fourth)], [('mythos', '神話圖鑑', '', 'compendium')])
        self.assertEqual([c['title'] for c in self.works.ref_cards(fourth, 'mythos')], ['修格斯（ショゴス）', '深潛者'])
        self.works.remove_ref(fourth, 'mythos')
        (shelf / 'mythos.md').unlink()
        self.assertEqual(self.works.refs(self.works.create('第五部', ['zh'])['id']), [])

    def test_set_entry_replaces_one_body_and_adds_a_missing_one(self):
        self.works.set_entry(self.work, 'characters.md', '威廉', '新的內容。\n第二行。')
        self.assertEqual(self.works.bible(self.work, 'characters.md'),
                         '前言\n\n## 威廉\n新的內容。\n第二行。\n\n## 瑟西\n咒鳥。\n')
        self.works.set_entry(self.work, 'characters.md', '白明', '黑紅火。')
        self.assertEqual([(e['title'], e['body']) for e in self.works.entries(self.work, 'characters.md')],
                         [('威廉', '新的內容。\n第二行。'), ('瑟西', '咒鳥。'), ('白明', '黑紅火。')])
        with self.assertRaises(WorkError):
            self.works.set_entry(self.work, 'characters.md', '白明', '  ')
        with self.assertRaises(WorkError):
            self.works.set_entry(self.work, 'summary.md', '白明', '內容')

    def test_remove_entry_leaves_the_rest_as_written(self):
        self.works.remove_entry(self.work, 'characters.md', '威廉')
        self.assertEqual(self.works.bible(self.work, 'characters.md'), '前言\n\n## 瑟西\n咒鳥。\n')
        with self.assertRaises(KeyError):
            self.works.remove_entry(self.work, 'characters.md', '威廉')


if __name__ == '__main__':
    unittest.main()
