"""Shared, persisted provider settings. Secrets never appear in the public settings response."""
from __future__ import annotations

import copy
import glob
import hashlib
import json
import os
import platform
from pathlib import Path
import re
import shutil
import threading
from urllib.parse import urlsplit
from storage import atomic_json
from provider_models import ModelCatalog, PROVIDER_EFFORTS, runtime_settings


KINDS = ('claude', 'codex', 'antigravity', 'grok-build', 'openai-compatible')
COMMANDS = {'claude': 'claude', 'codex': 'codex', 'antigravity': 'agy', 'grok-build': 'grok'}
SHELL_WRAPPERS = ('.cmd', '.bat', '.ps1')
AGY_NO_UPDATE = 'AGY_CLI_DISABLE_AUTO_UPDATE'
_agy_check = {'left': False, 'lock': threading.Lock()}


def hold_antigravity_updates() -> None:
    """Antigravity checks for an update whenever its last check is over 15 minutes old, and the
    updater it spawns opens a console window of its own that no flag on our side can hide. The
    server switches that off for every CLI it starts and leaves one check for `antigravity_env`.
    A switch the user set themselves is left alone, and then no check is handed out."""
    with _agy_check['lock']:
        _agy_check['left'] = AGY_NO_UPDATE not in os.environ
        os.environ.setdefault(AGY_NO_UPDATE, 'true')


def antigravity_env(env: dict) -> dict:
    """`env` for an Antigravity run. The first run after the server starts may check for an update."""
    with _agy_check['lock']:
        first, _agy_check['left'] = _agy_check['left'], False
    return {k: v for k, v in env.items() if k != AGY_NO_UPDATE} if first else env


def _codex_native(wrapper: Path | None = None) -> str | None:
    """Find native Codex without passing dialogue through an npm shell launcher."""
    if wrapper is not None:
        candidates = [wrapper.with_suffix('.exe')]
        package = wrapper.parent / 'node_modules/@openai/codex'
        if wrapper.parent.name == '.bin':
            package = wrapper.parent.parent / '@openai/codex'
        roots = [package / 'vendor']
        for modules in (package / 'node_modules/@openai', package.parent):
            if modules.is_dir():
                roots.extend(p / 'vendor' for p in modules.glob('codex-win32-*') if p.is_dir())
        for vendor in roots:
            if vendor.is_dir():
                arch = 'aarch64' if platform.machine().lower() in ('arm64', 'aarch64') else 'x86_64'
                # Older packages keep it in codex/, newer ones in bin/.
                for folder in ('bin', 'codex'):
                    candidates.extend(sorted(vendor.glob(f'{arch}-pc-windows-msvc/{folder}/codex.exe')))
        for candidate in candidates:
            if candidate.is_file():
                return str(candidate.resolve())
        # The npm install the user put on PATH is the one meant; another install would be a surprise.
        return None
    for folder in (Path.home() / '.local/bin', Path.home() / 'bin'):
        candidate = folder / 'codex.exe'
        if candidate.is_file():
            return str(candidate.resolve())
    local = os.environ.get('LOCALAPPDATA')
    if local:
        binary_root = Path(local) / 'OpenAI/Codex/bin'
        if binary_root.is_dir():
            candidates = [p for p in binary_root.glob('*/codex.exe') if p.is_file()]
            if candidates:
                return str(max(candidates, key=lambda p: (p.stat().st_mtime_ns, str(p))).resolve())
    return None


def find_claude(configured: str | None) -> str | None:
    if configured and Path(configured).is_file():
        return configured
    found = shutil.which('claude')
    if found:
        return found
    # The Claude desktop app keeps its own copy, one folder per version.
    patterns = [
        os.path.expandvars(r'%APPDATA%\Claude\claude-code\*\*\claude.exe'),
        os.path.expandvars(r'%LOCALAPPDATA%\Claude-Data\*\claude-code\*\*\claude.exe'),
        os.path.expanduser(r'~\.local\bin\claude.exe'),
    ]
    candidates = [p for pat in patterns for p in glob.glob(pat)]

    def version(path: str):
        m = re.search(r'claude-code[\\/](\d+)\.(\d+)\.(\d+)', path)
        return tuple(int(x) for x in m.groups()) if m else (0, 0, 0)

    return max(candidates, key=version) if candidates else None


def current_claude(path: str | None, configured: str | None = None) -> str | None:
    """`path` while it is still there, otherwise wherever Claude Code is now. The desktop app
    replaces its copy's version folder when it updates, so a path found when the server started
    can disappear while it runs. A bare command name is left for PATH to resolve."""
    if path and os.path.isabs(path) and not os.path.isfile(path):
        return find_claude(configured) or path
    return path


