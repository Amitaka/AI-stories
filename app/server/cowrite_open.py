"""一起寫故事: the open questions of a work (open.md), talked over and settled into the bible and the manuscript."""
from __future__ import annotations

import json
import re
import time
import uuid

from cowrite_store import WorkError
from greetings import now_note
from provider_runner import Cancelled
from storage import atomic_json
from cowrite_text import (Busy, NOTE_FILES, QUOTED, RECALL, REPLACE_TAG, TASKS, WRITE_DEADLINE, fix_tags, log,
                          parse_speech)


class OpenQuestions:
    """Mixed into Cowrite (cowrite.py), which keeps what these methods use of `self`."""

    # ---- settling what is still open --------------------------------------------------------
    def open_items(self, work_id: str) -> list[dict]:
        """The entries of open.md, each with what was said about it so far."""
        talk = self.talk(work_id)
        public = lambda f: {k: f[k] for k in ('id', 'file', 'title', 'body', 'before')}
        mine = lambda e: [f for f in self.pending.values() if f.get('open') == e['title'] and f['work'] == work_id]
        work = None
        items = []
        for e in self.works.entries(work_id, 'open.md'):
            # What she last proposed for it and he has not applied yet: still there when he comes back.
            swaps = [f for f in mine(e) if 'from' in f]
            work = work or (self.works.get(work_id) if swaps else None)
            items.append({'title': e['title'], 'body': e['body'], 'talk': talk.get('open:' + e['title'], []),
                          'fixes': [public(f) for f in mine(e) if 'from' not in f],
                          'replaces': [{'id': f['id'], 'from': f['from'], 'to': f['to'],
                                        'hits': self.hits(work, f['from'])} for f in swaps]})
        return items


    def hits(self, work: dict, term: str, only: str = '') -> list[dict]:
        """Every paragraph of the manuscript and every bible entry that uses `term`, in what it
        says or in its name (`bible-name:`), with the words around its first use: what a
        replacement would touch. With `only`, the paragraphs of that one scene and nothing else."""
        def row(scene, title, ident, text):
            at = text.find(term)
            return {'scene': scene, 'title': title, 'id': ident, 'count': text.count(term),
                    'before': text[max(0, at - 16):at].replace('\n', ' '),
                    'after': text[at + len(term):at + len(term) + 16].replace('\n', ' ')}
        found = []
        for s in work['scenes']:
            if only and s['id'] != only:
                continue
            for p in self.works.scene(work['id'], s['id'])['paragraphs']:
                if term in p['zh']:
                    found.append(row(s['id'], s['title'], p['id'], p['zh']))
        for key, name in NOTE_FILES.items():
            if key != 'open' and not only:
                for e in self.works.entries(work['id'], name):
                    if term in e['body']:
                        found.append(row('bible:' + key, '設定集', e['title'], e['body']))
                    # The names of the story's heart are fixed.
                    if term in e['title'] and key != 'core':
                        found.append(row('bible-name:' + key, '設定集', e['title'], e['title']))
        return found


    def swap(self, work_id: str, term: str, new: str, skip: set[str], by: str = '', only: str = '') -> int:
        """`term` becomes `new` wherever it is used, except in the places he left out. A changed
        paragraph keeps its old text as a version, like any other edit of hers."""
        changed = 0
        # The names last: what an entry says is found by the name it had.
        for hit in sorted(self.hits(self.works.get(work_id), term, only), key=lambda h: h['scene'].startswith('bible-name:')):
            if f'{hit["scene"]}/{hit["id"]}' in skip:
                continue
            if hit['scene'].startswith('bible-name:'):
                try:
                    self.works.rename_entry(work_id, NOTE_FILES[hit['scene'][11:]], hit['id'], hit['id'].replace(term, new).strip())
                except WorkError:
                    # Another entry has that name already, or nothing would be left of this one.
                    continue
            elif hit['scene'].startswith('bible:'):
                name = NOTE_FILES[hit['scene'][6:]]
                body = next(e['body'] for e in self.works.entries(work_id, name) if e['title'] == hit['id'])
                self.works.set_entry(work_id, name, hit['id'], body.replace(term, new))
            else:
                scene = self.works.scene(work_id, hit['scene'])
                text = next(p['zh'] for p in scene['paragraphs'] if p['id'] == hit['id'])
                self.works.replace_span(work_id, hit['scene'], [hit['id']], [text.replace(term, new)], by or self.who)
            changed += 1
        return changed


    def usage(self, work: dict, text: str) -> dict:
        """How often each quoted wording of an open question occurs in the manuscript itself."""
        terms = list(dict.fromkeys(QUOTED.findall(text)))[:12]
        if not terms:
            return {}
        body = '\n'.join(p['zh'] for s in work['scenes'] for p in self.works.scene(work['id'], s['id'])['paragraphs'])
        return {term: f'正文裡出現 {body.count(term)} 次' for term in terms}


    def related(self, work_id: str, text: str) -> list[dict]:
        """The entries an open question touches, with the page each is on: these may be rewritten."""
        found = []
        # The wordings the question quotes: an entry that uses one is part of it, whatever its title.
        quoted = [t for t in dict.fromkeys(QUOTED.findall(text)) if len(t) >= 2]
        for key, name in NOTE_FILES.items():
            if key == 'open':
                continue
            for entry in self.works.entries(work_id, name):
                # A question that speaks of the chronicle or the outline is given that page to look at.
                page = (key == 'timeline' and re.search(r'編年史|年表', text)) or \
                       (key == 'outline' and re.search(r'大綱|後日談|第[一二三四五六七八九十\d]+卷', text))
                touched = page or any(n in text for n in entry['names']) or any(t in entry['body'] for t in quoted)
                if touched and sum(len(f['內容']) for f in found) < 12000:
                    found.append({'file': key, 'title': entry['title'], '內容': entry['body']})
        return found


    def settle_talk(self, work_id: str, title: str, text: str) -> dict:
        """One reply of hers about an open question: what the choice is, or, once he has decided,
        what the bible should say instead (her fixes, which he applies or not)."""
        if not self.lock.acquire(timeout=3):
            raise Busy()
        try:
            work = self.works.get(work_id)
            item = next((e for e in self.works.entries(work_id, 'open.md') if e['title'] == title), None)
            if item is None:
                raise KeyError(title)
            key = 'open:' + title
            earlier = self.talk(work_id).get(key, [])
            about = '\n'.join([title, item['body'], text] + [r.get('user', '') for r in earlier])
            data = {'現在時間': now_note(),
                    '作品': {'書名': work['title'], '全書摘要': self.works.bible(work_id, 'summary.md')[:3000]},
                    '待確認的這一條': {'標題': title, '內容': item['body']},
                    '相關的設定條目（可以用 <fix> 改寫）': self.related(work_id, about),
                    '設定集每一頁現有的條目名稱': {k: [e['title'] for e in self.works.entries(work_id, n)]
                                        for k, n in NOTE_FILES.items() if k != 'open'}}
            if usage := self.usage(work, title + '\n' + item['body']):
                data['正文裡的用法（正文是定稿，設定與大綱和它不一樣時通常以正文為準）'] = usage
            summaries = [f'{s["title"]}：{s["summary"]}' for s in work['scenes'] if s.get('summary')]
            if summaries:
                data['各場景摘要'] = summaries[:60]
            if notes := self.notes(work_id):
                data['你的筆記'] = notes
            if earlier:
                data['這一條聊過的'] = [{'使用者': r.get('user', ''), '你': ''.join(l.get('zh', '') for l in r.get('lines', []))}
                                  for r in earlier[-RECALL:]]
            data['使用者現在說'] = text or '（他剛點開這一條，還沒說話）'
            data['本回合任務'] = TASKS['open']
            deadline = time.monotonic() + WRITE_DEADLINE
            lines, fixes, swaps, problem = None, [], [], ''
            for _ in range(2):
                if time.monotonic() >= deadline:
                    break
                try:
                    if problem:
                        data['上一次的輸出不合格'] = f'{problem}。照這個任務的格式重寫。'
                    reply = self.ask('story', json.dumps(data, ensure_ascii=False), deadline, voiced=False)
                    lines = parse_speech(reply, '你說的話', most=3)
                    fixes, swaps = [], []
                    for old, new in REPLACE_TAG.findall(reply)[:4]:
                        if len(old.strip()) < 2 or old == new or old != old.strip() or new != new.strip():
                            raise ValueError('<replace> 的 from 至少兩個字、不能和 to 一樣，前後不留空白')
                        swaps.append({'id': uuid.uuid4().hex[:10], 'from': old, 'to': new})
                    for file, name, body, more in fix_tags(reply, 4):
                        rename = more.pop('rename', '')
                        if file not in NOTE_FILES or file == 'open' or not (body or rename) or more:
                            raise ValueError('<fix> 的 file 只能是 characters、world、timeline、outline，而且要有內容；定案時不搬動也不刪除條目')
                        fix = {'id': uuid.uuid4().hex[:10], 'file': file, 'title': name, 'body': body}
                        if rename:
                            fix['rename'] = self.renamed(work_id, file, fix['title'], rename)
                            fix['body'] = fix['body'] or self.entry(work_id, file, fix['title'])
                        fixes.append(fix)
                    break
                except Cancelled:
                    raise
                except Exception as exc:
                    lines, problem = None, str(exc)
                    log.info('%s reply on an open question rejected: %s', self.who, problem)
            if lines is None:
                return {'lines': [], 'live': False, 'problem': problem or '沒有在時間內寫好'}
            lines = self.spoken(work_id, lines)
            # Her newest reply stands for the question: what she proposed before it is dropped.
            for ident in [i for i, f in self.pending.items() if f.get('open') == title and f['work'] == work_id]:
                self.pending.pop(ident, None)
            for fix in fixes:
                fix['before'] = next((e['body'] for e in self.works.entries(work_id, NOTE_FILES[fix['file']])
                                      if e['title'] == fix['title']), '')
                self.pending[fix['id']] = {**fix, 'work': work_id, 'open': title}
            for swap in swaps:
                self.pending[swap['id']] = {**swap, 'work': work_id, 'open': title}
                swap['hits'] = self.hits(work, swap['from'])
            self.keep_talk(work_id, key, {'at': time.strftime('%Y-%m-%d %H:%M'), 'kind': 'open', 'user': text, 'ids': [],
                                          'lines': [{k: l[k] for k in ('emotion', 'ja', 'zh')} for l in lines]})
            return {'lines': lines, 'live': True, 'fixes': fixes, 'replaces': swaps}
        finally:
            self.lock.release()


    def settle(self, work_id: str, title: str, fix_ids: list[str], swaps: list[dict] | None = None) -> dict:
        """The question is closed: the chosen fixes are written into the bible, the chosen wordings
        are replaced through the manuscript and the bible, and it leaves open.md. `swaps`:
        [{id, skip: ['scene/paragraph', ...]}]."""
        swaps = swaps or []
        fixes = [self.pending.get(i) for i in fix_ids]
        wanted = [(self.pending.get(str(s.get('id'))), {str(k) for k in s.get('skip') or []}) for s in swaps]
        if any(f is None or f['work'] != work_id or f.get('open') != title for f in fixes + [w for w, _ in wanted]) \
                or any('from' in f for f in fixes) or any('from' not in w for w, _ in wanted):
            raise KeyError(title)
        for fix in fixes:
            self.works.set_entry(work_id, NOTE_FILES[fix['file']], fix['title'], fix['body'])
            if fix.get('rename'):
                self.works.rename_entry(work_id, NOTE_FILES[fix['file']], fix['title'], fix['rename'])
        # After her rewritten entries, so a wording she left in one of them is caught as well.
        changed = sum(self.swap(work_id, w['from'], w['to'], skip) for w, skip in wanted)
        self.works.remove_entry(work_id, 'open.md', title)
        for ident in [i for i, f in self.pending.items() if f.get('open') == title and f['work'] == work_id]:
            self.pending.pop(ident, None)
        with self.files:
            data = self.talk(work_id)
            if data.pop('open:' + title, None) is not None:
                atomic_json(self.folder(work_id) / 'talk.json', data, indent=1)
        return {'ok': True, 'left': len(self.works.entries(work_id, 'open.md')), 'changed': changed}
