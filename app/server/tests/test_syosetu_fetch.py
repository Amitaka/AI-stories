"""Narou fetch records the day each chapter was posted, read from the contents pages."""
from pathlib import Path
import json
import sys
import tempfile
import unittest
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PROJECT / 'tools'))
import syosetu

CHAPTER = '<h1 class="p-novel__title">題</h1><div class="js-novel-text p-novel__text"><p>本文。</p></div>'
TOC = '''<div class="p-eplist">
<div class="p-eplist__sublist">
<a href="/n1234ab/1/" class="p-eplist__subtitle">一</a>
<div class="p-eplist__update">
2016/01/05 01:24
<span title="2019/10/27 16:51 改稿">（<u>改</u>）</span>
</div>
</div>
<div class="p-eplist__sublist">
<a href="/n1234ab/2/" class="p-eplist__subtitle">二</a>
</div>
<div class="p-eplist__sublist">
<a href="/n1234ab/3/" class="p-eplist__subtitle">三</a>
<div class="p-eplist__update">
2021/09/29 00:00
</div>
</div>
</div>'''


def novel(kind=1, chapters=3):
    return {'ncode': 'n1234ab', 'title': 't', 'chapters': chapters, 'novel_type': kind,
            'url': 'https://ncode.syosetu.com/n1234ab/', 'first_published': '2020-02-03'}


class PublishedDateTests(unittest.TestCase):
    def test_serial_chapters_take_the_posting_day_not_the_revision_day(self):
        asked = []

        def request(url):
            asked.append(url)
            return (TOC if '?p=' in url else CHAPTER).encode('utf-8')

        with tempfile.TemporaryDirectory() as folder, patch.object(
                syosetu, 'info', return_value=novel()), patch.object(syosetu, '_request', request):
            result = syosetu.fetch('n1234ab', 1, 3, folder)
            # Chapter 2 has no date on the page: it stays blank instead of borrowing chapter 3's.
            self.assertEqual([f['published_at'] for f in result['files']], ['2016-01-05', '', '2021-09-29'])
            self.assertEqual(asked[0], 'https://ncode.syosetu.com/n1234ab/?p=1')
            meta = json.loads(Path(folder, 'meta.json').read_text(encoding='utf-8'))
            self.assertEqual(meta['files'][2]['published_at'], '2021-09-29')

    def test_contents_pages_follow_the_range_and_a_failed_one_does_not_stop_the_fetch(self):
        asked = []

        def request(url):
            asked.append(url)
            if '?p=' in url:
                raise RuntimeError('HTTP 503')
            return CHAPTER.encode('utf-8')

        with tempfile.TemporaryDirectory() as folder, patch.object(
                syosetu, 'info', return_value=novel(chapters=250)), patch.object(syosetu, '_request', request):
            result = syosetu.fetch('n1234ab', 100, 101, folder)
        self.assertEqual([url for url in asked if '?p=' in url],
                         ['https://ncode.syosetu.com/n1234ab/?p=1', 'https://ncode.syosetu.com/n1234ab/?p=2'])
        self.assertEqual([f['published_at'] for f in result['files']], ['', ''])

    def test_short_story_uses_the_work_date_without_a_contents_page(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(
                syosetu, 'info', return_value=novel(kind=2, chapters=1)), patch.object(
                syosetu, '_request', return_value=CHAPTER.encode('utf-8')) as request:
            result = syosetu.fetch('n1234ab', 1, 1, folder)
        self.assertEqual(result['files'][0]['published_at'], '2020-02-03')
        self.assertEqual(request.call_count, 1)

    def test_work_date_comes_from_the_api_row(self):
        row = {'ncode': 'N1234AB', 'title': 't', 'writer': 'w', 'genre': 201, 'story': '', 'general_all_no': 1,
               'length': 1, 'end': 0, 'global_point': 0, 'novel_type': 2, 'general_firstup': '2020-02-03 04:05:06',
               'general_lastup': '2021-03-05 01:30:00'}
        self.assertEqual(syosetu._novel(row)['first_published'], '2020-02-03')
        self.assertEqual(syosetu._novel(row)['last_updated'], '2021-03-05')
        del row['general_firstup'], row['general_lastup']
        self.assertEqual(syosetu._novel(row)['first_published'], '')
        self.assertEqual(syosetu._novel(row)['last_updated'], '')


if __name__ == '__main__':
    unittest.main()