# How each kind of CLI answered about its sign-in the last time it was called: False once a call
# says it is signed out, True after one goes through. A kind never called is not listed.
SIGNED_IN: dict[str, bool] = {}
LOGIN_AGAIN = 'Claude Code 的登入過期了，請雙擊專案資料夾裡的 Login-Claude.cmd，在跳出的視窗輸入 /login 重新登入。'


def note_login(kind: str, ok: bool):
    SIGNED_IN[kind] = ok


def signed_out() -> list[str]:
    """The kinds of CLI whose last call said it is signed out."""
    return [kind for kind, ok in SIGNED_IN.items() if not ok]


def presets(config: dict) -> dict:
    return {
        'claude': {'name': 'Claude Code', 'kind': 'claude', 'command': config.get('claude_path') or '',
                   'model': config.get('chat_model') or '', 'talk_model': config.get('talk_model') or ''},
        'codex': {'name': 'Codex CLI', 'kind': 'codex'},
        'deepseek': {'name': 'DeepSeek API', 'kind': 'openai-compatible', 'base_url': 'https://api.deepseek.com',
                     'model': 'deepseek-flash', 'api_key_env': 'DEEPSEEK_API_KEY'},
        'antigravity': {'name': 'Antigravity CLI', 'kind': 'antigravity'},
        'grok-build': {'name': 'Grok Build CLI', 'kind': 'grok-build'},
        'custom': {'name': '自訂相容 API', 'kind': 'openai-compatible'},
    }


