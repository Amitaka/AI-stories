"""Character storytelling player: serves the web player, the story library and Irodori-TTS audio.

Run with the Irodori-TTS virtualenv:
    "Irodori-TTS\\.venv\\Scripts\\python.exe" app\\server\\main.py
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import shutil
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import uvicorn
from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from chat import MODES
from chat_hub import ChatHub
import chat_images
from music import list_tracks
from story import FIGURE_MEDIA_TYPES, Library, audio_folder, audio_path, figure_file, read_progress, tidy_audio, write_progress
from tts_config import DEFAULTS
from tts_engine import BACKGROUND, LATER, NOW, SOON
from characters import CharacterEngine
from together import Together
from reading import ReadingLog, Reread, shelf_keys
from stats import ListenLog, compute as compute_stats
from voice_file import VOICE_EXT, VOICE_MEDIA_TYPE, voice_seconds
from serials import SerialWatch
from wishlist import Wishlist, wish_request
from booklist import book_request, booklist, held
from collided import Collided
from picking import Picking
from reviews import read_review, review_line, write_review
from interject import Busy, Interject, MAX_TEXT as MAX_INTERJECTION
from provider_runner import Cancelled
from providers import signed_out
from reply_format import VOICE_KEY
from storage import atomic_write
from discuss import ERRORS as DISCUSS_ERRORS
from autotrpg import AutoTrpg
from party import PartyTrpg
from trio import TrioTrpg
from scenario_players import public_entry
from cowrite import Cowrite
import cowrite_routes
from cowrite_store import Works
import pixiv
from types import SimpleNamespace

ROOT = HERE.parents[1]
APP = HERE.parent
# How often the scripts on disk are compared with what was recorded, and how long a script must
# have been left alone before its changed lines are recorded.
SCRIPT_WATCH_SECONDS = 15
SCRIPT_SETTLE_SECONDS = 20
# How often the shelf is gone through for serials that are due to be asked about (serials.py).
SERIAL_WATCH_SECONDS = 600


def create_player(cfg: dict, broker, character_lookup=None, character_ids=None):
    ctx = SimpleNamespace()
    ctx.cfg = cfg
    for key in ('stories_dir', 'music_dir'):
        Path(cfg[key]).mkdir(parents=True, exist_ok=True)

    ctx.engine = CharacterEngine(broker, cfg)
    ctx.library = Library(Path(cfg['stories_dir']), audio_profile=ctx.engine.audio_profile, output_root=Path(cfg['output_dir']))
    ctx.VOICE_DIR = Path(cfg['output_dir']) / 'chat' / ctx.engine.audio_profile
    # Pre-written lines said again and again (the re-read opening): recorded once and kept.
    ctx.FIXED_VOICE_DIR = Path(cfg['output_dir']) / 'lines' / ctx.engine.audio_profile
    ctx._voice_lines = {}


    def register_voice(lines: list[dict], queue: bool, keep: bool = False):
        """The character's spoken ctx.chat lines (voiced chat). New replies are recorded right away, ahead of
        story pre-recording: the listener is waiting for her answer. `keep` lines outlive the session."""
        folder = ctx.FIXED_VOICE_DIR if keep else ctx.VOICE_DIR
        for line in lines:
            ctx._voice_lines[line['key']] = (line['ja'], line['emotion'], folder)
            if queue:
                ctx.engine.request(folder / f"{line['key']}{VOICE_EXT}", line['ja'], line['emotion'], NOW)


    def publish_story(story_id: str):
        """Queue recordings for a published book."""
        _record_all(ctx.library.get(story_id))


    def _record_all(s):
        """Queue every line of a book that was just written, continued or rewritten. Recordings of
        lines that are gone are removed first; unchanged lines keep theirs."""
        with ctx._record_lock:
            ctx.engine.keep(audio_folder(s), tidy_audio(s))
            # A story written while another one plays records behind it, not ahead of its next lines.
            priority = LATER if ctx._playing['story'] in (None, s.id) else BACKGROUND
            for seg in s.segments:
                ctx.engine.request(audio_path(s, seg), seg.ja, seg.emotion, priority)


    ctx._record_lock = threading.Lock()
    ctx._script_stamps = None


    def check_scripts(settle: float = SCRIPT_SETTLE_SECONDS):
        """Record books whose script changed on disk without anyone asking for it: a part rewritten
        or touched up by hand is recorded in the background instead of waiting until that book is
        played. Only books that already have recordings: a new book is queued when its first part
        passes the check. A script saved less than `settle` seconds ago may still be changing."""
        first = ctx._script_stamps is None
        stamps = ctx._script_stamps = ctx._script_stamps or {}
        for story_id in ctx.library.ids():
            try:
                stamp = ctx.library._stamp(ctx.library.root / story_id)
                if stamps.get(story_id) == stamp or (not first and time.time() - stamp < settle):
                    continue
                stamps[story_id] = stamp
                if first:
                    continue
                s = ctx.library.get(story_id)
                if s.issues or not s.segments or not audio_folder(s).is_dir():
                    continue
                _record_all(s)
                logging.getLogger('api').info('script of %s changed, recording it', story_id)
            except Exception:  # a half-written book must not stop the others
                logging.getLogger('api').exception('could not check the script of %s', story_id)


    def watch_scripts():
        def loop():
            while True:
                check_scripts()
                time.sleep(SCRIPT_WATCH_SECONDS)
        threading.Thread(target=loop, name=f'scripts-{cfg["character_id"]}', daemon=True).start()


    ctx.check_scripts = check_scripts
    ctx.watch_scripts = watch_scripts
    ctx.serials = SerialWatch(Path(cfg['stories_dir']))


    def watch_serials():
        """Ask the novel sites now and then whether a serial told up to its last episode has more."""
        def loop():
            while True:
                try:
                    ctx.serials.check(ctx.library)
                except Exception:
                    logging.getLogger('api').exception('could not check the serials for new episodes')
                time.sleep(SERIAL_WATCH_SECONDS)
        threading.Thread(target=loop, name=f'serials-{cfg["character_id"]}', daemon=True).start()


    ctx.watch_serials = watch_serials


    ctx.chat =ChatHub(Path(cfg.get('project_root', ROOT)), cfg, on_voice=register_voice, on_publish=publish_story)


    def shelves():
        """Every character's shelf, as the 共用書單 reads them."""
        return [{'id': i, 'name': lookup(i).cfg['character_name'], 'stories': lookup(i).cfg['stories_dir']}
                for i in (character_ids or [cfg['character_id']])]


    ctx.chat.shelves = shelves
    ctx.app = FastAPI(title=cfg['character_name'] + ' Stories')
    ctx.reading = ReadingLog(Path(cfg['stories_dir']))
    ctx.wishlist = Wishlist(Path(cfg['stories_dir']))
    ctx.listening = ListenLog(Path(cfg['stories_dir']))
    if not ctx.reading.path.exists():
        def shelf():
            for story_id in ctx.library.ids():
                try:
                    s = ctx.library.get(story_id)
                except Exception:
                    continue
                yield s, read_progress(s.path)
        ctx.reading.seed(shelf())
    ctx.reread = Reread(cfg)
    ctx.interject = Interject(cfg, ctx.chat.providers, ctx.chat.claude, shelf=lambda: ctx.discuss)
    ctx.discuss = ctx.chat.mode('discuss')
    ctx.discuss.library = ctx.library
    lookup = character_lookup or (lambda _id: ctx)
    ctx.together = Together(cfg, ctx.library, lookup,
                            character_ids or [cfg['character_id']], ctx.chat.providers, ctx.chat.claude,
                            table=lambda: (ctx.autotrpg, getattr(ctx, 'party', None), getattr(ctx, 'trio', None)))
    ctx.together.routes(ctx.app)

    def interject_voice(lines: list[dict]):
        """Record the answer to a remark made mid-story: the host's lines as her chat voice, a
        listening guest's through the visit."""
        register_voice([l for l in lines if l.get('speaker', cfg['character_id']) == cfg['character_id']], queue=True)
        ctx.together.voice_live([l for l in lines if l.get('speaker', cfg['character_id']) != cfg['character_id']])
    ctx.interject.lookup, ctx.interject.voice = lookup, interject_voice
    ctx.table_lock = threading.RLock()
    ctx.autotrpg = AutoTrpg(cfg, lookup, character_ids or [cfg['character_id']],
                            ctx.chat.providers, ctx.chat.claude,
                            table=lambda: ctx.chat.mode('trpg'), visit=lambda: ctx.together.visit,
                            other=lambda: (getattr(ctx, 'party', None), getattr(ctx, 'trio', None)), table_lock=ctx.table_lock)
    ctx.autotrpg.routes(ctx.app)
    ctx.party = PartyTrpg(cfg, lookup, character_ids or [cfg['character_id']],
                         ctx.chat.providers, ctx.chat.claude,
                         table=lambda: ctx.chat.mode('trpg'), visit=lambda: ctx.together.visit,
                         other=lambda: (ctx.autotrpg, getattr(ctx, 'trio', None)), table_lock=ctx.table_lock)
    ctx.party.routes(ctx.app)
    ctx.trio = TrioTrpg(cfg, lookup, character_ids or [cfg['character_id']],
                        ctx.chat.providers, ctx.chat.claude,
                        table=lambda: ctx.chat.mode('trpg'), visit=lambda: ctx.together.visit,
                        other=lambda: (ctx.autotrpg, ctx.party), table_lock=ctx.table_lock)
    ctx.trio.routes(ctx.app)
    ctx._playing = {'story': None}
    ctx._progress_lock = threading.Lock()


    def cowrite_voice(lines: list[dict], folder: Path):
        """Her lines at the writing desk: a paragraph read aloud keeps its recording with the work."""
        folder = folder / ctx.engine.audio_profile
        for line in lines:
            ctx._voice_lines[line['key']] = (line['said'], line['emotion'], folder)
            ctx.engine.request(folder / f"{line['key']}{VOICE_EXT}", line['said'], line['emotion'], NOW)
    ctx.cowrite = Cowrite(cfg, cfg.get('works') or Works(Path(cfg.get('project_root', ROOT)) / 'works'),
                          ctx.chat.providers, ctx.chat.claude, voice=cowrite_voice,
                          library=ctx.library, publish=publish_story,
                          small_talk=lambda: ctx.chat.modes.get('talk'),
                          visit=lambda: ctx.together.visit, cast=lookup)
    cowrite_routes.register(ctx.cowrite, ctx.app)


    def _remove_tree(path: Path):
        # Windows can hold a just-served file for a moment; try again briefly before giving up.
        for attempt in range(5):
            try:
                shutil.rmtree(path)
                return
            except FileNotFoundError:
                return
            except OSError:
                if attempt == 4:
                    raise HTTPException(500, f'刪不掉 {path.name}，請稍後再試。') from None
                time.sleep(0.2)


    def _story(story_id: str):
        try:
            return ctx.library.get(story_id)
        except KeyError:
            raise HTTPException(404, f'no story {story_id}')


    def _queue_from(story, start: int, near: int, rest: int = LATER):
        """Next `near` lines as SOON, the rest of the story as `rest`."""
        for seg in story.segments[start:]:
            priority = SOON if seg.index < start + near else rest
            ctx.engine.request(audio_path(story, seg), seg.ja, seg.emotion, priority)


    def _resume_recording():
        """Queue missing Irodori audio for the whole ctx.library, prioritising the last story listened to."""
        started = []
        for item in ctx.library.list():
            progress = item.get('progress') or {}
            if item.get('error') or item['audio_ready'] >= item['segments']:
                continue
            started.append((progress.get('updated', ''), item['id'], progress))
        started.sort(reverse=True)
        for n, (_, story_id, progress) in enumerate(started):
            s = ctx.library.get(story_id)
            tidy_audio(s)  # lines renumbered while the server was off keep their recordings
            if n == 0 and progress and not progress.get('finished'):
                _queue_from(s, max(0, int(progress.get('index', 0))), 0)
                _queue_from(s, 0, 0, BACKGROUND)  # anything skipped before the listening position
                ctx._playing['story'] = s.id
            else:
                _queue_from(s, 0, 0, BACKGROUND)
            logging.getLogger('api').info('queued Irodori recording of %s', s.id)


    if cfg.get('pregen_on_start', False):
        _resume_recording()


    @ctx.app.get('/api/status')
    def status():
        return {'tts': ctx.engine.status(), 'playing': ctx._playing['story'], 'signed_out': signed_out()}


    @ctx.app.get('/api/stories')
    def stories():
        told = ctx.reading.read()['told']
        books = ctx.library.list()
        for book in books:
            book['told_times'] = (told.get(book['id']) or {}).get('times', 0)
            book['review'] = read_review(ctx.library.root / book['id'])
        return ctx.serials.apply(books)


    @ctx.app.get('/api/stories/{story_id}')
    def story(story_id: str):
        s = _story(story_id)
        data = s.to_json()
        data['progress'] = read_progress(s.path)
        ready = {p.name for p in audio_folder(s).glob('*' + VOICE_EXT)}
        for item, seg in zip(data['items'], s.segments):
            item['ready'] = audio_path(s, seg).name in ready
        return ctx.serials.apply([data])[0]


    @ctx.app.get('/api/stories/{story_id}/audio/{index}')
    async def audio(story_id: str, index: int):
        s = _story(story_id)
        if not 0 <= index < len(s.segments):
            raise HTTPException(404, 'no such line')
        if ctx._playing['story'] != story_id:
            # Other stories keep recording, just behind this one.
            ctx.engine.focus(audio_folder(s))
            ctx._playing['story'] = story_id
        seg = s.segments[index]
        path = audio_path(s, seg)
        job = ctx.engine.request(path, seg.ja, seg.emotion, NOW)
        _queue_from(s, index + 1, cfg['prefetch'])
        if job is not None:
            await asyncio.to_thread(job.done.wait, 300)
            if job.error:
                raise HTTPException(503, job.error)
        if not path.exists():
            raise HTTPException(504, 'synthesis timed out')
        # This route is stable across voice/model changes; revalidate its cached response.
        return FileResponse(path, media_type=VOICE_MEDIA_TYPE, headers={'Cache-Control': 'no-cache'})


    @ctx.app.get('/api/stories/{story_id}/figures/{name}')
    def figure(story_id: str, name: str):
        """A picture of the original that the book shows while it is told."""
        path = figure_file(_story(story_id).path, name)
        if not path:
            raise HTTPException(404, 'no such picture')
        return FileResponse(path, media_type=FIGURE_MEDIA_TYPES[path.suffix],
                            headers={'Cache-Control': 'no-cache', 'X-Content-Type-Options': 'nosniff'})


    @ctx.app.post('/api/stories/{story_id}/prefetch')
    def prefetch(story_id: str, start: int = 0):
        s = _story(story_id)
        _queue_from(s, start, cfg['prefetch'])
        return ctx.engine.status()


    @ctx.app.post('/api/stories/{story_id}/pregen')
    def pregen(story_id: str):
        _record_all(_story(story_id))
        return ctx.engine.status()


    @ctx.app.post('/api/stories/{story_id}/progress')
    def progress(story_id: str, body: dict = Body(...)):
        s = _story(story_id)
        with ctx._progress_lock:
            old = read_progress(s.path) or {}
            # Requests can land out of order when the listener skips quickly; the newest wins.
            if body.get('seq', 0) < old.get('seq', 0):
                return old
            data = {**old, **body, 'updated': time.strftime('%Y-%m-%dT%H:%M:%S')}
            write_progress(s.path, data)
            ctx.reading.record_told(s, body.get('index'), body.get('finished') is True, old.get('finished') is True)
            if (cfg.get('discuss_prewarm', True) and body.get('finished') is True
                    and not old.get('finished') and s.meta.get('kind') != 'relay'):
                ctx.discuss.prewarm(story_id)
        return data


    @ctx.app.post('/api/stories/{story_id}/finished')
    def mark_finished(story_id: str):
        """Put a book that was told to the end before back to finished, after a test or a skim
        left its progress halfway. It is not a new finish: the told count stays as it is."""
        s = _story(story_id)
        if not s.segments:
            raise HTTPException(409, '這本書還沒有內容。')
        if (ctx.reading.told(story_id) or {}).get('times', 0) < 1:
            raise HTTPException(409, '這本書還沒聽完過一次。')
        with ctx._progress_lock:
            old = read_progress(s.path) or {}
            total = len(s.segments)
            # Newer than any report already sent, so a late one from the player does not undo it.
            seq = max(int(time.time() * 1_000_000), old.get('seq', 0) + 1)
            data = {**old, 'index': total - 1, 'total': total, 'finished': True, 'seq': seq,
                    'updated': time.strftime('%Y-%m-%dT%H:%M:%S')}
            write_progress(s.path, data)
        return data


    @ctx.app.put('/api/stories/{story_id}/review')
    def review(story_id: str, body: dict = Body(...)):
        """The listener's stars (in halves) and a few words on a book; she reads them in her prompts."""
        s = _story(story_id)
        try:
            return {'review': write_review(s.path, body.get('stars', 0), body.get('text', ''))}
        except ValueError as e:
            raise HTTPException(400, str(e)) from None


    @ctx.app.post('/api/stories/{story_id}/reread')
    def reread(story_id: str):
        """The opening before telling a book again from the top; no lines for a first telling."""
        s = _story(story_id)
        told = ctx.reading.told(story_id)
        if not ctx.reread.wanted(s, told):
            return {'lines': []}
        lines = ctx.reread.lines(told)
        register_voice(lines, queue=True, keep=True)
        return {'lines': lines}


    @ctx.app.post('/api/stories/{story_id}/interject')
    def interject(story_id: str, body: dict = Body(...)):
        """The listener paused the story to say something. The host answers in a few lines; with
        a guest listening, whoever the remark is for answers first, and `more` names the turns
        still being written (see the route below)."""
        s = _story(story_id)
        text, index = body.get('text'), body.get('index')
        if not isinstance(text, str) or not text.strip() or len(text.strip()) > MAX_INTERJECTION:
            raise HTTPException(400, f'插話需為 1 到 {MAX_INTERJECTION} 字')
        if type(index) is not int or not 0 <= index < len(s.segments):
            raise HTTPException(400, '沒有這一句')
        room = ctx.together.cut_room(s, index)
        try:
            lines, live, more = ctx.interject.answer(s, index, text.strip(), str(body.get('id') or ''),
                                                     told=ctx.reading.told(story_id), room=room)
        except Cancelled:
            raise HTTPException(409, '插話取消了。') from None
        except Busy:
            raise HTTPException(409, '上一句插話還在回應。') from None
        interject_voice(lines)
        if room:
            ctx.together.cut_in(s, index)
        return {'lines': lines, 'live': live, 'more': more}


    @ctx.app.post('/api/stories/{story_id}/interject/more')
    def interject_more(story_id: str, body: dict = Body(...)):
        """With a guest in the room: the next turn after the first answer, once it is taken or let
        pass. `more` is the id to ask with again, or '' when nobody has anything to add."""
        ident = str(body.get('id') or '')
        lines, more = ctx.interject.more(ident)
        return {'lines': lines, 'more': ident if more else ''}


    @ctx.app.delete('/api/stories/{story_id}/interject')
    def cancel_interject(story_id: str, body: dict | None = Body(None)):
        ctx.interject.cancel(str((body or {}).get('id') or ''))
        return {'ok': True}


    @ctx.app.delete('/api/stories/{story_id}')
    def delete_story(story_id: str):
        """Take a book off the shelf for good: its folder, and its recorded audio in every voice."""
        if story_id not in ctx.library.ids():
            raise HTTPException(404, f'no story {story_id}')
        folder = ctx.library.root / story_id
        if ctx.chat.mode('story').busy:
            raise HTTPException(409, '正在寫稿，等寫完再刪除。')
        ctx.together.delete_book(story_id)
        ctx.discuss.delete_book(story_id)
        try:
            # She remembers it was taken off: a few words and how far the listener got.
            ctx.reading.record_removed(ctx.library.get(story_id), review_line(folder))
        except Exception:
            logging.getLogger('api').exception('could not remember removed book %s', story_id)
        _remove_tree(folder)
        ctx.reading.forget_told(story_id)
        for other in (character_ids or [cfg['character_id']]):
            lookup(other).reading.forget_heard(cfg['character_id'], story_id)
        ctx.library._cache.pop(story_id, None)
        audio = Path(cfg['output_dir']) / 'stories' / story_id
        ctx.engine.drop(audio)
        _remove_tree(audio)
        if ctx._playing['story'] == story_id:
            ctx._playing['story'] = None
        return {'ok': True}


    @ctx.app.get('/api/booklist')
    def shared_booklist():
        """共用書單: the なろう／カクヨム works on every character's shelf and 想聽的書 list."""
        ids = character_ids or [cfg['character_id']]
        rows = booklist([{'id': i, 'name': lookup(i).cfg['character_name'], 'stories': lookup(i).cfg['stories_dir']}
                         for i in ids])
        for row in rows:
            row['request'] = book_request(row)
        return {'me': cfg['character_id'], 'items': rows}


    @ctx.app.post('/api/booklist/held')
    def shared_held(body: dict = Body(...)):
        """Which of the candidate cards' works somebody has told or put aside; the cards say so."""
        urls = body.get('urls') if isinstance(body.get('urls'), list) else []
        ids = character_ids or [cfg['character_id']]
        rooms = [{'id': i, 'name': lookup(i).cfg['character_name'], 'stories': lookup(i).cfg['stories_dir']} for i in ids]
        return {'me': cfg['character_id'], 'held': held(rooms, urls[:20])}


    @ctx.app.get('/api/wishlist')
    def wishlist():
        """想聽的書: candidates put aside from her recommendations, newest first."""
        return {'items': ctx.wishlist.items()}


    @ctx.app.post('/api/wishlist')
    def wishlist_add(body: dict = Body(...)):
        try:
            entry = ctx.wishlist.add(body.get('title', ''), body.get('meta', ''), body.get('hook', ''), body.get('url', ''))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        return {'item': entry, 'items': ctx.wishlist.items()}


    @ctx.app.post('/api/wishlist/remove')
    def wishlist_remove(body: dict = Body(...)):
        ctx.wishlist.remove(str(body.get('id', '')))
        return {'items': ctx.wishlist.items()}


    @ctx.app.post('/api/wishlist/listen')
    def wishlist_listen(body: dict = Body(...)):
        """What to say in the story chat to hear a put-aside book now."""
        entry = next((r for r in ctx.wishlist.items() if r['id'] == str(body.get('id', ''))), None)
        if not entry:
            raise HTTPException(404, '清單裡沒有這本')
        return {'text': wish_request(entry)}


    @ctx.app.post('/api/stories/{story_id}/request')
    def listener_request(story_id: str, body: dict = Body(...)):
        """The end-of-story choice. Claude Code reads stories/<id>/request.json on the next turn."""
        s = _story(story_id)
        data = {'action': body.get('action'), 'note': body.get('note', ''), 'at': time.strftime('%Y-%m-%dT%H:%M:%S')}
        (s.path / 'request.json').write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        return data


    @ctx.app.get('/api/chat')
    async def chat_poll(after: int = 0, wait: float = 20):
        return await asyncio.to_thread(ctx.chat.poll, after, min(wait, 25))


    def _mode(body: dict | None) -> str:
        mode = str((body or {}).get('mode') or 'story')
        if mode not in MODES:
            raise HTTPException(400, f'no ctx.chat mode {mode}')
        return mode


    @ctx.app.post('/api/chat')
    def chat_send(body: dict = Body(...)):
        mode = _mode(body)
        if mode in chat_images.IMAGE_MODES and body.get('image'):
            return ctx.chat.mode(mode).send(str(body.get('text', '')), body.get('length'), image=body['image'])
        if mode == 'story' and body.get('fresh') is True:
            return ctx.chat.mode(mode).send(str(body.get('text', '')), body.get('length'), fresh=True)
        return ctx.chat.mode(mode).send(str(body.get('text', '')), body.get('length'))

    def _image_mode(mode: str):
        if mode not in chat_images.IMAGE_MODES:
            raise HTTPException(400, f'no pictures in ctx.chat mode {mode}')
        return ctx.chat.mode(mode)

    @ctx.app.post('/api/chat/image')
    async def chat_image_upload(request: Request, mode: str = 'talk'):
        """A picture for the next message: the body is the file itself."""
        chat = _image_mode(mode)
        too_large = {'ok': False, 'reason': 'too-large', 'message': chat_images.ERRORS['too-large']}
        if int(request.headers.get('content-length') or 0) > chat_images.MAX_UPLOAD:
            return too_large
        data = bytearray()
        async for chunk in request.stream():
            data += chunk
            if len(data) > chat_images.MAX_UPLOAD:
                return too_large
        return await asyncio.to_thread(chat.save_image, bytes(data))

    @ctx.app.get('/api/chat/image')
    def chat_image(mode: str, id: str):
        path = _image_mode(mode).image_path(id)
        if not path:
            raise HTTPException(404, 'no such picture')
        return FileResponse(path, media_type=chat_images.MEDIA_TYPES[path.suffix],
                            headers={'Cache-Control': 'private, max-age=86400'})

    def _discuss_book(story_id: str, eligible=False):
        try:
            return ctx.discuss.validate(story_id, eligible=eligible)
        except KeyError:
            raise HTTPException(404, DISCUSS_ERRORS['missing']) from None
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None

    @ctx.app.get('/api/discuss')
    def discuss_list():
        return ctx.discuss.listing()

    @ctx.app.post('/api/discuss/open')
    def discuss_open(body: dict = Body(...)):
        ident = body.get('story_id')
        _discuss_book(ident, eligible=True)
        if type(body.get('fresh', False)) is not bool:
            raise HTTPException(400, DISCUSS_ERRORS['fresh'])
        return ctx.discuss.open(ident, fresh=body.get('fresh', False))

    @ctx.app.post('/api/discuss/finish')
    def discuss_finish():
        return ctx.discuss.finish()

    @ctx.app.post('/api/discuss/focus')
    def discuss_focus(body: dict = Body(...)):
        ident = body.get('story_id')
        _discuss_book(ident, eligible=True)
        try:
            return ctx.discuss.set_focus(ident, body.get('episode'), body.get('scope'))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None

    @ctx.app.get('/api/stories/{story_id}/discuss/notes')
    def discuss_notes(story_id: str):
        _discuss_book(story_id)
        return {'text': ctx.discuss.book(story_id).memory.read()}

    def _save_notes(story_id, text):
        _discuss_book(story_id)
        book = ctx.discuss.book(story_id)
        try:
            book.save_memory(text)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        return {'ok': True}

    @ctx.app.put('/api/stories/{story_id}/discuss/notes')
    def save_discuss_notes(story_id: str, body: dict = Body(...)):
        return _save_notes(story_id, body.get('text'))

    @ctx.app.delete('/api/stories/{story_id}/discuss/notes')
    def clear_discuss_notes(story_id: str):
        return _save_notes(story_id, '')

    @ctx.app.put('/api/chat/provider')
    def chat_provider(body: dict = Body(...)):
        mode = _mode(body)
        with ctx.chat.providers.lock, ctx.chat.cond:
            if ctx.chat.mode(mode).busy:
                raise HTTPException(409, '請先等待這段對話完成或停止。')
            try:
                ctx.chat.providers.select(cfg['character_id'], mode, body.get('provider', ''))
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from None
            ctx.chat.push(mode, {'type': 'routing'})
            return ctx.chat.state()['routing']


    @ctx.app.post('/api/chat/stop')
    def chat_stop(body: dict | None = Body(None)):
        ctx.chat.mode(_mode(body)).stop()
        return {'ok': True}


    @ctx.app.post('/api/chat/reset')
    def chat_reset(body: dict | None = Body(None)):
        return ctx.chat.mode(_mode(body)).reset()


    @ctx.app.post('/api/chat/unfold')
    def chat_unfold(body: dict | None = Body(None)):
        """接回去: 點故事 goes back to the conversation it put away when the request changed books."""
        return ctx.chat.mode('story').unfold((body or {}).get('length'))


    @ctx.app.get('/api/trpg')
    def trpg_options():
        return ctx.chat.mode('trpg').options()

    @ctx.app.post('/api/trpg/start')
    def trpg_start(body: dict = Body(...)):
        """Open a game: her own scenario on a theme, or one read from a pixiv novel."""
        try:
            return ctx.chat.mode('trpg').start(body)
        except pixiv.PixivError as exc:
            raise HTTPException(502, str(exc)) from None

    def _kept(change):
        try:
            return change()
        except KeyError:
            raise HTTPException(404, '找不到這份保存的劇本。') from None
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None

    @ctx.app.put('/api/trpg/scenarios/{ident}/review')
    def trpg_review(ident: str, body: dict = Body(...)):
        """The player's stars and a few words on a kept scenario; she reads them when choosing the next."""
        game = ctx.chat.mode('trpg')
        return {'review': _kept(lambda: game.review(ident, body.get('stars', 0), body.get('text', '')))}

    @ctx.app.delete('/api/trpg/scenarios/{ident}')
    def trpg_forget(ident: str):
        game = ctx.chat.mode('trpg')
        _kept(lambda: game.forget(ident))
        return {'ok': True}

    @ctx.app.post('/api/trpg/recommend')
    def trpg_recommend(body: dict = Body(...)):
        """She looks through pixiv and offers a few scenarios to choose from."""
        return ctx.chat.mode('trpg').recommend(body)

    @ctx.app.post('/api/trpg/roll')
    def trpg_roll():
        """The dice she asked for; the server rolls and tells her the result."""
        return ctx.chat.mode('trpg').roll()

    @ctx.app.get('/api/trpg/pixiv')
    def trpg_pixiv(q: str = '', p: int = 1, seats: int = 1):
        """Scenarios on pixiv by tag; a novel link or id returns that one work's card."""
        try:
            ident = pixiv.novel_id(q) if re.search(r'pixiv\.net|^\s*\d+\s*$', q) else None
            if seats not in (1, 2):
                raise HTTPException(400, '探索者人數無效。')
            if ident:
                table = ctx.chat.mode('trpg')
                # Importing for a card also caches the complete work; starting won't fetch it again.
                try:
                    record = table.acquire('pixiv', ident, seats)
                except HTTPException as exc:
                    if exc.status_code != 409:
                        raise
                    record = table._record(f'pixiv-{ident}')
                work = {'id': ident, 'title': record['title'], 'author': record['credit']['author'],
                        'chars': len(record['text']), 'bookmarks': None, 'tags': record.get('tags', []),
                        'summary': record.get('summary', '')[:400], 'date': '', 'too_long': False,
                        'url': record['credit']['url']}
                return {'word': q, 'page': 1, 'total': 1,
                        'items': [public_entry(work, seats, record['players'], checked=True)]}
            page = pixiv.search(q, p)
            page['items'] = [public_entry(w, seats) for w in page['items']]
            return page
        except pixiv.PixivError as exc:
            raise HTTPException(502, str(exc)) from None


    @ctx.app.get('/api/voice/{key}')
    async def voice(key: str):
        """One of the character's spoken ctx.chat lines (voiced chat)."""
        if not VOICE_KEY.fullmatch(key):
            raise HTTPException(404)
        line = ctx._voice_lines.get(key)
        path = (line[2] if line else ctx.VOICE_DIR) / f'{key}{VOICE_EXT}'
        if not path.exists():
            if line is None:
                raise HTTPException(404, 'unknown line')
            job = ctx.engine.request(path, line[0], line[1], NOW)
            if job is not None:
                await asyncio.to_thread(job.done.wait, 300)
                if job.error:
                    raise HTTPException(503, job.error)
            if not path.exists():
                raise HTTPException(504, 'synthesis timed out')
        return FileResponse(path, media_type=VOICE_MEDIA_TYPE, headers={'Cache-Control': 'no-cache'})


    @ctx.app.get('/api/music')
    def music():
        # Re-scanned on every call, so tracks (and zips) dropped into music/ show up without a restart.
        return list_tracks(Path(cfg['music_dir']))

    @ctx.app.get('/api/persona')
    def get_persona():
        return {'name': cfg['character_name'], 'text': Path(cfg['persona_path']).read_text(encoding='utf-8')}

    @ctx.app.get('/api/talk-memory')
    def get_talk_memory():
        return {'name': cfg['character_name'], 'text': ctx.chat.mode('talk').memory.read()}

    @ctx.app.put('/api/talk-memory')
    def save_talk_memory(body: dict = Body(...)):
        try:
            ctx.chat.mode('talk').save_memory(body.get('text'))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        return {'ok': True}

    @ctx.app.delete('/api/talk-memory')
    def clear_talk_memory():
        ctx.chat.mode('talk').save_memory('')
        return {'ok': True}

    @ctx.app.get('/api/picking')
    def get_picking():
        return {'name': cfg['character_name'], 'text': Picking(cfg['stories_dir']).read()}

    @ctx.app.put('/api/picking')
    def save_picking(body: dict = Body(...)):
        try:
            Picking(cfg['stories_dir']).save(body.get('text'))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        return {'ok': True}

    @ctx.app.delete('/api/picking')
    def clear_picking():
        Picking(cfg['stories_dir']).save('')
        return {'ok': True}

    @ctx.app.get('/api/telling')
    def get_telling():
        return {'name': cfg['character_name'], 'text': ctx.chat.mode('story').memory.read()}

    @ctx.app.put('/api/telling')
    def save_telling(body: dict = Body(...)):
        # Through the conversation, like the talk memory: what is on screen is not read again.
        try:
            ctx.chat.mode('story').save_memory(body.get('text'))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        return {'ok': True}

    @ctx.app.delete('/api/telling')
    def clear_telling():
        ctx.chat.mode('story').save_memory('')
        return {'ok': True}

    @ctx.app.get('/api/reading')
    def get_reading():
        return ctx.reading.summary(lambda ident: lookup(ident).cfg['character_name'] if ident in (character_ids or []) else ident)

    def seed_listening():
        """Count what was heard before the listening log existed, once (stats.ListenLog.seed)."""
        def heard_before():
            for story_id, entry in ctx.reading.read()['told'].items():
                try:
                    yield ctx.library.get(story_id), entry.get('furthest')
                except Exception:  # taken off the shelf, or half-written
                    continue
        ctx.listening.seed(heard_before())

    def seed_listening_soon():
        # Reading the length of every recording heard so far takes a while on a full shelf; the
        # server does it once after starting, so the first look at the numbers does not wait for it.
        threading.Thread(target=seed_listening, name=f'listening-{cfg["character_id"]}', daemon=True).start()

    ctx.seed_listening_soon = seed_listening_soon

    @ctx.app.post('/api/audio/underrun')
    def audio_underrun(body: dict = Body(...)):
        """The player's sound output ran dry for a moment (heard as a pop): written to the log so a
        report of pops can be matched against what the browser measured."""
        def number(key):
            value = body.get(key)
            return round(float(value), 2) if type(value) in (int, float) else None
        logging.getLogger('audio').info(
            'output underrun: %s time(s), %s ms; %s s after a voice line started; window %s, %s; latency %s ms',
            number('events'), number('ms'), number('since_voice'),
            'focused' if body.get('focused') is True else 'not focused',
            'visible' if body.get('visible') is True else 'hidden', number('latency_ms'))
        return {'ok': True}

    @ctx.app.post('/api/stats/heard')
    def stats_heard(body: dict = Body(...)):
        """The player heard a recording to its end: a line of a book ({story_id, index}) or one of
        her spoken chat lines ({mode, key}). Its length is read from the recording itself."""
        if body.get('story_id') is not None:
            s, index = _story(str(body['story_id'])), body.get('index')
            if type(index) is not int or not 0 <= index < len(s.segments):
                raise HTTPException(400, '沒有這一句')
            seconds = voice_seconds(audio_path(s, s.segments[index]))
            return {'counted': ctx.listening.heard_line(s.id, s.meta.get('title', s.id), index, seconds)}
        mode, key = body.get('mode'), str(body.get('key') or '')
        if mode not in MODES or not VOICE_KEY.fullmatch(key):
            raise HTTPException(400, '沒有這一句')
        line = ctx._voice_lines.get(key)
        seconds = voice_seconds((line[2] if line else ctx.VOICE_DIR) / f'{key}{VOICE_EXT}')
        return {'counted': ctx.listening.heard_voice(mode, key, seconds)}

    @ctx.app.get('/api/stats')
    def get_stats():
        """What the listener did in this room, in numbers (stats.py)."""
        told = ctx.reading.read()['told']
        seed_listening()
        books = ctx.serials.apply(ctx.library.list())
        removed = ctx.reading.removed(shelf_keys(ctx.library.root))
        return compute_stats(cfg['character_name'], ctx.library.root, books, told, removed, ctx.listening.read())

    @ctx.app.delete('/api/stats')
    def clear_stats():
        """Empty this room's numbers: the listening time, the days and the chat topics, and where
        he stands with each book (its place on the shelf and the reading log), which the rest of
        the window is worked out from. Stars and what was said about a book stay."""
        with ctx._progress_lock:
            for path in ctx.library.root.glob('*/progress.json'):
                path.unlink(missing_ok=True)
            ctx.reading.clear()
        ctx.listening.clear()
        return {'ok': True}

    @ctx.app.delete('/api/reading')
    def clear_reading():
        ctx.reading.clear()
        # The books she ran into on another shelf go with it: she may offer them as new again.
        Collided(Path(cfg['stories_dir'])).clear()
        return {'ok': True}

    @ctx.app.put('/api/persona')
    def save_persona(body: dict = Body(...)):
        text = body.get('text')
        if not isinstance(text, str) or not text.strip() or len(text) > 100_000:
            raise HTTPException(400, '角色書需為 1 到 100000 字的文字')
        atomic_write(Path(cfg['persona_path']), text)
        return {'ok': True}


    @ctx.app.exception_handler(Exception)
    async def unexpected(_req, exc):
        logging.getLogger('api').exception('unhandled')
        return JSONResponse({'detail': str(exc)}, status_code=500)


    ctx.RIG_DIR = Path(cfg['rig_dir']).resolve()


    @ctx.app.get('/api/rig')
    def rig_version():
        """Changes whenever the character's rig is rebuilt. The player loads the rig from
        /rig/v/<version>/, so a browser can never pair a cached old texture with a new atlas.
        `still` is true unless character.json sets "stage": "rig": the player then shows /still.
        `height` is how tall she stands next to the others (character.json "height", 1 by default),
        `drop` how many PSD pixels lower she stands at the same size (character.json "drop").
        These three are read from character.json on every call, so an edit shows on the next page
        refresh; a file caught half-saved falls back to what the server started with."""
        files = sorted(p for p in ctx.RIG_DIR.iterdir() if p.is_file())
        stats = [(p.name, p.stat().st_size, p.stat().st_mtime_ns) for p in files]
        try:
            live = json.loads((Path(cfg['persona_path']).parent / 'character.json').read_text(encoding='utf-8'))
            live = {'stage': live.get('stage', 'still'), 'height': live.get('height', 1), 'drop': live.get('drop', 0)}
        except (OSError, ValueError, AttributeError):
            live = cfg
        return {'version': hashlib.sha1(repr(stats).encode()).hexdigest()[:10], 'format': 'json', 'name': 'character',
                'still': live.get('stage', 'still') != 'rig', 'height': live.get('height', 1),
                'drop': live.get('drop', 0)}


    @ctx.app.get('/rig/v/{version}/{name}')
    def rig_file(version: str, name: str):
        path = (ctx.RIG_DIR / name).resolve()
        if path.parent != ctx.RIG_DIR or not path.is_file():
            raise HTTPException(404)
        return FileResponse(path, headers={'Cache-Control': 'no-cache'})


    @ctx.app.get('/still')
    def still():
        """The flattened PSD (spine_rig/setup_reference.png, 2x the rig), shown while the stage is
        set to a still portrait. Rebuilding the character's art rewrites it, so the browser revalidates."""
        path = ctx.RIG_DIR.parent / 'setup_reference.png'
        if not path.is_file():
            raise HTTPException(404)
        return FileResponse(path, headers={'Cache-Control': 'no-cache'})


    ctx.app.mount('/rig', StaticFiles(directory=cfg['rig_dir']), name='rig')
    ctx.app.mount('/bg', StaticFiles(directory=cfg['background_dir']), name='bg')
    @ctx.app.get('/portrait')
    def portrait():
        path = Path(cfg['persona_path']).parent / 'generated/portrait.png'
        if not path.is_file():
            raise HTTPException(404)
        return FileResponse(path)

    @ctx.app.get('/work/{name}')
    def work(name: str):
        """A looping chibi animation of her at work (generated/work/<name>.webp, built by
        tools/work_art.py): search, write, read or record, as chat.WORK_ART picks for a status
        line. Missing art is a 404: the player then shows the status line alone."""
        folder = (Path(cfg['persona_path']).parent / 'generated/work').resolve()
        path = (folder / f'{name}.webp').resolve()
        if path.parent != folder or not path.is_file():
            raise HTTPException(404)
        return FileResponse(path, headers={'Cache-Control': 'no-cache'})

    ctx.app.mount('/music', StaticFiles(directory=cfg['music_dir']), name='music')
    dist = APP / 'web' / 'dist'
    if dist.is_dir():
        ctx.app.mount('/', StaticFiles(directory=dist, html=True), name='web')


    ctx.app.state.runtime = ctx
    ctx._resume_recording = _resume_recording
    ctx.NOW = NOW
    ctx.BACKGROUND = BACKGROUND
    return ctx.app
