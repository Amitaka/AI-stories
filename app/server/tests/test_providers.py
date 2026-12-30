"""Routing, provider transports, conversation continuity and bounded story tools."""
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPResponse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
import shutil
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from fake_cli import cli_proc, sent
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from chat_hub import ChatHub
from provider_runner import ProviderRunner, Cancelled
from providers import ProviderSettings
import providers
from story import load_story
from story_tools import StoryTools, STORY_EDIT_GUIDANCE
import test_characters

PROJECT = Path(__file__).resolve().parents[3]


class ClaudeLoginTests(unittest.TestCase):
    def test_only_a_sign_in_failure_counts_as_an_expired_login(self):
        from provider_runner import claude_login_expired
        expired = json.dumps({'is_error': True, 'result': 'Failed to authenticate: this login reached its time limit'
                                                          ' and cannot be renewed. Run `claude auth login` to sign in again'})
        self.assertTrue(claude_login_expired(expired))
        self.assertTrue(claude_login_expired(json.dumps({'result': 'Invalid API key · Please run /login'})))
        self.assertFalse(claude_login_expired(json.dumps({'is_error': True, 'result': 'API Error: 529 Overloaded'})))
        self.assertFalse(claude_login_expired(''))
        self.assertFalse(claude_login_expired('[]'))

    def test_a_call_that_finds_claude_signed_out_is_remembered_until_one_goes_through(self):
        expired = json.dumps({'is_error': True, 'result': 'Failed to authenticate: this login reached its time limit'})
        answered = json.dumps({'is_error': False, 'result': '[smile]你好'})
        overloaded = json.dumps({'is_error': True, 'result': 'API Error: 529 Overloaded'})

        def call(out, code):
            runner = ProviderRunner({'kind': 'claude', 'name': 'Claude Code', 'command': 'claude.exe'})
            with patch.object(ProviderSettings, 'executable', return_value='claude.exe'), \
                    patch('provider_runner.subprocess.Popen', return_value=cli_proc(out, code)):
                return runner.complete('角色書', '你好', {})

        with patch.dict(providers.SIGNED_IN, clear=True):
            self.assertEqual(providers.signed_out(), [])
            with self.assertRaisesRegex(ValueError, 'Login-Claude.cmd'):
                call(expired, 1)
            self.assertEqual(providers.signed_out(), ['claude'])
            with self.assertRaises(ValueError):
                call(overloaded, 1)  # Another kind of failure tells nothing about the sign-in.
            self.assertEqual(providers.signed_out(), ['claude'])
            with tempfile.TemporaryDirectory() as tmp:
                listed = ProviderSettings(Path(tmp), {}).public()['providers']
            self.assertIs(listed['claude']['signed_in'], False)
            self.assertIsNone(listed['codex']['signed_in'])
            self.assertEqual(call(answered, 0), '[smile]你好')
            self.assertEqual(providers.signed_out(), [])

    def test_a_path_the_desktop_app_update_removed_is_looked_up_again(self):
        # The desktop app swaps its version folder when it updates, while the server keeps running.
        with tempfile.TemporaryDirectory() as tmp:
            old, new = Path(tmp) / '2.1.1/claude.exe', Path(tmp) / '2.1.2/claude.exe'
            new.parent.mkdir()
            new.write_bytes(b'')
            with patch.object(providers, 'find_claude', return_value=str(new)) as find:
                self.assertEqual(providers.current_claude(str(old)), str(new))
                self.assertEqual(providers.current_claude(str(new)), str(new))
                self.assertEqual(providers.current_claude('claude.exe'), 'claude.exe')
                self.assertIsNone(providers.current_claude(None))
                self.assertEqual(find.call_count, 1)
            with patch.object(providers, 'find_claude', return_value=None):
                self.assertEqual(providers.current_claude(str(old)), str(old))

    def test_a_safety_refusal_is_explained_in_chinese_with_the_model_named(self):
        from chat import CharacterChat as ChatMode
        from provider_runner import safeguards_flagged
        error = ("API Error: Opus 5.5's safeguards flagged this message (https://www.anthropic.com/legal/aup). This sometimes"
                 " happens with safe, normal conversations. Claude Code can't respond to this message with Opus 5.5.")
        self.assertEqual(safeguards_flagged(error), ' Opus 5.5 ')
        self.assertEqual(safeguards_flagged('blocked, see https://www.anthropic.com/legal/aup'), '')
        self.assertIsNone(safeguards_flagged('API Error: 529 Overloaded'))
        said = ChatMode._explain(error)
        self.assertIn('Opus 5.5 的安全審查', said)
        self.assertIn('繼續', said)
        self.assertNotIn('API Error', said)
        self.assertIn('529', ChatMode._explain('API Error: 529 Overloaded'))


class AntigravityUpdateTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(providers._agy_check.update, left=False)

    def test_only_the_first_run_after_start_may_check_for_an_update(self):
        with patch.dict(os.environ):
            os.environ.pop(providers.AGY_NO_UPDATE, None)
            providers.hold_antigravity_updates()
            env = dict(os.environ)
            self.assertEqual(env[providers.AGY_NO_UPDATE], 'true')
            self.assertNotIn(providers.AGY_NO_UPDATE, providers.antigravity_env(env))
            self.assertEqual(providers.antigravity_env(env)[providers.AGY_NO_UPDATE], 'true')

    def test_a_switch_the_user_set_is_never_lifted(self):
        with patch.dict(os.environ, {providers.AGY_NO_UPDATE: '1'}):
            providers.hold_antigravity_updates()
            self.assertEqual(providers.antigravity_env(dict(os.environ))[providers.AGY_NO_UPDATE], '1')


