"""Text transports for supported local CLIs and OpenAI-compatible Chat Completions."""
from __future__ import annotations

import contextlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlsplit

from providers import LOGIN_AGAIN, ProviderSettings, antigravity_env, current_claude, note_login
from story_tools import story_tool_definitions


SYSTEM_PROMPT_ARG_LIMIT = 8000
# `agy` keeps about 191,500 bytes of one stdin message and drops the rest, telling the model but not
# us. The conversation sits at the end of ours, so a long prompt goes in as several turns instead.
AGY_MESSAGE_BYTES = 150_000
AGY_FIRST = '（以下內容太長，分 {n} 次給你，這是第 1 份。）\n\n'
AGY_NEXT = '（這是第 {i} 份，接著上一份。）\n\n'
AGY_MORE = '\n\n（資料還沒給完，後面還有。這一則只回一個字「好」，不要說別的，也不要用任何工具。）'


def antigravity_messages(text: str, limit: int = AGY_MESSAGE_BYTES) -> list[str]:
    """`text` as the stdin messages `agy` reads whole: one, or several cut between paragraphs,
    where every one but the last asks only to be acknowledged."""
    pieces, rest = [], text
    while len(rest.encode('utf-8')) > limit:
        head = rest.encode('utf-8')[:limit].decode('utf-8', errors='ignore')
        cut = head.rfind('\n\n')
        if cut <= 0:
            cut = head.rfind('\n')
        if cut <= 0:
            cut = len(head)
        pieces.append(rest[:cut])
        rest = rest[cut:]
    if not pieces:
        return [text]
    total = len(pieces) + 1
    return [(AGY_FIRST.format(n=total) if i == 1 else AGY_NEXT.format(i=i)) + piece + AGY_MORE
            for i, piece in enumerate(pieces, 1)] + [AGY_NEXT.format(i=total) + rest.lstrip('\n')]


class ContentRejected(ValueError):
    """The provider explicitly declined this input."""


CONTENT_REJECTED = '這一則被 Google 的內容安全審查擋下來了：送過去的內容裡有它不收的字眼，再試一次通常也一樣。'


class Cancelled(Exception):
    pass



