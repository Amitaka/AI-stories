"""一起寫故事: the Japanese version. Paragraphs translated as they are heard, the names and the scene titles."""
from __future__ import annotations

import json
import time
from pathlib import Path

from cowrite_store import WorkError, text_hash
from provider_runner import Cancelled
from reply_format import check_spoken
from storage import atomic_json
from cowrite_text import (Busy, READ_BUDGET, SPACE, TASKS, TITLES_DEADLINE, TITLE_TAG, WRITE_DEADLINE, glossary_rows,
                          log, manuscript, parse_translation, spoken_text)


class Japanese:
    """Mixed into Cowrite (cowrite.py), which keeps what these methods use of `self`."""

    # ---- reading aloud --------------------------------------------------------------------
    def pairs_path(self, work_id: str, scene_id: str) -> Path:
        return self.works.root / work_id / 'lines' / f'{scene_id}.json'


    def pairs(self, work_id: str, scene_id: str) -> dict:
        try:
            data = json.loads(self.pairs_path(work_id, scene_id).read_text(encoding='utf-8'))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}


    def ready(self, paragraph: dict, pairs: dict) -> list | None:
        """The paragraph's lines when its Japanese is of the Chinese it has now."""
        kept = pairs.get(paragraph['id'])
        if paragraph.get('ja_state') == 'fresh' and kept and kept.get('of') == text_hash(paragraph['zh']):
            return kept['pairs']
        return None


    def translate(self, work: dict, scene: dict, batch: list[dict], deadline: float) -> dict:
        wanted = {p['id']: p['zh'] for p in batch}
        text = scene['title'] + '\n' + '\n'.join(p['zh'] for p in scene['paragraphs'])
        index = {p['id']: n for n, p in enumerate(scene['paragraphs'])}
        first = index[batch[0]['id']]
        before = [p for p in scene['paragraphs'][max(0, first - 3):first]]
        data = {'作品': {'書名': work['title']}, '場景': scene['title'],
                '前面幾段（只供接續語氣，不要譯）': [{'原文': p['zh'], '日文': p.get('ja', '') if p.get('ja_state') == 'fresh' else ''}
                                        for p in before],
                '要譯的段落': [f'{p["id"]} {p["zh"]}' for p in batch]}
        if relevant := self.works.relevant(work['id'], '\n'.join(wanted.values()), 2500):
            data['設定'] = relevant
        if names := self.names(work['id'], text):
            data['名字的日文寫法（括號裡是念法，日文行只寫括號前面的寫法）'] = names
        data['本回合任務'] = TASKS['read']
        problem = ''
        for _ in range(2):
            if problem:
                data['上一次的輸出不合格'] = f'{problem}。照格式重寫全部段落。'
            try:
                return parse_translation(self.ask('story', json.dumps(data, ensure_ascii=False), deadline, voiced=False), wanted,
                                         glossary_rows(self.works.glossary(work['id'])))
            except Cancelled:
                raise
            except ValueError as exc:
                problem = str(exc)
                log.info('%s translation rejected: %s', self.who, problem)
                if time.monotonic() >= deadline:
                    break
        raise ValueError(problem or '沒有在時間內譯好')


    def read(self, work_id: str, scene_id: str, ids: list[str]) -> dict:
        """The lines of the leading paragraphs that are ready to be heard, translating as many of
        the ones that are not as fit one call. `rest` is what to ask for next."""
        work, scene = self.works.get(work_id), self.works.scene(work_id, scene_id)
        by_id = {p['id']: p for p in scene['paragraphs']}
        ids = [i for i in ids if i in by_id]
        if not ids:
            raise WorkError('沒有可以唸的段落。')
        if 'ja' in work['target'] and not glossary_rows(self.works.glossary(work_id)) \
                and not self.state().get('names_skipped', {}).get(work_id):
            return {'lines': [], 'rest': ids, 'need': 'glossary'}
        pairs = self.pairs(work_id, scene_id)
        todo, size = [], 0
        for ident in ids:
            if self.ready(by_id[ident], pairs) is None:
                if todo and size + len(by_id[ident]['zh']) > READ_BUDGET:
                    break
                todo.append(by_id[ident])
                size += len(by_id[ident]['zh'])
        if todo:
            if not self.lock.acquire(timeout=3):
                raise Busy()
            try:
                found = self.translate(work, scene, todo, time.monotonic() + WRITE_DEADLINE)
            finally:
                self.lock.release()
            with self.files:
                pairs = self.pairs(work_id, scene_id)
                for p in todo:
                    of = text_hash(p['zh'])
                    if self.works.set_ja(work_id, scene_id, p['id'], manuscript(found[p['id']]), of):
                        pairs[p['id']] = {'of': of, 'pairs': found[p['id']]}
                atomic_json(self.pairs_path(work_id, scene_id), pairs)
            scene = self.works.scene(work_id, scene_id)
            by_id = {p['id']: p for p in scene['paragraphs']}
        lines, done = [], 0
        for ident in ids:
            if ident not in by_id or (kept := self.ready(by_id[ident], pairs)) is None:
                break
            lines += self.spoken(work_id, [{'ja': ja, 'zh': zh} for ja, zh in kept], ident)
            done += 1
        return {'lines': lines, 'rest': ids[done:], 'scene': scene}


    def propose_names(self, work_id: str) -> str:
        """Her proposal for how the names are written in Japanese, saved as the glossary for the
        author to look over."""
        work = self.works.get(work_id)
        people = [e['title'] for e in self.works.entries(work_id, 'characters.md')]
        things = [e['title'] for e in self.works.entries(work_id, 'world.md')]
        # The opening of the manuscript goes with the bible: what recurs on the page and is easily
        # written two ways (a model number, a sound, a thing on a screen) is in no entry's title,
        # and with no bible yet it is where the names are.
        sample = ''
        for s in work['scenes'][:3]:
            sample += '\n'.join(p['zh'] for p in self.works.scene(work_id, s['id'])['paragraphs'])[:2500] + '\n'
        data = {'作品': work['title'], '要定寫法的名字': {'人物': people, '世界觀條目（從中挑出地名與術語）': things},
                '本回合任務': TASKS['glossary']}
        if sample.strip():
            data['稿子的開頭（從中找出人名、地名、型號代號，以及反覆出現的擬聲詞與物件）'] = sample
        reply = self.ask('story', json.dumps(data, ensure_ascii=False), time.monotonic() + WRITE_DEADLINE, voiced=False)
        start = reply.find('# 術語表')
        text = reply[start:].strip() if start >= 0 else reply.strip()
        if not glossary_rows(text):
            raise ValueError('沒有寫出名字的表格')
        self.works.write_glossary(work_id, text + '\n')
        return text


    def translate_titles(self, work_id: str) -> None:
        """The scene titles that have no Japanese yet get one, in a single reply: the Japanese
        manuscript is exported under them. What she does not give, or gives unusably, stays as it
        was and is asked for again at the next export."""
        rows = self.works.untitled(work_id)
        if not rows:
            return
        work = self.works.get(work_id)
        names = glossary_rows(self.works.glossary(work_id))
        data = {'作品': {'書名': work['title']},
                '要譯的場景標題': [{'場景': r['id'], '標題': r['title'], '這一場的摘要': r['summary']} for r in rows]}
        if listed := self.names(work_id, '\n'.join(r['title'] for r in rows)):
            data['名字的日文寫法（括號裡是念法，只寫括號前面的寫法）'] = listed
        data['本回合任務'] = TASKS['titles']
        reply = self.ask('story', json.dumps(data, ensure_ascii=False), time.monotonic() + TITLES_DEADLINE, voiced=False)
        wanted = {r['id']: r['title'] for r in rows}
        for ident, body in TITLE_TAG.findall(reply or ''):
            ja = SPACE.sub(' ', body).strip()
            if ident not in wanted or not ja:
                continue
            try:
                check_spoken([{'ja': ja, 'said': spoken_text(ja, names)}], shortest=1, longest=40)
            except ValueError as exc:
                log.info('%s scene title rejected: %s', self.who, exc)
                continue
            self.works.set_title_ja(work_id, ident, ja, text_hash(wanted.pop(ident)))