@unittest.skipUnless(os.name == 'nt', 'Windows CLI installation discovery')
class CodexDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='cli & 安裝 ')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.home = self.root / 'home'
        self.local = self.root / 'local'
        self.home.mkdir()
        self.addCleanup(patch.stopall)
        patch.object(providers.Path, 'home', return_value=self.home).start()
        patch.dict(os.environ, {'LOCALAPPDATA': str(self.local)}).start()
        self.which = patch.object(providers.shutil, 'which', return_value=None).start()

    def file(self, relative):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'test executable fixture')
        return path

    def test_desktop_native_binary_is_found_when_gui_path_has_no_codex(self):
        older = self.file('local/OpenAI/Codex/bin/older/codex.exe')
        latest = self.file('local/OpenAI/Codex/bin/latest/codex.exe')
        os.utime(older, (100, 100))
        os.utime(latest, (200, 200))
        provider = {'kind': 'codex', 'name': 'Codex CLI'}
        self.assertEqual(ProviderSettings.executable(provider), str(latest.resolve()))
        self.assertIsNone(ProviderSettings(self.root, {}).problem(provider))

    def test_npm_cmd_or_ps1_resolves_its_own_packaged_binary_without_shell(self):
        self.file('local/OpenAI/Codex/bin/desktop/codex.exe')
        for layout, suffix in (('codex', '.cmd'), ('codex', '.ps1'), ('bin', '.cmd')):
            with self.subTest(layout=layout, suffix=suffix):
                package = self.root / 'npm/node_modules/@openai/codex'
                if package.exists():
                    shutil.rmtree(package)
                native = self.file('npm/node_modules/@openai/codex/node_modules/@openai/codex-win32-x64/vendor/'
                                   f'x86_64-pc-windows-msvc/{layout}/codex.exe')
                wrapper = self.file('npm/codex' + suffix)
                self.which.return_value = str(wrapper)
                provider = {'kind': 'codex', 'name': 'Codex CLI'}
                with patch.object(providers.platform, 'machine', return_value='AMD64'):
                    self.assertEqual(ProviderSettings.executable(provider), str(native.resolve()))
                    proc = cli_proc(json.dumps({'type': 'item.completed', 'item': {'type': 'agent_message', 'text': '你好'}}))
                    with patch('provider_runner.subprocess.Popen', return_value=proc) as spawn:
                        self.assertEqual(ProviderRunner(provider).complete('角色書', '& echo injected %PATH%', {}), '你好')
                    self.assertEqual(spawn.call_args.args[0][0], str(native.resolve()))
                    self.assertFalse(spawn.call_args.kwargs.get('shell', False))
                    self.assertIn('& echo injected %PATH%', sent(proc))

    def test_explicit_missing_exe_does_not_silently_select_another_install(self):
        self.file('local/OpenAI/Codex/bin/desktop/codex.exe')
        provider = {'kind': 'codex', 'name': 'Codex CLI', 'command': str(self.root / 'missing.exe')}
        self.assertIsNone(ProviderSettings.executable(provider))

    def test_native_path_remains_preferred_and_incomplete_wrapper_has_clear_error(self):
        native = self.file('native/codex.exe')
        self.which.return_value = str(native)
        self.assertEqual(ProviderSettings.executable({'kind': 'codex'}), str(native))
        self.file('local/OpenAI/Codex/bin/desktop/codex.exe')
        wrapper = self.file('broken/codex.cmd')
        self.which.return_value = str(wrapper)
        error = ProviderSettings(self.root, {}).problem({'kind': 'codex', 'name': 'Codex CLI'})
        self.assertIn('缺少對應的原生執行檔', error)


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = ProviderSettings(self.root, {'chat_model': 'legacy-model'})

    def enable(self):
        body = self.store.public()
        body['allow_character_switch'] = True
        body['character_providers'] = {'gpt': 'codex'}
        self.store.save(body)

    def test_grok_api_assignments_migrate_to_build_without_copying_api_settings(self):
        data = self.store.public()
        data['providers']['grok-api'] = {'kind': 'openai-compatible', 'name': 'Grok API',
                                         'model': 'api-only', 'api_key': 'old-secret'}
        data.update(default_provider='grok-api', allow_character_switch=True,
                    character_providers={'grok': 'grok-api', 'gpt': 'codex'},
                    conversation_providers={'grok:talk': 'grok-api'})
        self.store.path.parent.mkdir(parents=True, exist_ok=True)
        self.store.path.write_text(json.dumps(data), encoding='utf-8')
        store = ProviderSettings(self.root, {})
        self.assertEqual(store.resolve('grok', 'talk')['kind'], 'grok-build')
        self.assertEqual(store.resolve('claude', 'story')['id'], 'grok-build')
        self.assertEqual(store.resolve('gpt', 'talk')['id'], 'codex')
        self.assertNotIn('grok-api', store.public()['providers'])
        self.assertNotIn('old-secret', json.dumps(store.data))
        self.assertNotEqual(store.resolve('grok', 'talk').get('model'), 'api-only')
        store.save(store.public())
        self.assertNotIn('grok-api', json.loads(store.path.read_text(encoding='utf-8'))['providers'])

    def test_cursor_profiles_and_overrides_migrate_to_grok_build(self):
        data = self.store.public()
        self.assertNotIn('cursor', data['providers'])
        data['providers']['cursor'] = {'kind': 'cursor', 'name': 'Cursor CLI', 'model': 'cursor-only'}
        data['providers']['custom-cursor'] = {'kind': 'cursor', 'name': 'Other Cursor'}
        data.update(default_provider='cursor', allow_character_switch=True,
                    character_providers={'grok': 'custom-cursor', 'gpt': 'codex'},
                    conversation_providers={'grok:trpg': 'cursor'})
        self.store.path.parent.mkdir(parents=True, exist_ok=True)
        self.store.path.write_text(json.dumps(data), encoding='utf-8')
        store = ProviderSettings(self.root, {})
        self.assertEqual(store.resolve('grok', 'trpg')['kind'], 'grok-build')
        self.assertEqual(store.resolve('grok', 'talk')['id'], 'grok-build')
        self.assertEqual(store.resolve('claude', 'talk')['id'], 'grok-build')
        self.assertEqual(store.resolve('gpt', 'talk')['id'], 'codex')
        self.assertFalse(any(p['kind'] == 'cursor' for p in store.public()['providers'].values()))
        store.save(store.public())
        self.assertNotIn('cursor-only', store.path.read_text(encoding='utf-8'))
        body = store.public()
        body['providers']['custom']['kind'] = 'cursor'
        with self.assertRaises(ValueError):
            store.save(body)

    def test_switch_requires_opt_in_and_default_is_enforced_for_every_character_mode(self):
        self.assertEqual(self.store.resolve('gpt', 'talk')['model'], 'legacy-model')
        with self.assertRaises(ValueError):
            self.store.select('gpt', 'talk', 'codex')
        self.enable()
        self.store.select('gpt', 'talk', 'deepseek')
        self.assertEqual(self.store.resolve('gpt', 'talk')['id'], 'deepseek')
        self.assertEqual(self.store.resolve('gpt', 'story')['id'], 'codex')
        self.assertEqual(self.store.resolve('claude', 'talk')['id'], 'claude')
        body = self.store.public()
        body['allow_character_switch'] = False
        body['default_provider'] = 'grok-build'
        self.store.save(body)
        for character in ('gpt', 'claude', 'deepseek'):
            for mode in ('story', 'talk', 'trpg'):
                self.assertEqual(self.store.resolve(character, mode)['id'], 'grok-build')
        restored = ProviderSettings(self.root, {})
        self.assertFalse(restored.public()['allow_character_switch'])
        self.assertEqual(restored.resolve('gpt', 'talk')['id'], 'grok-build')

    def test_legacy_provider_slot_loads_as_trpg_without_rewriting_file(self):
        data = self.store.public()
        data.update(allow_character_switch=True,
                    conversation_providers={'gpt:relay': 'codex', 'claude:relay': 'deepseek',
                                            'claude:trpg': 'codex', 'gpt:talk': 'deepseek'})
        self.store.path.parent.mkdir(parents=True, exist_ok=True)
        self.store.path.write_text(json.dumps(data), encoding='utf-8')
        saved = self.store.path.read_bytes()
        store = ProviderSettings(self.root, {})
        self.assertEqual(store.resolve('gpt', 'trpg')['id'], 'codex')
        self.assertEqual(store.resolve('claude', 'trpg')['id'], 'codex')
        self.assertEqual(store.resolve('gpt', 'talk')['id'], 'deepseek')
        self.assertEqual(store.public()['conversation_providers'], {
            'gpt:trpg': 'codex', 'claude:trpg': 'codex', 'gpt:talk': 'deepseek'})
        self.assertEqual(store.path.read_bytes(), saved)
        store.select('gpt', 'trpg', 'deepseek')
        self.assertEqual(ProviderSettings(self.root, {}).resolve('gpt', 'trpg')['id'], 'deepseek')

    def test_secrets_are_redacted_preserved_cleared_and_not_reused_for_changed_destination(self):
        body = self.store.public()
        body['providers']['deepseek']['api_key'] = 'secret-token'
        self.store.save(body)
        self.assertNotIn('secret-token', json.dumps(self.store.public()))
        self.assertTrue(self.store.public()['providers']['deepseek']['has_api_key'])
        self.store.save(self.store.public())
        self.assertEqual(self.store.data['providers']['deepseek']['api_key'], 'secret-token')
        body = self.store.public()
        body['providers']['deepseek']['base_url'] = 'https://another.example/v1'
        self.store.save(body)
        self.assertEqual(self.store.data['providers']['deepseek']['api_key'], '')
        body = self.store.public()
        body['providers']['deepseek'].update(api_key='replacement', clear_api_key=True)
        self.store.save(body)
        self.assertFalse(self.store.public()['providers']['deepseek']['has_api_key'])

    def test_stale_or_invalid_settings_never_replace_the_valid_file(self):
        stale = self.store.public()
        self.store.save(self.store.public())
        before = self.store.path.read_bytes()
        with self.assertRaises(RuntimeError):
            self.store.save(stale)
        for url in ('file:///etc/passwd', 'https://user:key@example.com/v1', 'http://example.com/v1', 'https://example.com/v1?key=secret'):
            body = self.store.public()
            body['providers']['custom']['base_url'] = url
            with self.assertRaises(ValueError):
                self.store.save(body)
            self.assertEqual(self.store.path.read_bytes(), before)


