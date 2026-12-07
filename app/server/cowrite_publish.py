"""一起寫故事: a finished work on its way out. The sheet for the posting form, the fields and the Japanese
for pixiv, and the manuscript handed to her to tell as a book."""
from __future__ import annotations

import json
import time

import cowrite_pixiv
from cowrite_store import GENRES, RATINGS, SCENARIO, WorkError, check_submission
from greetings import now_note
import kakuyomu_tags
from persona import mode_path
from provider_runner import Cancelled
from storage import atomic_json, atomic_write
from cowrite_text import (Busy, MODE, PART_CHUNK, PART_OTHERS, PART_PEOPLE, PART_TAIL, RECALL, SCENARIO_KEY,
                          SETS_MOST, SET_TAG, SHEET, SHEET_KEYS, SPACE, TASKS, WRITE_DEADLINE, log, parse_part,
                          parse_pixiv, parse_speech, parse_submission, sheet_draft, sheet_value)


class Publish:
    """Mixed into Cowrite (cowrite.py), which keeps what these methods use of `self`."""

    def sheet_data(self, work_id: str) -> dict:
        """What the story is, for writing or talking over what the posting form asks for."""
        work = self.works.get(work_id)
        scenes = [{'標題': s['title'], '摘要': s.get('summary') or ''} for s in work['scenes']]
        opening = '\n'.join(p['zh'] for p in self.works.scene(work_id, work['scenes'][0]['id'])['paragraphs'])[:2000] if work['scenes'] else ''
        data = {'作品': {'書名': work['title'], '場景數': len(scenes)},
                '全書摘要': self.works.bible(work_id, 'summary.md')[:4000],
                '故事核心': self.works.bible(work_id, 'core.md')[:2000],
                '各場景': scenes[:80], '第一場的開頭': opening,
                '可以選的類型': list(GENRES), '可以勾的分級': list(RATINGS)}
        if listed := self.names(work_id, work['title'] + data['全書摘要'] + opening):
            data['名字的日文寫法（括號裡是念法，只寫括號前面的寫法）'] = listed
        return data


    @staticmethod
    def tag_usage(draft: dict | None) -> list[dict]:
        """How the sheet's tags and its genre stand on the site, as far as he has had it looked up."""
        sheet = draft if isinstance(draft, dict) else {}
        tags = [str(t) for t in (sheet.get('tags') if isinstance(sheet.get('tags'), list) else [])][:12]
        rows = [kakuyomu_tags.known(t) for t in tags + [str(sheet.get('genre') or '')] if t]
        return [{'標籤': r['tag'], '作品數': r['works'], '常一起掛的': [t for t, _ in r['near']]} for r in rows if r]


    def propose_submission(self, work_id: str, wish: str = '', draft: dict | None = None) -> dict:
        """Her sheet for the posting form, for the author to look over: nothing is kept until he
        saves it. A reply the form would refuse is sent back once with the reason."""
        data = self.sheet_data(work_id)
        if previous := sheet_draft(draft):
            data['現在的投稿資料（他想換一版時參考，不要照抄）'] = previous
        if usage := self.tag_usage(draft):
            data['卡庫優姆上的標籤用法（他查過的；作品數是幾部作品掛這個標籤，常一起掛的是掛它的人氣作品另外掛了什麼）'] = usage
        if wish.strip():
            data['他這次的要求'] = wish.strip()[:500]
        data['本回合任務'] = TASKS['submission']
        deadline, wrong = time.monotonic() + WRITE_DEADLINE, ''
        for _ in range(2):
            if wrong:
                data['上一次被退回的原因'] = wrong
            reply = self.ask('story', json.dumps(data, ensure_ascii=False), deadline, voiced=False)
            try:
                return check_submission(parse_submission(reply or ''))
            except (ValueError, WorkError) as exc:
                wrong = str(exc)
                log.info('%s submission sheet rejected: %s', self.who, wrong)
        raise WorkError('她寫的投稿資料不合投稿頁的限制：' + wrong)


    def submission_talk(self, work_id: str, text: str, draft: dict | None) -> dict:
        """One reply of hers over the sheet as it stands in his dialog: what she thinks, and what
        she would put in a field instead, which he takes or leaves a field at a time."""
        if not self.lock.acquire(timeout=3):
            raise Busy()
        try:
            data = {'現在時間': now_note(), **self.sheet_data(work_id)}
            data['投稿資料現在的內容'] = sheet_draft(draft) or '（還沒有寫）'
            earlier = self.talk(work_id).get(SHEET, [])
            if notes := self.notes(work_id):
                data['你的筆記'] = notes
            if earlier:
                data['投稿資料聊過的'] = [self.said(r) for r in earlier[-RECALL:]]
            if usage := self.tag_usage(draft):
                data['卡庫優姆上的標籤用法（他查過的；作品數是幾部作品掛這個標籤，常一起掛的是掛它的人氣作品另外掛了什麼）'] = usage
            data['使用者現在說'] = text
            data['本回合任務'] = TASKS['sheet']
            deadline = time.monotonic() + WRITE_DEADLINE
            lines, sets, problem = None, [], ''
            for _ in range(2):
                if time.monotonic() >= deadline:
                    break
                try:
                    if problem:
                        data['上一次的輸出不合格'] = f'{problem}。照這個任務的格式重寫。'
                    reply = self.ask('story', json.dumps(data, ensure_ascii=False), deadline, voiced=False)
                    lines = parse_speech(SET_TAG.sub('', reply or ''), '你說的話', most=3)
                    sets = []
                    for name, body in SET_TAG.findall(reply or '')[:SETS_MOST]:
                        if name not in SHEET_KEYS:
                            raise ValueError('<set> 的 field 只能是 ' + '、'.join(SHEET_KEYS))
                        sets.append({'field': SHEET_KEYS[name], 'value': sheet_value(name, body)})
                    break
                except Cancelled:
                    raise
                except Exception as exc:
                    lines, problem = None, str(exc)
                    log.info('%s reply over the posting sheet rejected: %s', self.who, problem)
            if lines is None:
                return {'lines': [], 'live': False, 'problem': problem or '沒有在時間內寫好'}
            # Once he has had the tags looked up, the ones she proposes are looked up too.
            if usage:
                for row in sets:
                    if row['field'] == 'tags':
                        row['usage'] = kakuyomu_tags.survey(row['value'])
            lines = self.spoken(work_id, lines)
            self.keep_talk(work_id, SHEET, {'at': time.strftime('%Y-%m-%d %H:%M'), 'kind': 'sheet', 'user': text, 'ids': [],
                                            'lines': [{k: l[k] for k in ('emotion', 'ja', 'zh')} for l in lines]})
            return {'lines': lines, 'live': True, 'sets': sets}
        finally:
            self.lock.release()


    # ---- a scenario for pixiv ---------------------------------------------------------------
    def pixiv_view(self, work_id: str) -> dict:
        """What the dialog for posting a scenario on pixiv shows: the sheet as kept, the skills
        the scenario asks rolls of most, and which parts have Japanese of what they say now."""
        work = self.works.get(work_id)
        kept = self.works.pixiv_sheet(work_id)
        parts = self.works.scenario_parts(work_id, (kept or {}).get('edition') or '6')
        text = self.works.scenario_text(work_id)
        return {'sheet': kept, 'players': work.get('players') or None,
                'parts': [{'id': p['id'], 'title': p['title'], 'chars': sum(len(l) for l in p['lines']), 'fresh': p['fresh']} for p in parts],
                'skills': {edition: cowrite_pixiv.recommended(text, edition) for edition in cowrite_pixiv.EDITIONS},
                'editions': cowrite_pixiv.EDITIONS, 'ratings': cowrite_pixiv.RATINGS,
                'terms': [{'id': key, 'zh': zh, 'ja': ja} for key, (zh, ja) in cowrite_pixiv.TERMS.items()],
                'limits': {'title': cowrite_pixiv.TITLE_MOST, 'intro': cowrite_pixiv.INTRO_MOST, 'tag': cowrite_pixiv.TAG_MOST,
                           'tags': cowrite_pixiv.TAGS_MOST, 'caption': cowrite_pixiv.CAPTION_MOST}}


    def propose_pixiv(self, work_id: str, wish: str = '', draft: dict | None = None) -> dict:
        """The fields of pixiv's form that are hers to draft: the title, what a player may read
        of the story, where and how it is played, how long it takes, the tags. The rest is his to
        say. A reply the form would refuse is sent back once with the reason."""
        work = self.works.get(work_id)
        if work.get('kind') != SCENARIO:
            raise WorkError('這部作品不是跑團劇本。')
        text = self.works.scenario_text(work_id)
        if not text:
            raise WorkError('劇本還沒有內容。')
        edition = str((draft if isinstance(draft, dict) else self.works.pixiv_sheet(work_id) or {}).get('edition') or '6')
        data = {'作品': {'書名': work['title']}, '規則書的版本': cowrite_pixiv.EDITIONS.get(edition, cowrite_pixiv.EDITIONS['6'])}
        self.put_scenario(data, work, whole=True)
        if listed := self.names(work_id, text):
            data['名字的日文寫法（括號裡是念法，只寫括號前面的寫法）'] = listed
        if isinstance(draft, dict):
            data['現在的投稿資料（他想換一版時參考，不要照抄）'] = {
                'タイトル': str(draft.get('title') or '')[:100], 'あらすじ': str(draft.get('intro') or '')[:cowrite_pixiv.INTRO_MOST],
                '舞台': str(draft.get('stage') or '')[:60], '形式': str(draft.get('style') or '')[:60],
                'プレイ時間': str(draft.get('time') or '')[:60],
                'タグ': [str(t)[:40] for t in (draft.get('tags') if isinstance(draft.get('tags'), list) else [])][:12]}
        if wish.strip():
            data['他這次的要求'] = wish.strip()[:500]
        data['本回合任務'] = TASKS['pixiv']
        deadline, wrong = time.monotonic() + WRITE_DEADLINE, ''
        for _ in range(2):
            if wrong:
                data['上一次被退回的原因'] = wrong
            reply = self.ask('story', json.dumps(data, ensure_ascii=False), deadline, voiced=False)
            try:
                return parse_pixiv(reply or '')
            except ValueError as exc:
                wrong = str(exc)
                log.info('%s pixiv sheet rejected: %s', self.who, wrong)
        raise WorkError('她寫的投稿資料不合投稿頁的限制：' + wrong)


    def translate_part(self, work_id: str, scene_id: str, edition: str) -> dict:
        """One part of the scenario put into Japanese for pixiv, a line for a line, the skills
        under the names that edition's rulebook gives them. A long part goes a stretch at a time."""
        work = self.works.get(work_id)
        if edition not in cowrite_pixiv.EDITIONS:
            raise WorkError('規則書的版本只有第 6 版與第 7 版。')
        parts = self.works.scenario_parts(work_id, edition)
        part = next((p for p in parts if p['id'] == scene_id), None)
        if part is None:
            raise WorkError('這一節沒有內容。')
        if part['fresh']:
            return {'id': scene_id, 'fresh': True}
        chunks, size = [[]], 0
        for line in part['lines']:
            if chunks[-1] and size + len(line) > PART_CHUNK:
                chunks.append([])
                size = 0
            chunks[-1].append(line)
            size += len(line)
        people = next(('\n'.join(p['lines']) for p in parts if p['title'] == '登場人物' and p['id'] != scene_id), '')
        others, room = [], PART_OTHERS
        for other in parts:
            if other['fresh'] and other['id'] != scene_id and room > 0:
                others.append({'標題': other['title'], '日文': other['ja'][:room]})
                room -= len(other['ja'])
        heading, done = cowrite_pixiv.HEADINGS.get(part['title'], ''), []
        for number, lines in enumerate(chunks):
            data = {'作品': {'書名': work['title']}, '規則書': cowrite_pixiv.EDITIONS[edition],
                    '技能與能力的日文名稱（照這張表，不自己譯）': cowrite_pixiv.skills_table(edition),
                    '這一節': {'標題': part['title'], '要譯的行': lines}}
            if number == 0 and not heading:
                data['這一節']['標題也要譯'] = True
            data['各節在本文裡的章名（提到別的節時用這個名稱）'] = {
                p['title']: p['heading'] for p in parts if p['heading'] and p['id'] != scene_id}
            if done:
                data['這一節前面已經譯好的（接著譯，用詞照這裡）'] = '\n'.join(done)[-PART_TAIL:]
            if people:
                data['登場人物（名字的念法照這裡）'] = people[:PART_PEOPLE]
            if others:
                data['其他節已經譯好的日文（同一個東西用同一個寫法）'] = others
            if listed := self.names(work_id, '\n'.join(lines)):
                data['名字的日文寫法（括號裡是念法，只寫括號前面的寫法）'] = listed
            data[SCENARIO_KEY] = {'規則': mode_path(self.cfg, MODE).with_name('cowrite-scenario.md').read_text(encoding='utf-8')}
            data['本回合任務'] = TASKS['part']
            deadline, wrong, got = time.monotonic() + WRITE_DEADLINE, '', None
            for _ in range(2):
                if wrong:
                    data['上一次被退回的原因'] = wrong
                reply = self.ask('story', json.dumps(data, ensure_ascii=False), deadline, voiced=False)
                try:
                    got = parse_part(reply or '', lines, want_title=number == 0 and not heading)
                    break
                except ValueError as exc:
                    wrong = str(exc)
                    log.info('%s scenario part in Japanese rejected: %s', self.who, wrong)
            if got is None:
                raise WorkError(f'「{part["title"]}」這一節沒有譯好：{wrong}')
            done += got['lines']
            heading = heading or got['title']
        self.works.set_part_ja(work_id, scene_id, part['of'], '\n'.join(done), heading)
        return {'id': scene_id, 'fresh': True}


    # ---- handed to her to be told -----------------------------------------------------------
    def writer_of(self, work: dict, writer: str) -> str:
        """Which character mainly wrote the work: the one named now, the one named before, or her."""
        writer = writer or work.get('writer') or self.who
        if writer != self.who:
            try:
                known = self.cast(writer) if self.cast else None
            except Exception:
                known = None
            if known is None:
                raise WorkError('主筆要是五位人物其中一位。')
        return writer


    def hand_over(self, work_id: str, writer: str = '') -> dict:
        """The manuscript put where the originals of her books are kept, a scene a chapter, so
        that she retells it in her own words as she does a novel from a site. Handed over again,
        it replaces what was there."""
        if self.library is None:
            raise WorkError('這裡沒有書架。')
        work = self.works.get(work_id)
        writer = self.writer_of(work, writer)
        chapters = []
        for card in work['scenes']:
            scene = self.works.scene(work_id, card['id'])
            text = '\n\n'.join(p['zh'].strip() for p in scene['paragraphs'] if p['zh'].strip())
            if text:
                chapters.append((scene['title'], text))
        if not chapters:
            raise WorkError('稿子還沒有正文。')
        self.works.update(work_id, writer=writer)
        folder = self.library.root / '_sources' / f'cowrite-{work_id}'
        files = []
        for n, (title, text) in enumerate(chapters, 1):
            name = f'ch_{n:03d}.txt'
            atomic_write(folder / name, f'# 第{n}話　{title}\n\n{text}\n')
            files.append({'chapter': n, 'title': title, 'file': name, 'chars': len(SPACE.sub('', text))})
        for old in folder.glob('ch_*.txt'):
            if old.name not in {f['file'] for f in files}:
                old.unlink()
        if names := self.works.glossary(work_id).strip():
            atomic_write(folder / 'names.md', names + '\n')
        else:
            (folder / 'names.md').unlink(missing_ok=True)
        sheet = self.works.submission(work_id) or {}
        name = self.name(writer)
        atomic_json(folder / 'meta.json', {
            'site': 'cowrite', 'work_id': work_id, 'title': work['title'], 'title_ja': sheet.get('title') or '',
            'author': name, 'writer': writer, 'language': 'zh',
            # With no summary written, what the posting sheet says of the story in Chinese.
            'story': (SPACE.sub(' ', self.works.bible(work_id, 'summary.md')).strip() or (sheet.get('zh') or '').strip())[:1200],
            'genre': sheet.get('genre') or '', 'chapters': len(files),
            'total_chars': sum(f['chars'] for f in files), 'fetched_range': {'from': 1, 'to': len(files)},
            'files': files, 'names': 'names.md' if names else ''}, indent=2)
        return {'title': work['title'], 'writer': name, 'chapters': len(files), 'chars': sum(f['chars'] for f in files),
                'request': f'我想聽《{work["title"]}》，這是創作桌的作品，原文在 stories/_sources/cowrite-{work_id}/'}
