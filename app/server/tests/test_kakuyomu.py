"""Offline Kakuyomu page contracts, request policy and download boundaries."""
import io
import gzip
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request

PROJECT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PROJECT / 'tools'))
import kakuyomu


def work(code='123', **extra):
    return {'__typename': 'Work', 'id': code, 'title': '星と猫',
            'author': {'__ref': 'UserAccount:writer'}, 'catchphrase': '旅に出よう',
            'introduction': '遠い星を旅する猫。', 'genre': 'FANTASY',
            'tagLabels': ['冒険', '猫'], 'publicEpisodeCount': 12,
            'totalCharacterCount': 45678, 'serialStatus': 'COMPLETED',
            'reviewPoint': 1234, **extra}


def page(works=None, **entities):
    works = works if works is not None else [work()]
    state = {'ROOT_QUERY': {'searchWorks({"query":"猫"})': {
        'nodes': [{'__ref': f"Work:{w['id']}"} for w in works], 'totalCount': len(works)}},
        'UserAccount:writer': {'activityName': '猫の作者'},
        **{f"Work:{w['id']}": w for w in works}, **entities}
    return ('<html><script type="application/json" id="__NEXT_DATA__">'
            + json.dumps({'props': {'pageProps': {'__APOLLO_STATE__': state}}}, ensure_ascii=False)
            + '</script></html>').encode('utf-8')


def toc_page():
    # Numeric IDs deliberately disagree with TOC order; chapters contain headings,
    # private episodes and repeated references which must not shift public indices.
    return page([work(publicEpisodeCount=2, tableOfContentsV2=[{'__ref': 'TOC:b'}, {'__ref': 'TOC:a'}])], **{
        'TOC:b': {'episodeUnions': [{'__ref': 'Chapter:1'}, {'__ref': 'Episode:90'},
                                   {'__ref': 'Episode:private'}]},
        'TOC:a': {'episodeUnions': [{'__ref': 'Episode:10'}, {'__ref': 'Episode:90'}]},
        'Chapter:1': {'__typename': 'Chapter', 'id': '1', 'title': '見出し'},
        'Episode:90': {'__typename': 'Episode', 'id': '90', 'title': '最初',
                       'publishedAt': '2021-06-22T15:00:52.000Z'},
        'Episode:10': {'__typename': 'Episode', 'id': '10', 'title': '次'},
        'Episode:private': {'__typename': 'Episode', 'id': '99', 'isPublic': False},
    })


BODY = '''<html><p>広告</p><div class="widget-episodeBody js-episode-body">
<p id="p1">　<ruby>猫<rp>（</rp><rt>ねこ</rt><rp>）</rp></ruby>と星。</p>
<p>次の行。<br />また次。 &amp; 光。</p><p><br></p><p>終わり。</p>
</div><p>広告</p></html>'''.encode('utf-8')