class ProviderAPITests(unittest.TestCase):
    def setUp(self):
        test_characters.CharacterTests.setUp(self)

    def settings(self, **changes):
        body = self.client.get('/api/ai-settings').json()
        body.update(changes)
        result = self.client.put('/api/ai-settings', json=body)
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def test_shared_settings_and_server_side_gate(self):
        self.assertEqual(self.client.put('/c/gpt/api/chat/provider', json={'mode': 'talk', 'provider': 'codex'}).status_code, 400)
        self.settings(allow_character_switch=True, character_providers={'gpt': 'codex'})
        r = self.client.put('/c/gpt/api/chat/provider', json={'mode': 'talk', 'provider': 'deepseek'})
        self.assertEqual(r.status_code, 200)
        a = self.client.get('/c/gpt/api/chat?wait=0').json()['routing']
        b = self.client.get('/c/claude/api/chat?wait=0').json()['routing']
        self.assertEqual(a['active'], {'story': 'codex', 'talk': 'deepseek', 'discuss': 'deepseek', 'trpg': 'codex'})
        self.assertEqual(set(b['active'].values()), {'claude'})
        self.settings(allow_character_switch=False)
        self.assertEqual(set(self.client.get('/c/gpt/api/chat?wait=0').json()['routing']['active'].values()), {'claude'})

    def test_busy_requests_prevent_settings_changes_provider_switches_and_resets(self):
        self.settings(allow_character_switch=True)
        mode = self.app.state.players['gpt'].state.runtime.chat.mode('talk')
        mode.busy = True
        r = self.client.put('/api/ai-settings', json=self.client.get('/api/ai-settings').json())
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.client.put('/c/gpt/api/chat/provider', json={'mode': 'talk', 'provider': 'codex'}).status_code, 409)
        self.assertEqual(self.client.post('/c/gpt/api/chat/reset', json={'mode': 'talk'}).json()['reason'], 'busy')
        mode.busy = False

    def test_unconfigured_api_has_actionable_error_and_does_not_erase_history(self):
        self.settings(default_provider='deepseek')
        r = self.client.post('/c/gpt/api/chat', json={'mode': 'talk', 'text': '你好'})
        self.assertEqual(r.json()['reason'], 'provider-unavailable')
        events = self.client.get('/c/gpt/api/chat?wait=0').json()['events']
        self.assertTrue(any(e['type'] == 'error' and '金鑰' in e['text'] for e in events))
        self.assertTrue(any(e['type'] == 'hinata' and e['mode'] == 'talk' for e in events))

    def test_antigravity_turn_that_stops_before_publishing_is_asked_once_more(self):
        from story_tools import STORY_RETRY
        mode = self.app.state.players['gpt'].state.runtime.chat.mode('story')
        source = Path(mode.cfg['stories_dir']) / '_sources/n8715mb/ch_001.txt'
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text('ねこです。', encoding='utf-8')

        def publish(tools, ident):
            tools.execute('write_file', {'path': f'{ident}/meta.json', 'text': json.dumps({
                'title': '小貓', 'kind': 'syosetu', 'summary': '測試', 'category': '奇幻', 'source': {'ncode': 'n8715mb'}})})
            tools.execute('write_file', {'path': f'{ident}/parts/01.txt', 'text': 'ねこです。\n是小貓。\n'})
            tools.execute('write_file', {'path': f'{ident}/glossary.md',
                                         'text': '| 原文 | 日文稿 | 中文字幕 | 避免寫法 | 說明 |\n'})
            self.assertTrue(tools.execute('check_story', {'id': ident})['ok'])

        # (接口, 重試那一輪是否失敗, 預期的各輪 (提示是否為重試句, 工作階段))
        cases = [('antigravity', False, [(False, 'old'), (True, 'old')]),
                 ('antigravity', True, [(False, 'old'), (True, 'old'), (False, None)]),
                 ('grok-build', False, [(False, 'old')])]
        for index, (kind, broken, expected) in enumerate(cases):
            with self.subTest(kind=kind, broken=broken):
                calls = []
                start = len(mode.hub.events)
                mode.busy = True
                mode.session_id = 'old'

                def turn(runner, tools, system, prompt, env, workspace, log_path, session, remember, say):
                    calls.append((prompt == STORY_RETRY, session))
                    if len(calls) == 1:
                        tools.execute('read_source', {'path': '_sources/n8715mb/ch_001.txt', 'offset': 0, 'limit': 2000})
                        say('等我一下。')
                    elif broken and len(calls) == 2:
                        raise ValueError('Request contains an invalid argument.')
                    else:
                        publish(tools, f'retry{index}')
                        say('第一段放上書架了。')

                with patch('chat.run_story_cli', side_effect=turn):
                    mode._run_provider('繼續', {'id': kind, 'kind': kind, 'name': '測試接口', 'model': 'test'})
                self.assertEqual(calls, expected)
                errors = [e for e in list(mode.hub.events)[start:] if e['type'] == 'error']
                self.assertEqual(len(errors), 1 if kind == 'grok-build' else 0)
                self.assertFalse(mode.busy)

    def test_novel_turn_without_publication_explains_progress_before_idle(self):
        for kind in ('antigravity', 'grok-build'):
            with self.subTest(kind=kind):
                self.check_novel_turn_notice(kind)

    def check_novel_turn_notice(self, kind):
        mode = self.app.state.players['gpt'].state.runtime.chat.mode('story')
        provider = {'id': kind, 'kind': kind, 'name': '測試接口', 'model': 'test'}
        cases = [
            ('https://ncode.syosetu.com/n8715mb/ 想聽這個', '等我一下。', 'none', '原文還沒抓'),
            ('《AI小説のみわけかた》', '我去看看。', 'none', '原文還沒抓'),
            ('繼續', '讀好了。', 'source', '改編還沒寫完'),
            ('想聽這本', '等我一下。', 'missing', 'read_file：找不到檔案'),
            ('改編這本小說', '稿子寫好了。', 'draft', '還沒通過檢查'),
            ('推薦幾本小說', '這幾本如何？<choices>甲|乙</choices>', 'none', None),
            ('《AI小説のみわけかた》', '請選範圍。<choices>一話|兩話</choices>', 'none', None),
            ('《AI小説のみわけかた》', '已上架。', 'publish', None),
        ]
        source = Path(mode.cfg['stories_dir']) / '_sources/n8715mb/ch_001.txt'
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text('ねこです。', encoding='utf-8')
        for text, reply, action, expected in cases:
            with self.subTest(action=action, text=text):
                start = len(mode.hub.events)
                mode.busy = True

                def finish(runner, tools, system, prompt, env, workspace, log_path, session, remember, say):
                    if action == 'source':
                        tools.execute('read_source', {'path': '_sources/n8715mb/ch_001.txt', 'offset': 0, 'limit': 2000})
                    elif action == 'missing':
                        with self.assertRaises(ValueError):
                            tools.execute('read_file', {'path': 'nowhere/meta.json'})
                    elif action in ('draft', 'publish'):
                        tools.execute('write_file', {'path': 'novel/meta.json', 'text': json.dumps({
                            'title': '小貓', 'kind': 'syosetu', 'summary': '測試', 'category': '奇幻',
                            'source': {'ncode': 'n8715mb'}})})
                        tools.execute('write_file', {'path': 'novel/parts/01.txt', 'text': 'ねこです。\n是小貓。\n'})
                        if action == 'publish':
                            tools.execute('write_file', {'path': 'novel/glossary.md',
                                                        'text': '| 原文 | 日文稿 | 中文字幕 | 避免寫法 | 說明 |\n'})
                            self.assertTrue(tools.execute('check_story', {'id': 'novel'})['ok'])
                    say(reply)

                with patch('chat.run_story_cli', side_effect=finish):
                    mode._run_provider(text, provider)
                events = list(mode.hub.events)[start:]
                errors = [e for e in events if e['type'] == 'error']
                if expected:
                    self.assertEqual(len(errors), 1)
                    self.assertIn(expected, errors[0]['text'])
                    self.assertLess(events.index(errors[0]), next(i for i, e in enumerate(events)
                                                                  if e['type'] == 'busy' and not e['value']))
                    self.assertIn(errors[0], mode.log)
                else:
                    self.assertEqual(errors, [])
                self.assertFalse(mode.busy)
        self.assertEqual(self.client.get('/c/claude/api/stories/novel').status_code, 404)

    def test_story_tool_denial_is_visible_and_persisted_before_idle(self):
        for kind in ('antigravity', 'grok-build'):
            with self.subTest(kind=kind):
                self.check_story_tool_denial(kind)

    def check_story_tool_denial(self, kind):
        mode = self.app.state.players['gpt'].state.runtime.chat.mode('story')
        provider = {'id': kind, 'kind': kind, 'name': '測試接口', 'model': 'test'}
        start = len(mode.hub.events)

        def denied(runner, tools, system, prompt, env, workspace, log_path, session, remember, say):
            tools.report_error('run_command', '說故事時只能用自己書庫的故事工具。')
            with self.assertRaises(ValueError):
                tools.execute('read_source', {'path': '../claude/private.txt', 'offset': 0, 'limit': 2000})
            say('先停在這裡。')

        with patch('chat.run_story_cli', side_effect=denied):
            mode._run_provider('你好', provider)
        events = list(mode.hub.events)[start:]
        errors = [e for e in events if e['type'] == 'error']
        self.assertEqual(len(errors), 2)
        self.assertIn('run_command', errors[0]['text'])
        self.assertIn('read_source', errors[1]['text'])
        self.assertTrue(all(e in mode.log for e in errors))
        self.assertEqual(events[-1]['type'], 'busy')
        self.assertFalse(events[-1]['value'])

    def test_other_story_providers_keep_guidance_and_silent_tool_errors(self):
        mode = self.app.state.players['gpt'].state.runtime.chat.mode('story')

        def finish(tools, say):
            self.assertIsNone(tools.on_error)
            with self.assertRaises(ValueError):
                tools.execute('read_file', {'path': '../private.txt'})
            say('等我一下。')

        for kind in ('openai-compatible', 'codex'):
            with self.subTest(kind=kind):
                provider = {'id': kind, 'kind': kind, 'name': '測試接口', 'model': 'test'}
                self.assertNotIn('read_source', mode._story_system(provider))
                start = len(mode.hub.events)
                mode.busy = True
                with patch.object(ProviderRunner, 'api_story', side_effect=lambda messages, tools, say, checkpoint:
                                  finish(tools, say)), patch('chat.run_story_cli', side_effect=
                                  lambda runner, tools, system, prompt, env, workspace, log_path, session, remember, say:
                                  finish(tools, say)):
                    mode._run_provider('https://ncode.syosetu.com/n8715mb/ 想聽這個', provider)
                events = list(mode.hub.events)[start:]
                self.assertFalse(any(e['type'] == 'error' for e in events), events)
                self.assertFalse(mode.busy)

    def test_chunked_providers_continued_novel_without_tools_explains_before_idle(self):
        for kind in ('antigravity', 'grok-build'):
            with self.subTest(kind=kind):
                self.check_continued_novel_notice(kind)

    def check_continued_novel_notice(self, kind):
        mode = self.app.state.players['gpt'].state.runtime.chat.mode('story')
        provider = {'id': kind, 'kind': kind, 'name': '測試接口', 'model': 'test'}
        mode._push({'type': 'user', 'text': 'https://kakuyomu.jp/works/123 想聽這本小說'})
        mode._push({'type': 'hinata', 'text': '等我一下。'})
        mode._push({'type': 'user', 'text': '繼續（故事長度：約 15 分鐘）'})
        mode.busy = True
        with patch('chat.run_story_cli'):
            mode._run_provider('繼續（故事長度：約 15 分鐘）', provider)
        self.assertIn('原文還沒抓', mode.log[-1]['text'])
        self.assertEqual(mode.log[-1]['type'], 'error')
        self.assertFalse(mode.busy)

    def test_switch_replays_only_this_character_and_never_reuses_claude_resume(self):
        self.settings(allow_character_switch=True)
        hub = self.app.state.players['gpt'].state.runtime.chat
        mode = hub.mode('talk')
        mode._push({'type': 'user', 'text': '記得我們的約定'})
        mode._say('[happy]\n覚えてるよ。\n我記得喔。')
        self.app.state.players['claude'].state.runtime.chat.mode('talk')._push({'type': 'user', 'text': 'OTHER CHARACTER SECRET'})
        mode.session_id = 'claude-session'
        mode.provider_fingerprint = hub.providers.fingerprint(hub.providers.resolve('gpt', 'talk'))
        body = hub.providers.public()
        body['providers']['custom'].update(base_url='http://127.0.0.1:9999/v1', model='local-test', no_auth=True)
        hub.providers.save(body)
        hub.providers.select('gpt', 'talk', 'custom')
        self.assertIsNone(mode._begin())
        self.assertIsNone(mode.session_id)
        mode._push({'type': 'user', 'text': '接下去'})
        with patch.object(ProviderRunner, 'complete', return_value='[smile]\nもちろん。\n當然可以。') as complete:
            mode._run('接下去')
        prompt = complete.call_args.args[1]
        self.assertIn('記得我們的約定', prompt)
        self.assertIn('覚えてるよ。', prompt)
        self.assertNotIn('OTHER CHARACTER SECRET', prompt)
        self.assertFalse(mode.busy)
        self.assertEqual(mode.log[-1]['lines'][0]['zh'], '當然可以。')
        hub.providers.select('gpt', 'talk', 'claude')
        self.assertIsNone(mode._begin())
        self.assertNotIn('--resume', mode._command())
        mode.busy = False


    def test_story_provider_can_write_check_and_publish_without_cli_file_access(self):
        body = self.client.get('/api/ai-settings').json()
        body['default_provider'] = 'custom'
        mode = self.app.state.players['gpt'].state.runtime.chat.mode('story')
        operations = [
            ('write_file', {'path': 'new-story/meta.json', 'text': json.dumps({'title': '新故事', 'kind': 'original', 'summary': '測試故事', 'category': '奇幻'})}),
            ('write_file', {'path': 'new-story/parts/01.txt', 'text': '[smile]\nこんにちは。\n你好。\n'}),
            ('write_file', {'path': 'new-story/glossary.md', 'text': '| 原文 | 日文稿 | 中文字幕 | 避免寫法 | 說明 |\n'}),
            ('check_story', {'id': 'new-story'}),
        ]
        calls = [{'id': f'call-{i}', 'type': 'function',
                  'function': {'name': name, 'arguments': json.dumps(arguments)}}
                 for i, (name, arguments) in enumerate(operations)]
        received = []
        edit_calls = [
            {'id': 'edit', 'type': 'function', 'function': {'name': 'edit_file', 'arguments': json.dumps({
                'path': 'new-story/parts/01.txt', 'old_text': '你好。', 'new_text': '早安。'})}},
            {**calls[-1], 'id': 'recheck'},
        ]
        replies = iter([{'content': '我來寫囉。', 'reasoning_content': 'first reasoning', 'tool_calls': calls},
                        {'content': '放上書架了。', 'reasoning_content': 'final reasoning'},
                        {'content': '我來修稿。', 'tool_calls': edit_calls},
                        {'content': '修稿完成。'}])

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                received.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                message = next(replies)
                payload = json.dumps({'choices': [{'message': message}]}).encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                body['providers']['custom'].update(base_url=f'http://127.0.0.1:{server.server_port}',
                                                   model='test', no_auth=True)
                self.assertEqual(self.client.put('/api/ai-settings', json=body).status_code, 200)
                # Her storytelling notes would ask the same server about what was typed.
                with patch.object(mode, '_maybe_consolidate_memory'):
                    for text in ('寫個故事', '繼續'):
                        self.assertIsNone(mode._begin())
                        mode._push({'type': 'user', 'text': text})
                        mode._run(text)
            finally:
                server.shutdown()
        self.assertEqual(received[0]['model'], 'test')
        self.assertTrue({'edit_file', 'check_story'} <= {tool['function']['name'] for tool in received[0]['tools']})
        self.assertIn(STORY_EDIT_GUIDANCE, received[2]['messages'][0]['content'])
        self.assertEqual(received[1]['messages'][2]['reasoning_content'], 'first reasoning')
        self.assertEqual([msg['tool_call_id'] for msg in received[1]['messages'][3:]], ['call-0', 'call-1', 'call-2', 'call-3'])
        self.assertEqual(received[2]['messages'][-2]['reasoning_content'], 'final reasoning')
        self.assertIn('繼續', received[2]['messages'][-1]['content'])
        self.assertEqual([msg['tool_call_id'] for msg in received[3]['messages'][-2:]], ['edit', 'recheck'])
        part = Path(mode.cfg['stories_dir']) / 'new-story/parts/01.txt'
        self.assertIn('早安。', part.read_text(encoding='utf-8'))
        self.assertEqual(self.client.get('/c/gpt/api/stories/new-story').status_code, 200)
        self.assertEqual(self.client.get('/c/claude/api/stories/new-story').status_code, 404)
        self.assertTrue(any(e['type'] == 'library' and e['story'] == 'new-story' for e in mode.hub.events))


