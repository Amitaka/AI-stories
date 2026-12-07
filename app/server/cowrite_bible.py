"""一起寫故事: putting the bible in order from the manuscript, and the books referred to made into cards.

Both are long jobs of many calls, run one at a time and stopped from the page."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from cowrite_store import WorkError
from discuss import furthest
from provider_runner import Cancelled
from reading import ReadingLog
from storage import atomic_json
from cowrite_text import (BUILD_DEADLINE, Busy, CARD_CHUNK, CARD_LIMIT, CARD_TAG, ENTRY_TAG, NOTE_FILES,
                          REFERENCE_CHUNK, SPACE, SUMMARY_CHUNK, SUMMARY_TAG, TASKS, glossary_rows, log)


class BibleBuild:
    """Mixed into Cowrite (cowrite.py), which keeps what these methods use of `self`."""

    # ---- the bible -------------------------------------------------------------------------
    def job(self, work_id: str) -> dict:
        return {k: v for k, v in self.jobs.get(work_id, {'state': 'idle'}).items() if k != 'cancel'}


    def build(self, work_id: str) -> dict:
        self.works.get(work_id)
        job = self.jobs.get(work_id)
        if job and job['state'] == 'running':
            return self.job(work_id)
        job = self.jobs[work_id] = {'state': 'running', 'kind': 'bible', 'step': '準備中', 'done': 0, 'total': 0,
                                    'problems': [], 'cancel': threading.Event()}
        threading.Thread(target=self._build, args=(work_id, job), daemon=True, name=f'cowrite-build-{self.who}').start()
        return self.job(work_id)


    def stop_build(self, work_id: str):
        job = self.jobs.get(work_id)
        if job and job['state'] == 'running':
            job['cancel'].set()
            runner = self.runner
            if runner:
                runner.stop()


    # ---- books referred to -------------------------------------------------------------------
    def heard(self, story_id: str):
        """(the book on her own shelf, how many of its lines the listener has heard); (None, 0)
        when it is not on her shelf."""
        try:
            story = self.library.get(story_id) if self.library is not None else None
        except Exception:
            story = None
        if story is None:
            return None, 0
        return story, furthest(story, ReadingLog(Path(self.cfg['stories_dir'])).told(story.id)) + 1


    def shelf(self, work_id: str) -> list[dict]:
        """Her own books that could be referred to: the ones he has heard some of."""
        taken = {r['id'] for r in self.works.refs(work_id)}
        rows = []
        for ident in (self.library.ids() if self.library is not None else []):
            story, limit = self.heard(ident)
            if story is not None and ident not in taken and limit > 0 and not story.meta.get('cowrite'):
                rows.append({'id': ident, 'title': str(story.meta.get('title') or ident)})
        return sorted(rows, key=lambda r: r['id'], reverse=True)


    def ref_view(self, work_id: str) -> list[dict]:
        rows = []
        starting = {(r['id'], r['owner']) for r in self.works.default_refs()}
        for row in self.works.refs(work_id):
            # The book is on the shelf of whoever it was taken from; another's book of the same
            # folder name is a different book.
            story, limit = self.heard(row['id']) if row.get('owner') == self.who else (None, 0)
            rows.append({**row, 'note': self.book_note(row['id']) if row.get('owner') == self.who else {},
                         'text': self.works.ref_text(work_id, row['id']),
                         'default': (row['id'], row.get('owner', '')) in starting,
                         'cards': len(self.works.ref_cards(work_id, row['id'])),
                         'fresh': self.works.fresh_cards(work_id, row['id']),
                         'here': story is not None, 'waiting': limit > row['upto'],
                         'unheard': story is not None and limit < len(story.segments)})
        return rows


    def add_ref(self, work_id: str, story_id: str) -> dict:
        story, limit = self.heard(story_id)
        if story is None:
            raise KeyError(story_id)
        if limit <= 0:
            raise WorkError('這本書還沒聽過，先聽一段再拿來參考。')
        source = story.meta.get('source') if isinstance(story.meta.get('source'), dict) else {}
        return self.works.add_ref(work_id, story_id, str(story.meta.get('title') or story_id),
                                  str(source.get('author') or ''), self.who, self.cfg['character_name'])


    def build_refs(self, work_id: str, ref_id: str) -> dict:
        """She goes through the part of the book he has heard that is not in cards yet."""
        row = next((r for r in self.works.refs(work_id) if r['id'] == ref_id), None)
        if row is None:
            raise KeyError(ref_id)
        job = self.jobs.get(work_id)
        if job and job['state'] == 'running':
            raise Busy()
        story, limit = self.heard(ref_id) if row.get('owner') == self.who else (None, 0)
        if row.get('kind') == 'compendium':
            raise WorkError('圖鑑的卡片是現成的，不用請她整理。')
        if story is None:
            raise WorkError(f'這本書在{row.get("owner_name") or "別人"}的書架上，要請她整理。')
        if limit <= row['upto']:
            raise WorkError('聽過的部分都整理好了；再往下聽，就能請她整理新的部分。')
        job = self.jobs[work_id] = {'state': 'running', 'kind': 'refs', 'step': '準備中', 'done': 0, 'total': 0,
                                    'problems': [], 'cancel': threading.Event()}
        threading.Thread(target=self._cards, args=(work_id, row, story, limit, job), daemon=True,
                         name=f'cowrite-refs-{self.who}').start()
        return self.job(work_id)


    def _cards(self, work_id: str, row: dict, story, limit: int, job: dict):
        try:
            chunks, part, size = [], [], 0
            for seg in story.segments[row['upto']:limit]:
                # A new chapter starts a new call once the one in hand is half full.
                if part and (size + len(seg.zh) > CARD_CHUNK or (seg.heading and size > CARD_CHUNK // 2)):
                    chunks.append(part)
                    part, size = [], 0
                part.append(seg)
                size += len(seg.zh)
            if part:
                chunks.append(part)
            job['total'] = len(chunks)
            for n, part in enumerate(chunks, 1):
                if job['cancel'].is_set():
                    raise Cancelled()
                job['step'] = f'整理參考卡 {n}／{len(chunks)}（{row["title"]}）'
                chapter = next((s.heading['zh'] for s in reversed(story.segments[:part[0].index + 1]) if s.heading), '')
                text = '\n'.join((f'# {s.heading["zh"]}\n' if s.heading else '') + s.zh for s in part)
                data = {'參考書': {'書名': row['title'], '作者': row.get('author', ''), '這一段在哪一章': chapter},
                        '已經有的卡片': [c['title'] for c in self.works.ref_cards(work_id, row['id'])],
                        '這一段的內容': text, '本回合任務': TASKS['cards']}
                reply = self.ask('story', json.dumps(data, ensure_ascii=False), time.monotonic() + BUILD_DEADLINE, voiced=False)
                found = [(t.strip(), b.strip()[:CARD_LIMIT]) for t, b in CARD_TAG.findall(reply) if t.strip() and b.strip()]
                if not found and '<none' not in reply:
                    # This part stays unread, so the next time starts from it again.
                    raise ValueError('沒有寫出任何卡片')
                self.works.add_cards(work_id, row['id'], found, part[-1].index + 1)
                job['done'] = n
            job['state'], job['step'] = 'done', '整理好了'
        except Cancelled:
            job['state'], job['step'] = 'stopped', '停下來了'
        except Exception as exc:
            log.warning('%s could not make cards of %s for %s', self.who, row['id'], work_id, exc_info=True)
            job['state'], job['step'] = 'error', str(exc)


    def _step(self, job: dict, step: str, call):
        """One call of the build. A call that fails is noted and the rest goes on."""
        if job['cancel'].is_set():
            raise Cancelled()
        job['step'] = step
        try:
            call()
        except Cancelled:
            raise
        except Exception as exc:
            log.warning('%s: %s failed: %s', self.who, step, exc)
            job['problems'].append(f'{step}：{exc}')
        job['done'] += 1


    def _build(self, work_id: str, job: dict):
        works = self.works
        try:
            work = works.get(work_id)
            chunks = []
            for source in works.sources(work_id):
                if source.get('kind') != 'reference' or source.get('built'):
                    continue
                part, size = [], 0
                for line in works.source_lines(work_id, source['name']):
                    if part and size + len(line) > REFERENCE_CHUNK:
                        chunks.append((source['name'], '\n'.join(part)))
                        part, size = [], 0
                    part.append(line)
                    size += len(line)
                if part:
                    chunks.append((source['name'], '\n'.join(part)))
            scenes = [works.scene(work_id, s['id']) for s in work['scenes'] if not s.get('summary')]
            batches, batch, size = [], [], 0
            for scene in scenes:
                length = sum(len(p['zh']) for p in scene['paragraphs'])
                if not length:
                    continue
                if batch and size + length > SUMMARY_CHUNK:
                    batches.append(batch)
                    batch, size = [], 0
                batch.append(scene)
                size += length
            if batch:
                batches.append(batch)
            want_names = 'ja' in work['target'] and not glossary_rows(works.glossary(work_id))
            job['total'] = len(chunks) + len(batches) + 1 + (1 if want_names else 0)
            names = sorted({name for name, _ in chunks})
            for n, (name, text) in enumerate(chunks, 1):
                self._step(job, f'整理設定資料 {n}／{len(chunks)}（{name}）', lambda text=text: self._entries(work, text))
            if not any(p.startswith('整理設定資料') for p in job['problems']):
                self._mark_built(work_id, names)
            for n, batch in enumerate(batches, 1):
                self._step(job, f'寫場景摘要 {n}／{len(batches)}', lambda batch=batch: self._summaries(work, batch))
            self._step(job, '寫全書摘要', lambda: self._book(work_id))
            if want_names:
                self._step(job, '提出名字的日文寫法', lambda: self.propose_names(work_id))
            job['state'], job['step'] = 'done', '整理好了'
        except Cancelled:
            job['state'], job['step'] = 'stopped', '停下來了'
        except Exception as exc:
            log.warning('%s could not put the bible of %s in order', self.who, work_id, exc_info=True)
            job['state'], job['step'] = 'error', str(exc)


    def _mark_built(self, work_id: str, names: list[str]):
        """Sources already put into entries are not gone through again on the next build."""
        path = self.works.root / work_id / 'work.json'
        with self.works.lock:
            data = json.loads(path.read_text(encoding='utf-8'))
            for source in data.get('sources', []):
                if source['name'] in names:
                    source['built'] = True
            atomic_json(path, data, indent=1)


    def _entries(self, work: dict, text: str):
        work_id = work['id']
        have = {key: [e['title'] for e in self.works.entries(work_id, name)] for key, name in NOTE_FILES.items()}
        data = {'作品': work['title'], '已經有的條目': {k: v for k, v in have.items() if v}, '設定資料': text,
                '本回合任務': TASKS['entries']}
        reply = self.ask('story', json.dumps(data, ensure_ascii=False), time.monotonic() + BUILD_DEADLINE, voiced=False)
        found = ENTRY_TAG.findall(reply)
        if not found and '<none' not in reply:
            raise ValueError('沒有寫出任何條目')
        for file, title, body in found:
            if file in NOTE_FILES and title.strip() and body.strip():
                self.works.add_entry(work_id, NOTE_FILES[file], title.strip(), body.strip())


    def _summaries(self, work: dict, scenes: list[dict]):
        data = {'作品': work['title'],
                '要摘要的場景': [{'編號': s['id'], '標題': s['title'], '內文': '\n'.join(p['zh'] for p in s['paragraphs'])}
                           for s in scenes],
                '本回合任務': TASKS['summaries']}
        reply = self.ask('story', json.dumps(data, ensure_ascii=False), time.monotonic() + BUILD_DEADLINE, voiced=False)
        wanted = {s['id'] for s in scenes}
        found = {ident: SPACE.sub(' ', body).strip() for ident, body in SUMMARY_TAG.findall(reply) if ident in wanted}
        if not found:
            raise ValueError('沒有寫出任何摘要')
        for ident, body in found.items():
            if body:
                self.works.set_summary(work['id'], ident, body[:400])


    def _book(self, work_id: str):
        work = self.works.get(work_id)
        rows = [f'{s["title"]}：{s["summary"]}' for s in work['scenes'] if s.get('summary')]
        if not rows:
            return
        data = {'作品': work['title'], '各場景摘要': rows, '本回合任務': TASKS['book']}
        reply = self.ask('story', json.dumps(data, ensure_ascii=False), time.monotonic() + BUILD_DEADLINE, voiced=False)
        text = reply.strip()
        if len(text) < 80:
            raise ValueError('全書摘要太短')
        self.works.write_bible(work_id, 'summary.md', text[:4000] + '\n')
