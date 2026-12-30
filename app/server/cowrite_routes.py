"""一起寫故事: the routes of the desk. They check what the page sent and hand it to the Cowrite of this character."""
from __future__ import annotations

from fastapi import Body, HTTPException, Request

from cowrite_store import AI_TAGS, CATCH_MOST, GENRES, RATINGS, TAG_MOST, TAGS_MOST, WorkError
import kakuyomu_tags
from provider_runner import Cancelled
from storage import atomic_json
from cowrite_text import (BEAT_NAMES, Busy, LEADS, MAX_TEXT, MEASURED, NOTES_EVERY, NOTES_LIMIT, REVISE_BUDGET, SHEET,
                          ZH_PER_JA, glossary_rows, log)


def register(desk, app):
    """Every route of the desk, on the app of the character whose desk it is."""
    works = desk.works

    def guard(call):
        try:
            return call()
        except WorkError as exc:
            raise HTTPException(400, str(exc)) from None
        except KeyError:
            raise HTTPException(404, '找不到這份稿子、場景或段落。') from None
        except Busy:
            raise HTTPException(409, f'{desk.cfg["character_name"]}還在忙上一件事。') from None
        except Cancelled:
            raise HTTPException(409, '停下來了。') from None
        except ValueError as exc:
            raise HTTPException(502, str(exc)) from None

    def strings(value, most: int) -> list[str]:
        if not isinstance(value, list) or len(value) > most or not all(isinstance(v, str) for v in value):
            raise HTTPException(400, '格式不對。')
        return value

    def opened(work_id: str, scene_id: str) -> dict:
        scene = works.scene(work_id, scene_id)
        return {'scene': scene, 'talk': desk.talk(work_id).get(scene_id, [])}

    @app.get('/api/cowrite/works')
    def list_works():
        state = desk.state()
        return {'works': works.list(), 'last': state.get('work', ''), 'scenes': state.get('scenes', {}),
                'limits': {'revise': REVISE_BUDGET, 'zh_per_ja': ZH_PER_JA, 'measured': MEASURED}}

    @app.post('/api/cowrite/works')
    def create_work(body: dict = Body(...)):
        work = guard(lambda: works.create(str(body.get('title') or ''), body.get('target') or ['ja', 'zh'],
                                          body.get('length') or '', str(body.get('kind') or '')))
        desk.remember_place(work['id'])
        return work

    @app.get('/api/cowrite/works/{work_id}')
    def get_work(work_id: str):
        work = guard(lambda: works.get(work_id))
        desk.remember_place(work_id)
        return {**work, 'job': desk.job(work_id), 'names': bool(glossary_rows(works.glossary(work_id))),
                'open': len(works.entries(work_id, 'open.md'))}

    @app.put('/api/cowrite/works/{work_id}')
    def update_work(work_id: str, body: dict = Body(...)):
        return guard(lambda: works.update(work_id, title=body.get('title'), target=body.get('target'),
                                          length=body.get('length'), players=body.get('players'),
                                          data_file=body.get('data_file')))

    @app.delete('/api/cowrite/works/{work_id}')
    def delete_work(work_id: str):
        guard(lambda: desk.delete_work(work_id))
        return {'works': works.list()}

    @app.post('/api/cowrite/works/{work_id}/sources')
    async def add_source(work_id: str, request: Request, name: str = ''):
        data = await request.body()
        return guard(lambda: works.add_source(work_id, name, data))

    @app.post('/api/cowrite/works/{work_id}/sources/import')
    def import_source(work_id: str, body: dict = Body(...)):
        name = str(body.get('name') or '')
        if body.get('kind') == 'reference':
            guard(lambda: works.mark_reference(work_id, name))
            return {'scenes': []}
        headings = body.get('headings') if isinstance(body.get('headings'), list) else []
        volume = body.get('volume') if isinstance(body.get('volume'), str) and body.get('volume') else None
        return {'scenes': guard(lambda: works.import_scenes(work_id, name, headings, bool(body.get('replace')),
                                                            volume, str(body.get('volume_title') or '')))}

    @app.post('/api/cowrite/works/{work_id}/volumes')
    def start_volume(work_id: str, body: dict = Body(...)):
        """A new volume from this scene on."""
        return {'volumes': guard(lambda: works.start_volume(work_id, str(body.get('scene') or ''),
                                                            str(body.get('title') or '')))}

    @app.put('/api/cowrite/works/{work_id}/volumes/{volume_id}')
    def rename_volume(work_id: str, volume_id: str, body: dict = Body(...)):
        return {'volumes': guard(lambda: works.rename_volume(work_id, volume_id, str(body.get('title') or '')))}

    @app.delete('/api/cowrite/works/{work_id}/volumes/{volume_id}')
    def merge_volume(work_id: str, volume_id: str):
        """The volume joins the one before it; no scene is removed."""
        return {'volumes': guard(lambda: works.merge_volume(work_id, volume_id))}

    @app.get('/api/cowrite/works/{work_id}/scenes/{scene_id}')
    def get_scene(work_id: str, scene_id: str):
        result = guard(lambda: opened(work_id, scene_id))
        desk.remember_place(work_id, scene_id)
        return result

    @app.delete('/api/cowrite/works/{work_id}/scenes/{scene_id}')
    def delete_scene(work_id: str, scene_id: str):
        """The scene is gone for every character; only the one at the desk loses her talk about it here."""
        left = guard(lambda: works.delete_scene(work_id, scene_id))
        desk.forget_scene(work_id, scene_id)
        return {'scenes': left}

    @app.post('/api/cowrite/works/{work_id}/scenes')
    def new_scene(work_id: str, body: dict = Body(...)):
        """An empty scene to write in: at the end, or after the scene `after`."""
        return {'scene': guard(lambda: works.new_scene(work_id, str(body.get('title') or ''),
                                                       str(body.get('after') or '')))}

    @app.get('/api/cowrite/works/{work_id}/idea')
    def idea(work_id: str):
        result = guard(lambda: desk.idea_view(work_id))
        desk.remember_place(work_id)
        return result

    @app.get('/api/cowrite/works/{work_id}/design')
    def design(work_id: str):
        """The story's skeleton and how far the manuscript has come against it."""
        return guard(lambda: desk.design(works.get(work_id)))

    @app.post('/api/cowrite/works/{work_id}/idea/say')
    def idea_say(work_id: str, body: dict = Body(...)):
        """Talk about the work as a whole; with no text she opens it herself."""
        if body.get('task') == 'check':
            return guard(lambda: desk.check(work_id))
        text = str(body.get('text') or '').strip()
        if len(text) > MAX_TEXT:
            raise HTTPException(400, f'一次最多說 {MAX_TEXT} 字。')
        lead = body.get('lead') or 'ask'
        if lead not in LEADS:
            raise HTTPException(400, '沒有這種引導方式。')
        return guard(lambda: desk.idea(work_id, text, lead))

    @app.post('/api/cowrite/works/{work_id}/idea/both')
    def idea_both(work_id: str, body: dict = Body(...)):
        """One question about the work, put to the host and to the guest in the room."""
        text = str(body.get('text') or '').strip()
        if not text or len(text) > MAX_TEXT:
            raise HTTPException(400, f'說一句要問她們的事，{MAX_TEXT} 字以內。')
        return guard(lambda: desk.debate(work_id, text))

    @app.get('/api/cowrite/works/{work_id}/plays')
    def plays(work_id: str):
        """The finished games played from the scenario."""
        return {'plays': guard(lambda: desk.plays(work_id))}

    @app.post('/api/cowrite/works/{work_id}/plays/review')
    def review_play(work_id: str, body: dict = Body(...)):
        """She looks back on one of them against the scenario; once a game."""
        return guard(lambda: desk.review_play(work_id, str(body.get('key') or '')))

    @app.put('/api/cowrite/works/{work_id}/design/row')
    def design_row(work_id: str, body: dict = Body(...)):
        """A row of the design page as he has written it himself, without a word to her."""
        file, title, text = (body.get(key) for key in ('file', 'title', 'text'))
        beat, move, rename, before, after = body.get('beat'), body.get('move') or 0, body.get('rename'), body.get('before'), body.get('after')
        if (not all(isinstance(value, str) for value in (file, title, text)) or move not in (-1, 0, 1)
                or not all(isinstance(value, (str, type(None))) for value in (beat, rename, before, after))):
            raise HTTPException(400, '格式不對。')
        return guard(lambda: desk.write_row(work_id, file, title, text, beat, move, rename, before, after))

    @app.put('/api/cowrite/works/{work_id}/scenes')
    def reorder(work_id: str, body: dict = Body(...)):
        return {'scenes': guard(lambda: works.reorder_scenes(work_id, strings(body.get('order'), 2000)))}

    @app.post('/api/cowrite/works/{work_id}/scenes/{scene_id}/move')
    def move_scene(work_id: str, scene_id: str, body: dict = Body(...)):
        """One place up or down; at the edge of a volume the scene joins the neighbouring volume."""
        if body.get('to') not in ('up', 'down'):
            raise HTTPException(400, '沒有這個動作。')
        return {'scenes': guard(lambda: works.move_scene(work_id, scene_id, body['to'] == 'up'))}

    @app.post('/api/cowrite/works/{work_id}/scenes/{scene_id}/edit')
    def edit(work_id: str, scene_id: str, body: dict = Body(...)):
        """Every change to a scene's text. `by` is the character when a revision of hers is adopted."""
        op = body.get('op')
        by = desk.who if body.get('hers') else 'user'
        if body.get('by') and body.get('by') != desk.who:
            # A version of the guest's (兩人各寫一版) goes into the record under her own name.
            try:
                by = desk.cast(str(body['by'])).cfg['character_id']
            except Exception:
                raise HTTPException(400, '沒有這位人物。')
        pid = str(body.get('id') or '')
        if op == 'replace':
            call = lambda: works.replace_span(work_id, scene_id, strings(body.get('ids'), 200),
                                              strings(body.get('texts'), 200), by)
        elif op == 'append':
            call = lambda: works.append(work_id, scene_id, strings(body.get('texts'), 400), by)
        elif op == 'insert':
            call = lambda: works.insert_after(work_id, scene_id, pid or None, str(body.get('text') or ''), by)
        elif op == 'remove':
            # `ids`: several that stand together, taken out at once.
            call = (lambda: works.remove_span(work_id, scene_id, strings(body.get('ids'), 400))) if body.get('ids') \
                else (lambda: works.remove(work_id, scene_id, pid))
        elif op == 'restore':
            call = lambda: works.restore_removed(work_id, scene_id, pid)
        elif op == 'version':
            call = lambda: works.restore_version(work_id, scene_id, pid, int(body.get('index', -1)), by)
        elif op == 'rename':
            call = lambda: works.rename_scene(work_id, scene_id, str(body.get('title') or ''))
        elif op == 'plan':
            beat, hook = body.get('beat'), body.get('hook')
            if beat and beat not in BEAT_NAMES:
                raise HTTPException(400, '沒有這一拍。')
            call = lambda: works.plan_scene(work_id, scene_id, beat, hook)
        elif op == 'split':
            call = lambda: {'new': works.split_scene(work_id, scene_id, pid, str(body.get('title') or '')),
                            **works.scene(work_id, scene_id)}
        else:
            raise HTTPException(400, '沒有這個動作。')
        return {'scene': guard(call)}

    @app.post('/api/cowrite/works/{work_id}/scenes/{scene_id}/say')
    def say(work_id: str, scene_id: str, body: dict = Body(...)):
        if body.get('task') == 'sync':
            return guard(lambda: desk.compare(work_id, scene_id))
        if body.get('both'):
            # The same draft or revision from the host and from the guest in the room.
            if body.get('task') not in ('draft', 'revise'):
                raise HTTPException(400, '兩人各寫一版只有起草和改一版。')
            earlier = body.get('previous') if isinstance(body.get('previous'), dict) else {}
            return guard(lambda: desk.versions(
                work_id, scene_id, body['task'], strings(body.get('ids') or [], 200),
                str(body.get('text') or '').strip()[:MAX_TEXT],
                {str(who)[:40]: strings(texts or [], 400) for who, texts in list(earlier.items())[:2]}))
        if body.get('task') == 'draft':
            return guard(lambda: desk.draft(work_id, scene_id, str(body.get('text') or '').strip()[:MAX_TEXT],
                                            strings(body.get('previous') or [], 400)))
        task = body.get('task') if body.get('task') in ('say', 'revise') else 'say'
        text = str(body.get('text') or '').strip()
        if task == 'say' and not 1 <= len(text) <= MAX_TEXT:
            raise HTTPException(400, f'一次說 1 到 {MAX_TEXT} 字。')
        ids = strings(body.get('ids') or [], 200)
        previous = strings(body.get('previous') or [], 200)
        return guard(lambda: desk.answer(work_id, scene_id, task, ids, text if task == 'say' else '',
                                         text[:MAX_TEXT] if task == 'revise' else '', previous))

    @app.post('/api/cowrite/works/{work_id}/scenes/{scene_id}/read')
    def read(work_id: str, scene_id: str, body: dict = Body(...)):
        return guard(lambda: desk.read(work_id, scene_id, strings(body.get('ids'), 2000)))

    @app.post('/api/cowrite/works/{work_id}/scenes/{scene_id}/retranslate')
    def retranslate(work_id: str, scene_id: str, body: dict | None = Body(None)):
        """The scene's Japanese (or that of the paragraphs named) goes stale for every
        character, to be translated again by whoever reads it next."""
        ids = strings(body['ids'], 2000) if body and body.get('ids') is not None else None
        guard(lambda: works.expire_ja(work_id, scene_id, ids))
        return opened(work_id, scene_id)

    @app.put('/api/cowrite/works/{work_id}/scenes/{scene_id}/title-ja')
    def title_ja(work_id: str, scene_id: str, body: dict = Body(...)):
        """His own Japanese for the scene's title; empty hands it back to be translated."""
        guard(lambda: works.write_title_ja(work_id, scene_id, body.get('text')))
        return opened(work_id, scene_id)

    @app.delete('/api/cowrite/busy')
    def stop():
        desk.halted.set()
        for who in (desk, desk.partner):
            runner = getattr(who, 'runner', None)
            if runner:
                runner.stop()
        return {'ok': True}

    @app.post('/api/cowrite/works/{work_id}/notes/{note_id}')
    def accept(work_id: str, note_id: str):
        return guard(lambda: desk.accept_note(work_id, note_id))

    @app.get('/api/cowrite/works/{work_id}/open')
    def open_items(work_id: str):
        return {'items': guard(lambda: desk.open_items(work_id))}

    @app.post('/api/cowrite/works/{work_id}/open/say')
    def open_say(work_id: str, body: dict = Body(...)):
        text = str(body.get('text') or '').strip()
        if len(text) > MAX_TEXT:
            raise HTTPException(400, f'一次最多說 {MAX_TEXT} 字。')
        return guard(lambda: desk.settle_talk(work_id, str(body.get('title') or ''), text))

    @app.post('/api/cowrite/works/{work_id}/open/settle')
    def open_settle(work_id: str, body: dict = Body(...)):
        swaps = body.get('replaces') or []
        if not isinstance(swaps, list) or len(swaps) > 10 or not all(isinstance(s, dict) for s in swaps):
            raise HTTPException(400, '格式不對。')
        return guard(lambda: desk.settle(work_id, str(body.get('title') or ''), strings(body.get('fixes') or [], 10), swaps))

    def wording(body: dict) -> tuple[str, str]:
        old, new = body.get('from'), body.get('to', '')
        if not isinstance(old, str) or not isinstance(new, str) or not 2 <= len(old) <= 30 or len(new) > 30 \
                or old == new or '\n' in old + new:
            raise HTTPException(400, '要換的詞至少兩個字、最多三十個字，而且不能和換成的詞一樣。')
        return old, new

    def one_scene(work_id: str, body: dict) -> str:
        """The scene a find-and-replace is kept to, when he asked for only the one on the desk."""
        only = body.get('scene') or ''
        if not isinstance(only, str):
            raise HTTPException(400, '格式不對。')
        if only and all(s['id'] != only for s in guard(lambda: works.get(work_id))['scenes']):
            raise HTTPException(404, '找不到這個場景。')
        return only

    @app.post('/api/cowrite/works/{work_id}/wording/find')
    def find_wording(work_id: str, body: dict = Body(...)):
        """Every place in the manuscript and the bible that uses a wording, or in one scene."""
        old, _ = wording({**body, 'to': ''})
        only = one_scene(work_id, body)
        return {'hits': guard(lambda: desk.hits(works.get(work_id), old, only))}

    @app.post('/api/cowrite/works/{work_id}/wording')
    def replace_wording(work_id: str, body: dict = Body(...)):
        """The listener's own find-and-replace: no call to her, the old text is kept as a version."""
        old, new = wording(body)
        skip = set(strings(body.get('skip') or [], 5000))
        only = one_scene(work_id, body)
        return {'changed': guard(lambda: desk.swap(work_id, old, new, skip, 'user', only))}

    @app.get('/api/cowrite/works/{work_id}/bible')
    def bible(work_id: str):
        guard(lambda: works.get(work_id))
        from cowrite_store import BIBLE_FILES
        return {'files': {name: works.bible(work_id, name) for name in BIBLE_FILES},
                'glossary': works.glossary(work_id), 'sources': works.sources(work_id), 'job': desk.job(work_id)}

    @app.get('/api/cowrite/works/{work_id}/notes')
    def her_notes(work_id: str):
        guard(lambda: works.get(work_id))
        return {'text': desk.notes(work_id), 'limit': NOTES_LIMIT, 'every': NOTES_EVERY}

    @app.put('/api/cowrite/works/{work_id}/notes')
    def save_notes(work_id: str, body: dict = Body(...)):
        text = body.get('text')
        if not isinstance(text, str):
            raise HTTPException(400, '格式不對。')
        return {'text': guard(lambda: desk.write_notes(work_id, text))}

    @app.delete('/api/cowrite/works/{work_id}/notes')
    def clear_notes(work_id: str):
        return {'text': guard(lambda: desk.write_notes(work_id, ''))}

    @app.put('/api/cowrite/works/{work_id}/bible/{name}')
    def save_bible(work_id: str, name: str, body: dict = Body(...)):
        text = body.get('text')
        if not isinstance(text, str):
            raise HTTPException(400, '格式不對。')
        if name == 'glossary.md':
            guard(lambda: works.write_glossary(work_id, text))
        else:
            guard(lambda: works.write_bible(work_id, name, text))
        return {'ok': True}

    @app.post('/api/cowrite/works/{work_id}/bible/build')
    def build(work_id: str):
        return guard(lambda: desk.build(work_id))

    @app.delete('/api/cowrite/works/{work_id}/bible/build')
    def stop_build(work_id: str):
        desk.stop_build(work_id)
        return desk.job(work_id)

    @app.get('/api/cowrite/works/{work_id}/refs')
    def refs(work_id: str):
        """The books this work refers to with their cards, and her books that could be added."""
        def view():
            rows = desk.ref_view(work_id)
            hung = {r['id'] for r in rows}
            return {'refs': rows, 'shelf': desk.shelf(work_id), 'job': desk.job(work_id),
                    'shelved': works.shelved(work_id),
                    'compendia': [c for c in works.compendia() if c['id'] not in hung]}
        return guard(view)

    @app.post('/api/cowrite/works/{work_id}/refs')
    def add_ref(work_id: str, body: dict = Body(...)):
        if body.get('compendium'):
            return guard(lambda: works.add_compendium(work_id, str(body['compendium'])))
        if body.get('kept'):
            return guard(lambda: works.rehang_style(work_id, str(body['kept'])))
        return guard(lambda: desk.add_ref(work_id, str(body.get('story') or '')))

    @app.put('/api/cowrite/works/{work_id}/refs/{ref_id}')
    def save_ref(work_id: str, ref_id: str, body: dict = Body(...)):
        text = body.get('text')
        if not isinstance(text, str):
            raise HTTPException(400, '格式不對。')
        guard(lambda: works.write_ref(work_id, ref_id, text))
        return {'ok': True}

    @app.put('/api/cowrite/works/{work_id}/refs/{ref_id}/default')
    def default_ref(work_id: str, ref_id: str, body: dict = Body(...)):
        """Whether every work made from now on starts with this book and its cards."""
        guard(lambda: works.set_default_ref(work_id, ref_id, body.get('on') is True))
        return {'ok': True}

    @app.delete('/api/cowrite/works/{work_id}/refs/{ref_id}')
    def remove_ref(work_id: str, ref_id: str):
        job = desk.jobs.get(work_id)
        if job and job['state'] == 'running' and job.get('kind') in ('refs', 'style'):
            raise HTTPException(409, f'{desk.cfg["character_name"]}還在整理參考卡，先停下來再拿掉。')
        guard(lambda: works.remove_ref(work_id, ref_id))
        return {'ok': True}

    @app.delete('/api/cowrite/works/{work_id}/refs/{ref_id}/kept')
    def discard_ref(work_id: str, ref_id: str):
        """The cards kept of a book taken off the work are deleted for good."""
        guard(lambda: works.discard_ref(work_id, ref_id))
        return {'ok': True}

    @app.post('/api/cowrite/works/{work_id}/refs/{ref_id}/sync')
    def sync_ref(work_id: str, ref_id: str):
        """The cards a collection has gained since it was hung are added to this work's copy."""
        return {'added': guard(lambda: works.sync_compendium(work_id, ref_id))}

    @app.post('/api/cowrite/works/{work_id}/refs/{ref_id}/build')
    def build_ref(work_id: str, ref_id: str):
        return guard(lambda: desk.build_refs(work_id, ref_id))

    @app.post('/api/cowrite/works/{work_id}/refs/{ref_id}/style')
    def build_style(work_id: str, ref_id: str, body: dict = Body(...)):
        """The parts he picked are taken apart for how they are written, and made into cards."""
        return guard(lambda: desk.build_style(work_id, ref_id, body.get('parts'), body.get('liked') or ''))

    @app.post('/api/cowrite/works/{work_id}/names')
    def names(work_id: str, body: dict | None = Body(None)):
        """Her proposal for the names, or (skip) going on without one."""
        if (body or {}).get('skip'):
            state = desk.state()
            skipped = state.get('names_skipped') if isinstance(state.get('names_skipped'), dict) else {}
            skipped[work_id] = True
            atomic_json(desk.home / 'state.json', {**state, 'names_skipped': skipped})
            return {'glossary': works.glossary(work_id)}
        if not desk.lock.acquire(timeout=3):
            raise HTTPException(409, f'{desk.cfg["character_name"]}還在忙上一件事。')
        try:
            return {'glossary': guard(lambda: desk.propose_names(work_id))}
        finally:
            desk.lock.release()

    @app.post('/api/cowrite/works/{work_id}/export')
    def export(work_id: str, body: dict = Body(...)):
        lang = str(body.get('lang') or '')
        # The Japanese manuscript wants Japanese scene titles. With her busy, or the reply
        # not coming, it goes out under the Chinese ones and says which.
        if lang == 'ja' and desk.lock.acquire(timeout=3):
            try:
                desk.translate_titles(work_id)
            except Cancelled:
                pass
            except Exception as exc:
                log.info('%s scene titles not translated: %s', desk.who, exc)
            finally:
                desk.lock.release()
        return guard(lambda: works.export(work_id, lang))

    @app.post('/api/cowrite/works/{work_id}/tell')
    def tell(work_id: str, body: dict | None = Body(None)):
        return guard(lambda: desk.hand_over(work_id, str((body or {}).get('writer') or '')))

    @app.get('/api/cowrite/works/{work_id}/table')
    def table_view(work_id: str):
        return guard(lambda: desk.table_view(work_id))

    @app.post('/api/cowrite/works/{work_id}/table')
    def table(work_id: str, body: dict | None = Body(None)):
        chosen = (body or {}).get('authors')
        return guard(lambda: desk.to_table(work_id, None if chosen is None else strings(chosen, 20),
                                           (body or {}).get('players')))

    @app.get('/api/cowrite/works/{work_id}/pixiv')
    def pixiv_view(work_id: str):
        return guard(lambda: desk.pixiv_view(work_id))

    @app.put('/api/cowrite/works/{work_id}/pixiv')
    def write_pixiv(work_id: str, body: dict = Body(...)):
        return {'sheet': guard(lambda: works.write_pixiv_sheet(work_id, body))}

    def hers(call):
        """A piece of writing asked of her, when she is not at another."""
        if not desk.lock.acquire(timeout=3):
            raise HTTPException(409, f'{desk.cfg["character_name"]}還在忙上一件事。')
        try:
            return guard(call)
        finally:
            desk.lock.release()

    @app.post('/api/cowrite/works/{work_id}/pixiv')
    def propose_pixiv(work_id: str, body: dict | None = Body(None)):
        body = body or {}
        return {'sheet': hers(lambda: desk.propose_pixiv(work_id, str(body.get('wish') or ''), body.get('sheet')))}

    @app.post('/api/cowrite/works/{work_id}/pixiv/parts/{scene_id}')
    def translate_part(work_id: str, scene_id: str, body: dict | None = Body(None)):
        return hers(lambda: desk.translate_part(work_id, scene_id, str((body or {}).get('edition') or '6')))

    @app.post('/api/cowrite/works/{work_id}/pixiv/export')
    def export_pixiv(work_id: str):
        return guard(lambda: works.export_pixiv(work_id))

    @app.get('/api/cowrite/works/{work_id}/submission')
    def submission(work_id: str):
        return {'sheet': guard(lambda: works.submission(work_id)), 'genres': GENRES, 'ratings': RATINGS,
                'talk': desk.talk(work_id).get(SHEET, []),
                'ai': AI_TAGS, 'limits': {'catch': CATCH_MOST, 'tag': TAG_MOST, 'tags': TAGS_MOST}}

    @app.put('/api/cowrite/works/{work_id}/submission')
    def write_submission(work_id: str, body: dict = Body(...)):
        return {'sheet': guard(lambda: works.write_submission(work_id, body))}

    @app.post('/api/cowrite/works/{work_id}/submission')
    def propose_submission(work_id: str, body: dict | None = Body(None)):
        if not desk.lock.acquire(timeout=3):
            raise HTTPException(409, f'{desk.cfg["character_name"]}還在忙上一件事。')
        try:
            body = body or {}
            return {'sheet': guard(lambda: desk.propose_submission(work_id, str(body.get('wish') or ''), body.get('sheet')))}
        finally:
            desk.lock.release()

    @app.post('/api/cowrite/works/{work_id}/submission/export')
    def export_submission(work_id: str):
        return {'file': guard(lambda: works.export_submission(work_id))}

    @app.post('/api/cowrite/works/{work_id}/submission/tags')
    def submission_tags(work_id: str, body: dict = Body(...)):
        """The tags in his dialog, and the genre as a tag, as they stand on the site."""
        guard(lambda: works.get(work_id))
        genre = str(body.get('genre') or '')
        rows = kakuyomu_tags.survey(strings(body.get('tags') or [], 40) + ([genre] if genre in GENRES else []))
        return {'tags': [r for r in rows if r['tag'] != genre], 'genre': next((r for r in rows if r['tag'] == genre), None)}

    @app.post('/api/cowrite/works/{work_id}/submission/say')
    def submission_say(work_id: str, body: dict = Body(...)):
        text = str(body.get('text') or '').strip()
        if not text or len(text) > MAX_TEXT:
            raise HTTPException(400, f'說一句話，最多 {MAX_TEXT} 字。')
        return guard(lambda: desk.submission_talk(work_id, text, body.get('sheet')))
