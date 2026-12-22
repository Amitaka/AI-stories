"""Model capabilities read from the installed provider CLIs."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import http.client
import json
from pathlib import Path
import queue
import re
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlsplit


EFFORTS = ('none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max', 'ultra')
PROVIDER_EFFORTS = {
    'claude': ('low', 'medium', 'high', 'max'),
    'codex': EFFORTS,
    'antigravity': ('low', 'medium', 'high', 'xhigh', 'max'),
    'grok-build': ('low', 'medium', 'high'),
    'openai-compatible': EFFORTS,
}
# Offered only while Claude Code cannot be asked for its own list.
CLAUDE_FALLBACK = (('claude-opus-5-6', 'Opus 5.6'), ('claude-fable-5-2', 'Fable 5.2'),
                   ('claude-sonnet-5-6', 'Sonnet 5.6'), ('claude-haiku-5-5', 'Haiku 5.5'))


class ModelCatalog:
    def __init__(self):
        self.lock = threading.Lock()
        self._key_locks: dict[str, threading.Lock] = {}
        self.cache: dict[str, tuple[float, dict]] = {}
        self.renewing: set[str] = set()

    def _lock_for(self, key: str) -> threading.Lock:
        with self.lock:
            return self._key_locks.setdefault(key, threading.Lock())

    def for_turn(self, kind: str, exe: str | None) -> dict:
        """The catalog a turn starts with. Reading it from the CLI takes seconds, so a turn uses
        whatever copy is cached and an old copy is renewed behind it; only the first read waits."""
        read = getattr(self, kind.replace('-', '_'))
        key = exe if kind == 'codex' else f'{kind}:{exe}'
        cached = self.cache.get(key)
        if not cached:
            return read(exe)
        if time.monotonic() - cached[0] >= 300 and key not in self.renewing:
            self.renewing.add(key)

            def renew():
                try:
                    read(exe, True)
                finally:
                    self.renewing.discard(key)

            threading.Thread(target=renew, daemon=True).start()
        return cached[1]

    def api(self, base_url: str, key: str, refresh: bool = False) -> dict:
        """The models an OpenAI-compatible service lists at GET /models, with the version each
        alias is served by when the service reports one. The chat reply only echoes the alias."""
        empty = {'models': [], 'default_model': '', 'source': '', 'error': ''}
        url = urlsplit((base_url or '').rstrip('/'))
        if url.scheme not in ('http', 'https') or not url.hostname:
            return empty
        path = url.path.rstrip('/').removesuffix('/chat/completions') + '/models'
        cache_key = f'api:{url.scheme}://{url.netloc}{path}:{hashlib.sha256(key.encode()).hexdigest()[:12]}'
        with self._lock_for(cache_key):
            cached = self.cache.get(cache_key)
            if cached and not refresh and time.monotonic() - cached[0] < 300:
                return cached[1]
            try:
                result = {**empty, 'models': self._query_api(url, path, key), 'source': '接口的模型清單'}
            except (OSError, ValueError, KeyError, TypeError, AttributeError, http.client.HTTPException):
                result = {**empty, 'error': '這個接口沒有回報模型清單，看不到模型版本；模型 ID 請手動填寫。'}
            self.cache[cache_key] = (time.monotonic(), result)
            return result

    @staticmethod
    def _query_api(url, path: str, key: str) -> list[dict]:
        cls = http.client.HTTPSConnection if url.scheme == 'https' else http.client.HTTPConnection
        conn = cls(url.hostname, url.port, timeout=15)
        try:
            conn.request('GET', path, headers={'Accept': 'application/json',
                                               **({'Authorization': 'Bearer ' + key} if key else {})})
            with conn.getresponse() as response:
                if response.status >= 400:
                    raise ValueError(f'HTTP {response.status}')
                payload = response.read(4 * 1024 * 1024 + 1)
        finally:
            conn.close()
        if len(payload) > 4 * 1024 * 1024:
            raise ValueError('model list too large')
        models = []
        for row in json.loads(payload)['data']:
            ident = str(row['id'])[:200]
            name = row.get('name')
            # DeepSeek reports the dated version behind an alias as a badge in client_metadata.
            badges = [v.get('badge', {}).get('text') for v in (row.get('client_metadata') or {}).values()
                      if isinstance(v, dict) and isinstance(v.get('badge'), dict)]
            version = next((b for b in badges if isinstance(b, str) and b.strip()), '')
            models.append({'id': ident, 'name': name[:200] if isinstance(name, str) and name else ident,
                           'version': version.strip()[:40],
                           'efforts': list(PROVIDER_EFFORTS['openai-compatible']), 'default_effort': ''})
        return models

    def grok_build(self, exe: str | None, refresh: bool = False) -> dict:
        if not exe or not Path(exe).is_file():
            return {'models': [], 'default_model': '', 'source': '', 'error': '尚未找到 Grok Build 執行檔。'}
        key = f'grok-build:{exe}'
        with self._lock_for(key):
            cached = self.cache.get(key)
            if cached and not refresh and time.monotonic() - cached[0] < 300:
                return cached[1]
            try:
                result = self._query_grok_build(exe)
            except (OSError, ValueError, subprocess.SubprocessError):
                result = {'models': [], 'default_model': '', 'source': '',
                          'error': '無法讀取 Grok Build 模型清單，請確認已登入後重新讀取；仍可手動指定模型。'}
            self.cache[key] = (time.monotonic(), result)
            return result

    @staticmethod
    def _query_grok_build(exe: str) -> dict:
        with tempfile.TemporaryDirectory(prefix='ai-story-models-') as work:
            report = subprocess.run([exe, '--no-auto-update', 'models'], cwd=work, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    encoding='utf-8', errors='replace', check=True, timeout=15,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout
        report = re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]', '', report)
        default = re.search(r'^Default model:\s*(\S+)\s*$', report, re.M)
        default_model = default[1] if default else ''
        ids = list(dict.fromkeys(re.findall(r'^\s*[*-]\s+([a-z0-9][a-z0-9._:/-]*)(?:\s+\(default\))?\s*$', report, re.M)))
        if not ids:
            raise ValueError('CLI returned no model IDs')
        if default_model not in ids:
            default_model = ''
        return {'models': [{'id': ident, 'name': ident.replace('grok-', 'Grok ', 1),
                            'efforts': list(PROVIDER_EFFORTS['grok-build']), 'default_effort': '',
                            'is_default': ident == default_model} for ident in ids],
                'default_model': default_model, 'source': 'Grok Build CLI models',
                'error': '' if default_model else '已讀取可用模型，但 CLI 未回報預設模型；請從清單選擇。'}

    def antigravity(self, exe: str | None, refresh: bool = False) -> dict:
        if not exe or not Path(exe).is_file():
            return {'models': [], 'default_model': '', 'source': '', 'error': '尚未找到 Antigravity 執行檔。'}
        key = f'antigravity:{exe}'
        with self._lock_for(key):
            cached = self.cache.get(key)
            if cached and not refresh and time.monotonic() - cached[0] < 300:
                return cached[1]
            try:
                result = self._query_antigravity(exe)
            except (OSError, ValueError, subprocess.SubprocessError):
                result = {'models': [], 'default_model': '', 'source': '',
                          'error': '無法讀取 Antigravity 模型清單，請確認已登入後重新讀取；仍可手動指定模型。'}
            self.cache[key] = (time.monotonic(), result)
            return result

    @staticmethod
    def _query_antigravity(exe: str) -> dict:
        # CLI report commands do not generate text or change the saved CLI model.
        with tempfile.TemporaryDirectory(prefix='ai-story-models-') as work:
            def report(*args):
                return subprocess.run([exe, *args], cwd=work, stdin=subprocess.DEVNULL,
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                      encoding='utf-8', errors='replace', check=True, timeout=15,
                                      creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout

            def rows(output):
                output = re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]', '', output)
                return [(m[1], m[2].strip()) for line in output.splitlines()
                        if (m := re.fullmatch(r'([a-z0-9][a-z0-9._:/-]*)\s+(.+)', line.strip()))]

            available = rows(report('models'))
            if not available:
                raise ValueError('CLI returned no model IDs')

            models = {}
            for ident, name in available:
                base, _, suffix = ident.rpartition('-')
                effort = suffix if suffix in PROVIDER_EFFORTS['antigravity'] else ''
                family = base if effort else ident
                model = models.setdefault(family, {
                    'id': family, 'name': re.sub(r'\s+\((Low|Medium|High|XHigh|Max)\)$', '', name, flags=re.I) if effort else name,
                    'efforts': [], 'default_effort': '', 'variants': {}, 'is_default': False,
                })
                if effort:
                    model['variants'][effort] = ident
                    model['efforts'] = [e for e in PROVIDER_EFFORTS['antigravity'] if e in model['variants']]

            # Query the CLI default and every variant family's default in one parallel wave
            # rather than waiting for `/model` first and running a second wave afterwards.
            def query_default():
                try:
                    selected = rows(report('--print', '/model'))
                    default_id = selected[0][0] if selected else ''
                    if not default_id:
                        raise ValueError('CLI returned no default model')
                    return default_id, ''
                except (OSError, ValueError, subprocess.SubprocessError):
                    return '', '已讀取可用模型，但無法確認 CLI 預設模型；請從清單選擇。'

            def resolve(model):
                try:
                    selected = rows(report('--print', '/model', '--model', model['id']))
                    selected_id = selected[0][0] if selected else ''
                    model['default_effort'] = next((e for e, ident in model['variants'].items() if ident == selected_id), '')
                except (OSError, ValueError, subprocess.SubprocessError):
                    pass

            variant_models = [m for m in models.values() if m['variants']]
            with ThreadPoolExecutor(1 + len(variant_models)) as pool:
                default_future = pool.submit(query_default)
                family_futures = [pool.submit(resolve, m) for m in variant_models]
                default_id, default_error = default_future.result()
                for future in family_futures:
                    future.result()

            default_model = ''
            for model in models.values():
                if default_id and (default_id == model['id'] or default_id in model['variants'].values()):
                    model['is_default'] = True
                    default_model = model['id']
                    if default_id in model['variants'].values():
                        model['default_effort'] = next(e for e, ident in model['variants'].items() if ident == default_id)

            return {'models': list(models.values()), 'default_model': default_model,
                    'source': 'Antigravity CLI models /model', 'error': default_error}

    def claude(self, exe: str | None, refresh: bool = False) -> dict:
        """The models Claude Code offers this account. When it cannot be asked, the list falls
        back to CLAUDE_FALLBACK so a model can still be picked."""
        def fallback(error: str) -> dict:
            return {'models': [{'id': ident, 'name': name, 'efforts': list(PROVIDER_EFFORTS['claude']),
                                'default_effort': '', 'is_default': False} for ident, name in CLAUDE_FALLBACK],
                    'default_model': '', 'source': '', 'error': error}

        if not exe or not Path(exe).is_file():
            return fallback('尚未找到 Claude Code 執行檔，先列出內建的模型；新模型可手動指定模型 ID。')
        key = f'claude:{exe}'
        with self._lock_for(key):
            cached = self.cache.get(key)
            if cached and not refresh and time.monotonic() - cached[0] < 300:
                return cached[1]
            try:
                result = self._query_claude(exe)
            except (OSError, ValueError, subprocess.SubprocessError):
                result = fallback('無法向 Claude Code 讀取模型清單，先列出內建的模型；請確認已登入後重新讀取，新模型可手動指定模型 ID。')
            self.cache[key] = (time.monotonic(), result)
            return result

    @staticmethod
    def _query_claude(exe: str) -> dict:
        # The initialize request is answered before any prompt exists: no conversation, no inference.
        ask = json.dumps({'type': 'control_request', 'request_id': 'models',
                          'request': {'subtype': 'initialize'}}) + '\n'
        with tempfile.TemporaryDirectory(prefix='ai-story-models-') as work:
            output = subprocess.run([exe, '-p', '--input-format', 'stream-json', '--output-format', 'stream-json',
                                     '--verbose'], cwd=work, input=ask, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, encoding='utf-8', errors='replace', timeout=30,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout
        rows = None
        for line in output.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get('type') == 'control_response':
                rows = ((event.get('response') or {}).get('response') or {}).get('models')
                break
        if not isinstance(rows, list):
            raise ValueError('CLI returned no model list')
        models, default_model = {}, ''
        for row in rows:
            # An alias (opus, sonnet) moves with the CLI version, so the list keeps the full ID
            # it resolves to and the label always matches the model that runs.
            ident = row.get('resolvedModel') or row.get('value') or ''
            if not isinstance(ident, str) or not re.fullmatch(r'claude-[a-z0-9][a-z0-9._-]{0,80}', ident):
                continue
            if row.get('value') == 'default':
                default_model = ident
                continue
            name = row.get('displayName')
            models.setdefault(ident, {
                'id': ident, 'name': name[:80] if isinstance(name, str) and name else ident,
                'efforts': [e for e in PROVIDER_EFFORTS['claude'] if e in (row.get('supportedEffortLevels') or [])],
                'default_effort': '', 'is_default': False})
        if not models:
            raise ValueError('CLI returned no model IDs')
        if default_model in models:
            models[default_model]['is_default'] = True
        else:
            default_model = ''
        return {'models': list(models.values()), 'default_model': default_model,
                'source': 'Claude Code 回報的模型清單', 'error': ''}

    def codex(self, exe: str | None, refresh: bool = False) -> dict:
        if not exe or not Path(exe).is_file():
            return {'models': [], 'default_model': '', 'source': '', 'error': '尚未找到 Codex 執行檔。'}
        with self._lock_for(exe):
            cached = self.cache.get(exe)
            if cached and not refresh and time.monotonic() - cached[0] < 300:
                return cached[1]
            try:
                result = self._query_codex(exe)
            except (OSError, ValueError, queue.Empty, RuntimeError):
                result = {'models': [], 'default_model': '', 'source': '',
                          'error': '無法讀取 Codex 模型清單，請確認已登入後重新讀取；仍可手動指定模型。'}
            self.cache[exe] = (time.monotonic(), result)
            return result

    @staticmethod
    def _query_codex(exe: str) -> dict:
        # Reading capabilities creates no conversation and runs no model inference.
        with tempfile.TemporaryDirectory(prefix='ai-story-models-') as work:
            proc = subprocess.Popen([exe, 'app-server'], cwd=work, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, encoding='utf-8', errors='replace',
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            events = queue.Queue()
            def read():
                try:
                    for line in proc.stdout:
                        try:
                            events.put(json.loads(line))
                        except ValueError:
                            pass
                finally:
                    events.put(None)
            reader = threading.Thread(target=read, daemon=True)
            reader.start()
            deadline = time.monotonic() + 15
            def send(ident, method, params):
                proc.stdin.write(json.dumps({'id': ident, 'method': method, 'params': params}) + '\n')
                proc.stdin.flush()
                while True:
                    event = events.get(timeout=max(0.01, deadline - time.monotonic()))
                    if event is None:
                        raise RuntimeError('CLI exited')
                    if event.get('id') == ident:
                        if event.get('error'):
                            raise RuntimeError('CLI rejected capability request')
                        return event['result']
            try:
                send(1, 'initialize', {'clientInfo': {'name': 'ai_story_settings', 'version': '1.0'}})
                proc.stdin.write('{"method":"initialized","params":{}}\n')
                proc.stdin.flush()
                rows = []
                cursor = None
                ident = 2
                while True:
                    page = send(ident, 'model/list', {'limit': 100, 'cursor': cursor})
                    rows.extend(page.get('data', []))
                    cursor = page.get('nextCursor')
                    if not cursor or len(rows) > 1000:
                        break
                    ident += 1
                models = [{'id': m['model'], 'name': m.get('displayName') or m['model'],
                           'efforts': [e['reasoningEffort'] for e in m.get('supportedReasoningEfforts', [])],
                           'default_effort': m.get('defaultReasoningEffort') or '',
                           'is_default': bool(m.get('isDefault'))}
                          for m in rows if not m.get('hidden')]
                return {'models': models, 'default_model': next((m['id'] for m in models if m['is_default']), ''),
                        'source': 'Codex CLI model/list', 'error': ''}
            finally:
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
                reader.join(timeout=1)
                proc.stdin.close()
                proc.stdout.close()


def runtime_settings(provider: dict, catalog: dict, voiced: bool) -> dict:
    model = (provider.get('talk_model') if voiced else '') or provider.get('model') or ''
    effort = (provider.get('talk_reasoning_effort') if voiced else '') or provider.get('reasoning_effort') or ''
    if provider['kind'] == 'antigravity':
        model = model or catalog.get('default_model', '')
        match = next((m for m in catalog.get('models', [])
                      if m['id'] == model or model in m.get('variants', {}).values()), None)
        if match:
            fixed_effort = next((e for e, ident in match.get('variants', {}).items() if ident == model), '')
            # A separate talk model inherits only efforts that it supports.
            if voiced and provider.get('talk_model') and not provider.get('talk_reasoning_effort'):
                if effort not in match['efforts'] or (fixed_effort and effort != fixed_effort):
                    effort = ''
            if effort and (effort not in match['efforts'] or (fixed_effort and effort != fixed_effort)):
                raise ValueError(f'{model} 不支援推理強度 {effort}，請調整接口設定。')
            effort = effort or fixed_effort or match['default_effort']
            model = match.get('variants', {}).get(effort, model)
        return {'model': model, 'reasoning_effort': effort}
    if provider['kind'] in ('codex', 'grok-build'):
        model = model or catalog.get('default_model', '')
        match = next((m for m in catalog.get('models', []) if m['id'] == model), None)
        if match:
            if effort and effort not in match['efforts']:
                raise ValueError(f'{model} 不支援推理強度 {effort}，請調整接口設定。')
            effort = effort or match['default_effort']
    return {'model': model, 'reasoning_effort': effort}
