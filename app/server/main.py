"""AI Stories: five character-local players sharing one synthesis worker."""
from __future__ import annotations
import json
import logging
import os
import shutil
import threading
from pathlib import Path
from contextlib import asynccontextmanager
import uvicorn
from fastapi import FastAPI, Body, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from characters import load_characters, spoken_names
from cowrite_store import Works
from greetings import load_greetings, title_line
from persona import relation_labels
from player_api import create_player
from tts_config import DEFAULTS, voice_references
from tts_engine import TTSEngine
from stt_engine import STTEngine, add_stt_routes
from providers import ProviderSettings, hold_antigravity_updates, signed_out
from presence import Presence, watch

ROOT = Path(__file__).resolve().parents[2]

def load_config(root: Path = ROOT):
    config = {'port': 7871, **DEFAULTS, 'project_root': str(root), 'irodori_root': str(root / 'Irodori-TTS'),
              'tts_workers': 1, 'prefetch': 12, 'discuss_prewarm': True, 'pregen_on_start': True,
              'music_dir': str(root / 'music')}
    path = root / 'app/config.json'
    if path.is_file():
        config.update(json.loads(path.read_text(encoding='utf-8')))
    return config

def character_config(base, character):
    folder = character['folder']
    return {**base, 'character_id': character['id'], 'character_name': character['name'],
            'voice': str(folder / character['voice']), 'persona_path': str(folder / character['persona']),
            'greetings_path': str(folder / 'greetings.json'),
            'stories_dir': str(folder / 'stories'), 'output_dir': str(folder / 'output'),
            'rig_dir': str(folder / character['rig']), 'background_dir': str(folder / 'background'),
            'stage': character.get('stage', 'still'), 'height': character.get('height', 1),
            'drop': character.get('drop', 0)}

def create_app(root: Path = ROOT, broker=None, config=None, *, recording_stories: Path | None = None):
    if recording_stories is None:
        hold_antigravity_updates()
    cfg = config or load_config(root)
    cfg = {**cfg, 'provider_settings': ProviderSettings(root, cfg)}
    characters = load_characters(root)
    cfg['together_locks'] = {c['id']: threading.Lock() for c in characters}
    cfg['spoken_names'] = spoken_names(characters)
    # One store for all five: the manuscripts are the listener's, not any one character's.
    cfg['works'] = Works(Path(cfg.get('project_root', root)) / 'works')
    # The model is only loaded when somebody has a voice to speak with.
    cfg['tts_enabled'] = any(voice_references(c['folder'] / c['voice']) for c in characters)
    broker = broker or TTSEngine(character_config(cfg, characters[0]))
    players = {}

    @asynccontextmanager
    async def lifespan(_app):
        if recording_stories is not None:
            yield
            return

        def earlier_chats():
            for player in list(players.values()):
                player.state.runtime.together.backfill_heard()
            for player in list(players.values()):
                try:
                    player.state.runtime.chat.mode('discuss').flush_pending()
                except Exception:
                    logging.getLogger('discuss').warning('book talk left unwritten', exc_info=True)
                for mode in ('talk', 'story'):
                    try:
                        player.state.runtime.chat.mode(mode).flush_memory()
                    except Exception:
                        logging.getLogger('chat').warning('%s chat left unwritten', mode, exc_info=True)
        threading.Thread(target=earlier_chats, name='together-heard', daemon=True).start()
        yield
        for player in players.values():
            player.state.runtime.together.stop()
            player.state.runtime.autotrpg.shutdown()
            player.state.runtime.party.shutdown()
            player.state.runtime.trio.shutdown()
            player.state.runtime.chat.stop_all()
        stt.stop()

    app = FastAPI(title='AI Stories', lifespan=lifespan)
    app.state.players = players
    # The listener's microphone is theirs, not one character's: one recogniser for every room.
    app.state.stt = stt = STTEngine(cfg)
    add_stt_routes(app, stt)
    app.state.providers = cfg['provider_settings']
    app.state.broker = broker
    app.state.presence = presence = Presence()

    @app.post('/api/presence')
    async def presence_beat(request: Request):
        presence.beat((await request.body()).decode('utf-8', 'replace')[:64])
        return {'ok': True}

    @app.post('/api/presence/sleep')
    async def presence_sleep(request: Request):
        # Sent with navigator.sendBeacon from the page's freeze event, so the body is plain text.
        presence.sleep((await request.body()).decode('utf-8', 'replace')[:64])
        return {'ok': True}

    @app.post('/api/presence/leave')
    async def presence_leave(request: Request):
        # Sent with navigator.sendBeacon while the page unloads, so the body is plain text.
        presence.leave((await request.body()).decode('utf-8', 'replace')[:64])
        return {'ok': True}

    def background_version(character):
        """Changes whenever a room image is saved again, so the page asks for the new file
        instead of showing the copy the browser kept."""
        stamps = []
        for field in ('background_day', 'background_night'):
            try:
                stamps.append((character['folder'] / character[field]).stat().st_mtime_ns)
            except OSError:
                stamps.append(0)
        return '-'.join(format(stamp, 'x') for stamp in stamps)

    @app.get('/api/characters')
    def character_list():
        # Read on every request, so edited greetings show up after a page reload.
        listed = []
        for character in characters:
            greetings = load_greetings(character['folder'] / 'greetings.json')
            listed.append({**{k: v for k, v in character.items() if k != 'folder'},
                           'background_version': background_version(character),
                           'ending': greetings['ending'], 'title': title_line(greetings),
                           'relations': relation_labels(character['folder'] / 'relations.md')})
        return listed

    @app.get('/api/status')
    def status():
        return {'app': 'ai-storys', 'tts': broker.status(), 'characters': list(players), 'signed_out': signed_out()}

    @app.get('/api/ai-settings')
    def ai_settings():
        return cfg['provider_settings'].public()

    @app.get('/api/ai-settings/{ident}/models')
    def ai_model_info(ident: str, refresh: bool = False):
        try:
            return cfg['provider_settings'].model_info(ident, refresh)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None

    @app.put('/api/ai-settings/live-greetings')
    def save_live_greetings(body: dict = Body(...)):
        try:
            return cfg['provider_settings'].set_live_greetings(body.get('value'))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None

    @app.put('/api/ai-settings')
    def save_ai_settings(body: dict = Body(...)):
        try:
            result = cfg['provider_settings'].save(body)
            for player in players.values():
                player.state.runtime.chat.push('story', {'type': 'routing'})
            return result
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from None

    for character in characters:
        per_character = character_config(cfg, character)
        if recording_stories is not None:
            per_character['stories_dir'] = str(recording_stories / character['id'])
        player = create_player(per_character, broker,
                               lambda ident: players[ident].state.runtime, [c['id'] for c in characters])
        players[character['id']] = player
        app.mount('/c/' + character['id'], player)
    app.mount('/music', StaticFiles(directory=cfg['music_dir']), name='music')
    dist = root / 'app/web/dist'
    if dist.is_dir():
        app.mount('/', StaticFiles(directory=dist, html=True), name='web')
    return app