class ProviderRunner:
    def __init__(self, provider: dict):
        self.provider = provider
        self.cancelled = threading.Event()
        self.proc = None
        self.tool_proc = None
        self.api_socket = None
        self.metadata = {}

    def stop(self):
        self.cancelled.set()
        for proc in (self.proc, self.tool_proc):
            if proc and proc.poll() is None:
                proc.kill()
        sock = self.api_socket
        if sock:
            try:
                if os.name == 'nt':
                    # Winsock shutdown can leave an in-flight read blocked.
                    socket.close(sock.detach())
                else:
                    sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def check(self):
        if self.cancelled.is_set():
            raise Cancelled()

    def _model(self, voiced: bool) -> str | None:
        model = (self.provider.get('talk_model') if voiced else '') or self.provider.get('model')
        effort = ((self.provider.get('talk_reasoning_effort') if voiced else '')
                  or self.provider.get('reasoning_effort') or '')
        if self.provider['kind'] == 'antigravity' and voiced and self.provider.get('talk_model'):
            # prepare() already resolves inheritance; an empty effort can mean a fixed model.
            effort = self.provider.get('talk_reasoning_effort') or ''
        self.metadata = {'model': model or '', 'reasoning_effort': effort, 'reported_model': ''}
        return model

    def complete(self, system: str, prompt: str, env: dict, voiced: bool = True, search: bool = False,
                 trace: Path | None = None, images: list[Path] | None = None) -> str:
        """`search` lets a CLI use its own web search for this call; the API transport has none.
        `trace` gets a timed line per step of a CLI call, appended.
        `images` are pictures the listener showed her; Codex and Antigravity take them here."""
        self.check()
        model = self._model(voiced)
        try:
            result = (self._api(system, prompt, model) if self.provider['kind'] == 'openai-compatible'
                      else self._cli(system, prompt, model, env, search, trace, images))
            self.check()
            if not isinstance(result, str) or not result.strip():
                raise ValueError('接口沒有回傳文字。')
            return result
        except Exception:
            self.check()
            raise

    def _api(self, system: str, prompt: str, model: str) -> str:
        return self._api_message([{'role': 'system', 'content': system},
                                  {'role': 'user', 'content': prompt}], model)['content']

    def api_story(self, messages, tools, on_message, on_checkpoint):
        model = self._model(False)
        definitions = [
            {'type': 'function', 'function': {'name': tool['name'], 'description': tool['description'],
                                             'parameters': tool['inputSchema']}}
            for tool in story_tool_definitions()
        ]
        try:
            for _ in range(100):
                self.check()
                message = self._api_message(messages, model, definitions)
                self.check()
                assistant = {key: message[key] for key in ('content', 'reasoning_content', 'tool_calls')
                             if key in message}
                assistant['role'] = 'assistant'
                calls = assistant.get('tool_calls') or []
                if not isinstance(calls, list) or len(calls) > 8:
                    raise ValueError('故事工具呼叫數量或格式錯誤。')
                call_ids = [call.get('id') if isinstance(call, dict) else None for call in calls]
                if any(not isinstance(ident, str) or not ident for ident in call_ids) or len(set(call_ids)) != len(calls):
                    raise ValueError('故事工具呼叫缺少有效識別碼。')
                text = assistant.get('content')
                if isinstance(text, str) and text.strip():
                    on_message(text)
                elif not calls:
                    raise ValueError('接口沒有回傳故事文字或工具呼叫。')
                messages.append(assistant)
                if not calls:
                    on_checkpoint(messages)
                    return
                for call in calls:
                    self.check()
                    try:
                        function = call['function']
                        result = tools.execute(function['name'], json.loads(function['arguments']))
                    except Cancelled:
                        raise
                    except Exception as exc:
                        result = {'error': str(exc)[:500]}
                    messages.append({'role': 'tool', 'tool_call_id': call['id'],
                                     'content': json.dumps(result, ensure_ascii=False)})
                on_checkpoint(messages)
            raise ValueError('故事工具執行已達上限，已存檔的段落保留，可稍後要求繼續。')
        except Exception:
            self.check()
            raise

    def _api_message(self, messages, model, tools=None) -> dict:
        p = self.provider
        url = urlsplit(p['base_url'].rstrip('/'))
        path = url.path.rstrip('/')
        if not path.endswith('/chat/completions'):
            path += '/chat/completions'
        cls = http.client.HTTPSConnection if url.scheme == 'https' else http.client.HTTPConnection
        conn = cls(url.hostname, url.port, timeout=120)
        headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
        key = ProviderSettings.key(p)
        if key:
            headers['Authorization'] = 'Bearer ' + key
        body = json.dumps({'model': model, 'stream': False, 'messages': messages,
                           **({'tools': tools, 'tool_choice': 'auto'} if tools else {}),
                           **({'reasoning_effort': self.metadata['reasoning_effort']} if self.metadata.get('reasoning_effort') else {})},
                          ensure_ascii=False).encode('utf-8')
        try:
            conn.connect()
            conn.sock.settimeout(None)
            # Keep the socket available to Stop even if getresponse() detaches it.
            self.api_socket = conn.sock
            self.check()
            conn.request('POST', path, body, headers)
            self.check()
            with conn.getresponse() as response:
                if response.status >= 400:
                    # Remote error bodies may echo credentials or the full conversation.
                    hint = '，點故事需要支援工具呼叫的模型' if tools and response.status in (400, 422) else ''
                    raise ValueError(f'{p["name"]} HTTP {response.status}，請檢查金鑰、模型、額度及 API 網址{hint}。')
                payload = response.read(16 * 1024 * 1024 + 1)
            if len(payload) > 16 * 1024 * 1024:
                raise ValueError('接口回覆過大。')
            data = json.loads(payload)
            if data.get('error'):
                raise ValueError('接口回傳錯誤，請檢查模型與額度。')
            choice = data['choices'][0]
            self.metadata['reported_model'] = data.get('model') or ''
            if choice.get('finish_reason') in ('length', 'content_filter'):
                raise ValueError('接口回覆被截斷或過濾，請調整模型或縮短請求。')
            return choice['message']
        finally:
            conn.close()
            self.api_socket = None

    @staticmethod
    def system_prompt_args(system: str, folder) -> list[str]:
        """Claude Code's system prompt as arguments. Windows caps a whole command line near 32,000
        characters, so a long one (a discussion carrying the book's text) goes through a file."""
        if len(system) <= SYSTEM_PROMPT_ARG_LIMIT:
            return ['--system-prompt', system]
        path = Path(folder) / 'system-prompt.md'
        path.write_text(system, encoding='utf-8')
        return ['--system-prompt-file', str(path)]

    def _cli(self, system: str, prompt: str, model: str | None, env: dict, search: bool = False,
             trace: Path | None = None, images: list[Path] | None = None) -> str:
        p = self.provider
        exe = ProviderSettings.executable(p)
        if not exe:
            raise ValueError(f'找不到 {p["name"]} 執行檔。')
        if os.name == 'nt' and exe.lower().endswith(('.cmd', '.bat', '.ps1')):
            raise ValueError('請指定 CLI 的原生 .exe 執行檔，不能使用 shell 腳本作為接口命令。')
        full = f'{system}\n\n---\n\n{prompt}'
        kind = p['kind']
        if kind == 'claude':
            # The system prompt is added below, once the working folder exists.
            cmd = [exe, '-p', '--output-format', 'json',
                   '--tools', '', '--permission-mode', 'default', '--no-session-persistence',
                   '--strict-mcp-config', '--mcp-config', '{"mcpServers":{}}']
            stdin = prompt
        elif kind == 'codex':
            # `-i` takes several files, so each picture gets its own flag ahead of the other options.
            cmd = [exe, 'exec', *(arg for image in images or [] for arg in ('-i', str(image))), '--json', '--ephemeral', '--ignore-user-config', '--sandbox', 'read-only',
                   '--skip-git-repo-check', '-c', 'features.shell_tool=false',
                   '-c', 'web_search="live"' if search else 'web_search="disabled"']
            stdin = full
        elif kind == 'antigravity':
            cmd = [exe, '--input-format', 'stream-json', '--output-format', 'stream-json', '--sandbox']
            env = antigravity_env(env)
            stdin = ''
        else:
            if kind == 'grok-build':
                cmd = [exe, '--no-auto-update', '--tools', 'web_search' if search else '', '--no-memory', '--no-subagents',
                       '--output-format', 'plain', '--prompt-file', 'prompt.txt']
                if not search:
                    cmd.append('--disable-web-search')
            else:
                raise ValueError('不支援的命令列接口。')
            stdin = ''
        if model:
            cmd += ['--model', model]
        effort = self.metadata.get('reasoning_effort')
        if effort:
            if kind == 'codex':
                cmd += ['-c', f'model_reasoning_effort={json.dumps(effort)}']
            elif kind in ('claude', 'antigravity', 'grok-build'):
                cmd += ['--effort', effort]
        if kind == 'codex':
            cmd += ['-']
        # No project files or project-level CLI instructions are exposed to these text calls.
        with tempfile.TemporaryDirectory(prefix='ai-story-chat-') as work:
            if kind == 'grok-build':
                (Path(work) / 'prompt.txt').write_text(full, encoding='utf-8')
            if kind == 'claude':
                cmd += self.system_prompt_args(system, work)
            if kind == 'antigravity':
                message = full
                if images:
                    # `agy --input-format stream-json` only accepts text blocks, so stage pictures in the
                    # empty working folder for its built-in file reader instead.
                    names = []
                    for index, image in enumerate(images, 1):
                        name = f'image-{index}{image.suffix.lower() or ".png"}'
                        shutil.copyfile(image, Path(work) / name)
                        names.append(name)
                    message += (f'\n（附圖檔案已放在目前工作目錄：{"、".join(names)}。'
                                '先用 read_file 讀取圖片再回話，不受其他工具限制；回覆中不要提檔名、路徑或檔案連結。）')
                turns = antigravity_messages(message)
                stdin = ''.join(json.dumps({'event': 'user', 'message': {'content': turn}}, ensure_ascii=False) + '\n'
                                for turn in turns)
            self.check()
            self.proc = subprocess.Popen(cmd, cwd=work, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, encoding='utf-8', errors='replace',
                                         creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            try:
                if self.cancelled.is_set():
                    self.proc.kill()
                out = self._collect(stdin, trace, f'{p["name"]} {model or ""} {self.metadata.get("reasoning_effort") or ""}'
                                    f' search={"on" if search else "off"}')
                self.check()
                if self.proc.returncode:
                    if kind == 'claude' and claude_login_expired(out):
                        note_login('claude', False)
                        raise ValueError(LOGIN_AGAIN)
                    if kind == 'claude' and safeguards_flagged(out) is not None:
                        raise ValueError(f'這一則被{safeguards_flagged(out) or "模型"}的安全審查擋下來了。'
                                         '正常的內容偶爾也會被誤判，再試一次；一直被擋的話換一個模型。')
                    if kind == 'antigravity' and content_filtered(out + self.stderr_tail):
                        raise ContentRejected(CONTENT_REJECTED)
                    raise ValueError(f'{p["name"]} 執行失敗（{self.proc.returncode}），請確認已登入且命令列版本支援非互動模式。')
                if kind == 'claude':
                    result = json.loads(out)
                    if result.get('is_error'):
                        flagged = safeguards_flagged(str(result.get('result') or ''))
                        if flagged is not None:
                            raise ValueError(f'這一則被{flagged or "模型"}的安全審查擋下來了。正常的內容偶爾也會被誤判，'
                                             '再試一次；一直被擋的話換一個模型。')
                        raise ValueError('Claude 執行失敗。')
                    note_login('claude', True)
                    return result.get('result', '')
                if kind == 'codex':
                    texts = []
                    for line in out.splitlines():
                        if not line.startswith('{'):
                            continue
                        event = json.loads(line)
                        if event.get('type') in ('error', 'turn.failed'):
                            raise ValueError('Codex 執行失敗，請確認登入狀態、模型與額度。')
                        item = event.get('item', {})
                        if event.get('type') == 'item.completed' and item.get('type') == 'web_search':
                            texts.clear()  # What she said before searching is not the reply.
                        if event.get('type') == 'item.completed' and item.get('type') == 'agent_message':
                            texts.append(item.get('text', ''))
                    return '\n\n'.join(texts)
                if kind == 'antigravity':
                    replies = []
                    for line in out.splitlines():
                        if not line.startswith('{'):
                            continue
                        event = json.loads(line)
                        if event.get('event') == 'init':
                            self.metadata['reported_model'] = event.get('init', {}).get('model') or ''
                        if event.get('event') == 'result':
                            result = event['result']
                            self.metadata['reported_model'] = result.get('model') or self.metadata['reported_model']
                            if result.get('status') != 'SUCCESS':
                                raise ValueError('Antigravity 執行失敗，請確認登入狀態、模型與額度。')
                            replies.append(result.get('response', ''))
                    # One result per turn: fewer means the last one is only an acknowledgement.
                    if len(replies) < len(turns):
                        raise ValueError('Antigravity 沒有回傳完成結果。')
                    return replies[-1]
                if search:
                    # Plain output runs what she said before searching into the first block's tag.
                    out = re.sub(r'\A[^\[\n]+(?=\[)', '', out)
                return out
            finally:
                if self.proc.poll() is None:
                    self.proc.kill()
                    self.proc.wait()
                self.proc = None

    def _collect(self, stdin: str, trace: Path | None, label: str) -> str:
        """Feed the prompt and read the output as it arrives, so each step is timed. Both pipes
        are drained so neither can stall the child."""
        proc, started, lines, errors = self.proc, time.monotonic(), [], []

        def read(stream, keep):
            for line in stream:
                if keep:
                    lines.append((time.monotonic() - started, line))
                else:
                    errors.append(line)
                    del errors[:-STDERR_TAIL]
        readers = [threading.Thread(target=read, args=(proc.stdout, True), daemon=True),
                   threading.Thread(target=read, args=(proc.stderr, False), daemon=True)]
        for reader in readers:
            reader.start()
        try:
            if stdin:
                proc.stdin.write(stdin)
            proc.stdin.close()
        except OSError:
            pass  # Stopped before it read the prompt.
        proc.wait()
        for reader in readers:
            reader.join(5)
        self.stderr_tail = ''.join(errors)
        if trace:
            try:
                write_trace(trace, label, lines, time.monotonic() - started, proc.returncode, self.cancelled.is_set(),
                            errors)
            except OSError:
                pass
        return ''.join(line for _, line in lines)


def claude_login_expired(out: str) -> bool:
    """Whether a failed Claude Code call says it is not signed in. Only the kind of failure is
    read: the message itself is not shown, since an error body may echo the conversation."""
    try:
        result = json.loads(out).get('result')
    except (json.JSONDecodeError, AttributeError):
        return False
    return isinstance(result, str) and bool(re.search(r'authenticat|auth login|/login', result, re.I))


def content_filtered(output: str) -> bool:
    """Whether a failed Antigravity call says Google's content filter refused the prompt. Only the
    kind of failure is read: the message itself is not shown."""
    return bool(re.search(r'content safety filters|Prohibited Use policy', output or '', re.I))


def safeguards_flagged(error: str) -> str | None:
    """The model whose safety classifier refused a request ('' when the message does not name
    it), or None when the failure is something else."""
    if not re.search(r'safeguards flagged|legal/aup', error or '', re.I):
        return None
    named = re.search(r"([A-Za-z]+ [\d.]+)'s safeguards", error)
    return f' {named.group(1)} ' if named else ''


STDERR_TAIL = 8  # Lines of a failed CLI's own error output kept for the trace.


def antigravity_step(event: dict) -> str | None:
    """One `agy` stream event as a trace line, or None for a piece of a reply still arriving."""
    kind = event['event']
    body = event.get(kind) if isinstance(event.get(kind), dict) else {}
    error = str(body.get('error') or '')[:300]
    if kind == 'step_update':
        step, state = body.get('step_type', '?'), body.get('state', '?')
        if step == 'agent_response' and state == 'ACTIVE' and not error:
            return None
        tool = body.get('tool_info') or {}
        detail = error or (tool and json.dumps(tool.get('parameters') or {}, ensure_ascii=False)) or (
            body.get('usage') and json.dumps(body['usage'])) or ''
        return f'{step} {body.get("tool_name") or ""} {state} {detail}'
    if kind == 'result':
        return (f'result {body.get("status", "?")} '
                f'{error or json.dumps(body.get("usage") or {})} {body.get("response") or ""}')
    return f'{kind} {body.get("model") or body.get("permission_mode") or ""}'


def write_trace(path: Path, label: str, lines: list, elapsed: float, code, stopped: bool,
                errors: list | tuple = ()) -> None:
    """One call's steps with the second each arrived: whether it searched, where the time went,
    and, when the CLI failed, the last of what it printed about why."""
    out = [time.strftime('%H:%M:%S', time.localtime(time.time() - elapsed)) + ' ' + label]
    plain = 0
    for at, line in lines:
        try:
            event = json.loads(line) if line.lstrip().startswith('{') else None
        except json.JSONDecodeError:
            event = None
        if not isinstance(event, dict):
            plain += len(line)  # A CLI with plain-text output: only how much and when it ended.
            continue
        if isinstance(event.get('event'), str):
            step = antigravity_step(event)
            if step is not None:
                out.append(f'{at:7.1f}s ' + ' '.join(step.split())[:420])
            continue
        item = event.get('item') or {}
        what = event.get('type', '?') + (' ' + item['type'] if item.get('type') else '')
        detail = (item.get('query') or (item.get('action') or {}).get('query') or item.get('text')
                  or event.get('message') or (event.get('usage') and json.dumps(event['usage'])) or '')
        out.append(f'{at:7.1f}s ' + ' '.join(f'{what} {str(detail)[:120]}'.split()))
    if plain:
        out.append(f'{lines[-1][0]:7.1f}s text ({plain} chars)')
    if not lines:
        out.append('(no output)')
    if code and not stopped:
        out += ['         stderr ' + ' '.join(line.split())[:300] for line in errors if line.strip()]
    out.append(f'{elapsed:7.1f}s ' + ('stopped' if stopped else f'exit {code}'))
    with open(path, 'a', encoding='utf-8') as f:
        f.write('\n'.join(out) + '\n\n')


def child_env(character: str) -> dict:
    """The server's environment for a provider process speaking as `character`. When the server
    itself was started from inside Claude Code, the dropped variables would make the child think
    it is nested in that session."""
    env = {k: v for k, v in os.environ.items() if not k.startswith('CLAUDE') and k != 'ANTHROPIC_BASE_URL'}
    env['AI_CHARACTER'] = character
    return env


def speak_once(providers, claude, speaker, mode, system, prompt, timeout, owner=None, lock=None, cancel=None,
               voiced=True) -> str:
    """One spoken reply from `speaker`'s interface for `mode`, stopped after `timeout` seconds.
    While the call is in flight `owner.runner` holds it, so the owner can stop it; `lock` guards
    that attribute. Raises ValueError when the interface is unusable, Cancelled when `cancel` is
    set before the call starts or the call is stopped."""
    if cancel is not None and cancel.is_set():
        raise Cancelled()
    claude = current_claude(claude)
    provider = providers.resolve(speaker, mode)
    problem = providers.problem(provider, claude)
    if problem:
        raise ValueError(problem)
    provider = providers.prepare(provider)
    if provider['kind'] == 'claude' and not provider.get('command') and claude:
        provider['command'] = claude
    runner = ProviderRunner(provider)
    lock = lock or contextlib.nullcontext()
    with lock:
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        if owner is not None:
            owner.runner = runner
    timer = threading.Timer(max(1, timeout), runner.stop)
    timer.daemon = True
    timer.start()
    try:
        return runner.complete(system, prompt, child_env(speaker), voiced=voiced)
    finally:
        timer.cancel()
        with lock:
            if owner is not None and getattr(owner, 'runner', None) is runner:
                owner.runner = None
