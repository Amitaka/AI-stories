"""Model/effort selection must be visible, persisted and sent to the provider."""
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import subprocess
import threading
import time
import unittest
from fake_cli import cli_proc, sent
from unittest.mock import MagicMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from provider_models import ModelCatalog, runtime_settings
from provider_runner import ProviderRunner
from providers import ProviderSettings
import test_characters


CATALOG = {'models': [
    {'id': 'test-main', 'name': 'Main', 'efforts': ['low', 'medium', 'high'], 'default_effort': 'low', 'is_default': True},
    {'id': 'test-talk', 'name': 'Talk', 'efforts': ['medium', 'high'], 'default_effort': 'medium', 'is_default': False},
], 'default_model': 'test-main', 'source': 'Codex CLI model/list', 'error': ''}

AGY_MODELS = '''Fetching available models...
gemini-3.8-flash-high\tGemini 3.8 Flash (High)
gemini-3.8-flash-medium\tGemini 3.8 Flash (Medium)
gemini-3.8-flash-low\tGemini 3.8 Flash (Low)
claude-sonnet-4-6\tClaude Sonnet 4.6 (Thinking)
gpt-oss-120b-medium\tGPT-OSS 120B (Medium)
'''


def agy_report(cmd, **kwargs):
    if cmd[1:] == ['models']:
        return Mock(stdout=AGY_MODELS)
    if cmd[1:] in (['--print', '/model'], ['--print', '/model', '--model', 'gemini-3.8-flash']):
        return Mock(stdout='gemini-3.8-flash-high\tGemini 3.8 Flash (High)\n')
    if cmd[1:] == ['--print', '/model', '--model', 'gpt-oss-120b']:
        return Mock(stdout='gpt-oss-120b-medium\tGPT-OSS 120B (Medium)\n')
    raise AssertionError(f'Unexpected CLI command: {cmd}')


