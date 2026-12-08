"""Native story transports, continuation and the local MCP boundary."""
from contextlib import contextmanager
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from provider_runner import ProviderRunner
from story_cli import GROK_EDIT_HOOK, _is_story_permission, run_story_cli
from story_mcp import serve_story_mcp
from story_tools import GROK_EDIT_GUIDANCE, GROK_PART_REWRITE_ERROR, SOURCE_IMAGE_GUIDANCE, SOURCE_READ_GUIDANCE, StoryTools, STORY_EDIT_GUIDANCE, STORY_TOOL_GUIDANCE, story_tool_definitions


GLOSSARY = '| 原文 | 日文稿 | 中文字幕 | 避免寫法 | 說明 |\n| --- | --- | --- | --- | --- |\n| 猫 | ねこ | 小貓 | — | 主角 |\n'


def rpc_result(ident, **result):
    return {'id': ident, 'result': result}


def update(kind, text=''):
    return {'method': 'session/update', 'params': {
        'update': {'sessionUpdate': kind, 'content': {'type': 'text', 'text': text}}}}


class NativeStoryCliTests(unittest.TestCase):
    def test_kakuyomu_tool_dispatch_and_player_output_path(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            runner = ProviderRunner({'kind': 'codex'})
            tools = StoryTools(root, root / 'library', lambda _: None, {}, runner)
            proc = MagicMock()
            proc.communicate.return_value = ('{"work_id":"123"}', '')
            proc.returncode = 0
            with patch('story_tools.subprocess.Popen', return_value=proc) as spawn:
                result = tools.execute('kakuyomu', {'args': ['fetch', '123', '--from', '1', '--to', '2']})
                command = spawn.call_args.args[0]
                self.assertEqual(command[1], str(root / 'tools/kakuyomu.py'))
                self.assertEqual(command[-2:], ['--out', str(root / 'library/_sources/kakuyomu-123')])
                self.assertEqual(json.loads(result)['work_id'], '123')
                for args in (['fetch', '../123'], ['info', '１２３'], ['fetch'],
                             ['fetch', '123', '--out=x'], ['search', '--force'],
                             ['fetch', '123', '--out', 'elsewhere']):
                    with self.subTest(args=args), self.assertRaises(ValueError):
                        tools.execute('kakuyomu', {'args': args})
                self.assertEqual(spawn.call_count, 1)

    def test_kakuyomu_requires_source_and_reads_its_own_manifest(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            tools = StoryTools(root, root, lambda _: None, {}, ProviderRunner({'kind': 'codex'}))
            meta = {'title': '猫', 'kind': 'kakuyomu', 'summary': '測試', 'category': '奇幻'}
            tools.execute('write_file', {'path': 'cat/meta.json', 'text': json.dumps(meta)})
            with self.assertRaisesRegex(ValueError, 'source.work_id'):
                tools.execute('check_story', {'id': 'cat'})
            meta['source'] = {'site': 'kakuyomu', 'work_id': '123', 'chapters_covered': [1, 1]}
            for source_folder, manifest in (('123', {'work_id': '123'}),
                                            ('kakuyomu-123', {'work_id': '999'})):
                path = root / '_sources' / source_folder / 'meta.json'
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps({**manifest, 'fetched_range': {'from': 1, 'to': 2}}), encoding='utf-8')
                self.assertIsNone(tools._novel_progress('cat', meta))

    def test_a_book_retold_from_a_desk_work_reads_the_manuscript_handed_over(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            tools = StoryTools(root, root, lambda _: None, {}, ProviderRunner({'kind': 'codex'}))
            meta = {'title': '滴答人', 'kind': 'cowrite', 'summary': '測試', 'category': '恐怖・怪談'}
            tools.execute('write_file', {'path': 'tick/meta.json', 'text': json.dumps(meta)})
            with self.assertRaisesRegex(ValueError, 'source.work_id'):
                tools.execute('check_story', {'id': 'tick'})
            meta['source'] = {'site': 'cowrite', 'work_id': '20261204-b0dda0', 'chapters_covered': [1, 2]}
            self.assertIsNone(tools._novel_progress('tick', meta))
            path = root / '_sources/cowrite-20261204-b0dda0/meta.json'
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({'work_id': '20261204-b0dda0', 'fetched_range': {'from': 1, 'to': 6}}), encoding='utf-8')
            progress = tools._novel_progress('tick', meta)
            self.assertEqual((progress.source_folder, progress.covered, progress.batch_end), ('cowrite-20261204-b0dda0', 2, 6))

    def test_antigravity_resumes_kakuyomu_from_site_prefixed_folder(self):
        events = [rpc_result(1, agentCapabilities={'mcpCapabilities': {'http': True}}),
                  rpc_result(2, sessionId='kakuyomu-session'),
                  rpc_result(3, stopReason='end_turn'), rpc_result(4, stopReason='end_turn')]
        prompts = []

        def publish(tools, params):
            prompts.append(params['prompt'][0]['text'])
            covered = len(prompts)
            manifest = tools.folder / '_sources/kakuyomu-123/meta.json'
            manifest.parent.mkdir(parents=True, exist_ok=True)
            manifest.write_text(json.dumps({'site': 'kakuyomu', 'work_id': '123',
                                           'fetched_range': {'from': 1, 'to': 2}}), encoding='utf-8')
            meta = {'title': '猫', 'kind': 'kakuyomu', 'summary': '測試', 'category': '奇幻', 'source': {
                'site': 'kakuyomu', 'work_id': '123', 'chapters_covered': [1, covered], 'total_chapters': 10}}
            tools.execute('write_file', {'path': 'cat/meta.json', 'text': json.dumps(meta)})
            tools.execute('write_file', {'path': f'cat/parts/{covered:02d}.txt', 'text': 'ねこです。\n是小貓。\n'})
            tools.execute('write_file', {'path': 'cat/glossary.md', 'text': GLOSSARY})
            self.assertTrue(tools.execute('check_story', {'id': 'cat'})['ok'])

        self.run_fixture('antigravity', events, on_prompt=publish)
        self.assertEqual(len(prompts), 2)
        self.assertIn('_sources/kakuyomu-123/ch_002.txt', prompts[1])

    def run_fixture(self, kind, events, session=None, on_prompt=None, on_error=None, **settings):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            runner = ProviderRunner({'kind': kind, **settings})
            runner._model(False)
            tools = StoryTools(root, root, lambda _: None, {}, runner, on_error=on_error)
            proc = MagicMock()
            proc.stdout = io.StringIO(''.join(json.dumps(event) + '\n' for event in events))
            proc.stdin.__enter__.return_value = proc.stdin
            seen, sessions, args = [], [], []

            if on_prompt:
                def receive(line):
                    request = json.loads(line)
                    if request.get('method') == 'session/prompt':
                        on_prompt(tools, request['params'])

                proc.stdin.write.side_effect = receive

            @contextmanager
            def spawn(runner, command, workspace, env, log):
                args.extend(command)
                yield proc

            with patch('story_cli.ProviderSettings.executable', return_value='provider.exe'), patch(
                    'story_cli._process', side_effect=spawn):
                run_story_cli(runner, tools, '故事規則', '這輪的訊息', {}, root, root / 'stderr.log',
                              session, sessions.append, seen.append)
            sent = [call.args[0] for call in proc.stdin.write.call_args_list]
        return args, sent, sessions, seen

    def test_acp_denials_report_name_and_reason_without_allowing_shell(self):
        for kind in ('antigravity', 'grok-build'):
            with self.subTest(kind=kind):
                self.check_acp_denials(kind)

    def check_acp_denials(self, kind):
        for name, options, reason in (
                ('run_command', [{'kind': 'reject_once', 'optionId': 'reject'}], '只能用自己書庫'),
                ('run_command', [], '只能用自己書庫'),
                ('mcp__ai_story__read_source', [{'kind': 'allow_always', 'optionId': 'always'}], '允許一次')):
            with self.subTest(name=name, options=options):
                errors = []
                events = [rpc_result(1, agentCapabilities={'mcpCapabilities': {'http': True}}),
                          rpc_result(2, sessionId='source-session'),
                          update('agent_message_chunk', '等我一下。'),
                          {'method': 'session/request_permission', 'id': 501, 'params': {
                              'toolCall': {'toolName': name, 'rawInput': {
                                  'command': 'powershell Get-Content _sources/n1234ab/ch_001.txt'}},
                              'options': options}}, rpc_result(3, stopReason='end_turn')]
                if kind == 'grok-build':
                    events[0]['result']['authMethods'] = [{'id': 'cached_token'}]
                    events.insert(1, rpc_result(2))
                    events[2]['id'] = 3
                    events[-1]['id'] = 4
                _, sent, _, seen = self.run_fixture(kind, events, on_error=errors.append)
                self.assertEqual(seen, ['等我一下。'])
                self.assertEqual(len(errors), 1)
                self.assertIn(name, errors[0])
                self.assertIn(reason, errors[0])
                reply = next(json.loads(line) for line in sent if json.loads(line).get('id') == 501)
                self.assertEqual(reply['result']['outcome'],
                                 {'outcome': 'selected', 'optionId': 'reject'} if name == 'run_command' and options
                                 else {'outcome': 'cancelled'})

    def test_codex_uses_native_mcp_and_resumes_without_replaying_rules(self):
        args, sent, sessions, seen = self.run_fixture('codex', [
            {'type': 'thread.started', 'thread_id': 'existing'},
            {'type': 'item.completed', 'item': {'type': 'reasoning', 'text': 'hidden'}},
            {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': '接著寫囉。'}},
            {'type': 'turn.completed'},
        ], session='existing')
        self.assertIn('resume', args)
        self.assertIn('mcp_servers.ai_story.required=true', args)
        self.assertIn('mcp_servers.ai_story.default_tools_approval_mode="approve"', args)
        self.assertIn('existing', args)
        self.assertEqual(sent, [f'{SOURCE_IMAGE_GUIDANCE}\n\n{STORY_EDIT_GUIDANCE}\n\n這輪的訊息'])
        self.assertEqual(sessions, ['existing'])
        self.assertEqual(seen, ['接著寫囉。'])

    def test_acp_loads_session_and_only_approves_story_tools(self):
        init = {'agentCapabilities': {'mcpCapabilities': {'http': True}, '_meta': {'x.ai/hooks': {
            'blockingEvents': ['pre_tool_use'], 'decisions': ['deny']}}}, 'authMethods': [{'id': 'cached_token'}]}
        for kind in ('antigravity', 'grok-build'):
            with self.subTest(kind=kind):
                events = [rpc_result(1, **init)]
                if kind == 'grok-build':
                    events.append(rpc_result(2))
                load = len(events) + 1
                events += [update('agent_message_chunk', '歷史文字'), rpc_result(load),
                           update('agent_message_chunk', '開始'), update('agent_message_chunk', '寫囉。'),
                           update('tool_call')]
                if kind == 'grok-build':
                    events.append({'id': 503, 'method': '_x.ai/hooks/run',
                                   'params': {'hookCallbackId': GROK_EDIT_HOOK}})
                for ident, tool in ((501, 'mcp__ai_story__write_file'), (502, 'run_command')):
                    call = {'title': tool}
                    if ident == 501 and kind == 'grok-build':
                        call = {'title': 'ai_story__write_file',
                                'rawInput': {'variant': 'UseTool', 'tool_name': 'ai_story__write_file'}}
                    events.append({'method': 'session/request_permission', 'id': ident,
                                   'params': {'toolCall': call, 'options': [
                                       {'kind': 'allow_once', 'optionId': 'allow'},
                                       {'kind': 'reject_once', 'optionId': 'reject'}]}})
                final = '第一段好了。'
                if kind == 'antigravity':
                    final = 'Created At: 2026-11-05T18:58:04+08:00\nCompleted At: 2026-11-05T18:58:04+08:00\n' + final
                done = [update('agent_message_chunk', final), rpc_result(load + 1, stopReason='end_turn')]
                events += list(reversed(done)) if kind == 'grok-build' else done
                errors = []
                args, sent, sessions, seen = self.run_fixture(kind, events, session='existing', on_error=errors.append)
                sent = [json.loads(line) for line in sent]
                load_request = next(msg for msg in sent if msg.get('method') == 'session/load')
                self.assertEqual(load_request['params']['sessionId'], 'existing')
                self.assertEqual(load_request['params']['mcpServers'][0]['name'], 'ai_story')
                prompt = next(msg for msg in sent if msg.get('method') == 'session/prompt')
                prompt_text = prompt['params']['prompt'][0]['text']
                if kind == 'grok-build':
                    self.assertEqual(args[args.index('--tools') + 1], 'search_tool,use_tool,GetMcpTools,CallMcpTool')
                    self.assertEqual(args[args.index('--sandbox') + 1], 'read-only')
                    hooks = load_request['params']['_meta']['x.ai/hooks']['PreToolUse']
                    self.assertEqual(hooks, [{'matcher': 'search_replace', 'hookCallbackIds': [GROK_EDIT_HOOK]}])
                    hook_result = next(msg['result'] for msg in sent if msg['id'] == 503)
                    self.assertEqual(hook_result['decision'], 'deny')
                    self.assertEqual(hook_result['systemMessage'], STORY_EDIT_GUIDANCE)
                expected = f'{STORY_EDIT_GUIDANCE}\n\n這輪的訊息'
                if kind == 'grok-build':
                    expected = f'{GROK_EDIT_GUIDANCE}\n\n{expected}'
                expected = f'{SOURCE_READ_GUIDANCE}\n\n{expected}'
                self.assertEqual(len(errors), 1)
                self.assertEqual(prompt_text, expected)
                self.assertEqual(sessions, ['existing'])
                self.assertEqual(seen, ['開始寫囉。', '第一段好了。'])
                choices = [msg['result']['outcome']['optionId'] for msg in sent if msg['id'] in (501, 502)]
                self.assertEqual(choices, ['allow', 'reject'])

    def test_source_tool_and_permission_are_limited_to_chunked_providers(self):
        self.assertNotIn('read_source', STORY_TOOL_GUIDANCE)
        call = {'toolName': 'mcp__ai_story__read_source'}
        for kind in ('claude', 'codex', 'grok-build', 'openai-compatible', 'antigravity'):
            with self.subTest(kind=kind):
                names = {tool['name'] for tool in story_tool_definitions(kind)}
                chunked = kind in ('antigravity', 'grok-build')
                self.assertEqual('read_source' in names, chunked)
                self.assertEqual(_is_story_permission(call, kind), chunked)
                self.assertEqual(_is_story_permission({'rawInput': {
                    'variant': 'UseTool', 'tool_name': 'ai_story__read_source'}}, kind), chunked)
                self.assertFalse(_is_story_permission({'toolName': 'run_command'}, kind))
                # Antigravity 1.5.8 names the tool in `name` and sends only a summary as rawInput.
                self.assertTrue(_is_story_permission({
                    'name': 'mcp_ai_story_list_files', 'title': 'Run mcp_ai_story_list_files', 'kind': 'other',
                    'rawInput': {'toolSummary': 'List library files'}}, kind))
                self.assertFalse(_is_story_permission({'name': 'run_command', 'title': 'Run run_command'}, kind))
                # Antigravity 1.5.26 wraps every MCP call in `call_mcp_tool`.
                for server, tool, allowed in (('ai_story', 'list_files', True), ('other', 'list_files', False),
                                              ('ai_story', 'run_command', False)):
                    wrapped = {'Arguments': {}, 'ServerName': server, 'ToolName': tool}
                    self.assertEqual(_is_story_permission({
                        'name': 'call_mcp_tool', 'title': f'MCP Tool {tool}', 'kind': 'execute',
                        'args': wrapped, 'rawInput': wrapped}, kind), allowed)

    def test_other_providers_keep_full_source_reads_and_original_errors(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / '_sources/n1234ab/ch_001.txt'
            source.parent.mkdir(parents=True)
            text = '猫と星。' * 5000
            source.write_text(text, encoding='utf-8')
            for kind in ('claude', 'codex', 'openai-compatible'):
                with self.subTest(kind=kind):
                    errors = []
                    tools = StoryTools(root, root, lambda _: None, {}, ProviderRunner({'kind': kind}),
                                       on_error=errors.append)
                    self.assertEqual(tools.execute('read_file', {'path': '_sources/n1234ab/ch_001.txt'}), text)
                    source.write_text('あ' * 180000, encoding='utf-8')
                    with self.assertRaisesRegex(ValueError, '檔案過大'):
                        tools.execute('read_file', {'path': '_sources/n1234ab/ch_001.txt'})
                    source.write_text(text, encoding='utf-8')
                    with self.assertRaises(ValueError):
                        tools.execute('read_source', {'path': '_sources/n1234ab/ch_001.txt', 'offset': 0, 'limit': 100})
                    with self.assertRaises(FileNotFoundError):
                        tools.execute('read_file', {'path': 'missing.txt'})
                    tools.report_error('run_command', '拒絕')
                    self.assertEqual(errors, [])

    def test_antigravity_resumes_partial_novel_in_the_same_acp_session(self):
        for outcomes in ([2, 5, 10], [2, None]):
            with self.subTest(outcomes=outcomes):
                events = [rpc_result(1, agentCapabilities={'mcpCapabilities': {'http': True}}),
                          rpc_result(2, sessionId='novel-session')]
                prompts = []
                for ident in range(3, 3 + len(outcomes)):
                    events += [update('agent_message_chunk', '這一段好了。'),
                               rpc_result(ident, stopReason='end_turn')]

                def publish_part(tools, params):
                    covered = outcomes[len(prompts)]
                    prompts.append(params)
                    if covered is None:
                        tools.execute('check_story', {'id': 'cat-story'})
                        return
                    manifest = tools.folder / '_sources/n1234ab/meta.json'
                    manifest.parent.mkdir(parents=True, exist_ok=True)
                    manifest.write_text(json.dumps({'ncode': 'n1234ab', 'fetched_range': {'from': 1, 'to': 10}}),
                                        encoding='utf-8')
                    meta = {'title': '小貓', 'kind': 'syosetu', 'summary': '測試', 'category': '奇幻',
                            'source': {'ncode': 'n1234ab', 'chapters_covered': [1, covered], 'total_chapters': 56}}
                    tools.execute('write_file', {'path': 'cat-story/meta.json', 'text': json.dumps(meta)})
                    tools.execute('write_file', {'path': f'cat-story/parts/{len(prompts):02d}.txt',
                                                 'text': 'ねこです。\n是小貓。\n'})
                    tools.execute('write_file', {'path': 'cat-story/glossary.md', 'text': GLOSSARY})
                    self.assertTrue(tools.execute('check_story', {'id': 'cat-story'})['ok'])

                if outcomes[-1] is None:
                    with self.assertRaisesRegex(ValueError, '只上架到第 2 話'):
                        self.run_fixture('antigravity', events, on_prompt=publish_part)
                else:
                    self.run_fixture('antigravity', events, on_prompt=publish_part)
                    self.assertIn('ch_006.txt', prompts[2]['prompt'][0]['text'])
                self.assertEqual([p['sessionId'] for p in prompts], ['novel-session'] * len(outcomes))
                continuation = prompts[1]['prompt'][0]['text']
                self.assertIn('_sources/n1234ab/ch_003.txt', continuation)
                self.assertIn('第 10 話', continuation)

    def test_source_pictures_reach_only_transports_that_see_them(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            rel = '_sources/kakuyomu-123/img/ch_001_01.jpg'
            (root / rel).parent.mkdir(parents=True)
            Image.new('RGB', (3000, 1000), 'white').save(root / rel)
            (root / '_sources/kakuyomu-123/img/notes.jpg').write_bytes(b'x')
            codex = StoryTools(root, root, lambda _: None, {}, ProviderRunner({'kind': 'codex'}))
            with serve_story_mcp(codex) as url:
                def post(method, params=None):
                    req = Request(url, data=json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': method,
                                                        'params': params or {}}).encode())
                    with urlopen(req, timeout=3) as res:
                        return json.load(res)['result']

                self.assertIn('view_image', [tool['name'] for tool in post('tools/list')['tools']])
                block = post('tools/call', {'name': 'view_image', 'arguments': {'path': rel}})['content'][0]
                self.assertEqual((block['type'], block['mimeType']), ('image', 'image/jpeg'))
                import base64, io
                self.assertEqual(Image.open(io.BytesIO(base64.b64decode(block['data']))).size, (1568, 523))
                for bad in ('_sources/kakuyomu-123/img/notes.jpg', '_sources/kakuyomu-123/ch_001.txt',
                            '../ch_001_01.jpg'):
                    self.assertTrue(post('tools/call', {'name': 'view_image', 'arguments': {'path': bad}})['isError'])
                result = post('tools/call', {'name': 'read_file', 'arguments': {'path': rel}})
                self.assertIn('view_image', result['content'][0]['text'])
            for kind in ('antigravity', 'grok-build', 'openai-compatible'):
                with self.subTest(kind=kind):
                    self.assertNotIn('view_image', [tool['name'] for tool in story_tool_definitions(kind)])
                    blind = StoryTools(root, root, lambda _: None, {}, ProviderRunner({'kind': kind}))
                    for name in ('view_image', 'read_file'):
                        with self.assertRaisesRegex(ValueError, '看不到圖片'):
                            blind.execute(name, {'path': rel})
            self.assertNotIn('view_image', [tool['name'] for tool in story_tool_definitions()])

    def test_mcp_executes_tools_in_one_character_library(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            library = root / 'character'
            library.mkdir()
            (root / 'private.txt').write_text('secret', encoding='utf-8')
            runner = ProviderRunner({'kind': 'codex'})
            tools = StoryTools(root, library, lambda _: None, {}, runner)
            with serve_story_mcp(tools) as url:
                def post(method, params=None, headers=None):
                    req = Request(url, data=json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': method,
                                                        'params': params or {}}).encode(), headers=headers or {})
                    with urlopen(req, timeout=3) as res:
                        return json.load(res)['result']

                self.assertIn('write_file', [tool['name'] for tool in post('tools/list')['tools']])
                self.assertNotIn('read_source', [tool['name'] for tool in post('tools/list')['tools']])
                with self.assertRaises(HTTPError) as denied:
                    post('tools/list', headers={'Origin': 'https://example.com'})
                self.assertEqual(denied.exception.code, 403)
                result = post('tools/call', {'name': 'read_file', 'arguments': {'path': '../private.txt'}})
                self.assertTrue(result['isError'])
                result = post('tools/call', {'name': 'write_file', 'arguments': {'path': 'story/meta.json',
                              'text': json.dumps({'kind': 'original', 'title': '測試', 'parts': ['../../private.txt']})}})
                self.assertTrue(result['isError'])
                result = post('tools/call', {'name': 'write_file',
                                             'arguments': {'path': 'story/parts/01.txt', 'text': '故事'}})
                self.assertEqual(json.loads(result['content'][0]['text']), {'ok': True})
                self.assertEqual((library / 'story/parts/01.txt').read_text(encoding='utf-8'), '故事')
                result = post('tools/call', {'name': 'edit_file', 'arguments': {
                    'path': 'story/parts/01.txt', 'old_text': '故事', 'new_text': '新故事'}})
                self.assertEqual(json.loads(result['content'][0]['text']), {'ok': True})
                result = post('tools/call', {'name': 'edit_file', 'arguments': {
                    'path': 'story/parts/01.txt', 'old_text': '找不到', 'new_text': '毀損'}})
                self.assertTrue(result['isError'])
                self.assertEqual((library / 'story/parts/01.txt').read_text(encoding='utf-8'), '新故事')

    def test_mcp_reads_long_source_in_complete_bounded_unicode_chunks(self):
        for kind in ('antigravity', 'grok-build'):
            with self.subTest(kind=kind):
                self.check_mcp_source_chunks(kind)

    def check_mcp_source_chunks(self, kind):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            library = root / 'library'
            source = library / '_sources/n1234ab/ch_001.txt'
            source.parent.mkdir(parents=True)
            text = ('猫と星。🐈\n' * 3000) + '最後の一文字。'
            source.write_text(text, encoding='utf-8')
            published = []
            tools = StoryTools(root, library, published.append, {}, ProviderRunner({'kind': kind}))
            with serve_story_mcp(tools) as url:
                def post(name, args):
                    req = Request(url, data=json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                                                       'params': {'name': name, 'arguments': args}}).encode())
                    with urlopen(req, timeout=3) as response:
                        payload = response.read()
                        # Grok's recorded MCP preview cap is about 20,000 bytes.
                        self.assertLess(len(payload), 20000)
                        return json.loads(payload)['result']

                req = Request(url, data=json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}).encode())
                with urlopen(req, timeout=3) as response:
                    self.assertIn('read_source', {t['name'] for t in json.load(response)['result']['tools']})

                rel = '_sources/n1234ab/ch_001.txt'
                first = json.loads(post('read_file', {'path': rel})['content'][0]['text'])
                self.assertFalse(first['eof'])
                self.assertEqual(first['offset'], 0)
                self.assertEqual(first['next_offset'], 2000)
                self.assertEqual(len(first['text']), 2000)
                chunks = [first['text']]
                offset = first['next_offset']
                while offset < len(text):
                    result = post('read_source', {'path': rel, 'offset': offset, 'limit': 997})
                    self.assertNotIn('isError', result)
                    chunk = json.loads(result['content'][0]['text'])
                    self.assertEqual(chunk['offset'], offset)
                    self.assertEqual(chunk['total_chars'], len(text))
                    self.assertLessEqual(len(chunk['text']), 997)
                    self.assertGreater(chunk['next_offset'], offset)
                    chunks.append(chunk['text'])
                    offset = chunk['next_offset']
                self.assertTrue(chunk['eof'])
                self.assertEqual(''.join(chunks), text)
                eof = json.loads(post('read_source', {'path': rel, 'offset': offset, 'limit': 1})['content'][0]['text'])
                self.assertEqual(eof['text'], '')
                self.assertTrue(eof['eof'])
                for args in ({'path': '../claude/_sources/n1234ab/ch_001.txt', 'offset': 0, 'limit': 10},
                             {'path': '_talk/history.json', 'offset': 0, 'limit': 10},
                             {'path': rel, 'offset': -1, 'limit': 10},
                             {'path': rel, 'offset': True, 'limit': 10},
                             {'path': rel, 'offset': 0.5, 'limit': 10},
                             {'path': rel, 'offset': len(text) + 1, 'limit': 10},
                             {'path': rel, 'offset': 0, 'limit': 0},
                             {'path': rel, 'offset': 0, 'limit': 2001},
                             {'path': rel, 'offset': 0, 'limit': '100'},
                             {'path': rel, 'offset': 0, 'limit': 10, 'command': 'pwd'}):
                    with self.subTest(args=args):
                        self.assertTrue(post('read_source', args)['isError'])
                for path, content in (
                        ('cat/meta.json', json.dumps({'title': '小貓', 'kind': 'syosetu', 'summary': '測試', 'category': '奇幻',
                                                     'source': {'ncode': 'n1234ab'}})),
                        ('cat/parts/01.txt', 'ねこです。\n是小貓。\n'), ('cat/glossary.md', GLOSSARY)):
                    self.assertNotIn('isError', post('write_file', {'path': path, 'text': content}))
                checked = json.loads(post('check_story', {'id': 'cat'})['content'][0]['text'])
                self.assertTrue(checked['ok'], checked)
                self.assertEqual(published, ['cat'])
                self.assertTrue(tools.published_story)
            # Source chapters larger than the general read_file cap remain chunk-readable.
            source.write_text('あ' * 180000, encoding='utf-8')
            chunk = tools.execute('read_source', {'path': rel, 'offset': 179999, 'limit': 2000})
            self.assertEqual(chunk['text'], 'あ')
            self.assertTrue(chunk['eof'])
            source.write_text('短い原文。', encoding='utf-8')
            self.assertEqual(tools.execute('read_file', {'path': rel}), '短い原文。')
            # Only source chapters change their read_file result; other reads remain plain text.
            self.assertEqual(tools.execute('read_file', {'path': 'cat/glossary.md'}), GLOSSARY)
            # The library root holds nothing of her own to read or write.
            for name, args in (('read_file', {'path': '_profile.md'}), ('write_file', {'path': '_profile.md', 'text': '筆記'})):
                with self.assertRaises(ValueError):
                    tools.execute(name, args)


