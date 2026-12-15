"""一起寫故事: the listener brings his own manuscript and works on it with the character.

The manuscript, its bible and its Japanese version live in works/<id>/ and are the same for all
five characters (cowrite_store.py). What is hers alone is kept in her own folder: the talk about
each scene, her notes on the work, and her recordings. Talking uses her talk interface;
translating, revising and putting the bible in order use the one she writes with.

Cowrite here keeps her files, builds her prompts and holds the talk, the design, the drafts and
her notes. The rest of what the desk does is mixed in from the modules beside this one:
cowrite_pair (two characters at the desk), cowrite_open (open questions), cowrite_japanese (the
Japanese version), cowrite_bible (the bible and the reference cards), cowrite_publish (posting
forms, pixiv, handing over to be told) and cowrite_table (scenarios at the tables). What her
replies are held to and how they are read is in cowrite_text; the routes are in cowrite_routes."""
from __future__ import annotations

import json
import re
import shutil
import threading
import time
import uuid
from pathlib import Path

from cowrite_store import COMPASS, GAME, NOTES, SCENARIO, WorkError
from discuss import Discussed
from greetings import now_note
from persona import card, mode_path, solo_system
from provider_runner import Cancelled, speak_once
from reading import source_author
from reply_format import voice_key
from reviews import review_line, shelf_reviews_note
from shelf import mention
from story import read_progress
from storage import atomic_json, atomic_write
from talk_memory import about_user
from writing_memory import TO_TALK, split_about
from cowrite_text import (ARC_LINE, AROUND, AT_MOST, AT_TAG, BEATS, BEAT_LINE, BOOKS_KEY, BOOK_BLURB, BOOK_FELT,
                          BOOK_NOTES, Busy, CATALOGUE, CATALOGUE_KEY, COMPASS_KEY, DESIGN_PAGE, DRAFT_BEFORE,
                          DRAFT_TAIL, DRIFT, GAME_KEY, IDEA, IDEA_BIBLE, KEEP_TALK, LEADS, LENGTHS, LOOKUP_GRACE, LOOKUP_TAG,
                          MEASURED, MEMORY_DEADLINE, MODE, NOTES_EVERY, NOTES_LIMIT, NOTE_FILES, OPEN_PART,
                          OUTLINE_PART, RECALL, RECENT_BOOKS, RECENT_HEAD, REFS_KEY, REVISE_BUDGET, ROW_FILES,
                          ROW_MOST, SCENARIO_KEY, SCENARIO_TEXT, SCENE_BUDGET, SHEET, SHORT_SLACK, SYNC_BIBLE,
                          SYNC_CARDS, SYNC_SCENE, TALKED_BOOKS, TALKED_HEAD, TALK_DEADLINE, TASKS, WRITE_DEADLINE,
                          ZH_PER_JA, arc_of, beat_place, core_of, fix_tags, glossary_rows, log, outline_beat,
                          parse_draft, parse_notes, parse_revision, parse_speech, players_note, spoken_text, squeeze)
from cowrite_pair import Pair
from cowrite_open import OpenQuestions
from cowrite_japanese import Japanese
from cowrite_bible import BibleBuild
from cowrite_publish import Publish
from cowrite_table import Tables


