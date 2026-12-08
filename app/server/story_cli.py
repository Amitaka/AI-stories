"""Resumable native story turns for Codex and ACP agents."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import threading
import time

from providers import ProviderSettings, antigravity_env
from story_mcp import serve_story_mcp
from story_tools import (CHUNKED_SOURCE_PROVIDERS, GROK_EDIT_GUIDANCE, SOURCE_IMAGE_GUIDANCE, SOURCE_IMAGE_PROVIDERS,
                         SOURCE_READ_GUIDANCE, STORY_EDIT_GUIDANCE, story_tool_definitions)

GROK_EDIT_HOOK = 'ai-story-edit'


class StorySessionUnavailable(Exception):
    pass


def run_story_cli(runner, tools, system, prompt, env, workspace, log_path, session, on_session, on_text):
    provider = runner.provider
    exe = ProviderSettings.executable(provider)
    if not exe or Path(exe).suffix.lower() in ('.cmd', '.bat', '.ps1'):
        raise ValueError('找不到可執行的模型 CLI，請指定原生執行檔。')
    model = runner.metadata['model']
    effort = runner.metadata['reasoning_effort']
    workspace.mkdir(parents=True, exist_ok=True)
    text = prompt if session else f'{system}\n\n---\n\n{prompt}'
    text = f'{STORY_EDIT_GUIDANCE}\n\n{text}'
    if provider['kind'] == 'grok-build':
        text = f'{GROK_EDIT_GUIDANCE}\n\n{text}'
    if provider['kind'] in CHUNKED_SOURCE_PROVIDERS:
        text = f'{SOURCE_READ_GUIDANCE}\n\n{text}'
    if provider['kind'] in SOURCE_IMAGE_PROVIDERS:
        text = f'{SOURCE_IMAGE_GUIDANCE}\n\n{text}'
    with serve_story_mcp(tools) as url:
        if provider['kind'] == 'codex':
            args = [exe, '--sandbox', 'read-only', '--ask-for-approval', 'never', 'exec']
            if session:
                args.append('resume')
            args += ['--json', '--ignore-user-config', '--skip-git-repo-check',
                     '-c', 'features.shell_tool=false', '-c', 'web_search="disabled"',
                     '-c', f'mcp_servers.ai_story.url={json.dumps(url)}',
                     '-c', 'mcp_servers.ai_story.required=true',
                     '-c', 'mcp_servers.ai_story.default_tools_approval_mode="approve"',
                     '-c', 'mcp_servers.ai_story.tool_timeout_sec=195']
            if model:
                args += ['--model', model]
            if effort:
                args += ['-c', f'model_reasoning_effort={json.dumps(effort)}']
            if session:
                args.append(session)
            with _process(runner, [*args, '-'], workspace, env, log_path) as proc:
                _codex_turn(proc, text, session, on_session, on_text, log_path)
        else:
            if provider['kind'] == 'grok-build':
                args = [exe, '--no-auto-update', '--tools', 'search_tool,use_tool,GetMcpTools,CallMcpTool',
                        '--no-memory', '--no-subagents', '--disable-web-search', '--sandbox', 'read-only']
                if model:
                    args += ['--model', model]
                if effort:
                    args += ['--effort', effort]
                args += ['agent', 'stdio']
                env = {**env, 'GROK_CLAUDE_MCPS_ENABLED': 'false', 'GROK_CURSOR_MCPS_ENABLED': 'false',
                       'GROK_CLAUDE_HOOKS_ENABLED': 'false', 'GROK_CURSOR_HOOKS_ENABLED': 'false'}
            else:
                args = [exe, 'acp', '--sandbox', '--process-per-session', '--include-default-customizations=false']
                if provider['kind'] == 'antigravity':
                    env = antigravity_env(env)
            def say(text):
                if provider['kind'] == 'antigravity':
                    text = re.sub(r'\A(?:\s*(?:Created At|Completed At): \d{4}-\d{2}-\d{2}T\S+[^\S\n]*\n)+', '', text)
                on_text(text)

            with _process(runner, args, workspace, env, log_path) as proc:
                on_error = tools.report_error if provider['kind'] in CHUNKED_SOURCE_PROVIDERS else None
                _AcpTurn(proc, workspace, url, say, on_error).run(
                    session, text, model, effort, on_session, runner.metadata, provider['kind'], tools)


@contextmanager
def _process(runner, args, workspace, env, log_path):
    runner.check()
    with log_path.open('w', encoding='utf-8', errors='replace') as stderr:
        proc = runner.proc = subprocess.Popen(
            args, cwd=workspace, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
            encoding='utf-8', errors='replace', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            runner.check()
            yield proc
            runner.check()
            proc.stdin.close()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            proc.stdin.close()
            proc.stdout.close()
            runner.proc = None


def _events(pipe):
    for line in pipe:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            yield event


def _codex_turn(proc, text, session, on_session, on_text, log_path):
    def send():
        try:
            with proc.stdin:
                proc.stdin.write(text)
        except OSError:
            pass

    writer = threading.Thread(target=send, daemon=True)
    writer.start()
    started = completed = False
    for event in _events(proc.stdout):
        kind = event.get('type')
        if kind == 'thread.started' and event.get('thread_id'):
            on_session(event['thread_id'])
            started = True
        elif kind == 'item.completed':
            item = event.get('item', {})
            if item.get('type') == 'agent_message' and item.get('text'):
                on_text(item['text'])
        elif kind == 'turn.completed':
            completed = True
        elif kind == 'turn.failed':
            break
    if not completed:
        if session and not started and re.search(r'no (?:session|rollout) found|session .* not found',
                                                log_path.read_text(encoding='utf-8', errors='replace'), re.I):
            raise StorySessionUnavailable()
        raise ValueError('Codex 故事工作階段失敗，請確認登入、模型及故事工具連線。')


class _AcpTurn:
    def __init__(self, proc, workspace, url, on_text, on_error=None):
        self.proc = proc
        self.events = queue.Queue()
        threading.Thread(target=self._read_events, daemon=True).start()
        self.on_text = on_text
        self.on_error = on_error
        self.session_params = {'cwd': str(workspace), 'mcpServers': [
            {'type': 'http', 'name': 'ai_story', 'url': url, 'headers': []},
        ]}
        self.request_id = 0
        self.text = []
        self.prompting = False

    def _read_events(self):
        try:
            for event in _events(self.proc.stdout):
                self.events.put(event)
        finally:
            self.events.put(None)

    def _write(self, message):
        self.proc.stdin.write(json.dumps({'jsonrpc': '2.0', **message}, ensure_ascii=False) + '\n')
        self.proc.stdin.flush()

    def _rpc(self, method, params):
        self.request_id += 1
        ident = self.request_id
        self._write({'id': ident, 'method': method, 'params': params})
        while event := self.events.get():
            if 'method' in event:
                self._handle(event)
            elif event.get('id') == ident:
                if 'error' in event:
                    error = event['error']
                    message = str(error.get('message', 'ACP 請求失敗。'))[:300]
                    if method == 'session/load' and re.search(
                            r'not found|no such|unknown session|does not exist', message, re.I):
                        raise StorySessionUnavailable()
                    raise ValueError(message)
                return event.get('result') or {}
        raise ValueError('CLI 故事工作階段中斷，請檢查登入狀態與 CLI 版本。')

    def _handle(self, event):
        if 'id' in event:
            self._client_request(event)
        elif event.get('method') == 'session/update' and self.prompting:
            update = event.get('params', {}).get('update', {})
            kind = update.get('sessionUpdate')
            if kind == 'agent_message_chunk':
                block = update.get('content', {})
                if block.get('type') == 'text' and isinstance(block.get('text'), str):
                    self.text.append(block['text'])
            elif kind in ('tool_call', 'agent_thought_chunk'):
                self._flush()

    def _flush(self):
        if self.text:
            self.on_text(''.join(self.text))
            self.text.clear()

    def _client_request(self, event):
        if (event['method'] == '_x.ai/hooks/run'
                and event.get('params', {}).get('hookCallbackId') == GROK_EDIT_HOOK):
            # PreToolUse returns a tool error to the model. Rejecting the permission would cancel its turn.
            self._write({'id': event['id'], 'result': {'decision': 'deny', 'systemMessage': STORY_EDIT_GUIDANCE}})
            return
        if event['method'] != 'session/request_permission':
            self._write({'id': event['id'], 'error': {'code': -32601, 'message': 'Method not supported'}})
            return
        params = event.get('params', {})
        call = params.get('toolCall', {})
        allow = _is_story_permission(call, self.provider_kind)
        choice = next((option['optionId'] for option in params.get('options', [])
                       if option.get('kind') == ('allow_once' if allow else 'reject_once')), None)
        if (not allow or not choice) and self.on_error:
            raw = call.get('rawInput') or {}
            name = call.get('toolName') or (raw.get('tool_name') if isinstance(raw, dict) else None)
            name = name or call.get('name') or call.get('title') or call.get('kind') or '未知工具'
            reason = '說故事時只能用自己書庫的故事工具。' if not allow else 'CLI 沒給「允許一次」的選項。'
            self._flush()
            self.on_error(name, reason)
        outcome = {'outcome': 'selected', 'optionId': choice} if choice else {'outcome': 'cancelled'}
        self._write({'id': event['id'], 'result': {'outcome': outcome}})

    def run(self, session, text, model, effort, on_session, metadata, provider_kind, tools):
        self.provider_kind = provider_kind
        init = self._rpc('initialize', {'protocolVersion': 1, 'clientCapabilities': {},
                                        'clientInfo': {'name': 'ai-storys', 'version': '1'}})
        if not init.get('agentCapabilities', {}).get('mcpCapabilities', {}).get('http'):
            raise ValueError('CLI 版本不支援 ACP 的 HTTP 故事工具。')
        if provider_kind == 'grok-build':
            methods = {method['id'] for method in init.get('authMethods', [])}
            method = ('xai.api_key' if os.environ.get('XAI_API_KEY') and 'xai.api_key' in methods
                      else 'cached_token' if 'cached_token' in methods else None)
            if not method:
                raise ValueError('Grok Build CLI 需要登入，請先執行 grok login。')
            self._rpc('authenticate', {'methodId': method, '_meta': {'headless': True}})
            hooks = init.get('agentCapabilities', {}).get('_meta', {}).get('x.ai/hooks', {})
            if 'pre_tool_use' in hooks.get('blockingEvents', []) and 'deny' in hooks.get('decisions', []):
                self.session_params['_meta'] = {'x.ai/hooks': {'PreToolUse': [
                    {'matcher': 'search_replace', 'hookCallbackIds': [GROK_EDIT_HOOK]},
                ]}}
        if session:
            setup = self._rpc('session/load', {'sessionId': session, **self.session_params})
        else:
            setup = self._rpc('session/new', self.session_params)
            session = setup['sessionId']
        on_session(session)
        options = setup.get('configOptions') or []
        model_option = next((o for o in options if o.get('category') == 'model' or o.get('id') == 'model'), None)
        if model_option and model:
            candidates = [model]
            if provider_kind == 'antigravity':
                candidates.append(re.sub(r'-(?:low|medium|high|xhigh|max)$', '', model))
            chosen = self._select(session, model_option, candidates)
            metadata['reported_model'] = chosen
        effort_option = next((o for o in options if o.get('category') == 'thought_level'
                              or o.get('id') in ('thinking', 'effort', 'thinkingLevel', 'reasoning_effort')), None)
        if effort_option and effort:
            self._select(session, effort_option, [effort, 'extra'] if effort == 'xhigh' else [effort])
        self._prompt(session, text, provider_kind)
        if provider_kind != 'antigravity' or not tools.novel_progress:
            return
        progress = tools.novel_progress
        story_id, source_folder, batch_end = progress.story_id, progress.source_folder, progress.batch_end
        while progress.covered < batch_end:
            tools.runner.check()
            self._prompt(session, (
                f'（播放器自動接續目前的點故事請求）《{story_id}》已上架到原作第 {progress.covered} 話。'
                f'請從 _sources/{source_folder}/ch_{progress.covered + 1:03d}.txt 開始讀剩餘的原文，'
                '用 read_source 從 offset=0、limit=2000 逐塊讀到 eof=true。'
                f'沿用 {story_id}，從下一個 part 編號繼續寫到原作第 {batch_end} 話。'
                f'寫之前先讀 {story_id}/glossary.md，人名、地名與術語照它寫，新出現的補進去。'
                '說明欄「已講過：」記的事使用者都聽過了，原文再提到時不當成新發現。'
                '每新增一段都更新實際涵蓋的話數並用 check_story 上架。完成這批後回一句收尾。'
            ), provider_kind)
            updated = tools.novel_progress
            if (not updated or updated.story_id != story_id or updated.source_folder != source_folder
                    or updated.covered <= progress.covered):
                raise ValueError(f'小說只上架到第 {progress.covered} 話。已上架的段落仍可播放，請再說「繼續」接著寫。')
            progress = updated

    def _prompt(self, session, text, provider_kind):
        self.prompting = True
        result = self._rpc('session/prompt', {'sessionId': session, 'prompt': [{'type': 'text', 'text': text}]})
        if provider_kind == 'grok-build':
            # Grok can deliver its last text update just after the prompt result.
            until = time.monotonic() + 1
            while time.monotonic() < until:
                try:
                    event = self.events.get(timeout=0.25)
                except queue.Empty:
                    break
                if event is None:
                    break
                if 'method' in event:
                    self._handle(event)
        self._flush()
        self.prompting = False
        if result.get('stopReason') != 'end_turn':
            raise ValueError('CLI 未能完成故事回覆，已存檔的段落可繼續使用。')

    def _select(self, session, option, candidates):
        values = []
        for item in option.get('options', []):
            values.extend(item.get('options', [item]))
        for candidate in candidates:
            for item in values:
                value = item.get('value', '')
                if candidate.lower() in (value.lower(), item.get('name', '').lower()):
                    if value != option.get('currentValue'):
                        self._rpc('session/set_config_option', {'sessionId': session, 'configId': option['id'],
                                                                'value': value})
                    return value
        raise ValueError(f'CLI 工作階段不支援已設定的選項 {candidates[0]}。')


def _is_story_permission(call, provider_kind=None):
    names = {tool['name'] for tool in story_tool_definitions(provider_kind)}
    raw = call.get('rawInput') or {}
    if isinstance(raw, dict):
        # Antigravity 1.5.26 wraps every MCP call in `call_mcp_tool` and names the server and tool here.
        server = raw.get('server_name') or raw.get('serverName') or raw.get('ServerName') or raw.get('server')
        tool = raw.get('tool_name') or raw.get('toolName') or raw.get('ToolName') or raw.get('tool')
        if server == 'ai_story' and tool in names:
            return True
        if raw.get('variant') == 'UseTool' and any(tool == f'ai_story__{name}' for name in names):
            return True
    for value in (call.get('toolName'), call.get('name'), call.get('title')):
        if isinstance(value, str) and any(value in (f'mcp__ai_story__{name}', f'mcp_ai_story_{name}',
                                                      f'ai_story/{name}', f'ai_story: {name}',
                                                      f'mcp(ai_story/{name})', f'Run mcp_ai_story_{name}')
                                          for name in names):
            return True
    return False