class ModelCatalogTests(unittest.TestCase):
    def test_grok_build_native_install_is_found_without_path_entry(self):
        with tempfile.TemporaryDirectory() as temp:
            profile = Path(temp)
            exe = profile / '.grok/bin/grok.exe'
            exe.parent.mkdir(parents=True)
            exe.touch()
            with patch.dict(os.environ, {'GROK_HOME': str(profile / '.grok')}), patch('providers.shutil.which', return_value=None), patch('providers.Path.home', return_value=profile):
                self.assertEqual(ProviderSettings.executable({'kind': 'grok-build'}), str(exe))

    def test_grok_build_catalog_reads_models_and_default_without_inference(self):
        output = 'You are logged in with grok.com.\n\nDefault model: grok-4.7\n\nAvailable models:\n  * grok-4.7 (default)\n  - grok-4.7-build-fast\n  - grok-4.6\n'
        with patch('provider_models.subprocess.run', return_value=Mock(stdout=output)) as run:
            catalog = ModelCatalog._query_grok_build('grok.exe')
        self.assertEqual(run.call_args.args[0], ['grok.exe', '--no-auto-update', 'models'])
        self.assertEqual(catalog['default_model'], 'grok-4.7')
        self.assertEqual([m['id'] for m in catalog['models']], ['grok-4.7', 'grok-4.7-build-fast', 'grok-4.6'])
        self.assertEqual(catalog['models'][0]['default_effort'], '')
        self.assertEqual(runtime_settings({'kind': 'grok-build', 'reasoning_effort': 'high'}, catalog, False),
                         {'model': 'grok-4.7', 'reasoning_effort': 'high'})
        with patch('provider_models.subprocess.run', return_value=Mock(stdout='Please log in.')):
            with self.assertRaises(ValueError):
                ModelCatalog._query_grok_build('grok.exe')

    def test_claude_catalog_lists_full_model_ids_without_sending_a_prompt(self):
        efforts = ['low', 'medium', 'high', 'xhigh', 'max']
        rows = [
            {'value': 'default', 'resolvedModel': 'claude-test-9-1', 'displayName': 'Default (recommended)',
             'supportedEffortLevels': efforts},
            {'value': 'opus', 'resolvedModel': 'claude-test-9-1', 'displayName': 'Test 9.1', 'supportedEffortLevels': efforts},
            {'value': 'claude-test-9-0', 'resolvedModel': 'claude-test-9-0', 'displayName': 'Test 9', 'supportedEffortLevels': efforts},
            {'value': 'claude-small-1', 'resolvedModel': 'claude-small-1', 'displayName': 'Small 1'},
            {'value': 'sonnet', 'displayName': 'Alias only'},
        ]
        output = '\n'.join(['not json', json.dumps({'type': 'system', 'subtype': 'hook_started'}),
                            json.dumps({'type': 'control_response', 'response': {'response': {'models': rows}}})])
        with patch('provider_models.subprocess.run', return_value=Mock(stdout=output)) as run:
            catalog = ModelCatalog._query_claude('claude.exe')
        self.assertEqual(json.loads(run.call_args.kwargs['input'])['request'], {'subtype': 'initialize'})
        self.assertEqual([(m['id'], m['name'], m['is_default']) for m in catalog['models']],
                         [('claude-test-9-1', 'Test 9.1', True), ('claude-test-9-0', 'Test 9', False),
                          ('claude-small-1', 'Small 1', False)])
        self.assertEqual(catalog['default_model'], 'claude-test-9-1')
        self.assertEqual(catalog['models'][0]['efforts'], ['low', 'medium', 'high', 'max'])
        self.assertEqual(catalog['models'][2]['efforts'], [])
        with patch('provider_models.subprocess.run', return_value=Mock(stdout='Please log in.')):
            with self.assertRaises(ValueError):
                ModelCatalog._query_claude('claude.exe')

    def test_claude_catalog_falls_back_to_the_built_in_list_and_caches_a_reading(self):
        catalog = ModelCatalog()
        missing = catalog.claude(None)
        self.assertTrue(missing['models'] and missing['error'])
        with tempfile.NamedTemporaryFile(suffix='.exe') as exe:
            with patch.object(catalog, '_query_claude', side_effect=subprocess.TimeoutExpired('claude', 30)):
                failed = catalog.claude(exe.name)
            self.assertEqual(failed['models'], missing['models'])
            self.assertIn('無法向 Claude Code 讀取', failed['error'])
            with patch.object(catalog, '_query_claude', return_value=CATALOG) as query:
                self.assertEqual(catalog.claude(exe.name, True), CATALOG)
                self.assertEqual(catalog.claude(exe.name), CATALOG)
            self.assertEqual(query.call_count, 1)

    def test_grok_build_reads_long_utf8_prompt_from_a_temporary_file(self):
        proc = cli_proc('連線成功')
        prompt = '測試長篇故事' * 10000
        work = None
        def spawn(cmd, **kwargs):
            nonlocal work
            work = Path(kwargs['cwd'])
            self.assertNotIn(prompt, cmd)
            self.assertEqual((work / cmd[cmd.index('--prompt-file') + 1]).read_text(encoding='utf-8'), '角色書\n\n---\n\n' + prompt)
            self.assertEqual(cmd[cmd.index('--tools') + 1], '')
            return proc
        runner = ProviderRunner({'kind': 'grok-build', 'name': 'Grok Build', 'model': 'grok-4.7'})
        with patch('provider_runner.ProviderSettings.executable', return_value='grok.exe'), patch('provider_runner.subprocess.Popen', side_effect=spawn):
            self.assertEqual(runner.complete('角色書', prompt, {}), '連線成功')
        self.assertFalse(work.exists())

    def test_antigravity_winget_install_is_found_without_path_entry(self):
        with tempfile.TemporaryDirectory() as temp:
            local = Path(temp)
            exe = local / 'Microsoft/WinGet/Links/agy.exe'
            exe.parent.mkdir(parents=True)
            exe.touch()
            with patch.dict(os.environ, {'LOCALAPPDATA': str(local)}), patch('providers.shutil.which', return_value=None), patch('providers.Path.home', return_value=local / 'profile'):
                self.assertEqual(ProviderSettings.executable({'kind': 'antigravity'}), str(exe))
                self.assertIsNone(ProviderSettings.executable({'kind': 'antigravity', 'command': str(local / 'missing.exe')}))

    def test_antigravity_reads_real_report_shape_and_groups_supported_effort_variants(self):
        with patch('provider_models.subprocess.run', side_effect=agy_report) as run:
            catalog = ModelCatalog._query_antigravity('agy.exe')
        self.assertEqual(len(catalog['models']), 3)
        self.assertEqual(catalog['default_model'], 'gemini-3.8-flash')
        gemini, claude, oss = catalog['models']
        self.assertEqual(gemini['efforts'], ['low', 'medium', 'high'])
        self.assertEqual(gemini['default_effort'], 'high')
        self.assertEqual(claude['efforts'], [])
        self.assertEqual(oss['default_effort'], 'medium')
        for call in run.call_args_list:
            self.assertEqual(call.kwargs['stdin'], subprocess.DEVNULL)
            self.assertEqual(call.kwargs['timeout'], 15)

    def test_antigravity_default_report_failure_keeps_models_without_inventing_a_default(self):
        def report(cmd, **kwargs):
            if cmd[1:] == ['--print', '/model']:
                raise subprocess.TimeoutExpired(cmd, 15)
            return agy_report(cmd, **kwargs)
        with patch('provider_models.subprocess.run', side_effect=report):
            catalog = ModelCatalog._query_antigravity('agy.exe')
        self.assertEqual(len(catalog['models']), 3)
        self.assertEqual(catalog['default_model'], '')
        self.assertTrue(catalog['error'])

    def test_antigravity_cache_refresh_and_sanitized_failures(self):
        catalog = ModelCatalog()
        with tempfile.NamedTemporaryFile(suffix='.exe') as exe:
            with patch.object(catalog, '_query_antigravity', return_value=CATALOG) as query:
                self.assertEqual(catalog.antigravity(exe.name), CATALOG)
                catalog.antigravity(exe.name)
                self.assertEqual(query.call_count, 1)
                catalog.antigravity(exe.name, refresh=True)
                self.assertEqual(query.call_count, 2)
            with patch.object(catalog, '_query_antigravity', side_effect=ValueError('secret report')):
                result = catalog.antigravity(exe.name, refresh=True)
        self.assertEqual(result['models'], [])
        self.assertNotIn('secret', result['error'])

    def test_a_turn_never_waits_for_a_catalog_it_already_has(self):
        catalog = ModelCatalog()
        renewed = threading.Event()
        newer = {**CATALOG, 'source': 'renewed'}
        with tempfile.NamedTemporaryFile(suffix='.exe') as exe:
            with patch.object(catalog, '_query_antigravity', return_value=CATALOG) as query:
                self.assertEqual(catalog.for_turn('antigravity', exe.name), CATALOG)
                self.assertEqual(catalog.for_turn('antigravity', exe.name), CATALOG)
                self.assertEqual(query.call_count, 1)
            key = f'antigravity:{exe.name}'
            catalog.cache[key] = (catalog.cache[key][0] - 301, CATALOG)

            def slow(_exe):
                renewed.wait(3)
                return newer

            with patch.object(catalog, '_query_antigravity', side_effect=slow) as query:
                self.assertEqual(catalog.for_turn('antigravity', exe.name), CATALOG)
                self.assertEqual(catalog.for_turn('antigravity', exe.name), CATALOG)
                renewed.set()
                for _ in range(300):
                    if not catalog.renewing:
                        break
                    time.sleep(.01)
                self.assertEqual(query.call_count, 1)
                self.assertEqual(catalog.for_turn('antigravity', exe.name), newer)

    def test_prewarm_catalogs_populates_installed_cli_providers_in_background(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fake_exe = root / 'agy.exe'
            fake_exe.write_bytes(b'')
            settings = ProviderSettings(root, {})
            done = threading.Event()

            def fake_for_turn(kind, exe):
                if kind == 'antigravity':
                    settings.catalog.cache[f'antigravity:{exe}'] = (time.monotonic(), CATALOG)
                    done.set()
                return CATALOG

            def fake_exec(provider):
                return str(fake_exe) if provider['kind'] == 'antigravity' else None

            with patch.object(ProviderSettings, 'executable', side_effect=fake_exec), patch.object(
                    settings.catalog, 'for_turn', side_effect=fake_for_turn) as call, patch(
                    'providers.find_claude', return_value='claude.exe'):
                settings.prewarm_catalogs()
                self.assertTrue(done.wait(3))
                for _ in range(300):
                    if call.call_count == 2:
                        break
                    time.sleep(.01)
            self.assertCountEqual(call.call_args_list, [((('antigravity', str(fake_exe))), {}),
                                                        ((('claude', 'claude.exe')), {})])

    def test_claude_settings_page_gets_the_list_at_hand_and_waits_only_for_a_refresh(self):
        with tempfile.TemporaryDirectory() as temp, tempfile.NamedTemporaryFile(suffix='.exe') as exe:
            settings = ProviderSettings(Path(temp), {})
            newer = {**CATALOG, 'source': 'renewed'}
            renewed = threading.Event()
            with patch('providers.find_claude', return_value=exe.name):
                with patch.object(settings.catalog, '_query_claude', return_value=CATALOG):
                    self.assertEqual(settings.model_info('claude')['source'], CATALOG['source'])
                key = f'claude:{exe.name}'
                settings.catalog.cache[key] = (settings.catalog.cache[key][0] - 301, CATALOG)

                def slow(_exe):
                    renewed.wait(3)
                    return newer

                with patch.object(settings.catalog, '_query_claude', side_effect=slow) as query:
                    self.assertEqual(settings.model_info('claude')['source'], CATALOG['source'])
                    renewed.set()
                    for _ in range(300):
                        if not settings.catalog.renewing:
                            break
                        time.sleep(.01)
                    self.assertEqual(query.call_count, 1)
                    self.assertEqual(settings.model_info('claude')['source'], 'renewed')
                with patch.object(settings.catalog, '_query_claude', return_value=CATALOG) as query:
                    self.assertEqual(settings.model_info('claude', True)['source'], CATALOG['source'])
                    self.assertEqual(query.call_count, 1)

    def test_antigravity_resolves_variants_and_does_not_inherit_unsupported_talk_effort(self):
        with patch('provider_models.subprocess.run', side_effect=agy_report):
            catalog = ModelCatalog._query_antigravity('agy.exe')
        p = {'kind': 'antigravity', 'reasoning_effort': 'low', 'talk_model': 'claude-sonnet-4-6'}
        self.assertEqual(runtime_settings(p, catalog, False), {'model': 'gemini-3.8-flash-low', 'reasoning_effort': 'low'})
        self.assertEqual(runtime_settings(p, catalog, True), {'model': 'claude-sonnet-4-6', 'reasoning_effort': ''})
        p['talk_model'] = 'gpt-oss-120b'
        self.assertEqual(runtime_settings(p, catalog, True), {'model': 'gpt-oss-120b-medium', 'reasoning_effort': 'medium'})
        p['talk_reasoning_effort'] = 'high'
        with self.assertRaises(ValueError):
            runtime_settings(p, catalog, True)
        p.update(model='gemini-3.8-flash-high')
        with self.assertRaises(ValueError):
            runtime_settings(p, catalog, False)

    def test_antigravity_keeps_the_cli_reported_model(self):
        proc = cli_proc('\n'.join(json.dumps(e) for e in [
            {'event': 'init', 'init': {'model': 'reported-model'}},
            {'event': 'result', 'result': {'status': 'SUCCESS', 'response': 'ok'}},
        ]))
        runner = ProviderRunner({'kind': 'antigravity', 'name': 'Antigravity', 'model': 'requested-model'})
        with patch('provider_runner.ProviderSettings.executable', return_value='agy.exe'), patch('provider_runner.subprocess.Popen', return_value=proc):
            self.assertEqual(runner.complete('system', 'prompt', {}), 'ok')
        self.assertEqual(runner.metadata['reported_model'], 'reported-model')
        self.assertEqual(runner.metadata['model'], 'requested-model')

    def test_catalog_handshake_reads_models_efforts_and_default_without_starting_turn(self):
        proc = Mock()
        proc.stdin = io.StringIO()
        proc.stdout = io.StringIO('\n'.join(json.dumps(e) for e in [
            {'id': 1, 'result': {}},
            {'id': 2, 'result': {'data': [
                {'model': 'available-model', 'displayName': 'Available', 'supportedReasoningEfforts': [{'reasoningEffort': 'high'}],
                 'defaultReasoningEffort': 'high', 'isDefault': True},
                {'model': 'hidden-model', 'hidden': True},
            ], 'nextCursor': None}},
        ]))
        # Keep input inspectable after the catalog closes the pipe.
        proc.stdin.close = Mock()
        proc.poll.return_value = None
        with patch('provider_models.subprocess.Popen', return_value=proc):
            result = ModelCatalog._query_codex('codex.exe')
        self.assertEqual(result['default_model'], 'available-model')
        self.assertEqual(result['models'][0]['efforts'], ['high'])
        self.assertEqual(len(result['models']), 1)
        methods = [json.loads(line)['method'] for line in proc.stdin.getvalue().splitlines()]
        self.assertEqual(methods, ['initialize', 'initialized', 'model/list'])
        proc.kill.assert_called_once()

    def test_unknown_default_is_not_presented_as_a_specific_model_or_effort(self):
        value = runtime_settings({'kind': 'codex'}, {'models': [], 'default_model': ''}, False)
        self.assertEqual(value, {'model': '', 'reasoning_effort': ''})

    def test_model_defaults_and_per_mode_overrides_are_resolved_consistently(self):
        p = {'kind': 'codex', 'talk_model': 'test-talk'}
        self.assertEqual(runtime_settings(p, CATALOG, False), {'model': 'test-main', 'reasoning_effort': 'low'})
        self.assertEqual(runtime_settings(p, CATALOG, True), {'model': 'test-talk', 'reasoning_effort': 'medium'})
        p.update(reasoning_effort='high', talk_reasoning_effort='medium')
        self.assertEqual(runtime_settings(p, CATALOG, False)['reasoning_effort'], 'high')
        self.assertEqual(runtime_settings(p, CATALOG, True)['reasoning_effort'], 'medium')
        p['talk_reasoning_effort'] = 'xhigh'
        with self.assertRaises(ValueError):
            runtime_settings(p, CATALOG, True)

    def test_cli_sends_the_selected_effort_using_its_provider_protocol(self):
        for kind, expected in [('codex', ['-c', 'model_reasoning_effort="high"']), ('antigravity', ['--effort', 'high']), ('grok-build', ['--effort', 'high'])]:
            with self.subTest(kind=kind):
                out = ('{"type":"item.completed","item":{"type":"agent_message","text":"ok"}}' if kind == 'codex'
                       else '{"event":"result","result":{"status":"SUCCESS","response":"ok"}}' if kind == 'antigravity' else 'ok')
                proc = cli_proc(out)
                runner = ProviderRunner({'kind': kind, 'name': kind, 'model': 'explicit-model', 'reasoning_effort': 'low', 'talk_reasoning_effort': 'high'})
                with patch('provider_runner.ProviderSettings.executable', return_value='cli.exe'), patch('provider_runner.subprocess.Popen', return_value=proc) as spawn:
                    self.assertEqual(runner.complete('system', 'user', {}, voiced=True), 'ok')
                cmd = spawn.call_args.args[0]
                self.assertIn(expected, [cmd[i:i+2] for i in range(len(cmd)-1)])
                self.assertEqual(runner.metadata['reasoning_effort'], 'high')

    def test_api_sends_effort_and_keeps_reported_model_separate_from_requested_model(self):
        response = MagicMock(status=200)
        response.__enter__.return_value = response
        response.read.return_value = json.dumps({'model': 'reported-snapshot', 'choices': [{'message': {'content': 'ok'}}]}).encode()
        connection = Mock()
        connection.getresponse.return_value = response
        runner = ProviderRunner({'kind': 'openai-compatible', 'name': 'test', 'base_url': 'https://example.com/v1',
                                 'model': 'requested-alias', 'reasoning_effort': 'high', 'no_auth': True})
        with patch('provider_runner.http.client.HTTPSConnection', return_value=connection):
            self.assertEqual(runner.complete('system', 'user', {}), 'ok')
        body = json.loads(connection.request.call_args.args[2])
        self.assertEqual(body['reasoning_effort'], 'high')
        self.assertEqual(runner.metadata['model'], 'requested-alias')
        self.assertEqual(runner.metadata['reported_model'], 'reported-snapshot')


class ModelSettingsAPITests(unittest.TestCase):
    def setUp(self):
        test_characters.CharacterTests.setUp(self)

    def test_grok_character_uses_build_cli_and_model_settings_persist(self):
        body = self.client.get('/api/ai-settings').json()
        self.assertNotIn('grok-api', body['providers'])
        body['allow_character_switch'] = True
        body['character_providers']['grok'] = 'grok-build'
        body['providers']['grok-build'].update(model='grok-4.7', reasoning_effort='high')
        self.assertEqual(self.client.put('/api/ai-settings', json=body).status_code, 200)
        store = self.app.state.players['gpt'].state.runtime.chat.providers
        self.assertEqual(store.resolve('grok', 'talk')['kind'], 'grok-build')
        with patch.object(store.catalog, 'grok_build', return_value=CATALOG):
            info = self.client.get('/api/ai-settings/grok-build/models').json()
            self.assertEqual(info['default_model'], 'test-main')
            prepared = store.prepare(store.resolve('grok', 'talk'))
        self.assertEqual(prepared['model'], 'grok-4.7')
        self.assertEqual(prepared['talk_reasoning_effort'], 'high')

    def test_antigravity_model_settings_reach_cli_with_supported_effort_and_survive_reload(self):
        with patch('provider_models.subprocess.run', side_effect=agy_report):
            catalog = ModelCatalog._query_antigravity('agy.exe')
        body = self.client.get('/api/ai-settings').json()
        body['providers']['antigravity'].update(model='gemini-3.8-flash', reasoning_effort='medium',
                                               talk_model='claude-sonnet-4-6', talk_reasoning_effort='')
        result = self.client.put('/api/ai-settings', json=body)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.client.get('/api/ai-settings').json()['providers']['antigravity']['model'], 'gemini-3.8-flash')
        store = self.app.state.players['gpt'].state.runtime.chat.providers
        with patch.object(store.catalog, 'antigravity', return_value=catalog) as query:
            info = self.client.get('/api/ai-settings/antigravity/models?refresh=true').json()
            self.assertEqual(info['default_model'], 'gemini-3.8-flash')
            self.assertTrue(query.call_args.args[1])
            ready = store.prepare({'id': 'antigravity', **result.json()['providers']['antigravity']})
        self.assertEqual(ready['model'], 'gemini-3.8-flash-medium')
        self.assertEqual(ready['talk_reasoning_effort'], '')
        for voiced, expected in [(False, 'gemini-3.8-flash-medium'), (True, 'claude-sonnet-4-6')]:
            proc = cli_proc('{"event":"result","result":{"status":"SUCCESS","response":"ok"}}')
            with patch('provider_runner.ProviderSettings.executable', return_value='agy.exe'), patch('provider_runner.subprocess.Popen', return_value=proc) as spawn:
                self.assertEqual(ProviderRunner(ready).complete('system', 'prompt', {}, voiced=voiced), 'ok')
            cmd = spawn.call_args.args[0]
            self.assertEqual(cmd[cmd.index('--model') + 1], expected)
            self.assertEqual('--effort' in cmd, not voiced)

    def test_settings_roundtrip_keeps_both_efforts_and_exposes_live_capabilities(self):
        body = self.client.get('/api/ai-settings').json()
        body['providers']['codex'].update(model='test-main', reasoning_effort='high', talk_model='test-talk', talk_reasoning_effort='medium')
        result = self.client.put('/api/ai-settings', json=body)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()['providers']['codex']['talk_reasoning_effort'], 'medium')
        store = self.app.state.players['gpt'].state.runtime.chat.providers
        with patch.object(store.catalog, 'codex', return_value=CATALOG):
            info = self.client.get('/api/ai-settings/codex/models').json()
            self.assertEqual(info['default_model'], 'test-main')
            ready = store.prepare({'id': 'codex', **result.json()['providers']['codex']})
            self.assertEqual(ready['reasoning_effort'], 'high')
        body = result.json()
        body['providers']['codex']['reasoning_effort'] = 'unrecognized-effort'
        self.assertEqual(self.client.put('/api/ai-settings', json=body).status_code, 400)

    def test_api_model_list_shows_the_version_behind_an_alias(self):
        body = self.client.get('/api/ai-settings').json()
        body['providers']['deepseek'].update(api_key='secret-token', base_url='https://example.com/v1/chat/completions')
        self.assertEqual(self.client.put('/api/ai-settings', json=body).status_code, 200)
        response = MagicMock(status=200)
        response.__enter__.return_value = response
        response.read.return_value = json.dumps({'data': [
            {'id': 'test-alias', 'name': 'Test Flash', 'client_metadata': {'harness': {'badge': {'text': '1214'}}}},
            {'id': 'test-plain'}]}).encode()
        connection = Mock()
        connection.getresponse.return_value = response
        with patch('provider_models.http.client.HTTPSConnection', return_value=connection) as connect:
            info = self.client.get('/api/ai-settings/deepseek/models').json()
            self.client.get('/api/ai-settings/deepseek/models')
        self.assertEqual(connect.call_count, 1)
        self.assertEqual(connection.request.call_args.args[:2], ('GET', '/v1/models'))
        self.assertEqual(connection.request.call_args.kwargs['headers']['Authorization'], 'Bearer secret-token')
        self.assertEqual([(m['id'], m['name'], m['version']) for m in info['models']],
                         [('test-alias', 'Test Flash', '1214'), ('test-plain', 'test-plain', '')])
        self.assertNotIn('secret-token', json.dumps(info))
        response.status = 404
        with patch('provider_models.http.client.HTTPSConnection', return_value=connection):
            info = self.client.get('/api/ai-settings/deepseek/models?refresh=true').json()
        self.assertEqual(info['models'], [])
        self.assertIn('沒有回報模型清單', info['error'])

    def test_recent_provider_metadata_survives_restart_without_exposing_chat_text(self):
        mode = self.app.state.players['gpt'].state.runtime.chat.mode('talk')
        mode._request_provider = {'id': 'codex', 'kind': 'codex'}
        mode._record_generation({'model': 'test-main', 'reasoning_effort': 'high', 'reported_model': ''})
        store = mode.hub.providers
        with patch.object(store.catalog, 'claude', return_value=CATALOG):
            info = self.client.get('/api/ai-settings/claude/models').json()
        self.assertEqual(info['recent'], [])
        with patch.object(store.catalog, 'codex', return_value=CATALOG):
            info = self.client.get('/api/ai-settings/codex/models').json()
        self.assertEqual(info['recent'][0]['model'], 'test-main')
        self.assertEqual(info['recent'][0]['mode'], 'talk')
        self.assertEqual(info['recent'][0]['reasoning_effort'], 'high')
        self.assertNotIn('text', info['recent'][0])
        self.assertEqual(json.loads((mode.dir / 'session.json').read_text(encoding='utf-8'))['last_generation']['model'], 'test-main')

    def test_claude_applies_general_and_talk_effort_to_chat_commands(self):
        body = self.client.get('/api/ai-settings').json()
        body['providers']['claude'].update(reasoning_effort='high', talk_reasoning_effort='medium')
        self.assertEqual(self.client.put('/api/ai-settings', json=body).status_code, 200)
        hub = self.app.state.players['gpt'].state.runtime.chat
        story = hub.mode('story')._command()
        talk = hub.mode('talk')._command()
        self.assertEqual(story[story.index('--effort')+1], 'high')
        self.assertEqual(talk[talk.index('--effort')+1], 'medium')
