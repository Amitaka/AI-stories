"""Character isolation, live role-book updates and shared GPU job routing."""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
import wave
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
from main import character_config, create_app, load_config, remove_chat_audio
from characters import load_characters
from story import audio_folder
from tts_engine import TTSEngine

PROJECT = Path(__file__).resolve().parents[3]

class CharacterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        shutil.copytree(PROJECT / '.claude', self.root / '.claude')
        (self.root / 'music').mkdir()
        (self.root / 'app/web/dist').mkdir(parents=True)
        for ident in ('claude', 'gpt'):
            folder = self.root / 'characters' / ident
            for sub in ('voice_reference', 'spine_rig/export', 'background', 'stories/example/parts', 'output'):
                (folder / sub).mkdir(parents=True)
            with wave.open(str(folder / 'voice_reference/voice.wav'), 'wb') as wav:
                wav.setparams((1, 2, 48000, 0, 'NONE', 'not compressed'))
                wav.writeframes((b'\x01\x00' if ident == 'claude' else b'\x02\x00') * 4800)
            manifest = {'id': ident, 'name': ident.upper(), 'accent': '#abcdef', 'room': ident,
                        'voice': 'voice_reference/voice.wav', 'persona': 'persona.md', 'portrait': 'generated/portrait.png',
                        'rig': 'spine_rig/export', 'psd': 'spine_fixes/template.psd',
                        'background_day': 'background/room_day.png', 'background_night': 'background/room_night.png'}
            if ident == 'claude':
                manifest['stage'] = 'rig'
            (folder / 'character.json').write_text(json.dumps(manifest), encoding='utf-8')
            (folder / 'persona.md').write_text(f'{ident} role book: INITIAL', encoding='utf-8')
            (folder / 'stories/example/meta.json').write_text(json.dumps({'title': 'Example', 'kind': 'original'}), encoding='utf-8')
            (folder / 'stories/example/parts/01.txt').write_text('[smile]\nこんにちは。\n你好。\n', encoding='utf-8')
        self.broker = Mock()
        self.broker.status.return_value = {'state': 'ready'}
        def synthesize(path, text, emotion, priority, **kw):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(Path(kw['voice']).read_bytes())
            return None
        self.broker.request.side_effect = synthesize
        cfg = load_config(self.root)
        cfg['pregen_on_start'] = False
        with patch('chat.find_claude', return_value='claude.exe'):
            self.app = create_app(self.root, self.broker, cfg)
        self.client = TestClient(self.app)

    def test_character_list_carries_each_ending_line(self):
        greetings = self.root / 'characters/gpt/greetings.json'
        greetings.write_text(json.dumps({'ending': {'original': '故事講完了。'}}), encoding='utf-8')
        listed = {c['id']: c['ending'] for c in self.client.get('/api/characters').json()}
        self.assertEqual(listed['gpt']['original'], '故事講完了。')
        self.assertNotEqual(listed['claude']['original'], listed['gpt']['original'])
        self.assertEqual(set(listed['claude']), {'novel_more', 'novel_done', 'original'})

    def test_party_routes_are_mounted_per_room_with_two_investigator_lengths(self):
        for host in ('claude', 'gpt'):
            response = self.client.get(f'/c/{host}/api/party/state')
            self.assertEqual(response.status_code, 200)
            self.assertIsNone(response.json()['state'])
            self.assertEqual(response.json()['lengths'], {'short': 8, 'medium': 14, 'long': 20})
            self.assertEqual(len(response.json()['occupations']), 14)

    def test_character_list_carries_each_title_line(self):
        from greetings import DEFAULT_GREETINGS
        greetings = self.root / 'characters/gpt/greetings.json'
        greetings.write_text(json.dumps({'title': ['待っていた。', '我在等你。']}), encoding='utf-8')
        (self.root / 'characters/claude/greetings.json').write_text(json.dumps({'title': ['一行だけ']}), encoding='utf-8')
        listed = {c['id']: c['title'] for c in self.client.get('/api/characters').json()}
        self.assertEqual(listed['gpt'], ['待っていた。', '我在等你。'])
        # A malformed line falls back to the default instead of breaking the title screen.
        self.assertEqual(listed['claude'], DEFAULT_GREETINGS['title'])

    def test_same_story_uses_each_voice_and_separate_output(self):
        a = self.client.get('/c/claude/api/stories/example/audio/0')
        b = self.client.get('/c/gpt/api/stories/example/audio/0')
        self.assertEqual((a.status_code, b.status_code), (200, 200))
        self.assertNotEqual(a.content, b.content)
        calls = self.broker.request.call_args_list
        self.assertIn('/characters/claude/output/stories/', calls[0].args[0].as_posix())
        self.assertIn('/characters/gpt/output/stories/', calls[-1].args[0].as_posix())
        self.assertNotEqual(calls[0].kwargs['voice'], calls[-1].kwargs['voice'])

    def test_finished_legacy_book_lists_loads_and_plays_without_continuation(self):
        from story import needs_glossary
        meta = self.root / 'characters/claude/stories/example/meta.json'
        meta.write_text(json.dumps({'title': '成品書', 'kind': 'relay'}), encoding='utf-8')
        listed = self.client.get('/c/claude/api/stories').json()
        self.assertEqual([s['id'] for s in listed], ['example'])
        self.assertEqual(listed[0]['kind'], 'relay')
        book = self.client.get('/c/claude/api/stories/example').json()
        self.assertEqual(book['items'][0]['zh'], '你好。')
        self.client.get('/c/claude/api/stories/example/audio/0').raise_for_status()
        self.assertFalse(needs_glossary({'kind': 'relay'}))
        ctx = self.app.state.players['claude'].state.runtime
        with self.assertRaises(ValueError):
            ctx.discuss.validate('example', eligible=False)

    def test_recording_character_is_shared_across_character_status_routes(self):
        cfg = load_config(self.root)
        cfg['pregen_on_start'] = False
        with patch('tts_engine.threading.Thread'):
            broker = TTSEngine(character_config(cfg, load_characters(self.root)[0]))
        broker._ready = 1
        client = TestClient(create_app(self.root, broker, cfg))

        client.post('/c/gpt/api/stories/example/pregen').raise_for_status()
        self.assertEqual(broker.status()['by_character'], {
            'gpt': {'running': 0, 'foreground': 1, 'background': 0},
        })
        job = broker._take(0)
        self.assertEqual(broker.status()['queued']['later'], 0)
        self.assertEqual(broker.status()['by_character']['gpt']['running'], 1)
        client.post('/c/claude/api/stories/example/pregen').raise_for_status()

        for ident in ('gpt', 'claude'):
            status = client.get(f'/c/{ident}/api/status').json()['tts']
            self.assertEqual(status['by_character'], {
                'gpt': {'running': 1, 'foreground': 1, 'background': 0},
                'claude': {'running': 0, 'foreground': 1, 'background': 0},
            })

        broker._finish(0, job)
        self.assertEqual(broker.status()['by_character'], {
            'claude': {'running': 0, 'foreground': 1, 'background': 0},
        })

    def test_chat_keys_and_histories_are_isolated(self):
        a = self.app.state.players['claude'].state.runtime
        b = self.app.state.players['gpt'].state.runtime
        for ctx in (a, b):
            ctx.chat.mode('talk')._say('[smile]\n同じ言葉。\n同一句話。')
        key = a.chat.mode('talk').log[-1]['lines'][0]['key']
        ra = self.client.get(f'/c/claude/api/voice/{key}')
        rb = self.client.get(f'/c/gpt/api/voice/{key}')
        self.assertNotEqual(ra.content, rb.content)
        self.assertNotEqual(a.VOICE_DIR, b.VOICE_DIR)
        a.chat.mode('talk')._push({'type':'user','text':'CLAUDE ONLY'})
        self.assertFalse(any(e.get('text') == 'CLAUDE ONLY' for e in b.chat.mode('talk').log))

    def test_persona_save_is_local_and_refreshes_next_command(self):
        reply = self.client.put('/c/gpt/api/persona', json={'text': 'GPT UPDATED ROLE'})
        self.assertEqual(reply.status_code, 200)
        mode = self.app.state.players['gpt'].state.runtime.chat.mode('talk')
        command = mode._command()
        self.assertIn('GPT UPDATED ROLE', command[command.index('--system-prompt')+1])
        self.assertIn('INITIAL', self.client.get('/c/claude/api/persona').json()['text'])
        self.assertEqual(self.client.put('/c/gpt/api/persona',json={'text':''}).status_code,400)

    def test_user_profile_endpoint_is_gone(self):
        self.assertEqual(self.client.get('/api/user-profile').status_code, 404)
        for player in self.app.state.players.values():
            for conversation in player.state.runtime.chat.modes.values():
                if conversation.spec.name == 'discuss':
                    conversation = conversation.book('example')
                self.assertNotIn('使用者個人設定', ' '.join(conversation._command()))

    def test_progress_and_story_tool_scope_are_character_local(self):
        self.client.post('/c/claude/api/stories/example/progress',json={'index':0,'finished':True,'seq':1})
        self.assertTrue(self.client.get('/c/claude/api/stories/example').json()['progress']['finished'])
        self.assertIsNone(self.client.get('/c/gpt/api/stories/example').json()['progress'])
        mode=self.app.state.players['gpt'].state.runtime.chat.mode('story')
        cmd=mode._command()
        allowed=cmd[cmd.index('--allowedTools')+1]
        self.assertIn('Write(/characters/gpt/stories/**)', allowed)
        self.assertIn('Edit(/characters/gpt/stories/**)', allowed)
        self.assertNotIn('stories/**)', allowed.replace('/characters/gpt/stories/**)', ''))
        self.assertEqual(mode._env()['AI_CHARACTER'],'gpt')

    def test_unknown_character_and_escaping_rig_are_rejected(self):
        self.assertEqual(self.client.get('/c/unknown/api/stories').status_code,404)
        self.assertEqual(self.client.get('/c/gpt/rig/v/test/%2E%2E%5Cpersona.md').status_code,404)

    def test_each_character_chooses_still_portrait_or_rig(self):
        self.assertFalse(self.client.get('/c/claude/api/rig').json()['still'])
        self.assertTrue(self.client.get('/c/gpt/api/rig').json()['still'])

    def test_stage_height_and_drop_follow_character_json_without_a_restart(self):
        path = self.root / 'characters/gpt/character.json'
        saved = json.loads(path.read_text(encoding='utf-8'))
        path.write_text(json.dumps({**saved, 'stage': 'rig', 'height': 0.9, 'drop': 40}), encoding='utf-8')
        rig = self.client.get('/c/gpt/api/rig').json()
        self.assertEqual((rig['still'], rig['height'], rig['drop']), (False, 0.9, 40))
        path.write_text('{"half saved', encoding='utf-8')
        rig = self.client.get('/c/gpt/api/rig').json()
        self.assertEqual((rig['still'], rig['height'], rig['drop']), (True, 1, 0))

    def test_novel_download_stays_in_the_active_character_library(self):
        sys.path.insert(0, str(PROJECT / 'tools'))
        import syosetu
        with patch.dict('os.environ', {'AI_CHARACTER': 'gpt'}), patch.object(syosetu, 'fetch', return_value={}) as fetch:
            self.assertEqual(syosetu.main(['fetch','n0001a','--out','stories/_sources/example']),0)
            self.assertEqual(Path(fetch.call_args.kwargs['out_dir']), PROJECT/'characters/gpt/stories/_sources/example')
            fetch.reset_mock()
            self.assertEqual(syosetu.main(['fetch','n0001a','--out','characters/claude/stories/_sources/example']),1)
            fetch.assert_not_called()

    def test_the_shared_booklist_shows_every_shelf_from_any_room(self):
        self.assertEqual(self.client.get('/c/claude/api/booklist').json(), {'me': 'claude', 'items': []})
        meta = self.root / 'characters/gpt/stories/example/meta.json'
        meta.write_text(json.dumps({'title': '康德醒來', 'kind': 'syosetu', 'source': {'ncode': 'n1234ab'}}), encoding='utf-8')
        for ident in ('claude', 'gpt'):
            data = self.client.get(f'/c/{ident}/api/booklist').json()
            self.assertEqual(data['me'], ident)
            self.assertEqual([(r['key'], [h['id'] for h in r['holders']], r['request']) for r in data['items']],
                             [('syosetu:n1234ab', ['gpt'], '我想聽《康德醒來》 https://ncode.syosetu.com/n1234ab/')])
            url = 'https://ncode.syosetu.com/N1234AB/'
            found = self.client.post(f'/c/{ident}/api/booklist/held', json={'urls': [url, 'https://kakuyomu.jp/works/9']}).json()
            self.assertEqual((found['me'], list(found['held']), [h['id'] for h in found['held'][url]['holders']]),
                             (ident, [url], ['gpt']))

    def test_deleting_a_book_removes_its_audio_in_every_voice_only_for_that_character(self):
        self.client.get('/c/claude/api/stories/example/audio/0').raise_for_status()
        self.client.get('/c/gpt/api/stories/example/audio/0').raise_for_status()
        claude = self.root / 'characters/claude'
        (claude / 'output/stories/example/old-voice').mkdir(parents=True)
        (claude / 'output/stories/example/old-voice/0000-x.ogg').write_bytes(b'x')
        self.broker.drop = Mock()

        self.assertEqual(self.client.delete('/c/claude/api/stories/example').json(), {'ok': True})
        self.assertFalse((claude / 'stories/example').exists())
        self.assertFalse((claude / 'output/stories/example').exists())
        self.assertEqual([c.args[0] for c in self.broker.drop.call_args_list], [
            claude / 'output/together/claude/example',
            self.root / 'characters/gpt/output/together/claude/example',
            claude / 'output/stories/example',
        ])
        self.assertEqual(self.client.get('/c/claude/api/stories').json(), [])
        self.assertEqual(self.client.delete('/c/claude/api/stories/example').status_code, 404)
        self.assertTrue((self.root / 'characters/gpt/stories/example/meta.json').is_file())
        self.assertTrue(any((self.root / 'characters/gpt/output/stories/example').rglob('*.ogg')))

    def test_deleted_book_is_remembered_for_story_requests_until_it_is_back(self):
        claude = self.root / 'characters/claude'
        meta = {'title': '夜班', 'kind': 'kakuyomu', 'summary': '便利商店的夜班故事。',
                'source': {'site': 'kakuyomu', 'work_id': '123', 'url': 'https://kakuyomu.jp/works/123',
                           'author': '某人', 'chapters_covered': [1, 10]}}

        def shelve(folder):
            (claude / 'stories' / folder / 'parts').mkdir(parents=True, exist_ok=True)
            (claude / 'stories' / folder / 'meta.json').write_text(json.dumps(meta, ensure_ascii=False), encoding='utf-8')
            (claude / 'stories' / folder / 'parts/01.txt').write_text(
                '# 第1話～第3話　開店\n[smile]\nこんにちは。\n你好。\n', encoding='utf-8')
            (claude / 'stories' / folder / 'parts/02.txt').write_text(
                '# 第4話～第6話　深夜\n[smile]\nこんばんは。\n晚安。\n\nまたね。\n再見。\n', encoding='utf-8')

        shelve('example')
        self.broker.drop = Mock()
        self.client.post('/c/claude/api/stories/example/progress', json={'index': 1, 'finished': False, 'seq': 1})
        self.client.put('/c/claude/api/stories/example/review', json={'stars': 2, 'text': '太拖'}).raise_for_status()
        self.client.delete('/c/claude/api/stories/example').raise_for_status()

        reading = json.loads((claude / 'stories/_talk/reading.json').read_text(encoding='utf-8'))
        self.assertNotIn('example', reading['told'])
        entry = reading['removed']['kakuyomu:123']
        self.assertEqual((entry['heard_chapter'], entry['chapters'], entry['parts'], entry['heard_part']), (6, 10, 2, 2))
        self.assertEqual((entry['summary'], entry['removed_times']), ('便利商店的夜班故事。', 1))
        self.assertIn('2 顆星', entry['review'])
        listed = self.client.get('/c/claude/api/reading').json()['removed']
        self.assertEqual(listed[0]['detail'], '聽到第 6 話（原作講到第 10 話）')

        story = self.app.state.players['claude'].state.runtime.chat.mode('story')
        note = story._remembered()
        self.assertIn('## 使用者從書架刪掉的書', note)
        # The line names where the book came from, and its author when the book says who wrote it.
        self.assertRegex(note, r'《夜班》（カクヨム[^）]* https://kakuyomu\.jp/works/123）：便利商店的夜班故事。')
        self.assertIn('他的評價：2 顆星', note)
        self.assertNotIn('夜班', self.app.state.players['gpt'].state.runtime.chat.mode('story')._remembered())

        # Pasted back in: on the shelf again, so no longer listed; taken off again counts twice.
        shelve('20261120-kakuyomu-123')
        self.assertNotIn('使用者從書架刪掉的書', story._remembered())
        self.assertIn('## 你書架上的書', story._remembered())
        self.client.delete('/c/claude/api/stories/20261120-kakuyomu-123').raise_for_status()
        self.assertIn('已經刪過 2 次', story._remembered())
        self.client.delete('/c/claude/api/reading').raise_for_status()
        self.assertNotIn('夜班', story._remembered())

    def test_recommendation_searches_skip_works_the_listener_deleted(self):
        sys.path.insert(0, str(PROJECT / 'tools'))
        import kakuyomu
        import syosetu
        for tool, removed in ((syosetu, ['n0001a']), (kakuyomu, ['123'])):
            with patch.object(tool, 'removed_works', return_value=removed), \
                    patch.object(tool, 'shelf_works', return_value=['7']), \
                    patch.object(tool, 'search', return_value={'novels': []}) as search:
                self.assertEqual(tool.main(['search', '--exclude-anime', '--exclude', '9']), 0)
                self.assertEqual(search.call_args.kwargs['exclude'], ','.join(['9', *removed, '7']))
                self.assertEqual(tool.main(['search', '--word', '夜班']), 0)
                self.assertIsNone(search.call_args.kwargs['exclude'])
        with patch.dict('os.environ', {'AI_CHARACTER': 'nobody'}):
            self.assertEqual(syosetu.removed_works('syosetu'), [])
            self.assertEqual(kakuyomu.shelf_works('kakuyomu'), [])

    def test_books_on_her_own_shelf_ride_with_story_requests_and_are_not_searched_again(self):
        sys.path.insert(0, str(PROJECT / 'tools'))
        import kakuyomu
        import syosetu
        stories = self.root / 'characters/claude/stories'
        for folder, meta in (
                ('20261207-kakuyomu-123', {'title': '鬼妃秘記', 'kind': 'kakuyomu', 'source': {
                    'work_id': '123', 'url': 'https://kakuyomu.jp/works/123', 'chapters_covered': [1, 12], 'total_chapters': 37}}),
                ('20261106-n0001a', {'title': '夜班', 'kind': 'syosetu', 'source': {'url': 'https://ncode.syosetu.com/N0001A/'}}),
                ('20261101-own', {'title': '滴答人', 'kind': 'original'})):
            (stories / folder).mkdir(parents=True, exist_ok=True)
            (stories / folder / 'meta.json').write_text(json.dumps(meta, ensure_ascii=False), encoding='utf-8')
        note = self.app.state.players['claude'].state.runtime.chat.mode('story')._remembered()
        self.assertIn('## 你書架上的書', note)
        self.assertIn('《鬼妃秘記》（stories/20261207-kakuyomu-123，カクヨム https://kakuyomu.jp/works/123）：講到第 12 話，原作共 37 話', note)
        self.assertIn('《滴答人》（stories/20261101-own，你寫的原創）', note)
        self.assertLess(note.index('鬼妃秘記'), note.index('夜班'))
        self.assertNotIn('鬼妃秘記', self.app.state.players['gpt'].state.runtime.chat.mode('story')._remembered())
        self.assertNotIn('你書架上的書', self.app.state.players['claude'].state.runtime.chat.mode('talk')._remembered())
        with patch.object(kakuyomu, '__file__', str(self.root / 'tools/kakuyomu.py')), \
                patch.object(syosetu, '__file__', str(self.root / 'tools/syosetu.py')), \
                patch.dict('os.environ', {'AI_CHARACTER': 'claude'}):
            self.assertEqual(kakuyomu.shelf_works('kakuyomu'), ['123'])
            self.assertEqual(syosetu.shelf_works('syosetu'), ['n0001a'])

    def test_book_is_not_deleted_while_its_writer_is_busy(self):
        chat = self.app.state.players['claude'].state.runtime.chat
        chat.mode('story').busy = True
        self.assertEqual(self.client.delete('/c/claude/api/stories/example').status_code, 409)
        self.assertTrue((self.root / 'characters/claude/stories/example/meta.json').is_file())
        chat.mode('story').busy = False
        self.broker.drop = Mock()
        self.assertEqual(self.client.delete('/c/claude/api/stories/example').status_code, 200)


    def test_chat_audio_is_removed_for_every_character(self):
        for ident in ('claude', 'gpt'):
            voice = self.root / f'characters/{ident}/output/chat/profile'
            voice.mkdir(parents=True)
            (voice / 'abc.ogg').write_bytes(b'x')
        self.client.get('/c/claude/api/stories/example/audio/0').raise_for_status()
        remove_chat_audio(self.root)
        for ident in ('claude', 'gpt'):
            self.assertFalse((self.root / f'characters/{ident}/output/chat').exists())
        self.assertTrue(any((self.root / 'characters/claude/output/stories').rglob('*.ogg')))

    def test_dropped_story_lines_are_not_recorded(self):
        cfg = load_config(self.root)
        with patch('tts_engine.threading.Thread'):
            broker = TTSEngine(character_config(cfg, load_characters(self.root)[0]))
        broker._ready = 1
        folder = self.root / 'characters/claude/output/stories/example'
        running = broker.request(folder / 'p/0000-a.ogg', 'あ', 'neutral', 0)
        queued = broker.request(folder / 'p/0001-b.ogg', 'い', 'neutral', 1)
        other = broker.request(self.root / 'characters/claude/output/stories/other/p/0000-c.ogg', 'う', 'neutral', 1)
        self.assertIs(broker._take(0), running)
        broker.drop(folder)
        self.assertTrue(queued.done.is_set())
        self.assertEqual(queued.error, 'story deleted')
        self.assertFalse(other.done.is_set())
        self.assertIs(broker._take(0), other)
        # The line that was being recorded finishes into a re-created folder, which is cleaned up.
        running.path.parent.mkdir(parents=True)
        running.path.write_bytes(b'x')
        broker._finish(0, running)
        broker._discard(running.path, running.dropped)
        self.assertFalse(folder.exists())
        self.assertTrue((self.root / 'characters/claude/output/stories').is_dir())

if __name__ == '__main__':
    unittest.main()