_job_handle = None

def bind_children_to_server():
    """Windows: put the server in a kill-on-close job so every child (Claude CLI runs, the TTS
    worker) dies with it. Stop-AI force-kills the server, which skips the lifespan cleanup; without
    this an orphaned Claude run keeps writing the story while the restarted server resumes the same
    session, and the two overwrite each other's parts."""
    global _job_handle
    import sys
    if os.name != 'nt' or _job_handle:
        return
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [('PerProcessUserTimeLimit', ctypes.c_int64), ('PerJobUserTimeLimit', ctypes.c_int64),
                    ('LimitFlags', wintypes.DWORD), ('MinimumWorkingSetSize', ctypes.c_size_t),
                    ('MaximumWorkingSetSize', ctypes.c_size_t), ('ActiveProcessLimit', wintypes.DWORD),
                    ('Affinity', ctypes.c_size_t), ('PriorityClass', wintypes.DWORD),
                    ('SchedulingClass', wintypes.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [('BasicLimitInformation', Basic), ('IoInfo', ctypes.c_uint64 * 6),
                    ('ProcessMemoryLimit', ctypes.c_size_t), ('JobMemoryLimit', ctypes.c_size_t),
                    ('PeakProcessMemoryUsed', ctypes.c_size_t), ('PeakJobMemoryUsed', ctypes.c_size_t)]

    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    job = k32.CreateJobObjectW(None, None)
    info = Extended()
    info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not (job and k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
            and k32.AssignProcessToJobObject(job, k32.GetCurrentProcess())):
        print(f'warning: child processes are not bound to the server (error {ctypes.get_last_error()})',
              file=sys.stderr)
        return
    _job_handle = job  # Kept open for the server's lifetime; the OS closes it when the process ends.

def chat_busy(app) -> bool:
    return any(mode.busy for player in app.state.players.values()
               for mode in player.state.runtime.chat.modes.values())

def stop_server(app):
    """No player page is left: end like Stop-AI. The job object takes the TTS workers along."""
    logging.getLogger('presence').info('player closed; stopping server')
    for player in app.state.players.values():
        player.state.runtime.together.stop()
        player.state.runtime.autotrpg.shutdown()
        player.state.runtime.party.shutdown()
        player.state.runtime.trio.shutdown()
        player.state.runtime.chat.stop_all()
    remove_chat_audio()
    logging.shutdown()
    os._exit(0)

def remove_partial_audio(root: Path = ROOT):
    """A worker killed mid-write leaves *.tmp.wav and *.tmp.ogg behind; nothing writes them before startup."""
    characters = (root / 'characters').resolve()
    for path in (*characters.rglob('*.tmp.wav'), *characters.rglob('*.tmp.ogg')):
        if path.resolve().is_relative_to(characters):
            path.unlink(missing_ok=True)

def remove_chat_audio(root: Path = ROOT):
    """Clear session-only chat audio at shutdown and startup; book recordings are kept."""
    characters = root / 'characters'
    for folder in characters.iterdir() if characters.is_dir() else ():
        shutil.rmtree(folder / 'output' / 'chat', ignore_errors=True)

if __name__ == '__main__':
    if request := os.environ.get('AI_STORY_INTRO_SERVER'):
        import sys
        sys.path.insert(0, str(ROOT / 'tools/intro_video'))
        from record_server import serve
        serve(json.loads(request), create_app, load_config())
        raise SystemExit

    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(name)s %(message)s', datefmt='%H:%M:%S')
    bind_children_to_server()
    remove_partial_audio()
    remove_chat_audio()
    config = load_config()
    app = create_app(config=config)
    app.state.providers.prewarm_catalogs()
    for player in app.state.players.values():
        player.state.runtime.watch_scripts()
        player.state.runtime.watch_serials()
        player.state.runtime.seed_listening_soon()
        # The pre-written arrival and goodbye lines: recorded once, ahead of any invitation.
        player.state.runtime.together.prerecord_fixed()
    if config.get('auto_stop', True):
        watch(app.state.presence, lambda: chat_busy(app), lambda: stop_server(app))
    uvicorn.run(app, host='127.0.0.1', port=int(config['port']), log_level='warning')