class KakuyomuTests(unittest.TestCase):
    def test_cli_checker_requires_kakuyomu_source(self):
        import story_check
        with tempfile.TemporaryDirectory() as folder, patch.object(story_check, 'STORIES', Path(folder)):
            path = Path(folder, 'cat')
            (path / 'parts').mkdir(parents=True)
            (path / 'parts/01.txt').write_text('ねこです。\n是小貓。\n', encoding='utf-8')
            (path / 'glossary.md').write_text('| 原文 | 日文稿 | 中文字幕 | 避免寫法 | 說明 |\n', encoding='utf-8')
            meta = {'title': '猫', 'summary': '測試', 'kind': 'kakuyomu', 'category': '日常・喜劇'}
            for source, expected in ((None, False), ({'work_id': '../123'}, False),
                                     ({'work_id': '123'}, True)):
                meta['source'] = source
                (path / 'meta.json').write_text(json.dumps(meta), encoding='utf-8')
                self.assertEqual(story_check.check('cat'), expected)
            # The shelf folder must be one of the fixed categories.
            for category in (None, '貓咪'):
                meta['category'] = category
                (path / 'meta.json').write_text(json.dumps(meta), encoding='utf-8')
                self.assertFalse(story_check.check('cat'))

    def test_search_normalizes_and_filters_all_metadata_text(self):
        rows = [work('1', title='アニメ化決定'), work('2', catchphrase='ＴＶアニメ'),
                work('3', introduction='テレビアニメ放送'), work('4', tagLabels=['アニメ第２期']),
                work('5', isPublic=False), work('6', isCruel=True, isViolent=True), work('7', isSexual=True),
                work('8', publicEpisodeCount=1), work('9'), work('10', genre='SF'),
                work('11', title='書籍化・漫画化', serialStatus='RUNNING', publishedAt='2019-01-01T00:00:00Z',
                     lastEpisodePublishedAt='2021-03-04T16:30:00Z')]
        with patch.object(kakuyomu, '_request', return_value=page(rows)) as request:
            result = kakuyomu.search(word='猫', genre='fantasy', order='weekly',
                                     exclude_anime=True, exclude='9', limit=3)
        self.assertEqual([w['work_id'] for w in result['novels']], ['6', '7', '11'])
        novel = result['novels'][2]
        self.assertEqual((novel['writer'], novel['site'], novel['genre_zh']),
                         ('猫の作者', 'kakuyomu', '異世界奇幻'))
        self.assertEqual((novel['chapters'], novel['length'], novel['global_point'], novel['end']),
                         (12, 45678, 1234, 'ongoing'))
        # Still marked as running: the day of the newest episode (Japan time) is what tells when it stopped.
        self.assertEqual((novel['first_published'], novel['last_updated']), ('2019-01-01', '2021-03-05'))
        self.assertGreater(novel['days_since_update'], 365)
        self.assertEqual((result['novels'][0]['last_updated'], result['novels'][0]['days_since_update']), ('', None))
        self.assertEqual(result['scanned'], len(rows))
        query = parse_qs(urlsplit(request.call_args.args[0]).query)
        self.assertEqual(query['genre_name'], ['fantasy'])
        self.assertEqual(query['order'], ['weekly'])
        self.assertEqual(query['q'], ['猫'])

    def test_search_order_aliases_use_site_values(self):
        for order, value in (('new', 'published_at'), ('updated', 'last_episode_published_at'),
                             ('published_at', 'published_at')):
            with patch.object(kakuyomu, '_request', return_value=page([])) as req:
                kakuyomu.search(order=order)
                self.assertEqual(parse_qs(urlsplit(req.call_args.args[0]).query)['order'], [value])

    def test_search_paginated_and_respects_limit(self):
        first = page([work('1', publicEpisodeCount=1)]).replace(b'"totalCount": 1', b'"totalCount": 3')
        with patch.object(kakuyomu, '_request', side_effect=[first, page([work('2'), work('3')])]) as req:
            result = kakuyomu.search(limit=1)
        self.assertEqual([n['work_id'] for n in result['novels']], ['2'])
        self.assertEqual(req.call_count, 2)
        self.assertIn('page=2', req.call_args.args[0])

    def test_search_visible_headings_determine_membership_and_order(self):
        source = page([work('1'), work('2')], **{'Work:3': work('3')}).decode()
        source += '<h3><a href="/works/2">second</a></h3><h3><a href="/works/1">first</a></h3>'
        with patch.object(kakuyomu, '_request', return_value=source.encode()):
            self.assertEqual([w['work_id'] for w in kakuyomu.search(limit=2)['novels']], ['2', '1'])

    def test_empty_and_changed_search_are_distinct(self):
        with patch.object(kakuyomu, '_request', return_value=page([])):
            self.assertEqual(kakuyomu.search()['novels'], [])
        with patch.object(kakuyomu, '_request', return_value=b'<html>Captcha</html>'):
            with self.assertRaisesRegex(ValueError, 'missing or changed'):
                kakuyomu.search()

    def test_search_repeated_page_terminates(self):
        source = page([work(publicEpisodeCount=1)]).replace(b'"totalCount": 1', b'"totalCount": 100')
        with patch.object(kakuyomu, '_request', return_value=source) as req:
            self.assertEqual(kakuyomu.search()['novels'], [])
        self.assertEqual(req.call_count, 2)

    def test_invalid_search_arguments_do_not_request(self):
        for args in ({'limit': 0}, {'min_chapters': -1}, {'genre': 'invalid'},
                     {'order': 'hyoka'}, {'exclude': '../123'}):
            with self.subTest(args=args), patch.object(kakuyomu, '_request') as req:
                with self.assertRaises(ValueError):
                    kakuyomu.search(**args)
                req.assert_not_called()

    def test_info_normalized_metadata(self):
        with patch.object(kakuyomu, '_request', return_value=page()) as req:
            result = kakuyomu.info('123')
        self.assertEqual(req.call_args.args[0], 'https://kakuyomu.jp/works/123')
        self.assertEqual(result['end'], 'finished')
        self.assertEqual(result['stars'], 1234)
        self.assertEqual(result['tags'], ['冒険', '猫'])
        self.assertEqual(result['catchphrase'], '旅に出よう')

    def test_self_rated_works_are_allowed_but_private_is_not(self):
        with patch.object(kakuyomu, '_request', return_value=page([work(isSexual=True, isCruel=True)])):
            self.assertEqual(kakuyomu.info('123')['work_id'], '123')
        with patch.object(kakuyomu, '_request', return_value=page([work(isPublic=False)])):
            with self.assertRaisesRegex(ValueError, 'private'):
                kakuyomu.info('123')

    def test_info_rejects_private_missing_and_invalid_ids(self):
        for source in (page([work(isPublic=False)]), page([work('456')])):
            with patch.object(kakuyomu, '_request', return_value=source):
                with self.assertRaises(ValueError):
                    kakuyomu.info('123')
        for code in ('１２３', '../123', '123/episodes/4', ''):
            with self.assertRaises(ValueError):
                kakuyomu.info(code)

    def test_episode_ruby_paragraphs_and_no_surrounding_content(self):
        body = kakuyomu._parse_episode(BODY.decode(), 'https://kakuyomu.jp/works/123/episodes/90')
        self.assertEqual(body, '　猫と星。\n\n次の行。\nまた次。 & 光。\n\n終わり。')
        with self.assertRaisesRegex(ValueError, 'body missing'):
            kakuyomu._parse_episode('<p>ログイン</p>', 'https://kakuyomu.jp/works/123/episodes/90')

    def test_fetch_keeps_figures_and_drops_decoration(self):
        def jpeg(width, height):
            return (b'\xff\xd8\xff\xe0\x00\x10JFIF\x00' + bytes(9)
                    + b'\xff\xc0\x00\x11\x08' + height.to_bytes(2, 'big') + width.to_bytes(2, 'big') + bytes(10))

        html = ('<div class="widget-episodeBody"><p>前。</p>'
                '<figure><img src="https://cdn.example.com/quote.jpg" /></figure>'
                '<figure><img src="https://cdn.example.com/figure.jpg" /></figure>'
                '<figure><img src="https://cdn.example.com/quote.jpg" /></figure>'
                '<figure><img src="//cdn.example.com/rule.jpg" /></figure>'
                '<figure><img src="https://cdn.example.com/gone.jpg" /></figure>'
                '<figure><img src="http://127.0.0.1/local.jpg" /></figure>'
                '<p>後。</p></div>').encode('utf-8')
        self.assertEqual(kakuyomu._parse_episode(html.decode(), 'u'), '前。\n\n後。')
        served = {'https://cdn.example.com/figure.jpg': jpeg(800, 474),
                  'https://cdn.example.com/rule.jpg': jpeg(800, 92),
                  'https://cdn.example.com/gone.jpg': b'<html>404</html>'}
        asked = []

        def download(url, user_agent, referer):
            kakuyomu.source_images._check_url(url)
            asked.append(url)
            return served[url]

        with tempfile.TemporaryDirectory() as folder, patch.object(
                kakuyomu, '_request', side_effect=[toc_page(), html, toc_page()]), patch.object(
                kakuyomu.source_images, '_download', side_effect=download), patch.object(
                kakuyomu.source_images.time, 'sleep'):
            result = kakuyomu.fetch('123', 1, 1, folder)
            self.assertEqual(result['files'][0]['images'], ['ch_001_01.jpg'])
            self.assertEqual(Path(folder, 'ch_001.txt').read_text(encoding='utf-8'),
                             '# 最初\n\n前。\n\n［原文附圖：img/ch_001_01.jpg］\n\n'
                             '［原文附圖：取不到］\n\n［原文附圖：取不到］\n\n後。\n')
            self.assertEqual(Path(folder, 'img/ch_001_01.jpg').read_bytes(), served['https://cdn.example.com/figure.jpg'])
            # The repeated picture is never fetched, the local address never reaches the network.
            self.assertEqual(asked, ['https://cdn.example.com/figure.jpg', 'https://cdn.example.com/rule.jpg',
                                     'https://cdn.example.com/gone.jpg'])
            self.assertEqual(kakuyomu.fetch('123', 1, 1, folder)['files'][0]['images'], ['ch_001_01.jpg'])
        for url in ('http://cdn.example.com/a.jpg', 'https://10.0.0.1/a.jpg', 'https://localhost/a.jpg',
                    'https://u:p@cdn.example.com/a.jpg', 'https://cdn.example.com:8443/a.jpg', 'file:///c:/a.jpg'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                kakuyomu.source_images._check_url(url)

    def test_pictures_of_a_block_left_out_are_not_fetched(self):
        images = kakuyomu.source_images
        body = '本文。' + images.slot(1)
        with tempfile.TemporaryDirectory() as folder, patch.object(
                images, '_download', return_value=b'\x89PNG\r\n\x1a\n' + bytes(8) + (400).to_bytes(4, 'big') * 2) as got:
            text, saved = images.place(body, ['/afterword.png', '/body.png'], Path(folder), 'ch_002',
                                       page_url='https://ncode.syosetu.com/n1234ab/2/', user_agent='t')
            self.assertEqual((text, saved), ('本文。\n\n［原文附圖：img/ch_002_01.png］', ['ch_002_01.png']))
            self.assertEqual([call.args[0] for call in got.call_args_list], ['https://ncode.syosetu.com/body.png'])

    def test_fetch_range_toc_order_manifest_and_cache(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(
                kakuyomu, '_request', side_effect=[toc_page(), BODY, BODY]) as req:
            result = kakuyomu.fetch('123', 1, 8, folder)
            self.assertEqual(result['fetched_range'], {'from': 1, 'to': 2})
            self.assertEqual(result['requested_range'], {'from': 1, 'to': 8})
            self.assertEqual([f['episode_id'] for f in result['files']], ['90', '10'])
            # Japan time, so 15:00 UTC is already the next day; an episode without a date stays blank.
            self.assertEqual([f['published_at'] for f in result['files']], ['2021-06-23', ''])
            self.assertTrue(Path(folder, 'ch_001.txt').read_text(encoding='utf-8').startswith('# 最初\n\n　猫'))
            meta = json.loads(Path(folder, 'meta.json').read_text(encoding='utf-8'))
            self.assertEqual((meta['work_id'], meta['site']), ('123', 'kakuyomu'))
            self.assertEqual(req.call_count, 3)
            with patch.object(kakuyomu, '_request', return_value=toc_page()) as cached:
                self.assertTrue(kakuyomu.fetch('123', 2, 2, folder)['files'][0]['skipped'])
                self.assertEqual(cached.call_count, 1)
            with patch.object(kakuyomu, '_request', side_effect=[toc_page(), BODY]):
                self.assertFalse(kakuyomu.fetch('123', 2, 2, folder, force=True)['files'][0]['skipped'])

    def test_legacy_toc_and_count_mismatch(self):
        state, _ = kakuyomu._page(toc_page().decode())
        w = state['Work:123']
        w['tableOfContents'] = w.pop('tableOfContentsV2')
        self.assertEqual([ep['id'] for ep in kakuyomu._episodes(w, state)], ['90', '10'])
        w['publicEpisodeCount'] = 3
        with self.assertRaisesRegex(ValueError, 'refusing to misnumber'):
            kakuyomu._episodes(w, state)

    def test_fetch_invalid_range_and_foreign_manifest(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(kakuyomu, '_request', return_value=toc_page()):
            for start, end in ((0, 2), (2, 1), (3, 4)):
                with self.assertRaises(ValueError):
                    kakuyomu.fetch('123', start, end, folder)
            Path(folder, 'meta.json').write_text('{"site":"kakuyomu","work_id":"999"}', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'another novel'):
                kakuyomu.fetch('123', 1, 2, folder)

    def test_cli_character_containment(self):
        with patch.dict(os.environ, {'AI_CHARACTER': 'gpt'}), patch.object(
                kakuyomu, 'fetch', return_value={}) as fetch:
            self.assertEqual(kakuyomu.main(['fetch', '123', '--out', 'stories/_sources/kakuyomu-123']), 0)
            self.assertEqual(Path(fetch.call_args.kwargs['out_dir']),
                             PROJECT / 'characters/gpt/stories/_sources/kakuyomu-123')
            fetch.reset_mock()
            for target in ('characters/claude/stories/_sources/123', 'stories/../../claude/stories/x',
                           tempfile.gettempdir()):
                self.assertEqual(kakuyomu.main(['fetch', '123', '--out', target]), 1)
            fetch.assert_not_called()
        with patch.dict(os.environ, {'AI_CHARACTER': 'unknown'}), patch.object(kakuyomu, 'fetch') as fetch:
            self.assertEqual(kakuyomu.main(['fetch', '123', '--out', 'stories/x']), 1)
            fetch.assert_not_called()

    def test_url_allowlist(self):
        for url in ('https://kakuyomu.jp/search?q=猫&page=2', 'https://kakuyomu.jp/works/123',
                    'https://kakuyomu.jp/works/123/episodes/456'):
            kakuyomu._check_url(url)
        for url in ('http://kakuyomu.jp/works/123', 'https://evil.test/works/123',
                    'https://kakuyomu.jp.evil.test/works/123', 'https://kakuyomu.jp:444/works/123',
                    'https://user@kakuyomu.jp/works/123', 'https://kakuyomu.jp/my/works/123',
                    'https://kakuyomu.jp/works/123/../456', 'https://kakuyomu.jp/works/１２３',
                    'https://kakuyomu.jp/works/123/episodes/456/extra'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                kakuyomu._check_url(url)

    def test_redirects_are_allowlisted(self):
        with patch.object(kakuyomu, '_last_request', None):
            with self.assertRaises(ValueError):
                kakuyomu._Redirects().redirect_request(Request('https://kakuyomu.jp/works/123'),
                    None, 302, 'Found', {}, 'https://evil.test/works/123')

    def test_retry_and_pacing(self):
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = b'works'
        opener = Mock()
        opener.open.side_effect = [HTTPError('url', 429, 'Busy', {'Retry-After': '4'}, io.BytesIO()), response]
        with patch.object(kakuyomu, 'build_opener', return_value=opener), patch.object(
                kakuyomu, '_last_request', None), patch.object(kakuyomu.time, 'monotonic', return_value=10), patch.object(
                kakuyomu.time, 'sleep') as sleep:
            self.assertEqual(kakuyomu._request('https://kakuyomu.jp/works/123'), b'works')
            self.assertEqual([call.args[0] for call in sleep.call_args_list], [4.0, 1.5])
            self.assertEqual(opener.open.call_args.args[0].get_header('User-agent'), kakuyomu.USER_AGENT)

    def test_http_errors_have_bounded_retries(self):
        for code, attempts in ((503, 4), (404, 1)):
            opener = Mock()
            opener.open.side_effect = [HTTPError('url', code, 'Error', {}, io.BytesIO())
                                       for _ in range(attempts)]
            with self.subTest(code=code), patch.object(kakuyomu, 'build_opener', return_value=opener), patch.object(
                    kakuyomu, '_pace'), patch.object(kakuyomu.time, 'sleep') as sleep:
                with self.assertRaisesRegex(RuntimeError, f'HTTP {code}'):
                    kakuyomu._request('https://kakuyomu.jp/works/123')
                self.assertEqual(opener.open.call_count, attempts)
                self.assertEqual(sleep.call_count, attempts - 1)

    def test_request_decodes_gzip(self):
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = gzip.compress(BODY)
        opener = Mock()
        opener.open.return_value = response
        with patch.object(kakuyomu, 'build_opener', return_value=opener), patch.object(kakuyomu, '_pace'):
            self.assertEqual(kakuyomu._request('https://kakuyomu.jp/works/123'), BODY)

    def test_source_tools_start_the_way_the_entry_point_runs_them(self):
        # tools/ai-story passes -I, so the tools folder is not on sys.path by itself.
        for name in ('kakuyomu.py', 'syosetu.py'):
            done = subprocess.run([sys.executable, '-I', str(PROJECT / 'tools' / name), 'genres'],
                                  capture_output=True, cwd=tempfile.gettempdir(), timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr.decode('utf-8', 'replace'))


if __name__ == '__main__':
    unittest.main()