class ProviderSettings:
    def __init__(self, root: Path, config: dict):
        self.path = root / 'app/ai-providers.json'
        self.lock = threading.RLock()
        self.hubs = []
        self.catalog = ModelCatalog()
        self.data = {'revision': 0, 'default_provider': 'claude', 'allow_character_switch': False, 'together_mode': 'each',
                     'live_greetings': True,
                     'character_providers': {}, 'conversation_providers': {}, 'providers': presets(config)}
        if self.path.is_file():
            saved = json.loads(self.path.read_text(encoding='utf-8'))
            self.data.update(saved)
            self.data['providers'] = {**presets(config), **saved.get('providers', {})}
        assignments = self.data['conversation_providers']
        for key in list(assignments):
            if key.endswith(':relay'):
                assignments.setdefault(key[:-6] + ':trpg', assignments[key])
                del assignments[key]
        retired = {'grok-api', 'cursor'} | {ident for ident, p in self.data['providers'].items() if p['kind'] == 'cursor'}
        for ident in retired:
            self.data['providers'].pop(ident, None)
        if self.data['default_provider'] in retired:
            self.data['default_provider'] = 'grok-build'
        for field in ('character_providers', 'conversation_providers'):
            self.data[field] = {k: 'grok-build' if v in retired else v for k, v in self.data[field].items()}

    def resolve(self, character: str, mode: str = 'story') -> dict:
        mode = 'talk' if mode == 'discuss' else mode
        # Writers replace the complete immutable snapshot. Polling holds a hub condition,
        # so reads must not acquire the settings lock in the opposite order to send().
        data = self.data
        key = data['default_provider']
        if data['allow_character_switch']:
            key = (data['conversation_providers'].get(f'{character}:{mode}')
                   or data['character_providers'].get(character) or key)
        return {'id': key, **copy.deepcopy(data['providers'][key])}

    @staticmethod
    def fingerprint(provider: dict) -> str:
        return hashlib.sha256(json.dumps(provider, sort_keys=True).encode()).hexdigest()[:24]

    @staticmethod
    def key(provider: dict) -> str:
        return provider.get('api_key') or os.environ.get(provider.get('api_key_env') or '', '')

    @staticmethod
    def executable(provider: dict) -> str | None:
        cmd = provider.get('command') or COMMANDS.get(provider['kind'], '')
        found = str(Path(cmd).resolve()) if cmd and Path(cmd).is_file() else shutil.which(cmd) if cmd else None
        if os.name == 'nt' and provider['kind'] == 'codex':
            if found and Path(found).suffix.lower() != '.exe':
                return _codex_native(Path(found)) or found
            if not found and not provider.get('command'):
                native = _codex_native()
                if native:
                    return native
        if not found and not provider.get('command'):
            names = [COMMANDS.get(provider['kind'], '')]
            local = Path(os.environ.get('LOCALAPPDATA', ''))
            folders = [Path.home() / '.local/bin', local / 'agy/bin']
            if provider['kind'] == 'grok-build':
                folders.append(Path(os.environ.get('GROK_HOME') or Path.home() / '.grok') / 'bin')
            if provider['kind'] == 'antigravity':
                folders.append(local / 'Microsoft/WinGet/Links')
            for name in names:
                for folder in folders:
                    for suffix in ('.exe', ''):
                        candidate = folder / (name + suffix)
                        try:
                            if name and candidate.is_file():
                                return str(candidate)
                        except OSError:
                            continue
        return found

    def problem(self, provider: dict, claude: str | None = None) -> str | None:
        if provider['kind'] != 'openai-compatible':
            found = (self.executable(provider) if provider.get('command') or provider['kind'] != 'claude' else claude)
            if found and os.name == 'nt' and str(found).lower().endswith(SHELL_WRAPPERS):
                if provider['kind'] == 'codex':
                    return '找到了 Codex 啟動腳本，但缺少對應的原生執行檔；請修復 CLI 安裝，或在設定指定 codex.exe。'
                return f'{provider["name"]} 請指定原生 .exe 執行檔，不能使用 shell 包裝腳本。'
            return None if found else f'找不到 {provider["name"]}，請安裝並登入，或在設定填入執行檔路徑。'
        if not provider.get('base_url') or not provider.get('model'):
            return f'{provider["name"]} 尚未設定 API 網址與模型。'
        if not self.key(provider) and not provider.get('no_auth'):
            return f'{provider["name"]} 尚未設定 API 金鑰。'
        return None

    def public(self) -> dict:
        with self.lock:
            data = copy.deepcopy(self.data)
        for provider in data['providers'].values():
            provider['has_api_key'] = bool(self.key(provider))
            provider.pop('api_key', None)
            provider['installed'] = bool(self.executable(provider)) if provider['kind'] != 'openai-compatible' else None
            # None until a call has told: nothing asks the CLI just to find out.
            provider['signed_in'] = SIGNED_IN.get(provider['kind'])
            if provider['kind'] == 'claude' and not provider.get('command'):
                provider['installed'] = provider['installed'] or any(h.claude for h in self.hubs)
        return data

    def model_info(self, ident: str, refresh: bool = False) -> dict:
        provider = self.data['providers'].get(ident)
        if provider is None:
            raise ValueError('接口不存在。')
        catalog = {'models': [], 'default_model': '', 'source': '', 'error': ''}
        if provider['kind'] == 'codex':
            catalog = self.catalog.codex(self.executable(provider), refresh)
        elif provider['kind'] == 'antigravity':
            catalog = self.catalog.antigravity(self.executable(provider), refresh)
        elif provider['kind'] == 'grok-build':
            catalog = self.catalog.grok_build(self.executable(provider), refresh)
        elif provider['kind'] == 'openai-compatible':
            if self.key(provider) or provider.get('no_auth'):
                catalog = self.catalog.api(provider.get('base_url') or '', self.key(provider), refresh)
        elif provider['kind'] == 'claude':
            # No turn needs this list, so the settings page gets the copy at hand and an old
            # one is renewed behind it; only 重新讀取 waits for Claude Code.
            exe = self._claude_executable(provider)
            catalog = self.catalog.claude(exe, True) if refresh else self.catalog.for_turn('claude', exe)
        return {**catalog, 'kind': provider['kind'], 'efforts': list(PROVIDER_EFFORTS[provider['kind']]),
                'recent': [{'character': h.character_id, 'mode': m.spec.name, **m.last_generation}
                           for h in self.hubs for m in h.modes.values()
                           if getattr(m, 'last_generation', None) and m.last_generation.get('provider_id') == ident]}

    def _claude_executable(self, provider: dict) -> str | None:
        return self.executable(provider) if provider.get('command') else find_claude(None)

    def prewarm_catalogs(self) -> None:
        """Warm CLI model catalogs in background threads on server startup so the first send
        (especially Antigravity, which queries multiple model families) does not stall."""
        with self.lock:
            targets = {(p['kind'], self.executable(p)) for p in self.data['providers'].values()
                       if p['kind'] in ('codex', 'antigravity', 'grok-build')}
            # Claude's list is only shown on the settings page; read ahead so it opens at once.
            targets |= {('claude', self._claude_executable(p)) for p in self.data['providers'].values()
                        if p['kind'] == 'claude'}
        for kind, exe in targets:
            if exe:
                threading.Thread(target=self.catalog.for_turn, args=(kind, exe),
                                 name=f'catalog-{kind}', daemon=True).start()

    def prepare(self, provider: dict) -> dict:
        if provider['kind'] in ('codex', 'antigravity', 'grok-build'):
            catalog = self.catalog.for_turn(provider['kind'], self.executable(provider))
        else:
            catalog = {}
        story = runtime_settings(provider, catalog, False)
        talk = runtime_settings(provider, catalog, True)
        return {**provider, 'model': story['model'], 'reasoning_effort': story['reasoning_effort'],
                'talk_model': talk['model'], 'talk_reasoning_effort': talk['reasoning_effort']}

    def save(self, body: dict) -> dict:
        with self.lock:
            if any(m.busy for hub in self.hubs for m in hub.modes.values()):
                raise RuntimeError('目前仍有對話執行中，請等回覆完成或停止後再儲存接口設定。')
            if body.get('revision') != self.data['revision']:
                raise RuntimeError('設定已在其他頁面更新，請重新讀取後再儲存。')
            data = copy.deepcopy(self.data)
            together_mode = body.get('together_mode', data.get('together_mode', 'each'))
            if together_mode not in ('each', 'host'):
                raise ValueError('一起聽的聊天模式無效。')
            data['together_mode'] = together_mode
            live_greetings = body.get('live_greetings', data.get('live_greetings', True))
            if type(live_greetings) is not bool:
                raise ValueError('入場與送客台詞的開關必須是布林值。')
            data['live_greetings'] = live_greetings
            if type(body.get('allow_character_switch')) is not bool:
                raise ValueError('接口切換開關必須是布林值。')
            data['allow_character_switch'] = body['allow_character_switch']
            incoming = body.get('providers')
            if not isinstance(incoming, dict) or not incoming or len(incoming) > 30:
                raise ValueError('請提供 1–30 組接口。')
            profiles = {}
            for ident, raw in incoming.items():
                if not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,39}', ident) or not isinstance(raw, dict):
                    raise ValueError('接口識別名稱格式錯誤。')
                old = data['providers'].get(ident, {})
                p = {}
                for field in ('name', 'kind', 'command', 'base_url', 'model', 'talk_model', 'api_key_env'):
                    value = raw.get(field, '')
                    if not isinstance(value, str) or len(value) > 2048 or any(c in value for c in '\r\n\x00'):
                        raise ValueError(f'{ident}: {field} 格式錯誤。')
                    p[field] = value.strip()
                if p['kind'] not in KINDS or not p['name']:
                    raise ValueError('請指定接口名稱與有效種類。')
                for field in ('reasoning_effort', 'talk_reasoning_effort'):
                    effort = raw.get(field, old.get(field, ''))
                    if not isinstance(effort, str) or (effort and effort not in PROVIDER_EFFORTS[p['kind']]):
                        raise ValueError(f'{ident}: 不支援的推理強度。')
                    p[field] = effort
                if p['api_key_env'] and not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', p['api_key_env']):
                    raise ValueError('金鑰環境變數名稱格式錯誤。')
                if p['base_url']:
                    url = urlsplit(p['base_url'])
                    if url.scheme not in ('http', 'https') or not url.hostname or url.username or url.password or url.query or url.fragment:
                        raise ValueError('API 網址必須是 http(s) 網址，不能含帳密、查詢或錨點。')
                    if url.scheme == 'http' and url.hostname not in ('localhost', '127.0.0.1', '::1'):
                        raise ValueError('遠端 API 網址必須使用 HTTPS。')
                secret = raw.get('api_key', '')
                if not isinstance(secret, str) or len(secret) > 8192 or any(c in secret for c in '\r\n\x00'):
                    raise ValueError('金鑰格式錯誤。')
                # A changed destination must never silently inherit a saved credential.
                p['api_key'] = secret.strip() or (old.get('api_key', '') if p['base_url'] == old.get('base_url', '') else '')
                if raw.get('clear_api_key'):
                    p['api_key'] = ''
                p['no_auth'] = raw.get('no_auth') is True
                profiles[ident] = p
            default = body.get('default_provider')
            if not isinstance(default, str) or default not in profiles:
                raise ValueError('預設接口不存在。')
            data.update(default_provider=default, providers=profiles)
            for field in ('character_providers', 'conversation_providers'):
                assignments = body.get(field, data[field])
                if not isinstance(assignments, dict) or any(not isinstance(k, str) or not isinstance(v, str) or v not in profiles for k, v in assignments.items()):
                    raise ValueError('人物或對話指定了不存在的接口。')
                data[field] = assignments
            self._persist(data)
            return self.public()

    def set_live_greetings(self, value):
        """The one switch on the first settings page: saved on its own, whatever is running, since
        it only matters at the next invitation or goodbye."""
        if type(value) is not bool:
            raise ValueError('入場與送客台詞的開關必須是布林值。')
        with self.lock:
            data = copy.deepcopy(self.data)
            data['live_greetings'] = value
            self._persist(data)
            return {'revision': data['revision'], 'live_greetings': value}

    def select(self, character: str, mode: str, provider: str):
        mode = 'talk' if mode == 'discuss' else mode
        with self.lock:
            if not self.data['allow_character_switch']:
                raise ValueError('請先在設定開啟「允許對話切換接口」。')
            if not isinstance(provider, str) or (provider not in self.data['providers'] and provider != ''):
                raise ValueError('接口不存在。')
            data = copy.deepcopy(self.data)
            key = f'{character}:{mode}'
            if provider:
                data['conversation_providers'][key] = provider
            else:
                data['conversation_providers'].pop(key, None)
            self._persist(data)

    def _persist(self, data: dict):
        data['revision'] += 1
        atomic_json(self.path, data, indent=2)
        self.data = data