class Cowrite(Pair, OpenQuestions, Japanese, BibleBuild, Publish, Tables):
    def __init__(self, cfg, works, providers, claude=None, voice=None, library=None, publish=None, small_talk=None,
                 visit=None, cast=None):
        self.cfg, self.works, self.providers, self.claude = cfg, works, providers, claude
        # () -> the visit to this room, and ident -> another character's player: with a guest
        # sitting in the room he can ask the two of them the same thing.
        self.visit, self.cast = visit or (lambda: None), cast
        self.partner, self.halted = None, threading.Event()
        # () -> her small talk, whose memory takes what he says of himself at the desk.
        self.small_talk = small_talk or (lambda: None)
        self.who = cfg['character_id']
        self.home = Path(cfg['persona_path']).parent / 'cowrite'
        # (lines, folder) -> None: her lines are recorded and can be asked for by key.
        self.voice = voice or (lambda lines, folder: None)
        self.library, self.publish_story = library, publish or (lambda story_id: None)
        self.lock = threading.Lock()
        self.files = threading.RLock()
        self.runner = None
        self.jobs: dict[str, dict] = {}
        self.pending: dict[str, dict] = {}
        self.notes_edits: dict[str, int] = {}

    # ---- her own files -------------------------------------------------------------------
    def folder(self, work_id: str) -> Path:
        return self.home / work_id

    def audio(self, work_id: str) -> Path:
        return Path(self.cfg['output_dir']) / 'cowrite' / work_id

    def state(self) -> dict:
        try:
            data = json.loads((self.home / 'state.json').read_text(encoding='utf-8'))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def remember_place(self, work_id: str, scene_id: str = ''):
        state = self.state()
        scenes = state.get('scenes') if isinstance(state.get('scenes'), dict) else {}
        if scene_id:
            scenes[work_id] = scene_id
        atomic_json(self.home / 'state.json', {**state, 'work': work_id, 'scenes': scenes})

    def talk(self, work_id: str) -> dict:
        try:
            data = json.loads((self.folder(work_id) / 'talk.json').read_text(encoding='utf-8'))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def seated(self) -> str:
        """The guest sitting in this room right now, or ''."""
        visit = self.visit() or {}
        guest = visit.get('guest')
        return guest if guest and guest != self.who and visit.get('status', 'listening') == 'listening' else ''

    def keep_talk(self, work_id: str, scene_id: str, row: dict):
        # A guest sitting at the desk hears what is said over a scene: the row says who did, so
        # that she can be given it when the two of them are asked for the same stretch.
        if scene_id not in (IDEA, SHEET) and (guest := self.seated()):
            row = {**row, 'heard': guest}
        with self.files:
            data = self.talk(work_id)
            data[scene_id] = (data.get(scene_id, []) + [row])[-KEEP_TALK:]
            data['_count'] = int(data.get('_count', 0)) + 1
            atomic_json(self.folder(work_id) / 'talk.json', data, indent=1)
            due = data['_count'] % NOTES_EVERY == 0
        if due:
            threading.Thread(target=self.update_notes, args=(work_id,), daemon=True).start()

    def delete_work(self, work_id: str):
        """The work goes for every character, with each one's talk, notes and recorded voice for it."""
        job = self.jobs.get(work_id)
        if job and job['state'] == 'running':
            raise WorkError(f'{self.cfg["character_name"]}還在讀這份稿子，先讓她停下來再刪。')
        if not self.lock.acquire(timeout=3):
            raise Busy()
        try:
            self.works.delete(work_id)
        finally:
            self.lock.release()
        self.jobs.pop(work_id, None)
        for ident in [i for i, f in self.pending.items() if f['work'] == work_id]:
            self.pending.pop(ident, None)
        for person in self.home.parent.parent.iterdir():
            for left in (person / 'cowrite' / work_id, person / 'output' / 'cowrite' / work_id):
                if left.is_dir():
                    shutil.rmtree(left, ignore_errors=True)
        with self.files:
            state = self.state()
            scenes = state.get('scenes') if isinstance(state.get('scenes'), dict) else {}
            scenes.pop(work_id, None)
            atomic_json(self.home / 'state.json', {**state, 'work': '' if state.get('work') == work_id else state.get('work', ''),
                                                   'scenes': scenes})

    def forget_scene(self, work_id: str, scene_id: str):
        """Her talk about a scene that has left the manuscript goes with it."""
        with self.files:
            data = self.talk(work_id)
            if data.pop(scene_id, None) is not None:
                atomic_json(self.folder(work_id) / 'talk.json', data, indent=1)
            state = self.state()
            scenes = state.get('scenes') if isinstance(state.get('scenes'), dict) else {}
            if scenes.get(work_id) == scene_id:
                del scenes[work_id]
                atomic_json(self.home / 'state.json', {**state, 'scenes': scenes})

    def notes(self, work_id: str) -> str:
        try:
            return (self.folder(work_id) / 'notes.md').read_text(encoding='utf-8').strip()
        except OSError:
            return ''

    def write_notes(self, work_id: str, text: str) -> str:
        """He edits or clears her notes on the work by hand: that goes before a rewrite of hers in flight."""
        self.works.get(work_id)
        text = text.strip()
        if len(text) > NOTES_LIMIT:
            raise WorkError(f'筆記最多 {NOTES_LIMIT} 字，現在有 {len(text)} 字。')
        with self.files:
            self.notes_edits[work_id] = self.notes_edits.get(work_id, 0) + 1
            path = self.folder(work_id) / 'notes.md'
            if text:
                atomic_write(path, text + '\n')
            else:
                path.unlink(missing_ok=True)
        return text

    # ---- prompts -------------------------------------------------------------------------
    def system(self) -> str:
        return solo_system(self.cfg, MODE) + about_user(self.cfg.get('stories_dir')) + self.reading_memory()

    def reading_memory(self) -> str:
        """What she remembers of his reading, the way her small talk does: the books he heard
        lately, how he rated the books on her shelf, and the ones they talked over. Without it
        she would meet a book they went through together as a stranger."""
        if not self.cfg.get('stories_dir'):
            return ''
        stories = Path(self.cfg['stories_dir'])
        try:
            heard = []
            for folder in stories.iterdir():
                # Read from the folders: the books need not be loaded to be remembered.
                if folder.name.startswith('_') or not folder.is_dir():
                    continue
                try:
                    meta = json.loads((folder / 'meta.json').read_text(encoding='utf-8'))
                except (OSError, ValueError, UnicodeError):
                    continue
                progress = read_progress(folder) or {}
                if not isinstance(meta, dict) or not progress.get('updated') or meta.get('cowrite'):
                    continue
                blurb = ' '.join(str(meta.get('summary') or '').split())
                genres = meta.get('genres')
                where = '聽完了' if progress.get('finished') else '還沒聽完'
                heard.append((str(progress['updated']), f'- 《{meta.get("title") or folder.name}》（'
                              + '；'.join(x for x in ('、'.join(map(str, genres)) if isinstance(genres, list) else '',
                                                     f'原作作者 {source_author(meta)}' if source_author(meta) else '', where) if x)
                              + '）' + (f'：{blurb[:80]}{"…" if len(blurb) > 80 else ""}' if blurb else '')))
            heard.sort(reverse=True)
            recent = RECENT_HEAD + '\n'.join(row for _, row in heard[:RECENT_BOOKS]) if heard else ''
            talked = [r for r in Discussed(stories).read() if isinstance(r, dict) and r.get('title') and r.get('summary')][:TALKED_BOOKS]
            listed = (TALKED_HEAD + '\n'.join(f'- 《{r["title"]}》（{r.get("date", "")} 聊過）：{r["summary"]}' for r in talked)
                      if talked else '')
            return recent + shelf_reviews_note(stories) + listed
        except Exception:
            log.warning('%s reading memory left out', self.who, exc_info=True)
            return ''

    def ask(self, mode: str, prompt: str, deadline: float, voiced: bool) -> str:
        return speak_once(self.providers, self.claude, self.who, mode, self.system(), prompt,
                          deadline - time.monotonic(), owner=self, voiced=voiced)

    def names(self, work_id: str, text: str) -> list[str]:
        return [f'{r["zh"]} → {r["ja"]}' + (f'（念作{r["reading"]}）' if r['reading'] else '')
                + (f'：{r["note"]}' if r['note'] and r['note'] != '—' else '')
                for r in glossary_rows(self.works.glossary(work_id)) if r['zh'] in text]

    def scene_rows(self, scene: dict, ids: list[str]) -> list[str]:
        """The scene's paragraphs as `id text`; a long scene is cut down to what surrounds the
        selection (or its opening, with nothing selected)."""
        rows = [(p['id'], p['zh']) for p in scene['paragraphs']]
        if sum(len(zh) for _, zh in rows) <= SCENE_BUDGET:
            return [f'{i} {zh}' for i, zh in rows]
        index = {i: n for n, (i, _) in enumerate(rows)}
        chosen = sorted(index[i] for i in ids if i in index) or [0]
        first, last = chosen[0], chosen[-1]
        before = after = 0
        while first > 0 and before + len(rows[first - 1][1]) <= AROUND:
            first -= 1
            before += len(rows[first][1])
        while last < len(rows) - 1 and after + len(rows[last + 1][1]) <= (AROUND if ids else SCENE_BUDGET):
            last += 1
            after += len(rows[last][1])
        out = [f'{i} {zh}' for i, zh in rows[first:last + 1]]
        if first:
            out.insert(0, f'（前面還有 {first} 段沒有列出）')
        if last < len(rows) - 1:
            out.append(f'（後面還有 {len(rows) - 1 - last} 段沒有列出）')
        return out

    def catalogue(self, work_id: str) -> dict:
        """The titles of the cards of each book referred to, so she knows what could be asked for."""
        found, left = {}, CATALOGUE
        rows = self.works.refs(work_id)
        # The collections are listed whole and apart from the books' share: hung after two long
        # books, one would otherwise have no name left on the list for her to look up.
        rows = [row for row in rows if not row['id'].startswith(COMPASS)]
        for row in rows:
            if row.get('kind') == 'compendium':
                titles = [c['title'] for c in self.works.ref_cards(work_id, row['id'])][:CATALOGUE]
                if titles:
                    found[row['title']] = titles
        for row in rows:
            if row.get('kind') != 'compendium':
                titles = [c['title'] for c in self.works.ref_cards(work_id, row['id'])][:left]
                if titles:
                    found[row['title']] = titles
                    left -= len(titles)
        return found

    @staticmethod
    def spoken_of(talk: list[dict], said: str) -> list[str]:
        """What he is saying with what he said just before it, then what she last said: a card
        named in either comes along, so a name she brought up herself need not be typed again."""
        return ['\n'.join([said] + [r.get('user', '') for r in talk[-3:]]).strip(),
                '\n'.join(''.join(l.get('zh', '') for l in r.get('lines', [])) for r in talk[-2:])]

    def put_refs(self, data: dict, work_id: str, texts: list[str], wanted: list[str] | None = None) -> list[str]:
        """The cards for this reply go into the prompt; the names she asked for that no card has
        are handed back."""
        cards, missing = self.works.relevant_refs(work_id, texts, wanted)
        self.put_compass(data, work_id)
        if cards:
            data[REFS_KEY] = [{k: v for k, v in c.items() if k != 'id'} for c in cards]
        if books := self.books(work_id, texts):
            data[BOOKS_KEY] = books
        return missing

    def put_compass(self, data: dict, work_id: str) -> None:
        if compass := self.works.compass(work_id):
            data[COMPASS_KEY] = compass

    def book_note(self, story_id: str) -> dict:
        """What her shelf knows of a book he heard: what it is, how he rated it, and what he said
        of it when they talked it over. {} for a book that is not on her shelf."""
        try:
            story = self.library.get(story_id) if self.library is not None else None
        except Exception:
            story = None
        if story is None:
            return {}
        meta = story.meta
        note = {'書': str(meta.get('title') or story_id)}
        if isinstance(meta.get('genres'), list) and meta['genres']:
            note['類型'] = '、'.join(map(str, meta['genres']))
        blurb = ' '.join(str(meta.get('summary') or '').split())
        if blurb:
            note['簡介'] = blurb[:BOOK_BLURB] + ('…' if len(blurb) > BOOK_BLURB else '')
        if review := review_line(story.path):
            note['他的評價'] = review
        try:
            talked = (story.path / 'discuss/notes.md').read_text(encoding='utf-8')
        except (OSError, UnicodeError):
            talked = ''
        section = lambda name: (re.search(rf'^## {name}[ \t]*\n(.*?)(?=^## |\Z)', talked, re.M | re.S) or ['', ''])[1].strip()
        if (line := ' '.join(section('一句話總結').split())) and line != '（暫無）':
            note['一句話總結'] = line[:200]
        if (felt := section('使用者的感想')) and felt != '（暫無）':
            note['他的感想'] = felt
        return note

    def books(self, work_id: str, texts: list[str]) -> list[dict]:
        """The books hung on the work that are on her shelf, as she knows them. Each in brief;
        what he said of a book is given whole for the ones this talk names, then for the others
        while there is room."""
        rows = []
        for order, row in enumerate(self.works.refs(work_id)):
            note = self.book_note(row['id']) if row.get('owner') == self.who else {}
            if note:
                named = max((mention(text, note['書'], []) for text in texts if text), default=0)
                rows.append((-named, order, note))
        left = BOOK_NOTES
        for _, _, note in sorted(rows, key=lambda r: r[:2]):
            felt = note.pop('他的感想', '')
            left -= sum(len(str(v)) for v in note.values())
            if felt and left > 200:
                note['他的感想'] = felt[:min(BOOK_FELT, left)] + ('…' if len(felt) > min(BOOK_FELT, left) else '')
                left -= len(note['他的感想'])
        return [note for _, _, note in sorted(rows, key=lambda r: r[1])]

    def lookup(self, data: dict, work_id: str, texts: list[str], reply: str) -> bool:
        """She asked to see cards she was not given: they are put into the prompt and she is asked
        again, so he never has to name a card for her."""
        names = list(dict.fromkeys(n.strip() for pair in LOOKUP_TAG.findall(reply or '') for n in pair if n.strip()))[:4]
        if not names:
            return False
        missing = self.put_refs(data, work_id, texts, names)
        got = [n for n in names if n not in missing]
        data['查卡的結果'] = ((f'你要查的「{"」「".join(got)}」已經放進「參考資料」。' if got else '')
                         + (f'「{"」「".join(missing)}」沒有這張卡：那本書整理過的部分沒有寫到。' if missing else '')
                         + '這次直接回應，不要再寫 <lookup>。')
        log.info('%s looked up cards: %s (missing: %s)', self.who, got, missing)
        return True

    def whole_bible(self, work_id: str) -> dict | None:
        """The outline, characters, world and chronicle as they stand, when together they are
        short enough to be read with every reply: {page: text}. None when they are too long."""
        pages = {}
        for key, label in (('outline', '大綱'), ('characters', '角色'), ('world', '世界觀'), ('timeline', '年表')):
            if page := self.works.bible(work_id, NOTE_FILES[key]).strip():
                pages[label] = page
        return pages if sum(map(len, pages.values())) <= IDEA_BIBLE else None

    def design(self, work: dict) -> dict:
        """The design of the story as it stands: its heart, the two ends of each character's
        arc, and one line of time (`line`): the outline entry by entry, each with the beat it
        is marked as, and a place held open where a beat of this length has no entry yet."""
        work_id, length, fields = work['id'], work.get('length') or '', arc_of(work)
        core = {e['title']: e['body'] for e in self.works.entries(work_id, 'core.md')}
        # The beat sheet that was once a page of its own: what it says stands in until the outline has the beat.
        old = {e['title']: e['body'] for e in self.works.entries(work_id, 'beats.md')}
        names = [beat[0] for beat in BEATS.get(length, ())]
        entries = []
        for e in self.works.entries(work_id, 'outline.md'):
            beat, text = outline_beat(e['body'], names)
            entries.append({'kind': 'entry', 'title': e['title'], 'body': text, 'beat': beat})
        held = {}
        for e in entries:
            if e['beat']:
                held.setdefault(e['beat'], e)
        line, shown = [], set()
        slot = lambda name: {'kind': 'slot', 'title': name, 'body': '', 'beat': name, 'old': old.get(name, '')}
        for e in entries:
            for name in names[:names.index(e['beat'])] if e['beat'] else ():
                if name not in held and name not in shown:
                    shown.add(name)
                    line.append(slot(name))
            line.append(e)
        line += [slot(name) for name in names if name not in held and name not in shown]
        plan = LENGTHS.get(length)
        # How far the manuscript has come, in the Japanese the lengths are counted in: what is
        # translated as it is, the rest by this work's own ratio once enough of it is translated.
        rows = self.works.measures(work_id)
        zh_ja, ja = sum(r['zh_ja'] for r in rows), sum(r['ja'] for r in rows)
        measured = zh_ja >= MEASURED
        ratio = ja / zh_ja if measured else 1 / ZH_PER_JA
        written, starts = 0.0, {}
        for r in rows:
            if r['beat']:
                starts.setdefault(r['beat'], {'scene': r['id'], 'scene_title': r['title'], 'actual_ja': round(written)})
            written += r['ja'] + (r['zh'] - r['zh_ja']) * ratio
        # A beat is placed against the planned length, or against what is written once that is longer.
        whole = max(plan['ja'], written) if plan else 0

        def placed(name: str, percent: int) -> dict:
            if name not in starts:
                return {}
            actual = round(starts[name]['actual_ja'] * 100 / whole)
            return {**starts[name], 'actual': actual,
                    'drift': 'late' if actual - percent > DRIFT else 'early' if percent - actual > DRIFT else ''}

        return {'length': length,
                'meter': {'ja': round(written), 'zh': sum(r['zh'] for r in rows), 'ratio': round(ratio, 2), 'measured': measured,
                          'goal': plan['ja'] if plan else 0, 'over': length == 'short' and written > plan['ja'] * SHORT_SLACK},
                'target': f'{plan["label"]}：{plan["rule"]}（中文約 {round(plan["ja"] * ZH_PER_JA):,} 字）' if plan else '',
                'core': [{'title': name, 'hint': hint, 'body': core.get(name, '')} for name, hint in core_of(work)],
                'kept': {name: body for name, body in core.items() if body and name not in dict(core_of(work))},
                'beats': [{'title': name, 'at': percent, 'where': beat_place(length, percent), 'plot': plot, 'arc': arc,
                           'entry': held[name]['title'] if name in held else '', 'body': held[name]['body'] if name in held else '',
                           'old': '' if name in held else old.get(name, ''), **placed(name, percent)}
                          for name, percent, plot, arc in BEATS.get(length, ())],
                'line': line,
                'arcs': [{'name': e['title'], 'body': e['body'],
                          'have': {k: found[k] for k in fields
                                   if k in (found := dict(reversed(ARC_LINE[fields].findall(e['body']))))}}
                         for e in self.works.entries(work_id, 'characters.md')][:12],
                'arc_fields': list(fields)}

    def put_design(self, data: dict, work: dict, whole: bool = False) -> str:
        """The design goes into her prompt: all of it with what is missing when the story is
        being designed (`whole`), else only what is settled. Returns the text of the story's
        heart, which she holds whole and so may propose to rewrite."""
        design = self.design(work)
        if work.get('kind') in NOTES:
            # Notes have no length or beats: the heart, and the lines each person in them is kept by.
            core = {row['title']: row['body'] or (f'（還沒定）{row["hint"]}' if whole else '') for row in design['core']}
            if core := {**{k: v for k, v in core.items() if v}, **design['kept']}:
                data['劇本的核心'] = core
            if whole and (ends := {a['name']: a['have'] for a in design['arcs'] if a['have']}):
                data['登場人物的' + '、'.join(design['arc_fields'])] = ends
            return self.works.bible(work['id'], 'core.md')[:DESIGN_PAGE]
        meter = design['meter']
        so_far = (f'日文約 {meter["ja"]:,} 字（中文 {meter["zh"]:,} 字；'
                  + ('照這部作品已經譯好的部分換算' if meter['measured'] else '還沒譯的部分用估的') + '）'
                  + ('，已經比短篇的篇幅長了不少' if meter['over'] else ''))
        actual = lambda b: ({'稿子裡現在落在': f'{b["actual"]}%（「{b["scene_title"]}」這一場開頭，日文約 {b["actual_ja"]:,} 字處）'
                             + {'late': '，比預定的晚', 'early': '，比預定的早', '': ''}[b['drift']]} if 'actual' in b else {})
        if whole:
            data['故事核心'] = {**{row['title']: row['body'] or f'（還沒定）{row["hint"]}' for row in design['core']}, **design['kept']}
            in_outline = lambda b: ({'大綱裡是': f'「{b["entry"]}」這一條'} if b['entry'] else
                                    {'大綱裡是': '（還沒有哪一條標成這一拍）', **({'以前的節拍表記的': b['old']} if b['old'] else {})})
            data['篇幅與節拍'] = ({'篇幅': design['target'], **({'目前寫了': so_far} if meter['zh'] else {}),
                                '節拍': [{'節拍': b['title'], '位置': f'{b["at"]}%，{b["where"]}', '情節上': b['plot'],
                                        '弧線上': b['arc'], **in_outline(b), **actual(b)}
                                       for b in design['beats']]}
                               if design['length'] else '（還沒選篇幅：長篇是日文 10 萬字以上，短篇是日文 2 萬字上下。他選了大綱才有節拍可以標）')
            if ends := {a['name']: a['have'] for a in design['arcs'] if a['have']}:
                data['主要角色的想要、謊言、真相'] = ends
        else:
            if core := {**{row['title']: row['body'] for row in design['core'] if row['body']}, **design['kept']}:
                data['故事核心'] = core
            if beats := [f'{b["title"]}（{b["at"]}%，{b["where"]}）：'
                         + (f'大綱的「{b["entry"]}」。{b["body"][:300]}' if b['entry'] else b['old'][:300])
                         for b in design['beats'] if b['entry'] or b['old']]:
                data['節拍'] = {'篇幅': design['target'], '節拍': beats}
        return self.works.bible(work['id'], 'core.md')[:DESIGN_PAGE]

    def put_scenario(self, data: dict, work: dict, whole: bool = False) -> None:
        """A tabletop scenario is written to other rules than a story: they go into the prompt
        with the format a keeper's own scenario follows. `whole` adds what the scenario says so
        far, for a task that has no scene's worth of it in hand."""
        skill = mode_path(self.cfg, MODE)
        if work.get('kind') == GAME:
            # A game's script has rules of its own and no table to be played at.
            note = {'規則': skill.with_name('cowrite-game.md').read_text(encoding='utf-8')}
            if whole and (text := self.works.scenario_text(work['id'])):
                note['劇本目前的內容'] = text[:SCENARIO_TEXT] + ('\n（後面還有，這次沒有列出）' if len(text) > SCENARIO_TEXT else '')
            data[GAME_KEY] = note
            return
        if work.get('kind') != SCENARIO:
            return
        note = {'探索者': players_note(work.get('players')), '規則': skill.with_name('cowrite-scenario.md').read_text(encoding='utf-8'),
                '劇本的寫法（主持人自己寫劇本時的規格）': skill.with_name('trpg-scenario.md').read_text(encoding='utf-8')}
        if whole and (text := self.works.scenario_text(work['id'])):
            note['劇本目前的內容'] = text[:SCENARIO_TEXT] + ('\n（後面還有，這次沒有列出）' if len(text) > SCENARIO_TEXT else '')
        data[SCENARIO_KEY] = note

    @staticmethod
    def scene_plan(work: dict, scene: dict) -> dict:
        """What he marked the scene as: the beat it carries and the hook it ends on."""
        plan = {}
        beat = next((b for b in BEATS.get(work.get('length') or '', ()) if b[0] == scene.get('beat')), None)
        if beat:
            plan['這一場的節拍'] = f'{beat[0]}（全書約 {beat[1]}% 處）。情節上：{beat[2]}。弧線上：{beat[3]}。'
        if scene.get('hook'):
            plan['這一話的引子（這一場要停在這裡，讓讀者想看下一話）'] = scene['hook']
        return plan

    def context(self, work: dict, scene: dict, ids: list[str], said: str = '') -> tuple[dict, list[str], str]:
        work_id = work['id']
        scene_text = scene['title'] + '\n' + '\n'.join(p['zh'] for p in scene['paragraphs'])
        talk = self.talk(work_id).get(scene['id'], [])
        # What he is saying and what he said just before it: a name used there brings its entry
        # along as well, so something the scene does not have yet can still be talked about.
        mine, hers = self.spoken_of(talk, said)
        texts = [mine, hers, scene_text]
        text = scene_text + '\n' + mine
        position = next((n for n, s in enumerate(work['scenes']) if s['id'] == scene['id']), 0)
        data = {'現在時間': now_note(),
                '作品': {'書名': work['title'], '成品語言': '、'.join({'ja': '日文', 'zh': '中文'}[t] for t in work['target']),
                       '全書摘要': self.works.bible(work_id, 'summary.md')[:3000]},
                '場景清單': [(f'▶ ' if n == position else '') + s['title'] + (f'：{s["summary"]}' if s.get('summary') else '')
                         for n, s in enumerate(work['scenes']) if abs(n - position) <= 6],
                '目前場景': {'標題': scene['title'], '第幾場': f'{position + 1}／{len(work["scenes"])}',
                         '段落': self.scene_rows(scene, ids)}}
        if scene.get('summary'):
            data['目前場景']['場景摘要'] = scene['summary']
        data['目前場景'].update(self.scene_plan(work, scene))
        self.put_scenario(data, work)
        if ids:
            data['選取的段落'] = ids
        # What of the bible she holds whole, and so may propose to rewrite. A short bible she
        # is given all of: a scene need not name the outline for a change to it to be hers to make.
        whole, given = self.whole_bible(work_id), ''
        if whole:
            data['設定集目前記下的'] = whole
            given = '\n'.join(whole.values())
        elif whole is None:
            if relevant := self.works.relevant(work_id, text):
                data['設定'] = given = relevant
            outline = self.works.bible(work_id, 'outline.md').strip()
            if outline:
                data['大綱'] = outline[:OUTLINE_PART] + ('\n（後面還有，這次沒有列出）' if len(outline) > OUTLINE_PART else '')
                given += '\n' + outline[:OUTLINE_PART]
        given += '\n' + self.put_design(data, work)
        self.put_refs(data, work_id, texts)
        if catalogue := self.catalogue(work_id):
            data[CATALOGUE_KEY] = catalogue
        if pending := self.works.bible(work_id, 'open.md').strip():
            data['待確認的事'] = pending[:3500]
        if names := self.names(work_id, text):
            data['名字的日文寫法（括號裡是念法，日文行只寫括號前面的寫法）'] = names
        if notes := self.notes(work_id):
            data['你的筆記'] = notes
        if earlier := self.recalled(talk):
            data['這一場聊過的'] = earlier
        return data, texts, given

    def recalled(self, talk: list[dict]) -> list[dict]:
        """The last of what was said in a scene, as her prompts carry it."""
        return [{**self.said(r), '針對的段落': r.get('ids') or '整個場景'} for r in talk[-RECALL:]]

    # ---- speaking ------------------------------------------------------------------------
    def spoken(self, work_id: str, lines: list[dict], paragraph: str = '') -> list[dict]:
        """Lines ready for the page: each with the key its recording is asked for by."""
        rows = glossary_rows(self.works.glossary(work_id))
        out = []
        for line in lines:
            said = spoken_text(line['ja'], rows)
            row = {'ja': line['ja'], 'zh': line['zh'], 'emotion': line.get('emotion') or 'neutral',
                   'key': voice_key(said, line.get('emotion') or 'neutral'), 'said': said}
            if paragraph:
                row['paragraph'] = paragraph
            out.append(row)
        self.voice(out, self.audio(work_id))
        return [{k: v for k, v in row.items() if k != 'said'} for row in out]

    def answer(self, work_id: str, scene_id: str, task: str, ids: list[str], text: str = '',
               direction: str = '', previous: list[str] | None = None) -> dict:
        """One reply of hers in a scene: an answer or a revision."""
        if not self.lock.acquire(timeout=3):
            raise Busy()
        try:
            work, scene = self.works.get(work_id), self.works.scene(work_id, scene_id)
            known = {p['id'] for p in scene['paragraphs']}
            ids = [i for i in ids if i in known]
            if task == 'revise':
                if not ids:
                    raise WorkError('先選要改的段落。')
                if sum(len(p['zh']) for p in scene['paragraphs'] if p['id'] in ids) > REVISE_BUDGET:
                    raise WorkError(f'一次最多改 {REVISE_BUDGET} 字，請少選幾段。')
            data, texts, given = self.context(work, scene, ids, text or direction)
            if text:
                data['使用者現在說'] = text
            if direction:
                data['修改方向'] = direction
            if previous:
                data['上一版'] = previous
            data['本回合任務'] = TASKS[task]
            deadline = time.monotonic() + (WRITE_DEADLINE if task == 'revise' else TALK_DEADLINE)
            lines, notes, revised, problem, looked, tries, at = None, [], [], '', False, 0, []
            while tries < 2 and time.monotonic() < deadline:
                tries += 1
                try:
                    if problem:
                        data['上一次的輸出不合格'] = f'{problem}。照這個任務的格式重寫。'
                    reply = self.ask('story' if task == 'revise' else 'talk',
                                     json.dumps(data, ensure_ascii=False), deadline, voiced=task != 'revise')
                    if not looked and self.lookup(data, work_id, texts, reply):
                        # Not a reply yet: she is asked again with the cards, and it is no failed try.
                        looked, tries, deadline = True, tries - 1, deadline + LOOKUP_GRACE
                        continue
                    lines = parse_speech(reply, '你說的話', most=2 if task != 'say' else 3)
                    if task == 'revise':
                        revised = parse_revision(reply, listed=work.get('kind') in NOTES)
                    elif task == 'say':
                        notes = (self.rewrites(work_id, reply, given) + parse_notes(reply, core=core_of(work)))[:2]
                        at = [i for i in dict.fromkeys(AT_TAG.findall(reply)) if i in known][:AT_MOST]
                    break
                except Cancelled:
                    raise
                except Exception as exc:
                    lines, problem = None, str(exc)
                    log.info('%s %s reply rejected: %s', self.who, task, problem)
            if lines is None:
                return {'lines': [], 'live': False, 'problem': problem or '沒有在時間內寫好'}
            lines = self.spoken(work_id, lines)
            row = {'at': time.strftime('%Y-%m-%d %H:%M'), 'kind': task, 'user': text or direction, 'ids': ids,
                   'lines': [{k: l[k] for k in ('emotion', 'ja', 'zh')} for l in lines], **({'points': at} if at else {})}
            self.keep_talk(work_id, scene_id, row)
            for note in notes:
                self.pending[note['id']] = {**note, 'work': work_id}
            result = {'lines': lines, 'live': True, 'notes': notes, **({'points': at} if at else {})}
            if task == 'revise':
                result.update(ids=ids, texts=revised)
            return result
        finally:
            self.lock.release()

    # ---- thinking the work up ---------------------------------------------------------------
    def idea_view(self, work_id: str) -> dict:
        """What the talk about the whole work has to show: the talk, and what is written down so far."""
        work = self.works.get(work_id)
        return {'talk': self.talk(work_id).get(IDEA, []),
                'pages': {key: [e['title'] for e in self.works.entries(work_id, name)]
                          for key, name in NOTE_FILES.items() if key != 'open'},
                'outline': self.works.bible(work_id, 'outline.md'),
                'design': self.design(work)}

    def outline_before(self, work_id: str, title: str, beat: str) -> str | None:
        """Where a new entry of the outline that carries `beat` goes: the title of the first
        entry marked as a later beat, which it is put ahead of. None when it goes at the end."""
        names = [b[0] for b in BEATS.get(self.works.get(work_id).get('length') or '', ())]
        entries = self.works.entries(work_id, 'outline.md')
        if beat not in names or any(e['title'] == title for e in entries):
            return None
        for e in entries:
            later = outline_beat(e['body'], names)[0]
            if later and names.index(later) > names.index(beat):
                return e['title']
        return None

    def write_row(self, work_id: str, file: str, title: str, text: str, beat: str | None = None, move: int = 0,
                  rename: str | None = None, before: str | None = None, after: str | None = None) -> dict:
        """He writes a row of the design himself: an entry of the story's heart (emptied, it is
        unsettled again), an entry of the outline with the beat it is marked as (emptied, it is
        taken out; `move` changes its place instead; `rename` is the name it goes by from now on;
        a new one goes ahead of the entry `before` or right behind the entry `after` when he says
        where), or the entry of a
        character (a new name adds one; `rename` renames it; emptied, it is taken out)."""
        title, text, rename = title.strip(), text.strip(), (rename or '').strip()
        if file not in ROW_FILES:
            raise WorkError('這一項不能在這裡改。')
        if len(text) > ROW_MOST or any(line.startswith('## ') for line in text.splitlines()):
            raise WorkError(f'一項最多 {ROW_MOST} 字，行首不能是「## 」。')
        name = NOTE_FILES[file]
        there = any(e['title'] == title for e in self.works.entries(work_id, name))
        if (rename and file == 'core') or ((before or after) and file != 'outline'):
            raise WorkError('這一項不能在這裡改。')
        if file == 'characters':
            # A character is his to add, rewrite, rename and take out here; emptied, the entry goes.
            if any(not n or len(n) > 60 or n.splitlines() != [n] for n in (title, rename or title)):
                raise WorkError('角色要有名稱，60 字以內。')
            if not there and (not text or rename):
                raise WorkError('設定集沒有這位角色。')
            if text and rename and rename != title:
                self.works.rename_entry(work_id, name, title, rename)
                title = rename
        elif file == 'outline':
            if move:
                if not there:
                    raise WorkError('大綱沒有這一條。')
                self.works.move_entry(work_id, name, title, move)
                return self.design(self.works.get(work_id))
            if any(not n or len(n) > 60 or n.splitlines() != [n] for n in (title, rename or title)):
                raise WorkError('大綱的這一條要有名稱，60 字以內。')
            if beat and beat not in [b[0] for b in BEATS.get(self.works.get(work_id).get('length') or '', ())]:
                raise WorkError('這個篇幅沒有這一拍。')
            if rename and rename != title:
                if not there:
                    raise WorkError('大綱沒有這一條。')
                if text:
                    self.works.rename_entry(work_id, name, title, rename)
                    title = rename
            # Where he says it goes comes first; otherwise the beat it carries finds its place.
            titles = [e['title'] for e in self.works.entries(work_id, name)]
            if any(at and at not in titles for at in (before, after)):
                raise WorkError('大綱沒有這一條。')
            if after:
                # Behind an entry is ahead of the one that follows it; behind the last is the end.
                before = next(iter(titles[titles.index(after) + 1:]), None)
            if beat:
                before = before or (None if after else self.outline_before(work_id, title, beat))
                if text:
                    text = f'節拍：{beat}\n{text}'
        elif title not in {n for n, _ in core_of(self.works.get(work_id))}:
            raise WorkError('沒有這一項。')
        if text:
            self.works.set_entry(work_id, name, title, text, before=before)
        elif there:
            self.works.remove_entry(work_id, name, title)
        return self.design(self.works.get(work_id))

    def said(self, row: dict) -> dict:
        """A kept exchange as her prompts carry it: what he said and what she answered. Where
        another character spoke too (兩人各說各的), her words are told apart from this one's own."""
        out = {'使用者': row.get('user', '')}
        for line in row.get('lines', []):
            who = line.get('speaker') or self.who
            key = '你' if who == self.who else f'{self.name(who)}（當時也在場）'
            out[key] = out.get(key, '') + line.get('zh', '')
        out.setdefault('你', '')
        return out

    def idea_data(self, work: dict, talk: list[dict], texts: list[str]) -> tuple[dict, str]:
        """What a reply about the work as a whole is written from, and the text of the entries
        she holds whole (the ones she may propose to rewrite)."""
        work_id = work['id']
        data = {'現在時間': now_note(),
                '作品': {'書名': work['title'], '成品語言': '、'.join({'ja': '日文', 'zh': '中文'}[t] for t in work['target']),
                       '已經寫了幾場': len(work['scenes'])}}
        if summary := self.works.bible(work_id, 'summary.md').strip():
            data['作品']['全書摘要'] = summary[:3000]
        # The whole of what is written down so far, while it is short: a story being thought up
        # has no scene whose words could pick the entries.
        pages, left = {}, IDEA_BIBLE
        for key, label in (('outline', '大綱'), ('characters', '角色'), ('world', '世界觀'), ('timeline', '年表')):
            page = self.works.bible(work_id, NOTE_FILES[key]).strip()[:left]
            if page:
                pages[label] = page
                left -= len(page)
        data['設定集目前記下的'] = pages or '（還什麼都沒有記）'
        self.put_scenario(data, work)
        given = '\n'.join(pages.values()) + '\n' + self.put_design(data, work, whole=True)
        scenes = [s['title'] + (f'：{s["summary"]}' if s.get('summary') else '') for s in work['scenes']]
        if scenes:
            data['場景清單'] = scenes[-40:]
        self.put_refs(data, work_id, texts)
        if catalogue := self.catalogue(work_id):
            data[CATALOGUE_KEY] = catalogue
        if pending := self.works.bible(work_id, 'open.md').strip():
            data['待確認的事'] = pending[:3500]
        if notes := self.notes(work_id):
            data['你的筆記'] = notes
        if talk:
            data['聊過的'] = [self.said(r) for r in talk[-RECALL:]]
        return data, given

    def idea(self, work_id: str, text: str = '', lead: str = 'ask') -> dict:
        """One reply of hers about the work as a whole, with no scene in hand: the place a story
        that has not been written yet is thought up. What is settled she proposes as notes.
        `lead`: whether she asks, only takes down what he says, or tosses in ideas of her own."""
        way, cards, blocks = LEADS[lead if text else 'ask']
        if not self.lock.acquire(timeout=3):
            raise Busy()
        try:
            work = self.works.get(work_id)
            talk = self.talk(work_id).get(IDEA, [])
            texts = self.spoken_of(talk, text)
            data, given = self.idea_data(work, talk, texts)
            if text:
                data['使用者現在說'] = text
            if way:
                data['引導方式'] = way
            data['本回合任務'] = TASKS['idea' if text else 'idea_first']
            deadline = time.monotonic() + TALK_DEADLINE
            lines, notes, problem, looked, tries = None, [], '', False, 0
            while tries < 2 and time.monotonic() < deadline:
                tries += 1
                try:
                    if problem:
                        data['上一次的輸出不合格'] = f'{problem}。照這個任務的格式重寫。'
                    reply = self.ask('talk', json.dumps(data, ensure_ascii=False), deadline, voiced=True)
                    if not looked and self.lookup(data, work_id, texts, reply):
                        looked, tries, deadline = True, tries - 1, deadline + LOOKUP_GRACE
                        continue
                    lines = parse_speech(reply, '你說的話', most=blocks if text else 2)
                    notes = (self.rewrites(work_id, reply, given, cards) + parse_notes(reply, cards, core_of(work)))[:cards] if text else []
                    break
                except Cancelled:
                    raise
                except Exception as exc:
                    lines, problem = None, str(exc)
                    log.info('%s reply while thinking the work up rejected: %s', self.who, problem)
            if lines is None:
                return {'lines': [], 'live': False, 'problem': problem or '沒有在時間內寫好'}
            lines = self.spoken(work_id, lines)
            self.keep_talk(work_id, IDEA, {'at': time.strftime('%Y-%m-%d %H:%M'), 'kind': 'idea', 'user': text, 'ids': [],
                                           'lines': [{k: l[k] for k in ('emotion', 'ja', 'zh')} for l in lines]})
            for note in notes:
                self.pending[note['id']] = {**note, 'work': work_id}
            return {'lines': lines, 'live': True, 'notes': notes}
        finally:
            self.lock.release()

    def name(self, who: str) -> str:
        try:
            return card(self.cast(who).cfg if self.cast and who != self.who else self.cfg, who)[0]
        except Exception:
            return who

    # ---- reading his work over, and writing for him --------------------------------------
    def check(self, work_id: str) -> dict:
        """She goes through the design of the story (its heart, the arcs, the beats) and says
        where the pieces do not meet. What she finds she proposes as open questions: the design
        is his, so nothing in it is changed, and nothing is written down until he takes a card."""
        if not self.lock.acquire(timeout=3):
            raise Busy()
        try:
            work = self.works.get(work_id)
            design = self.design(work)
            scenario, game = work.get('kind') in NOTES, work.get('kind') == GAME
            if not (any(r['body'] for r in design['core']) or design['kept'] or any(a['have'] for a in design['arcs'])
                    or any(row['kind'] == 'entry' for row in design['line'])
                    or (scenario and self.works.scenario_text(work_id))):
                raise WorkError('劇本的核心、登場人物、大綱和各節都還是空的，先寫下幾項再請她檢查。' if scenario else
                                '故事核心、主要角色和大綱都還是空的，先定下幾項再請她檢查。')
            data = {'現在時間': now_note(), '作品': {'書名': work['title'], '已經寫了幾場': len(work['scenes'])}}
            if summary := self.works.bible(work_id, 'summary.md').strip():
                data['作品']['全書摘要'] = summary[:3000]
            self.put_design(data, work, whole=True)
            self.put_scenario(data, work, whole=True)
            pages, left = {}, IDEA_BIBLE
            for key, label in (('characters', '角色'), ('outline', '大綱'), ('world', '世界觀')):
                page = self.works.bible(work_id, NOTE_FILES[key]).strip()[:left]
                if page:
                    pages[label] = page
                    left -= len(page)
            if pages:
                data['設定集目前記下的'] = pages
            scenes = self.works.measures(work_id)
            marked = {s['id']: s['beat'] for s in scenes if s['beat']}
            if work['scenes']:
                data['場景清單'] = [s['title'] + (f'〔標成：{marked[s["id"]]}〕' if s['id'] in marked else '')
                                + (f'：{s["summary"]}' if s.get('summary') else '') for s in work['scenes']][-60:]
            asked = [e['title'] for e in self.works.entries(work_id, 'open.md')]
            if asked:
                data['待確認已經有的條目（不要再提一次）'] = asked
            # What earlier checks brought up and is no longer waiting: he saw to it or let it be.
            if before := [r for r in self.works.raised(work_id) if r.split('：', 1)[0] not in asked]:
                data['之前檢查提過、他已經處理或決定不管的（不要換個說法再提）'] = before
            if notes := self.notes(work_id):
                data['你的筆記'] = notes
            data['本回合任務'] = TASKS['check_game' if game else 'check_scenario' if scenario else 'check']
            deadline = time.monotonic() + WRITE_DEADLINE
            lines, cards, problem = None, [], ''
            for _ in range(2):
                if time.monotonic() >= deadline:
                    break
                try:
                    if problem:
                        data['上一次的輸出不合格'] = f'{problem}。照這個任務的格式重寫。'
                    reply = self.ask('story', json.dumps(data, ensure_ascii=False), deadline, voiced=False)
                    lines = parse_speech(reply, '你說的話', most=2)
                    cards = [n for n in parse_notes(reply, SYNC_CARDS) if n['file'] == 'open' and n['title'] not in asked]
                    # Where in the manuscript a thing she found sits: the scene of that title, to be taken there.
                    for card in cards:
                        at = next((s['id'] for s in work['scenes'] if s['title'] == card.get('part')), None)
                        card.pop('part', None) if at is None else card.update(scene=at)
                    break
                except Cancelled:
                    raise
                except Exception as exc:
                    lines, problem = None, str(exc)
                    log.info('%s reply on the design of the story rejected: %s', self.who, problem)
            if lines is None:
                return {'lines': [], 'live': False, 'problem': problem or '沒有在時間內寫好'}
            lines = self.spoken(work_id, lines)
            self.keep_talk(work_id, IDEA, {'at': time.strftime('%Y-%m-%d %H:%M'), 'kind': 'check', 'user': '（請她檢查劇本）' if scenario else '（請她檢查結構）', 'ids': [],
                                           'lines': [{k: l[k] for k in ('emotion', 'ja', 'zh')} for l in lines]})
            for card in cards:
                self.pending[card['id']] = {**card, 'work': work_id}
            if cards:
                self.works.raised(work_id, [f'{c["title"]}：{c["body"]}' for c in cards])
            return {'lines': lines, 'live': True, 'notes': cards}
        finally:
            self.lock.release()

    def draft_data(self, work: dict, scene: dict, direction: str, previous: list[str] | None) -> dict:
        """What a draft for the end of a scene is written from."""
        work_id, scene_id = work['id'], scene['id']
        position = next((n for n, s in enumerate(work['scenes']) if s['id'] == scene_id), 0)
        written = '\n'.join(p['zh'] for p in scene['paragraphs'])
        pages, left = {}, IDEA_BIBLE
        for key, label in (('outline', '大綱'), ('characters', '角色'), ('world', '世界觀'), ('timeline', '年表')):
            page = self.works.bible(work_id, NOTE_FILES[key]).strip()[:left]
            if page:
                pages[label] = page
                left -= len(page)
        data = {'作品': {'書名': work['title'], '全書摘要': self.works.bible(work_id, 'summary.md')[:3000]},
                '設定集目前記下的': pages or '（還什麼都沒有記）',
                '場景清單': [(f'▶ ' if n == position else '') + s['title'] + (f'：{s["summary"]}' if s.get('summary') else '')
                         for n, s in enumerate(work['scenes']) if abs(n - position) <= 6],
                '這一場': {'標題': scene['title'], '第幾場': f'{position + 1}／{len(work["scenes"])}',
                        **self.scene_plan(work, scene)}}
        self.put_design(data, work)
        self.put_scenario(data, work, whole=True)
        if written:
            data['這一場已經寫的（草稿接在這後面）'] = (('（前面還有，這裡是最後一部分）\n' if len(written) > DRAFT_TAIL else '')
                                            + written[-DRAFT_TAIL:])
        else:
            data['這一場已經寫的（草稿接在這後面）'] = '（這一場還是空的，從頭寫起）'
        if position and len(written) < DRAFT_BEFORE:
            # How the scene before it ends: what this one goes on from, and how he writes.
            before = '\n'.join(p['zh'] for p in self.works.scene(work_id, work['scenes'][position - 1]['id'])['paragraphs'])
            if before:
                data['前一場的結尾'] = before[-DRAFT_BEFORE:]
        if pending := self.works.bible(work_id, 'open.md').strip():
            data['待確認的事'] = pending[:2000]
        if notes := self.notes(work_id):
            data['你的筆記'] = notes
        if books := self.books(work_id, [direction, written[-600:]]):
            data[BOOKS_KEY] = books
        self.put_compass(data, work_id)
        # What they just settled here is not in the bible or her notes yet: without the talk
        # she writes a scene they spent the last minutes on as if nothing had been said.
        if earlier := self.recalled(self.talk(work_id).get(scene_id, [])):
            data['這一場聊過的'] = earlier
        data['他要這一段寫什麼'] = direction or '（他沒有指定：照大綱和這一場的標題，寫接下來該發生的事）'
        if previous:
            data['上一版'] = previous
        data['本回合任務'] = TASKS['draft']
        return data

    def draft(self, work_id: str, scene_id: str, direction: str = '', previous: list[str] | None = None) -> dict:
        """A stretch of the scene written by her, to go after what it has so far: a proposal like
        a revision, in the manuscript only once he takes it."""
        if not self.lock.acquire(timeout=3):
            raise Busy()
        try:
            work = self.works.get(work_id)
            data = self.draft_data(work, self.works.scene(work_id, scene_id), direction, previous)
            deadline = time.monotonic() + WRITE_DEADLINE
            lines, texts, problem = None, [], ''
            for _ in range(2):
                if time.monotonic() >= deadline:
                    break
                try:
                    if problem:
                        data['上一次的輸出不合格'] = f'{problem}。照這個任務的格式重寫。'
                    reply = self.ask('story', json.dumps(data, ensure_ascii=False), deadline, voiced=False)
                    lines = parse_speech(reply, '你說的話', most=2)
                    texts = parse_draft(reply, listed=work.get('kind') in NOTES)
                    break
                except Cancelled:
                    raise
                except Exception as exc:
                    lines, problem = None, str(exc)
                    log.info('%s draft rejected: %s', self.who, problem)
            if lines is None:
                return {'lines': [], 'live': False, 'problem': problem or '沒有在時間內寫好'}
            lines = self.spoken(work_id, lines)
            self.keep_talk(work_id, scene_id, {'at': time.strftime('%Y-%m-%d %H:%M'), 'kind': 'draft',
                                               'user': direction or '（請她起草）', 'ids': [],
                                               'lines': [{k: l[k] for k in ('emotion', 'ja', 'zh')} for l in lines]})
            return {'lines': lines, 'live': True, 'notes': [], 'texts': texts, 'draft': True}
        finally:
            self.lock.release()

    def compare(self, work_id: str, scene_id: str) -> dict:
        """She goes through a scene he has written or changed and proposes what the bible should
        take from it: what is new as notes, what the scene contradicts as rewrites. Nothing is
        written until he accepts a card."""
        if not self.lock.acquire(timeout=3):
            raise Busy()
        try:
            work, scene = self.works.get(work_id), self.works.scene(work_id, scene_id)
            body = '\n'.join(p['zh'] for p in scene['paragraphs'])
            if not body.strip():
                raise WorkError('這一場還沒有正文。')
            pages, left = {}, SYNC_BIBLE
            for key, label in (('characters', '角色'), ('world', '世界觀'), ('timeline', '年表'), ('outline', '大綱')):
                page = self.works.bible(work_id, NOTE_FILES[key]).strip()[:left]
                if page:
                    pages[label] = page
                    left -= len(page)
            position = next((n for n, s in enumerate(work['scenes']) if s['id'] == scene_id), 0)
            data = {'現在時間': now_note(),
                    '作品': {'書名': work['title'], '全書摘要': self.works.bible(work_id, 'summary.md')[:3000]},
                    '這一場': {'標題': scene['title'], '第幾場': f'{position + 1}／{len(work["scenes"])}'},
                    '這一場的正文': body[:SYNC_SCENE] + ('\n（後面還有，這次沒有列出）' if len(body) > SYNC_SCENE else ''),
                    '設定集目前記下的': pages or '（還什麼都沒有記）',
                    '設定集每一頁現有的條目名稱': {k: [e['title'] for e in self.works.entries(work_id, n)]
                                        for k, n in NOTE_FILES.items()}}
            if notes := self.notes(work_id):
                data['你的筆記'] = notes
            data['本回合任務'] = TASKS['sync']
            deadline = time.monotonic() + WRITE_DEADLINE
            given = '\n'.join(pages.values())
            lines, cards, problem = None, [], ''
            for _ in range(2):
                if time.monotonic() >= deadline:
                    break
                try:
                    if problem:
                        data['上一次的輸出不合格'] = f'{problem}。照這個任務的格式重寫。'
                    reply = self.ask('story', json.dumps(data, ensure_ascii=False), deadline, voiced=False)
                    lines = parse_speech(reply, '你說的話', most=2)
                    fixes = self.rewrites(work_id, reply, given, most=SYNC_CARDS)
                    fixed = {(f['file'], f['title']) for f in fixes}
                    # A note that says what its entry already says, or goes to one she rewrites, is not shown.
                    said = lambda n: any(squeeze(n['body']) in squeeze(e['body'])
                                         for e in self.works.entries(work_id, NOTE_FILES[n['file']]) if e['title'] == n['title'])
                    notes = [n for n in parse_notes(reply, SYNC_CARDS) if (n['file'], n['title']) not in fixed and not said(n)]
                    cards = (fixes + notes)[:SYNC_CARDS]
                    break
                except Cancelled:
                    raise
                except Exception as exc:
                    lines, problem = None, str(exc)
                    log.info('%s reply on a scene against the bible rejected: %s', self.who, problem)
            if lines is None:
                return {'lines': [], 'live': False, 'problem': problem or '沒有在時間內寫好'}
            lines = self.spoken(work_id, lines)
            self.keep_talk(work_id, scene_id, {'at': time.strftime('%Y-%m-%d %H:%M'), 'kind': 'sync', 'user': '（對照設定集）', 'ids': [],
                                               'lines': [{k: l[k] for k in ('emotion', 'ja', 'zh')} for l in lines]})
            for card in cards:
                self.pending[card['id']] = {**card, 'work': work_id}
            return {'lines': lines, 'live': True, 'notes': cards}
        finally:
            self.lock.release()

    def entry(self, work_id: str, file: str, name: str) -> str | None:
        return next((e['body'] for e in self.works.entries(work_id, NOTE_FILES[file]) if e['title'] == name), None)

    def renamed(self, work_id: str, file: str, name: str, to: str) -> str:
        """The name she proposes for an entry that has one already, when it can take it."""
        to = to.strip()
        if file not in NOTE_FILES or file in ('open', 'core'):
            raise ValueError('<fix> 的 rename 只能用在 characters、world、timeline、outline 的條目；故事核心的條目名稱是固定的')
        if not to or to == name:
            raise ValueError('<fix> 的 rename 要寫和原本不一樣的新名稱')
        if self.entry(work_id, file, name) is None:
            raise ValueError(f'設定集的這一頁沒有「{name}」這一條，title 要照條目原本的名稱一字不差地寫')
        if self.entry(work_id, file, to) is not None:
            raise ValueError(f'設定集的這一頁已經有「{to}」這一條，不能把另一條改成同樣的名稱')
        return to

    def rewrites(self, work_id: str, reply: str, given: str, most: int = 2) -> list[dict]:
        """The entries she proposes to rewrite or to call by another name, each with what it says
        now. Only an entry whose whole text she was given is rewritten: one she rewrote from memory
        would lose what she did not see. A name alone can be changed without it."""
        found = []
        for file, name, body, more in fix_tags(reply, most):
            to = self.renamed(work_id, file, name, more['rename']) if more.get('rename') else ''
            side = next((s for s in ('before', 'after') if more.get(s)), '')
            drop = 'remove' in more
            if file not in NOTE_FILES or file == 'open' or not (body or to or side or drop) or len(body) > 2000:
                raise ValueError('<fix> 的 file 只能是 characters、world、timeline、outline、core，內容 2000 字以內')
            before = self.entry(work_id, file, name)
            if before is None:
                raise ValueError(f'設定集的這一頁沒有「{name}」這一條，<fix> 只能改已經有的條目；新的條目用 <note>')
            if (side or drop) and file == 'core':
                raise ValueError('故事核心的條目是固定的，不能搬動或刪除')
            if drop and (body or to or side):
                raise ValueError('<fix> 有 remove 時裡面留空，也不寫 rename、before、after')
            if side and (more[side] == name or self.entry(work_id, file, more[side]) is None):
                raise ValueError(f'<fix> 的 {side} 要寫同一頁另一個條目原本的名稱；這一頁沒有「{more[side]}」這一條')
            if body and before not in given:
                raise ValueError(f'「{name}」這一條的內容這次不在你手上，不能用 <fix> 改寫；在話裡說哪一句要改，請他自己到設定集改'
                                 + ('（只改名稱或只搬動的話，<fix> 裡面留空）' if to or side else ''))
            if side:
                # Already standing there: nothing to move.
                titles = [e['title'] for e in self.works.entries(work_id, NOTE_FILES[file])]
                if titles.index(name) == titles.index(more[side]) + (-1 if side == 'before' else 1):
                    side = ''
            card = {'id': uuid.uuid4().hex[:10], 'file': file, 'title': name, 'body': '' if drop else body or before, 'before': before,
                    **({'drop': True} if drop else {}), **({'rename': to} if to else {}), **({'move': {side: more[side]}} if side else {})}
            if drop or to or side or squeeze(before) != squeeze(card['body']):
                found.append(card)
        return found

    def accept_note(self, work_id: str, note_id: str) -> dict:
        note = self.pending.get(note_id)
        if not note or note['work'] != work_id or 'open' in note:
            raise KeyError(note_id)
        if 'before' in note:
            # A rewrite takes the place of what she read: not of what he has changed since.
            now = next((e['body'] for e in self.works.entries(work_id, NOTE_FILES[note['file']])
                        if e['title'] == note['title']), None)
            self.pending.pop(note_id, None)
            if now != note['before']:
                raise WorkError(f'「{note["title"]}」在{self.cfg["character_name"]}提議之後改過了，請她再提一次。')
            if note.get('drop'):
                self.works.remove_entry(work_id, NOTE_FILES[note['file']], note['title'])
                return {'ok': True}
            if note['body'] != now:
                self.works.set_entry(work_id, NOTE_FILES[note['file']], note['title'], note['body'])
            if note.get('move'):
                try:
                    self.works.place_entry(work_id, NOTE_FILES[note['file']], note['title'], **note['move'])
                except KeyError:
                    raise WorkError('要排在旁邊的那一條已經不在了，請她再提一次。')
            if note.get('rename'):
                self.works.rename_entry(work_id, NOTE_FILES[note['file']], note['title'], note['rename'])
            return {'ok': True}
        # A new entry of the outline that carries a beat goes where that beat falls, not at the end.
        mark = BEAT_LINE.search(note['body']) if note['file'] == 'outline' else None
        titles = [e['title'] for e in self.works.entries(work_id, NOTE_FILES[note['file']])]
        (side, beside), = (note.get('move') or {'': ''}).items()
        if side and beside in titles and note['title'] not in titles:
            # A new entry goes where she said: ahead of that one, or behind it.
            ahead = beside if side == 'before' else next(iter(titles[titles.index(beside) + 1:]), None)
            self.works.set_entry(work_id, NOTE_FILES[note['file']], note['title'], note['body'], before=ahead)
        elif mark and (before := self.outline_before(work_id, note['title'], mark[1])):
            self.works.set_entry(work_id, 'outline.md', note['title'], note['body'], before=before)
        else:
            # An open question that sits in a part of the manuscript says so where it is kept,
            # so that it can still be taken there when he comes back to it.
            where = f'\n{OPEN_PART}{note["part"]}' if note['file'] == 'open' and note.get('part') else ''
            self.works.add_entry(work_id, NOTE_FILES[note['file']], note['title'], note['body'] + where)
            if note.get('play'):
                self.works.reviews(work_id, note['play'], taken=note['title'])
        self.pending.pop(note_id, None)
        return {'ok': True}

    def update_notes(self, work_id: str):
        """Her notes on the work, rewritten from the old ones and the talk since."""
        try:
            talk = self.talk(work_id)
            recent = sorted((r for key, rows in talk.items() if isinstance(rows, list) for r in rows),
                            key=lambda r: r.get('at', ''))[-NOTES_EVERY * 2:]
            title = self.works.get(work_id)['title']
            edits = self.notes_edits.get(work_id, 0)
            # The older half was read last time: it is there for the thread, not to be told again.
            old = len(recent) - NOTES_EVERY
            data = {'作品': title, '你原本的筆記': self.notes(work_id),
                    '新的對話': [{'日期': str(r.get('at', ''))[:10], **self.said(r),
                              **({'先前整理過': True} if i < old else {})}
                             for i, r in enumerate(recent)], '本回合任務': TASKS['notes']}
            text = self.ask('talk', json.dumps(data, ensure_ascii=False), time.monotonic() + TALK_DEADLINE, voiced=True)
            text, about = split_about(text, time.strftime('%Y-%m-%d'))
            if 20 <= len(text) <= NOTES_LIMIT * 2:
                with self.files:
                    # What he saved or cleared by hand while she was writing stays as he left it.
                    if self.notes_edits.get(work_id, 0) == edits:
                        atomic_write(self.folder(work_id) / 'notes.md', text[:NOTES_LIMIT] + '\n')
        except Exception:
            log.warning('%s notes on %s left as they were', self.who, work_id, exc_info=True)
            return
        try:
            self.share_with_talk(title, about)
        except Exception:
            log.warning('%s kept what he said at the desk out of her talk memory', self.who, exc_info=True)

    def share_with_talk(self, title: str, about: str):
        """What he said of himself over the manuscript goes into her talk memory, the way a book
        talk's small talk does. Only when her notes call found any: most stretches have none."""
        talk = self.small_talk()
        memory = getattr(talk, 'memory', None)
        if not about or memory is None:
            return
        with talk._memory_lock:
            notes, revision, _, _ = memory.snapshot()
            prompt = ('目前日期：' + time.strftime('%Y-%m-%d') + '\n\n<現有筆記>\n' + notes
                      + '\n</現有筆記>\n\n<新對話>\n' + about + '\n</新對話>')
            system = memory.system + TO_TALK.format(title=title)
            say = lambda prompt: speak_once(self.providers, self.claude, self.who, 'talk', system, prompt,
                                            MEMORY_DEADLINE, voiced=False)
            text = say(prompt)
            if shorter := memory.shorten(text):
                text = say(shorter)
            text = text.strip()
            # Nothing personal after all: an empty memory stays empty.
            if notes or re.sub(r'^## .*$|（暫無）|\s', '', text, flags=re.M):
                memory.save(text, expected=revision)