class StoryEditRetryTests(unittest.TestCase):
    original_error = '舊文字必須剛好出現一次。請重讀段落並提供更精確的原文。'
    part = 'cat/parts/01.txt'
    text = '字幕。\n字幕。\n固有句。\n'

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.tools = self.make_tools('grok-build')
        self.tools.execute('write_file', {'path': self.part, 'text': self.text})

    def make_tools(self, kind):
        return StoryTools(self.root, self.root, lambda _: None, {}, ProviderRunner({'kind': kind}))

    def edit(self, old='字幕。', new='修正。', path=None, tools=None):
        return (tools or self.tools).execute('edit_file', {
            'path': path or self.part, 'old_text': old, 'new_text': new})

    def assert_edit_error(self, message, **kwargs):
        with self.assertRaises(ValueError) as error:
            self.edit(**kwargs)
        self.assertEqual(str(error.exception), message)

    def test_grok_requires_successful_whole_part_write_after_second_failure(self):
        self.assert_edit_error(self.original_error)
        # A successful patch does not erase the first failure in this turn.
        self.assertEqual(self.edit('固有句。', '別の句。'), {'ok': True})
        self.assert_edit_error(GROK_PART_REWRITE_ERROR, old='找不到')
        before = (self.root / self.part).read_text(encoding='utf-8')
        for old in ('別の句。', '字幕。', ''):
            self.assert_edit_error(GROK_PART_REWRITE_ERROR, old=old)
        self.assertEqual((self.root / self.part).read_text(encoding='utf-8'), before)

        # Neither unrelated writes nor failed writes release the blocked part.
        self.tools.execute('write_file', {'path': 'cat/parts/02.txt', 'text': '別の段落。'})
        self.tools.execute('write_file', {'path': 'cat/glossary.md', 'text': GLOSSARY})
        with self.assertRaises(ValueError):
            self.tools.execute('write_file', {'path': self.part, 'text': None})
        with patch.object(self.tools, '_save_text', side_effect=OSError('failed write')):
            with self.assertRaises(ValueError):
                self.tools.execute('write_file', {'path': self.part, 'text': '完整重寫。'})
        self.assert_edit_error(GROK_PART_REWRITE_ERROR, old='別の句。')
        self.assertEqual((self.root / self.part).read_text(encoding='utf-8'), before)

        self.assertEqual(self.tools.execute('write_file', {
            'path': self.part, 'text': '完整重寫。'}), {'ok': True})
        self.assertEqual(self.edit('完整重寫。', '重寫後修正。'), {'ok': True})
        self.assertEqual((self.root / self.part).read_text(encoding='utf-8'), '重寫後修正。')
        self.assert_edit_error(self.original_error, old='找不到')
        self.assert_edit_error(GROK_PART_REWRITE_ERROR, old='找不到')

    def test_grok_counts_each_part_independently_and_starts_fresh_next_turn(self):
        other = 'cat/parts/02.txt'
        self.tools.execute('write_file', {'path': other, 'text': self.text})
        self.assert_edit_error(self.original_error)
        self.assert_edit_error(self.original_error, path=other)
        self.assert_edit_error(GROK_PART_REWRITE_ERROR)
        self.assertEqual(self.edit('固有句。', path=other), {'ok': True})
        self.assert_edit_error(GROK_PART_REWRITE_ERROR, path=other)
        next_turn = self.make_tools('grok-build')
        self.assertEqual(self.edit('固有句。', tools=next_turn), {'ok': True})
        self.assert_edit_error(self.original_error, tools=next_turn)

    def test_grok_counts_validation_and_io_failures_on_a_part(self):
        self.assert_edit_error('請提供非空的舊文字與替換文字。', old='')
        with patch.object(Path, 'read_text', side_effect=OSError('failed read')):
            self.assert_edit_error(GROK_PART_REWRITE_ERROR)
        self.assert_edit_error(GROK_PART_REWRITE_ERROR, old='固有句。')

    def test_grok_glossary_keeps_original_retry_behavior(self):
        path = 'cat/glossary.md'
        self.tools.execute('write_file', {'path': path, 'text': self.text})
        for _ in range(16):
            self.assert_edit_error(self.original_error, path=path)
        self.assertEqual(self.edit('固有句。', path=path), {'ok': True})

    def test_other_providers_keep_unlimited_retries_and_original_errors(self):
        for kind in ('claude', 'codex', 'antigravity', 'openai-compatible'):
            with self.subTest(kind=kind):
                tools = self.make_tools(kind)
                tools.execute('write_file', {'path': self.part, 'text': self.text})
                for _ in range(16):
                    self.assert_edit_error(self.original_error, tools=tools)
                self.assertEqual(self.edit('固有句。', tools=tools), {'ok': True})