class TransportTests(unittest.TestCase):
    def test_http_transport_sends_utf8_model_prompt_auth_and_accepts_full_endpoint(self):
        received = []
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                received.append((self.path, self.headers.get('Authorization'), json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
                data = json.dumps({'choices': [{'message': {'content': '[smile]\n你好'}, 'finish_reason': 'stop'}]}).encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            def log_message(self, *args):
                pass
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        for suffix in ('/v1', '/v1/chat/completions'):
            runner = ProviderRunner({'name': 'Local', 'kind': 'openai-compatible', 'base_url': f'http://127.0.0.1:{server.server_port}{suffix}',
                                     'api_key': 'local-secret', 'model': 'story-model', 'talk_model': 'talk-model'})
            self.assertIn('你好', runner.complete('角色書', '對話內容', {}, voiced=True))
        for path, auth, data in received:
            self.assertEqual(path, '/v1/chat/completions')
            self.assertEqual(auth, 'Bearer local-secret')
            self.assertEqual(data['model'], 'talk-model')
            self.assertEqual(data['messages'][0]['content'], '角色書')

    def test_http_transport_can_stop_during_an_unlimited_response_read(self):
        reading = threading.Event()
        release = threading.Event()

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                self.send_response(200)
                self.send_header('Connection', 'close')
                self.send_header('Content-Length', '100')
                self.end_headers()
                release.wait(10)

            def log_message(self, *args):
                pass

        read = HTTPResponse.read

        def observe_read(response, size):
            reading.set()
            return read(response, size)

        with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                runner = ProviderRunner({'kind': 'openai-compatible', 'model': 'test',
                                         'base_url': f'http://127.0.0.1:{server.server_port}'})
                with patch.object(HTTPResponse, 'read', observe_read), ThreadPoolExecutor() as pool:
                    reply = pool.submit(runner.complete, 'system', 'prompt', {})
                    try:
                        self.assertTrue(reading.wait(5))
                        self.assertIsNone(runner.api_socket.gettimeout())
                        runner.stop()
                        with self.assertRaises(Cancelled):
                            reply.result(timeout=5)
                    finally:
                        release.set()
            finally:
                server.shutdown()

    def test_cancel_prevents_replies_even_if_transport_completes(self):
        runner = ProviderRunner({'name': 'Local', 'kind': 'openai-compatible', 'model': 'test'})
        def complete(*args):
            runner.stop()
            return 'must not be shown'
        with patch.object(runner, '_api', side_effect=complete), self.assertRaises(Cancelled):
            runner.complete('system', 'message', {})

    def test_cli_output_protocols_extract_only_final_text(self):
        cases = [
            ('codex', '\n'.join(json.dumps(e) for e in [
                {'type': 'item.completed', 'item': {'type': 'reasoning', 'text': 'hidden'}},
                {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': '[smile]你好'}},
                {'type': 'turn.completed'},
            ])),
            ('antigravity', json.dumps({'event': 'result', 'result': {'status': 'SUCCESS', 'response': '[smile]你好'}})),
            ('grok-build', '[smile]你好'),
        ]
        for kind, output in cases:
            with self.subTest(kind=kind):
                proc = cli_proc(output)
                runner = ProviderRunner({'kind': kind, 'name': kind, 'model': 'chosen-model'})
                with patch.object(ProviderSettings, 'executable', return_value='cli.exe'), patch('provider_runner.subprocess.Popen', return_value=proc) as spawn:
                    result = runner.complete('角色書', '你好', {'TEST': 'value'})
                self.assertEqual(result, '[smile]你好')
                proc.stdin.close.assert_called_once()
                self.assertIsNone(proc.wait.call_args.kwargs.get('timeout'))
                cmd = spawn.call_args.args[0]
                self.assertIn('chosen-model', cmd)
                self.assertNotIn('--resume', cmd)
                self.assertNotIn('--always-approve', cmd)

    def test_web_search_is_opened_only_for_the_call_that_asks(self):
        searched = '\n'.join(json.dumps(e) for e in [
            {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': '查一下。'}},
            {'type': 'item.completed', 'item': {'type': 'web_search', 'query': '映画'}},
            {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': '[smile]你好'}},
            {'type': 'turn.completed'},
        ])
        for kind, output, on, off in (
                ('codex', searched, 'web_search="live"', 'web_search="disabled"'),
                ('grok-build', '先查一下。[smile]你好', 'web_search', '')):
            for search in (True, False):
                with self.subTest(kind=kind, search=search):
                    proc = cli_proc(output)
                    runner = ProviderRunner({'kind': kind, 'name': kind})
                    with patch.object(ProviderSettings, 'executable', return_value='cli.exe'), patch(
                            'provider_runner.subprocess.Popen', return_value=proc) as spawn:
                        result = runner.complete('角色書', '你好', {}, search=search)
                    cmd = spawn.call_args.args[0]
                    self.assertEqual(result, '[smile]你好' if search or kind == 'codex' else output)
                    self.assertEqual('--disable-web-search' in cmd, kind == 'grok-build' and not search)
                    if kind == 'codex':
                        self.assertIn(on if search else off, cmd)
                        self.assertNotIn(off if search else on, cmd)
                    else:
                        self.assertEqual(cmd[cmd.index('--tools') + 1], on if search else off)

    def test_trace_logs_each_step_with_its_time_and_how_the_call_ended(self):
        output = '\n'.join(json.dumps(e) for e in [
            {'type': 'turn.started'},
            {'type': 'item.completed', 'item': {'type': 'web_search', 'query': '映画 評判'}},
            {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': '[smile]\n聞いたよ\n聽說了'}},
            {'type': 'turn.completed', 'usage': {'input_tokens': 9}},
        ]) + '\n'
        with tempfile.TemporaryDirectory() as temp:
            trace = Path(temp) / 'last_reply.log'
            for plain in (output, '[smile]你好\n'):
                runner = ProviderRunner({'kind': 'codex' if plain == output else 'grok-build', 'name': 'cli', 'model': 'm1'})
                with patch.object(ProviderSettings, 'executable', return_value='cli.exe'), patch(
                        'provider_runner.subprocess.Popen', return_value=cli_proc(plain)):
                    runner.complete('角色書', '你好', {}, search=True, trace=trace)
            text = trace.read_text(encoding='utf-8')
        first, second = text.strip().split('\n\n')
        self.assertIn('cli m1', first.splitlines()[0])
        self.assertIn('search=on', first.splitlines()[0])
        self.assertRegex(first, r'\d+\.\ds item\.completed web_search 映画 評判')
        self.assertIn('agent_message [smile] 聞いたよ 聽說了', first)
        self.assertIn('input_tokens', first)
        self.assertTrue(first.splitlines()[-1].endswith('exit 0'))
        self.assertIn('text (10 chars)', second)

    def test_trace_names_antigravity_steps_and_why_a_call_failed(self):
        def step(**body):
            return {'event': 'step_update', 'step_update': {'conversation_id': 'c', **body}}
        search = {'name': 'search_web', 'parameters': {'query': '映画 評判'}}
        output = '\n'.join(json.dumps(e) for e in [
            {'event': 'init', 'init': {'tools': ['search_web'], 'permission_mode': 'request-review'}},
            step(state='ACTIVE', step_type='tool', tool_name='search_web', tool_info=search),
            step(state='ACTIVE', step_type='agent_response', text_delta='聞い'),
            step(state='DONE', step_type='agent_response', usage={'input_tokens': 9}),
            {'event': 'result', 'result': {'status': 'ERROR', 'response': '', 'error': 'blocked by content safety filters'}},
        ]) + '\n'
        with tempfile.TemporaryDirectory() as temp:
            trace = Path(temp) / 'last_reply.log'
            proc = cli_proc(output, 3)
            proc.stderr = io.StringIO('error: The prompt could not be submitted.\n')
            runner = ProviderRunner({'kind': 'antigravity', 'name': 'Antigravity CLI', 'model': 'm1'})
            with patch.object(ProviderSettings, 'executable', return_value='agy.exe'), patch(
                    'provider_runner.subprocess.Popen', return_value=proc):
                with self.assertRaisesRegex(ValueError, '內容安全審查'):
                    runner.complete('角色書', '你好', {}, trace=trace)
            text = trace.read_text(encoding='utf-8')
        self.assertRegex(text, r'\d+\.\ds tool search_web ACTIVE \{"query": "映画 評判"\}')
        self.assertNotIn('聞い', text)  # Pieces of a reply still arriving are not steps.
        self.assertIn('agent_response DONE {"input_tokens": 9}', text)
        self.assertIn('result ERROR blocked by content safety filters', text)
        self.assertIn('stderr error: The prompt could not be submitted.', text)
        self.assertTrue(text.strip().endswith('exit 3'))
        self.assertNotIn('?', text)

    def test_story_tools_reject_cross_character_paths_runtime_and_arbitrary_commands(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            folder = root / 'characters/gpt/stories'
            folder.mkdir(parents=True)
            runner = ProviderRunner({'kind': 'codex'})
            publish = Mock()
            tools = StoryTools(root, folder, publish, {}, runner)
            for path in ('../../../claude/persona.md', '../outside.txt', '_talk/history.json', 'C:/Windows/test', 'x/../../escape.txt'):
                with self.subTest(path=path), self.assertRaises(ValueError):
                    tools.execute('write_file', {'path': path, 'text': 'bad'})
            with self.assertRaises(ValueError):
                tools.execute('shell', {'command': 'anything'})
            with self.assertRaises(ValueError):
                tools.execute('novel', {'args': ['fetch', 'n1234ab', '--out=/outside']})
            publish.assert_not_called()

    def test_story_tools_keep_the_listing_short_and_forget_errors_she_got_past(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            folder = root / 'characters/gemini/stories'
            for number in (*range(1, 101), 153):
                path = folder / f'long/parts/{number:02d}.txt'
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('ねこ。\n貓。\n', encoding='utf-8')
            (folder / 'long/meta.json').write_text('{}', encoding='utf-8')
            (folder / 'short/parts').mkdir(parents=True)
            (folder / 'short/parts/01.txt').write_text('ねこ。\n貓。\n', encoding='utf-8')
            tools = StoryTools(root, folder, Mock(), {}, ProviderRunner({'kind': 'antigravity'}))
            self.assertEqual(sorted(tools.execute('list_files', {})), [
                'long/meta.json', 'long/parts/01.txt ～ 153.txt（共 101 段）', 'short/parts/01.txt'])
            with self.assertRaises(ValueError):
                tools.execute('read_file', {'path': 'long/parts/154.txt'})
            self.assertIn('read_file', tools.last_error)
            self.assertIn('還沒有讀後筆記', tools.execute('read_file', {'path': 'long/discuss/notes.md'}))
            self.assertEqual(tools.last_error, '')
            with self.assertRaises(ValueError):
                tools.execute('read_file', {'path': 'long/discuss/book.json'})

    def test_check_story_rejects_chinese_words_in_spoken_lines(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            folder = root / 'characters/gemini/stories'
            folder.mkdir(parents=True)
            publish = Mock()
            tools = StoryTools(root, folder, publish, {}, ProviderRunner({'kind': 'codex'}))
            meta = {'title': '小貓', 'kind': 'original', 'summary': '測試', 'category': '奇幻'}
            tools.execute('write_file', {'path': 'cat/meta.json', 'text': json.dumps(meta)})
            tools.execute('write_file', {'path': 'cat/glossary.md', 'text': '| 原文 | 日文稿 | 中文字幕 | 避免寫法 | 說明 |\n'})
            tools.execute('write_file', {'path': 'cat/parts/01.txt',
                                         'text': 'さあ大哥哥、お話しするにゃ。\n來吧大哥哥，本喵要講故事囉。\n\n'
                                                 '気温とは別の寒さが背中を這い上がった。\n一股寒意爬上背脊。\n'})
            result = tools.execute('check_story', {'id': 'cat'})
            self.assertFalse(result['ok'])
            self.assertEqual(len([i for i in result['issues'] if '混入中文' in i]), 1)
            self.assertIn('哥', result['issues'][-1])
            publish.assert_not_called()
            tools.execute('write_file', {'path': 'cat/parts/01.txt',
                                         'text': 'さあお兄さん、お話しするにゃ。\n來吧大哥哥，本喵要講故事囉。\n'})
            self.assertTrue(tools.execute('check_story', {'id': 'cat'})['ok'])

    def test_check_story_limits_a_characters_pet_word_per_unrecorded_part(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            character = root / 'characters/claude'
            folder = character / 'stories'
            folder.mkdir(parents=True)
            (character / 'character.json').write_text(json.dumps({'word_limits': {'けれど': 1}}), encoding='utf-8')
            tools = StoryTools(root, folder, Mock(), {}, ProviderRunner({'kind': 'codex'}))
            meta = {'title': '雨', 'kind': 'original', 'summary': '測試', 'category': '奇幻'}
            tools.execute('write_file', {'path': 'rain/meta.json', 'text': json.dumps(meta)})
            tools.execute('write_file', {'path': 'rain/glossary.md', 'text': '| 原文 | 日文稿 | 中文字幕 | 避免寫法 | 說明 |\n'})
            twice = 'けれど、雨はやみません。\n可是雨沒有停。\n\n少し寒いですけれど、平気ですわ。\n有點冷，但不要緊。\n'
            tools.execute('write_file', {'path': 'rain/parts/01.txt', 'text': twice})
            result = tools.execute('check_story', {'id': 'rain'})
            self.assertFalse(result['ok'])
            self.assertIn('第 1 段「けれど」出現 2 次', result['issues'][-1])
            self.assertIn('少し寒いですけれど', result['issues'][-1])
            story = load_story(folder / 'rain')
            audio = character / 'output/stories/rain/irodori'
            audio.mkdir(parents=True)
            (audio / f'0000-{story.segments[0].key}.ogg').write_bytes(b'')
            self.assertTrue(tools.execute('check_story', {'id': 'rain'})['ok'])
            tools.execute('write_file', {'path': 'rain/parts/02.txt',
                                         'text': '雨はやみません。\n雨沒有停。\n\n少し寒いですけれど、平気ですわ。\n有點冷，但不要緊。\n'})
            self.assertTrue(tools.execute('check_story', {'id': 'rain'})['ok'])

    def test_check_story_wants_the_rooms_japanese_name_in_japanese_lines(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            character = root / 'characters/claude'
            folder = character / 'stories'
            folder.mkdir(parents=True)
            (character / 'character.json').write_text(json.dumps({'room': '橙花書房', 'room_ja': '橘の書斎'}), encoding='utf-8')
            tools = StoryTools(root, folder, Mock(), {}, ProviderRunner({'kind': 'codex'}))
            meta = {'title': '雨', 'kind': 'original', 'summary': '測試', 'category': '奇幻'}
            tools.execute('write_file', {'path': 'rain/meta.json', 'text': json.dumps(meta)})
            tools.execute('write_file', {'path': 'rain/glossary.md', 'text': '| 原文 | 日文稿 | 中文字幕 | 避免寫法 | 說明 |\n'})
            tools.execute('write_file', {'path': 'rain/parts/01.txt', 'text': 'ようこそ、橙花書房へ。\n歡迎來到橙花書房。\n'})
            result = tools.execute('check_story', {'id': 'rain'})
            self.assertFalse(result['ok'])
            self.assertIn('日文行改成「橘の書斎」', result['issues'][-1])
            # The subtitle keeps the Chinese name.
            tools.execute('write_file', {'path': 'rain/parts/01.txt', 'text': 'ようこそ、橘の書斎へ。\n歡迎來到橙花書房。\n'})
            self.assertTrue(tools.execute('check_story', {'id': 'rain'})['ok'])

    def test_check_story_rejects_a_part_told_as_a_report(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            character = root / 'characters/gpt'
            folder = character / 'stories'
            folder.mkdir(parents=True)
            config = {'word_limits': {'作者': {'limit': 2, 'hint': '把寫的人當主角'}}, 'quote_lines': 3}
            (character / 'character.json').write_text(json.dumps(config), encoding='utf-8')
            tools = StoryTools(root, folder, Mock(), {}, ProviderRunner({'kind': 'codex'}))
            meta = {'title': '隨筆', 'kind': 'original', 'summary': '測試', 'category': '奇幻'}
            tools.execute('write_file', {'path': 'essay/meta.json', 'text': json.dumps(meta)})
            tools.execute('write_file', {'path': 'essay/glossary.md', 'text': '| 原文 | 日文稿 | 中文字幕 | 避免寫法 | 說明 |\n'})
            report = '作者は、その違和感に名前を付けようとする。\n作者想替違和感找個名字。\n\n'
            scene = '彼女は画面を閉じて、小さく息を吐いた。\n她關掉畫面，輕輕吐了口氣。\n\n'
            spoken = '「これはバグじゃないの。仕様よ」\n「這不是錯誤，是規格。」\n\n'
            tools.execute('write_file', {'path': 'essay/parts/01.txt', 'text': report * 3 + scene * 17})
            issues = tools.execute('check_story', {'id': 'essay'})['issues']
            self.assertTrue(any('第 1 段「作者」出現 3 次，每段最多 2 次。把寫的人當主角' in i for i in issues))
            self.assertTrue(any('第 1 段只有 0 句帶「」的台詞，至少 3 句' in i for i in issues))
            tools.execute('write_file', {'path': 'essay/parts/01.txt', 'text': report * 2 + spoken * 3 + scene * 15})
            self.assertTrue(tools.execute('check_story', {'id': 'essay'})['ok'])
            # A short part is not asked for dialogue.
            tools.execute('write_file', {'path': 'essay/parts/01.txt', 'text': scene * 6})
            self.assertTrue(tools.execute('check_story', {'id': 'essay'})['ok'])

    def test_check_story_rejects_a_part_of_even_comma_heavy_lines(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            character = root / 'characters/gpt'
            folder = character / 'stories'
            folder.mkdir(parents=True)
            config = {'short_lines': 3, 'commas_per_sentence': 1.0}
            (character / 'character.json').write_text(json.dumps(config), encoding='utf-8')
            tools = StoryTools(root, folder, Mock(), {}, ProviderRunner({'kind': 'codex'}))
            meta = {'title': '隨筆', 'kind': 'original', 'summary': '測試', 'category': '奇幻'}
            tools.execute('write_file', {'path': 'essay/meta.json', 'text': json.dumps(meta)})
            tools.execute('write_file', {'path': 'essay/glossary.md', 'text': '| 原文 | 日文稿 | 中文字幕 | 避免寫法 | 說明 |\n'})
            choppy = '彼女は、文章にも、そんな未来を、静かに期待する。\n她期待文字也有這樣的未來。\n\n'
            smooth = '彼女は文章にもそんな未来を期待していると書いた。\n她寫道，期待文字也有這樣的未來。\n\n'
            brief = '強い。\n真強。\n\n'
            tools.execute('write_file', {'path': 'essay/parts/01.txt', 'text': choppy * 20})
            issues = tools.execute('check_story', {'id': 'essay'})['issues']
            self.assertTrue(any('第 1 段只有 0 行不到 15 個字，至少 3 行' in i for i in issues))
            self.assertTrue(any('第 1 段平均每句 3.00 個讀點，最多 1.00 個' in i for i in issues))
            tools.execute('write_file', {'path': 'essay/parts/01.txt', 'text': smooth * 17 + brief * 3})
            self.assertTrue(tools.execute('check_story', {'id': 'essay'})['ok'])
            # A range also turns back a part with the commas stripped out.
            config['commas_per_sentence'] = [0.4, 1.0]
            (character / 'character.json').write_text(json.dumps(config), encoding='utf-8')
            issues = tools.execute('check_story', {'id': 'essay'})['issues']
            self.assertTrue(any('第 1 段平均每句只有 0.00 個讀點，至少 0.40 個' in i for i in issues))
            paused = 'ところが、彼女は文章にもそんな未来を期待していると書いた。\n可是她寫道，期待文字也有這樣的未來。\n\n'
            tools.execute('write_file', {'path': 'essay/parts/01.txt', 'text': paused * 17 + brief * 3})
            self.assertTrue(tools.execute('check_story', {'id': 'essay'})['ok'])

    def test_check_story_limits_clipped_sentences_per_unrecorded_part(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            character = root / 'characters/grok'
            folder = character / 'stories'
            folder.mkdir(parents=True)
            (character / 'character.json').write_text(json.dumps({'short_sentence_share': 0.25}), encoding='utf-8')
            tools = StoryTools(root, folder, Mock(), {}, ProviderRunner({'kind': 'codex'}))
            meta = {'title': '斧', 'kind': 'original', 'summary': '測試', 'category': '奇幻'}
            tools.execute('write_file', {'path': 'axe/meta.json', 'text': json.dumps(meta)})
            tools.execute('write_file', {'path': 'axe/glossary.md', 'text': '| 原文 | 日文稿 | 中文字幕 | 避免寫法 | 說明 |\n'})
            clipped = 'さて、調査。そういう集め方。\n好，調查。就是這樣收集的。\n\n'
            full = '作者は読者から集めた手がかりを、ひとつずつ本文に書き足していった。\n作者把讀者給的線索一條條補進正文。\n\n'
            tools.execute('write_file', {'path': 'axe/parts/01.txt', 'text': clipped * 6 + full * 12})
            result = tools.execute('check_story', {'id': 'axe'})
            self.assertFalse(result['ok'])
            self.assertIn('第 1 段有 50% 的句子不到 10 個字，最多 25%', result['issues'][-1])
            self.assertIn('さて、調査。そういう集め方。', result['issues'][-1])
            tools.execute('write_file', {'path': 'axe/parts/01.txt', 'text': clipped * 2 + full * 16})
            self.assertTrue(tools.execute('check_story', {'id': 'axe'})['ok'])
            # Too few sentences to judge.
            tools.execute('write_file', {'path': 'axe/parts/01.txt', 'text': clipped * 6})
            self.assertTrue(tools.execute('check_story', {'id': 'axe'})['ok'])
            tools.execute('write_file', {'path': 'axe/parts/01.txt', 'text': clipped * 6 + full * 12})
            story = load_story(folder / 'axe')
            audio = character / 'output/stories/axe/irodori'
            audio.mkdir(parents=True)
            (audio / f'0000-{story.segments[0].key}.ogg').write_bytes(b'')
            self.assertTrue(tools.execute('check_story', {'id': 'axe'})['ok'])

    def test_check_story_limits_an_adaptation_against_the_length_of_its_source(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            character = root / 'characters/grok'
            folder = character / 'stories'
            (folder / '_sources/n1').mkdir(parents=True)
            (character / 'character.json').write_text(json.dumps({'source_share': 0.6}), encoding='utf-8')
            line = '作者は読者から集めた手がかりを本文に書き足した。'
            (folder / '_sources/n1/ch_001.txt').write_text(f'　{line}\n\n' * 10, encoding='utf-8')
            tools = StoryTools(root, folder, Mock(), {}, ProviderRunner({'kind': 'codex'}))
            meta = {'title': '斧', 'kind': 'syosetu', 'summary': '測試', 'category': '奇幻',
                    'source': {'ncode': 'n1', 'chapters_covered': [1, 1]}}
            tools.execute('write_file', {'path': 'axe/meta.json', 'text': json.dumps(meta)})
            tools.execute('write_file', {'path': 'axe/glossary.md', 'text': '| 原文 | 日文稿 | 中文字幕 | 避免寫法 | 說明 |\n'})
            block = f'{line}\n作者把線索補進正文。\n\n'
            tools.execute('write_file', {'path': 'axe/parts/01.txt', 'text': block * 9})
            result = tools.execute('check_story', {'id': 'axe'})
            self.assertFalse(result['ok'])
            self.assertIn('是原文 240 字的 90%，最多 60%', result['issues'][-1])
            tools.execute('write_file', {'path': 'axe/parts/01.txt', 'text': block * 6})
            self.assertTrue(tools.execute('check_story', {'id': 'axe'})['ok'])
            tools.execute('write_file', {'path': 'axe/parts/01.txt', 'text': block * 9})
            meta['source']['chapters_covered'] = [1, 2]  # second chapter was never fetched
            tools.execute('write_file', {'path': 'axe/meta.json', 'text': json.dumps(meta)})
            self.assertTrue(tools.execute('check_story', {'id': 'axe'})['ok'])

    def test_check_story_requires_glossary_and_lists_lines_that_drift_from_it(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / 'stories'
            folder.mkdir()
            publish = Mock()
            tools = StoryTools(Path(temp), folder, publish, {}, ProviderRunner({'kind': 'codex'}))
            meta = {'title': '鄰居', 'kind': 'syosetu', 'summary': '測試', 'category': '奇幻', 'source': {'ncode': 'n1234ab'}}
            tools.execute('write_file', {'path': 'n/meta.json', 'text': json.dumps(meta)})
            tools.execute('write_file', {'path': 'n/parts/01.txt', 'text': (
                'タカヒロは七階に住んでいる。\n貴弘住在七樓。\n\n'
                '貴弘は隣人に挨拶した。\n高良向鄰居打招呼。\n')})
            result = tools.execute('check_story', {'id': 'n'})
            self.assertFalse(result['ok'])
            self.assertIn('還沒有術語表', result['issues'][-1])

            header = '# 術語表\n\n## 人物\n| 原文 | 日文稿 | 中文字幕 | 避免寫法 | 說明 |\n| --- | --- | --- | --- | --- |\n'
            for row, message in (('| 貴弘 | タカヒロ | 貴弘 | 主角 |', '5 欄'),
                                 ('| 貴弘 | 說タカヒロ | 貴弘 | — | 主角 |', '混入中文'),
                                 ('| 貴弘 | タカヒロ | タカヒロ | — | 主角 |', '不能有假名'),
                                 ('| 貴弘 | タカヒロ | 貴弘 | 貴 | 主角 |', '太短'),
                                 ('| 貴弘 | タカヒロ | 貴弘 | タカヒ | 主角 |', '正確寫法的一部分')):
                with self.subTest(row=row):
                    tools.execute('write_file', {'path': 'n/glossary.md', 'text': f'{header}{row}\n'})
                    issues = tools.execute('check_story', {'id': 'n'})['issues']
                    self.assertTrue(any(message in issue for issue in issues), issues)

            tools.execute('write_file', {'path': 'n/glossary.md',
                                         'text': f'{header}| 貴弘 | タカヒロ | 貴弘 | 高良 | 主角，住在七樓 |\n'})
            issues = tools.execute('check_story', {'id': 'n'})['issues']
            self.assertEqual(issues, ['第 1 段日文寫成「貴弘」，術語表是「タカヒロ」：貴弘は隣人に挨拶した。',
                                      '第 1 段字幕寫成「高良」，術語表是「貴弘」：高良向鄰居打招呼。'])
            publish.assert_not_called()
            tools.execute('edit_file', {'path': 'n/parts/01.txt', 'old_text': '貴弘は', 'new_text': 'タカヒロは'})
            tools.execute('edit_file', {'path': 'n/parts/01.txt', 'old_text': '高良向', 'new_text': '貴弘向'})
            tools.execute('edit_file', {'path': 'n/glossary.md', 'old_text': '主角，', 'new_text': '主角。'})
            self.assertTrue(tools.execute('check_story', {'id': 'n'})['ok'])
            publish.assert_called_once_with('n')
            for path in ('n/glossary.txt', 'n/parts/glossary.md', 'glossary.md'):
                with self.subTest(path=path), self.assertRaises(ValueError):
                    tools.execute('write_file', {'path': path, 'text': header})

    def test_relay_stories_need_no_glossary(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / 'stories'
            folder.mkdir()
            tools = StoryTools(Path(temp), folder, Mock(), {}, ProviderRunner({'kind': 'codex'}))
            tools.execute('write_file', {'path': 'r/meta.json', 'text': json.dumps(
                {'title': '成品書', 'kind': 'relay', 'summary': '測試', 'category': '奇幻'})})
            tools.execute('write_file', {'path': 'r/parts/01.txt', 'text': 'ねこです。\n是小貓。\n'})
            self.assertTrue(tools.execute('check_story', {'id': 'r'})['ok'])


if __name__ == '__main__':
    unittest.main()
