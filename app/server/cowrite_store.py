"""Store manuscripts, revisions, and exports for the co-writing desk."""
from __future__ import annotations

from collections.abc import Iterable
import hashlib
import io
import json
import lzma
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
from tempfile import TemporaryDirectory
import threading
import time
import unicodedata
import uuid
import xml.etree.ElementTree as ET
import zipfile
import zlib

import cowrite_pixiv
from storage import atomic_json, atomic_write

BIBLE_FILES = ('summary.md', 'characters.md', 'world.md', 'timeline.md', 'outline.md', 'open.md', 'core.md', 'beats.md')
# How long the story is meant to be: which beat sheet it is planned on. '' while he has not said.
LENGTHS = ('', 'long', 'short')
# What a work is: a story (no `kind`), a tabletop scenario that goes to the 跑團 shelf, or the
# script of a game told through its play. The last two are written as notes: one text in
# Chinese, a part a scene, with no length to hold it to.
SCENARIO = 'scenario'
GAME = 'game'
NOTES = (SCENARIO, GAME)
PLAYERS_MOST = 6
# What checks have brought up, kept so that the next one does not go over it again.
RAISED_MOST = 40
RAISED_CHARS = 160
# A scenario starts with a blank scene for each part of trpg-scenario.md's format.
SCENARIO_PARTS = ('給玩家的導入', '真相', '登場人物', '場景', '線索鏈', '結局', '主持提醒')
# A game's script starts with the parts cowrite-game.md gives it.
GAME_PARTS = ('玩法核心', '登場人物', '箱庭', '物品與能力', '進度鏈', '插入場景', '台詞', '結局')
PARTS = {SCENARIO: SCENARIO_PARTS, GAME: GAME_PARTS}
VERSIONS = 10
MAX_SOURCE_BYTES = 20 * 1024 * 1024

_WORK_ID = re.compile(r'[0-9]{8}-[0-9a-f]{6}')
_SCENE_ID = re.compile(r's[0-9]{3}')
_PARAGRAPH_ID = re.compile(r'p[0-9a-f]{8}')
_VOLUME_ID = re.compile(r'v[0-9]{2,3}')
# A book on a character's shelf, by the name of its folder.
_REF_ID = re.compile(r'[0-9A-Za-z][0-9A-Za-z_-]{0,79}')
MAX_REFS = 16
# A collection that goes by such a name says what kind of story he is after: its cards are in
# every prompt, named or not.
COMPASS = 'compass-'
COMPASS_BUDGET = 4000
_BAD_FILENAME = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f-\x9f]')
_DEVICE = re.compile(r'(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³])', re.I)
_SECTION = re.compile(r'^## ([^\r\n]*)', re.M)
_TIME = '%Y-%m-%d %H:%M:%S'


class WorkError(ValueError):
    pass


def text_hash(text: str) -> str:
    return hashlib.sha1(text.encode('utf-8')).hexdigest()[:12]


def _lines(text: str) -> list[str]:
    return [line for part in text.splitlines() if (line := part.strip())]


def _docx_lines(file) -> list[str]:
    try:
        with zipfile.ZipFile(file) as docx:
            with docx.open('word/document.xml') as xml:
                root = ET.parse(xml).getroot()
    except (OSError, EOFError, ValueError, LookupError, RuntimeError, ET.ParseError,
            zipfile.BadZipFile, zlib.error, lzma.LZMAError) as exc:
        raise WorkError('這個 Word 檔打不開，可能不是 .docx 或檔案壞了。') from exc

    word = root.tag.split('}', 1)[0] + '}'
    body = root.find(word + 'body')
    if (word not in ('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}',
                     '{http://purl.oclc.org/ooxml/wordprocessingml/main}')
            or root.tag != word + 'document' or body is None):
        raise WorkError('這個 Word 檔打不開，可能不是 .docx 或檔案壞了。')

    paragraph, run_text = word + 'p', word + 't'
    separators = {word + 'tab': ' ', word + 'br': '\n', word + 'cr': '\n'}

    def runs(node):
        for child in node:
            if child.tag == run_text:
                yield child.text or ''
            elif child.tag in separators:
                yield separators[child.tag]
            elif child.tag != paragraph:
                yield from runs(child)

    try:
        return [line for node in body.iter(paragraph) for line in _lines(''.join(runs(node)))]
    except RecursionError as exc:
        raise WorkError('這個 Word 檔打不開，可能不是 .docx 或檔案壞了。') from exc


def _source_ext(name: str) -> str:
    suffix = Path(name).suffix.lower()
    if suffix not in ('.docx', '.txt'):
        raise WorkError('只收 .docx 和 .txt 的稿子。')
    return suffix


def _read_source(file, suffix: str) -> list[str]:
    if suffix == '.docx':
        return _docx_lines(file)
    try:
        return _lines(file.read().decode('utf-8-sig'))
    except UnicodeDecodeError as exc:
        raise WorkError('這個 .txt 不是 UTF-8 編碼，請另存成 UTF-8 再帶過來。') from exc


def read_source(path: Path) -> list[str]:
    path = Path(path)
    suffix = _source_ext(path.name)
    try:
        with path.open('rb') as file:
            return _read_source(file, suffix)
    except OSError as exc:
        raise WorkError('這個檔案讀不了。') from exc


def candidate_headings(lines: list[str]) -> list[int]:
    return [i for i, raw in enumerate(lines)
            if 0 < len(line := raw.strip()) <= 20 and line[0] not in '「『（('
            and line[-1] not in '。！？!?…」』）)，,、：:'
            and any(not c.isspace() and unicodedata.category(c)[0] not in 'PS' for c in line)]


def _checked_id(value: str, pattern: re.Pattern, message: str) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise WorkError(message)
    return value


def _device_name(name: str) -> bool:
    return bool(_DEVICE.fullmatch(name.split('.', 1)[0].rstrip()))


def _source_name(name: str) -> str:
    if (not isinstance(name, str) or not name or name.endswith(('.', ' '))
            or _BAD_FILENAME.search(name) or _device_name(name)):
        raise WorkError('這個檔名不能用，換個檔名再試一次。')
    return name


def _upload_name(filename: str) -> str:
    if not isinstance(filename, str):
        raise WorkError('這個檔名不能用，換個檔名再試一次。')
    path = PureWindowsPath(filename)
    if path.anchor or '..' in path.parts or filename.endswith(('/', '\\')):
        raise WorkError('這個檔名不能用，換個檔名再試一次。')
    return _source_name(path.name)


def _text(value: str, label: str, *, minimum: int = 0, maximum: int | None = None) -> str:
    if not isinstance(value, str):
        raise WorkError(f'{label}要是文字。')
    try:
        value.encode('utf-8')
    except UnicodeEncodeError as exc:
        raise WorkError(f'{label}要是文字。') from exc
    if len(value) < minimum:
        raise WorkError(f'{label}還沒填。')
    if maximum is not None and len(value) > maximum:
        raise WorkError(f'{label}最多 {maximum} 字。')
    return value


def _stripped(value: str, label: str, maximum: int | None = None) -> str:
    return _text(_text(value, label).strip(), label, minimum=1, maximum=maximum)


# The posting form of カクヨム: one genre, three ratings the author declares, up to eight tags.
GENRES = ('異世界ファンタジー', '現代ファンタジー', 'SF', '恋愛', 'ラブコメ', '現代ドラマ', 'ホラー', 'ミステリー',
          'エッセイ・ノンフィクション', '歴史・時代・伝奇', '創作論・評論', '詩・童話・その他')
RATINGS = ('残酷描写有り', '暴力描写有り', '性描写有り')
CATCH_MOST, TAG_MOST, TAGS_MOST = 35, 20, 8
# How far a generative AI wrote the text is the author's own to declare, as one of the tags:
# half the text or more, less than half, or only ideas, material and proofreading.
AI_TAGS = ('AI本文利用', 'AI本文一部利用', 'AI補助利用')
SUBMISSION_FILE = '投稿資料.txt'
# A scenario's sheet is for another site's form, and is kept apart from a story's.
PIXIV_SHEET = 'pixiv.json'


def part_hash(title: str, lines: list[str], edition: str) -> str:
    """What a part's Japanese is of: its title, its lines, and the edition whose names it uses."""
    return text_hash('\n'.join([edition, title, *lines]))


def _submission(data: dict) -> dict:
    """The sheet as it is kept: the limits are the form's own, so what passes can be pasted."""
    if not isinstance(data, dict):
        raise WorkError('投稿資料的格式不對。')
    genre = data.get('genre') or ''
    if genre not in GENRES:
        raise WorkError('類型要從投稿頁的十二種裡選一種。')
    ratings, tags = data.get('ratings') or [], data.get('tags') or []
    if not isinstance(ratings, list) or any(r not in RATINGS for r in ratings):
        raise WorkError('分級只有殘酷描寫、暴力描寫、性描寫三種。')
    ai = data.get('ai') or ''
    if ai not in ('',) + AI_TAGS:
        raise WorkError('AI 的使用只有本文利用、本文一部利用、補助利用三種。')
    if not isinstance(tags, list) or len(tags) + bool(ai) > TAGS_MOST:
        raise WorkError(f'標籤最多 {TAGS_MOST} 個' + ('，AI 的標籤也算一個。' if ai else '。'))
    tags = [_stripped(t, '標籤', TAG_MOST) for t in tags]
    if any(re.search(r'\s', t) for t in tags) or len(set(tags)) != len(tags):
        raise WorkError('標籤裡不能有空格，也不能重複。')
    if any(t in AI_TAGS for t in tags):
        raise WorkError('AI 的標籤從「AI 的使用」那一欄選，不寫在標籤裡。')
    return {'title': _stripped(data.get('title'), '日文書名', 100),
            'catch': _stripped(data.get('catch'), 'キャッチコピー', CATCH_MOST),
            'intro': _stripped(data.get('intro'), '紹介文', 2000),
            'genre': genre, 'ratings': [r for r in RATINGS if r in ratings], 'tags': tags, 'ai': ai,
            'zh': _text(data.get('zh') or '', '中文對照', maximum=3000).strip()}


check_submission = _submission


def submission_text(sheet: dict) -> str:
    rows = [('小説タイトル', sheet['title']), ('ジャンル', sheet['genre']), ('キャッチコピー', sheet['catch']),
            ('紹介文', sheet['intro']), ('セルフレイティング', '、'.join(sheet['ratings']) or 'なし'),
            ('タグ', '\n'.join(sheet['tags'] + ([sheet['ai']] if sheet.get('ai') else [])))]
    text = '\n\n'.join(f'【{label}】\n{value}' for label, value in rows)
    return text + (f'\n\n【中文對照】\n{sheet["zh"]}' if sheet['zh'] else '') + '\n'


def _target(target: list[str]) -> list[str]:
    if not isinstance(target, list) or not target or any(lang not in ('ja', 'zh') for lang in target):
        raise WorkError('日文稿和中文稿至少要選一種。')
    return [lang for lang in ('ja', 'zh') if lang in target]


# A row of one of a game script's tables: `- name｜field：what｜field：what`.
_ROW_MARK = re.compile(r'^[-・*][ \t]*')
_ROW_CELL = re.compile(r'^([^：:｜|]{1,20})[ \t]*[：:][ \t]*(.*)$')
UNDECIDED = '（還沒定）'


def game_rows(lines: list[str]) -> tuple[list[dict], list[str]]:
    """The lines of a part of a game's script -> the rows of its tables as the engine reads them
    (`name`, and `fields` by the names the script gives them), and the lines that are no row."""
    rows, notes = [], []
    for line in lines:
        text = line.strip()
        cells = [cell.strip() for cell in re.split(r'[｜|]', _ROW_MARK.sub('', text))]
        found = [_ROW_CELL.match(cell) for cell in cells[1:]]
        if _ROW_MARK.match(text) and cells[0] and found and all(found) and len({m[1].strip() for m in found}) == len(found):
            rows.append({'name': cells[0], 'fields': {m[1].strip(): m[2].strip() for m in found}})
        elif text:
            notes.append(text)
    return rows, notes


def _data_file(value) -> str:
    """Where a game's data is written besides the work's own folder: a .json file in a folder
    that is there (his game's project). A folder given alone gets a file name. '' is nowhere."""
    text = str(value or '').strip().strip('"').strip()
    if not text:
        return ''
    if len(text) > 400:
        raise WorkError('資料檔的位置太長。')
    path = Path(text)
    if not path.is_absolute():
        raise WorkError('資料檔的位置要寫完整路徑（例如 D:\\MyGame\\data\\game_data.json）。')
    if path.is_dir():
        path = path / 'game_data.json'
    if path.suffix.lower() != '.json':
        raise WorkError('資料檔的檔名要以 .json 結尾；只給資料夾的話會用 game_data.json。')
    if not path.parent.is_dir():
        raise WorkError(f'找不到這個資料夾：{path.parent}')
    return str(path)


def _players(value) -> dict:
    """How many investigators a scenario is for: one number or a range. Nothing is not decided yet."""
    if not value:
        return {}
    if (not isinstance(value, dict) or type(value.get('min')) is not int or type(value.get('max')) is not int
            or not 1 <= value['min'] <= value['max'] <= PLAYERS_MOST):
        raise WorkError(f'探索者人數是 1 到 {PLAYERS_MOST} 位，可以是一個範圍。')
    return {'min': value['min'], 'max': value['max']}


def _length(length: str) -> str:
    if length not in LENGTHS:
        raise WorkError('篇幅只能是長篇或短篇。')
    return length


class _FileBytes(str):
    """Pass original bytes through the text writer's UTF-8 encoding step."""

    def __new__(cls, data: bytes):
        instance = super().__new__(cls, '')
        instance.data = data
        return instance

    def encode(self, encoding='utf-8', errors='strict') -> bytes:
        return self.data


def _write_file(path: Path, data: dict | str | bytes) -> None:
    if isinstance(data, dict):
        atomic_json(path, data, indent=1)
    else:
        atomic_write(path, _FileBytes(data) if isinstance(data, bytes) else data)


def _new_scene(scene_id: str, title: str, source: str) -> dict:
    return {'id': scene_id, 'title': title, 'source': source, 'summary': '',
            'paragraphs': [], 'removed': []}


def _next_scene(work: dict) -> str:
    number = work['next_scene']
    if number > 999:
        raise WorkError('這份稿子的場景已經滿 999 個了。')
    work['next_scene'] += 1
    return f's{number:03d}'


def _volumes(work: dict) -> list[dict]:
    """Volumes in manuscript order. A volume runs from its first scene up to the next volume's first."""
    scenes = work['scenes']
    if not scenes:
        return []
    place = {ident: index for index, ident in enumerate(scenes)}
    rows = sorted((dict(row) for row in work.get('volumes') or [] if row.get('first') in place),
                  key=lambda row: place[row['first']])
    if not rows:
        # A work from before volumes is one volume named after its first manuscript file.
        stem = next((Path(row['name']).stem for row in work['sources'] if row.get('kind') == 'text'), '')
        rows = [{'id': 'v01', 'title': stem[:40] or '第一卷'}]
    rows[0]['first'] = scenes[0]
    return rows


def _volume_id(rows: list[dict]) -> str:
    number = max((int(row['id'][1:]) for row in rows), default=0) + 1
    if number > 999:
        raise WorkError('這份稿子的卷已經滿 999 卷了。')
    return f'v{number:02d}'


def _volume_view(work: dict) -> list[dict]:
    rows = _volumes(work)
    starts = [work['scenes'].index(row['first']) for row in rows] + [len(work['scenes'])]
    return [{**row, 'scenes': end - start} for row, start, end in zip(rows, starts, starts[1:])]


def _new_paragraph(text: str, used: set[str]) -> dict:
    while (ident := 'p' + uuid.uuid4().hex[:8]) in used:
        pass
    used.add(ident)
    return {'id': ident, 'zh': text, 'ja': '', 'ja_of': '', 'versions': []}


def _paragraph_ids(scene: dict) -> set[str]:
    return {p['id'] for p in scene['paragraphs'] + scene['removed']}


def _paragraph_index(paragraphs: list[dict], ident: str) -> int:
    _checked_id(ident, _PARAGRAPH_ID, '段落編號無效。')
    for index, paragraph in enumerate(paragraphs):
        if paragraph['id'] == ident:
            return index
    raise KeyError(ident)


def _ja_state(paragraph: dict) -> str:
    if not paragraph['ja']:
        return 'none'
    return 'fresh' if paragraph['ja_of'] == text_hash(paragraph['zh']) else 'stale'


def _title_ja(scene: dict) -> str:
    """The scene's title in Japanese, when it is of the title the scene has now."""
    return scene.get('title_ja') or '' if scene.get('title_ja_of') == text_hash(scene['title']) else ''


def _scene_view(scene: dict) -> dict:
    return {**scene, 'title_ja': _title_ja(scene),
            **{key: [{**p, 'ja_state': _ja_state(p)} for p in scene[key]] for key in ('paragraphs', 'removed')}}


def _chars(text: str) -> int:
    """The length a manuscript is counted in: every character but the spaces and line breaks."""
    return sum(not c.isspace() for c in text)


def _lengths(scene: dict) -> dict:
    """How long a scene is: its Chinese, the Japanese it has, and the Chinese that Japanese stands for."""
    done = [p for p in scene['paragraphs'] if _ja_state(p) == 'fresh']
    return {'zh': sum(_chars(p['zh']) for p in scene['paragraphs']),
            'ja': sum(_chars(p['ja']) for p in done), 'zh_ja': sum(_chars(p['zh']) for p in done)}


def _scene_card(scene: dict) -> dict:
    return {'id': scene['id'], 'title': scene['title'], 'summary': scene['summary'],
            'paragraphs': len(scene['paragraphs']),
            'translated': sum(_ja_state(p) == 'fresh' for p in scene['paragraphs']), **_lengths(scene)}


def _set_zh(paragraph: dict, text: str, by: str) -> None:
    if paragraph['zh'] != text:
        revision = {'zh': paragraph['zh'], 'at': time.strftime('%Y-%m-%d %H:%M'), 'by': by}
        paragraph['versions'] = (paragraph['versions'] + [revision])[-VERSIONS:]
        paragraph['zh'] = text


def _remove_span(scene: dict, start: int, end: int) -> None:
    paragraphs = scene['paragraphs']
    for index in range(start, end):
        after = paragraphs[index - 1]['id'] if index else None
        scene['removed'].append({**paragraphs[index], 'after': after})
    scene['removed'] = scene['removed'][-50:]
    del paragraphs[start:end]


def _safe_title(title: str) -> str:
    return _BAD_FILENAME.sub('_', title)


def _read_notes(path: Path) -> str:
    try:
        return path.read_bytes().decode('utf-8')
    except FileNotFoundError:
        return ''


def _bible_name(name: str) -> str:
    if name not in BIBLE_FILES:
        raise WorkError('設定集沒有這一頁。')
    return name


def _entry_sections(text: str):
    headings = list(_SECTION.finditer(text))
    for index, heading in enumerate(headings):
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        yield heading, end


def _entries(text: str) -> list[dict]:
    """The `##` sections of a page: each with the names it goes by (its title and the aliases in it)."""
    entries = []
    for heading, end in _entry_sections(text):
        title = heading[1].strip()
        names = [name for part in re.split(r'[／/、，,（）()]', title) if len(name := part.strip()) >= 2]
        entries.append({'title': title, 'names': names, 'body': text[heading.end():end].strip()})
    return entries


def _with_entry(text: str, title: str, body: str) -> str:
    """`text` with `body` under the section `title`: after what that section already says, or as
    a new section at the end."""
    for heading, end in _entry_sections(text):
        if heading[1].strip() == title:
            before, after = text[:end], text[end:]
            gap = ''
            if not before.endswith(('\n\n', '\n\r\n')):
                gap = '\n' if before.endswith('\n') else '\n\n'
            return before + gap + body + '\n' + ('\n' + after if after else '')
    gap = '\n' if text and not text.endswith('\n') else ''
    return text + gap + f'## {title}\n{body}\n'


class Works:
    def __init__(self, root: Path, compendia: Path | None = None):
        self.root = Path(root).resolve()
        # Card collections that belong to no book are kept with the project, beside the works.
        self.compendia_dir = Path(compendia).resolve() if compendia else self.root.parent / 'reference' / 'compendia'
        self.lock = threading.RLock()

    @staticmethod
    def _path(folder: Path, *parts: str) -> Path:
        path = folder.joinpath(*parts)
        try:
            if path.resolve() == path:
                return path
        except RuntimeError as exc:
            raise WorkError('這份稿子的資料夾位置不對。') from exc
        raise WorkError('這份稿子的資料夾位置不對。')

    def _work(self, work_id: str) -> tuple[Path, dict]:
        _checked_id(work_id, _WORK_ID, '沒有這份稿子。')
        folder = self._path(self.root, work_id)
        try:
            work = json.loads(self._path(folder, 'work.json').read_text(encoding='utf-8'))
        except (FileNotFoundError, NotADirectoryError):
            raise KeyError(work_id) from None
        return folder, work

    def _scene_path(self, folder: Path, scene_id: str) -> Path:
        _checked_id(scene_id, _SCENE_ID, '沒有這個場景。')
        return self._path(folder, 'scenes', scene_id + '.json')

    def _read_scene(self, folder: Path, work: dict, scene_id: str) -> dict:
        path = self._scene_path(folder, scene_id)
        if scene_id not in work['scenes']:
            raise KeyError(scene_id)
        try:
            return json.loads(path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            raise KeyError(scene_id) from None

    def _commit(self, folder: Path, work: dict, files: Iterable[tuple[Path, dict | str | bytes]] = (),
                *, remove: Iterable[Path] = ()) -> None:
        # Metadata is written last. Restore earlier files if a later write fails.
        path = self._path(folder, 'work.json')
        previous = []
        try:
            for file, data in files:
                old = file.read_bytes() if file.exists() else None
                _write_file(file, data)
                previous.append((file, old))
            for file in remove:
                old = file.read_bytes()
                file.unlink()
                previous.append((file, old))
            work['updated'] = time.strftime(_TIME)
            atomic_json(path, work, indent=1)
        except Exception:
            for file, old in reversed(previous):
                if old is None:
                    file.unlink()
                else:
                    _write_file(file, old)
            raise

    def _save_scene(self, folder: Path, work: dict, scene: dict) -> dict:
        self._commit(folder, work, [(self._scene_path(folder, scene['id']), scene)])
        return _scene_view(scene)

    def _scene_cards(self, folder: Path, work: dict) -> list[dict]:
        return [_scene_card(self._read_scene(folder, work, ident)) for ident in work['scenes']]

    def list(self) -> list[dict]:
        with self.lock:
            rows = []
            if not self.root.exists():
                return rows
            for folder in sorted(self.root.iterdir()):
                if not _WORK_ID.fullmatch(folder.name) or not folder.is_dir():
                    continue
                try:
                    folder, work = self._work(folder.name)
                    row = {key: work[key] for key in ('id', 'title', 'target', 'created', 'updated')}
                    if not isinstance(row['updated'], str) or not isinstance(work['scenes'], list):
                        continue
                    cards = self._scene_cards(folder, work)
                except (OSError, ValueError, KeyError, TypeError):
                    continue
                rows.append({**row, **({'kind': work['kind']} if work.get('kind') else {}), 'scenes': len(cards), 'volumes': len(_volumes(work)),
                             'paragraphs': sum(card['paragraphs'] for card in cards),
                             'translated': sum(card['translated'] for card in cards)})
            return sorted(rows, key=lambda row: row['updated'], reverse=True)

    def create(self, title: str, target: list[str], length: str = '', kind: str = '') -> dict:
        if kind not in ('', *NOTES):
            raise WorkError('要寫的只能是故事、跑團劇本或遊戲劇本。')
        if kind:
            # Notes are read as they are written: Chinese, and no length to hold them to.
            target, length = ['zh'], ''
        title, target, length = _stripped(title, '書名', 80), _target(target), _length(length)
        with self.lock:
            today = time.strftime('%Y%m%d')
            while True:
                work_id = today + '-' + uuid.uuid4().hex[:6]
                folder = self.root / work_id
                try:
                    folder.mkdir(parents=True)
                    break
                except FileExistsError:
                    continue
            work = {'id': work_id, 'title': title, 'target': target,
                    'created': time.strftime(_TIME), 'updated': '', 'scenes': [],
                    'next_scene': 1, 'sources': []}
            if length:
                work['length'] = length
            if kind:
                work['kind'] = kind
            try:
                for name in ('source', 'scenes', 'bible', 'export', 'refs'):
                    (folder / name).mkdir()
                files = list(self._start_refs(folder, work))
                for part in PARTS.get(kind, ()):
                    ident = _next_scene(work)
                    work['scenes'].append(ident)
                    files.append((self._scene_path(folder, ident), _new_scene(ident, part, '')))
                self._commit(folder, work, files)
            except Exception:
                shutil.rmtree(folder)
                raise
            return work

    def delete(self, work_id: str) -> None:
        """The whole work leaves the shelf: manuscript, source copies, bible, reference cards and exports."""
        with self.lock:
            folder, _ = self._work(work_id)
            shutil.rmtree(folder)

    def get(self, work_id: str) -> dict:
        with self.lock:
            folder, work = self._work(work_id)
            return {**work, 'scenes': self._scene_cards(folder, work), 'volumes': _volume_view(work)}

    def update(self, work_id: str, *, title: str | None = None, target: list[str] | None = None,
               length: str | None = None, writer: str | None = None, players=None, data_file=None) -> dict:
        with self.lock:
            folder, work = self._work(work_id)
            if data_file is not None:
                # Where the engine reads a game's data from: written there too each time it is exported.
                if work.get('kind') != GAME:
                    raise WorkError('只有遊戲劇本有給引擎讀的資料檔。')
                work.pop('data_file', None)
                if place := _data_file(data_file):
                    work['data_file'] = place
            if players is not None:
                # How many investigators a scenario is for is settled while it is written, and may
                # be a range; an empty one takes the decision back.
                if work.get('kind') != SCENARIO:
                    raise WorkError('只有跑團劇本有探索者人數。')
                work.pop('players', None)
                if players := _players(players):
                    work['players'] = players
            if writer is not None:
                # Which character mainly wrote it: said when the whole work is put on a shelf.
                work['writer'] = _text(writer, '主筆', maximum=40)
            if length is not None:
                work['length'] = _length(length)
            if title is not None:
                work['title'] = _stripped(title, '書名', 80)
            if target is not None:
                work['target'] = _target(target)
            cards = self._scene_cards(folder, work)
            self._commit(folder, work)
            return {**work, 'scenes': cards, 'volumes': _volume_view(work)}

    def raised(self, work_id: str, more: list[str] | None = None) -> list[str]:
        """What the checks of this work have brought up so far, newest last; `more` adds to it.
        A check is told, so that it does not bring the same thing up again in other words."""
        with self.lock:
            folder, work = self._work(work_id)
            kept = [str(x) for x in work.get('raised') or [] if isinstance(x, str)]
            if more:
                work['raised'] = kept = [*kept, *(str(x)[:RAISED_CHARS] for x in more)][-RAISED_MOST:]
                self._commit(folder, work)
            return kept

    def reviews(self, work_id: str, key: str = '', made: dict | None = None, taken: str = '') -> dict:
        """What was said of each game played from the scenario, by the game: a game is looked back
        on once. `made` keeps the one of `key`; `taken` marks a card of it as kept by him."""
        with self.lock:
            folder, _ = self._work(work_id)
            path = self._path(folder, 'reviews.json')
            try:
                kept = json.loads(path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                kept = {}
            kept = kept if isinstance(kept, dict) else {}
            if key and made:
                kept[key] = made
            elif key and taken and key in kept:
                for card in kept[key].get('cards') or []:
                    if card.get('title') == taken:
                        card['taken'] = True
            else:
                return kept
            atomic_json(path, kept, indent=1)
            return kept

    def _find_source(self, work: dict, name: str) -> dict | None:
        key = os.path.normcase(name)
        return next((row for row in work['sources'] if os.path.normcase(row['name']) == key), None)

    def _source(self, folder: Path, work: dict, name: str) -> tuple[Path, dict]:
        row = self._find_source(work, _source_name(name))
        if row is None:
            raise KeyError(name)
        path = self._path(folder, 'source', _source_name(row['name']))
        if not path.is_file():
            raise KeyError(name)
        return path, row

    def add_source(self, work_id: str, filename: str, data: bytes) -> dict:
        name = _upload_name(filename)
        suffix = _source_ext(name)
        if not isinstance(data, bytes):
            raise WorkError('這個檔案是空的或讀不了。')
        if len(data) > MAX_SOURCE_BYTES:
            raise WorkError('這個檔案超過 20 MB，太大了。')
        with self.lock:
            folder, work = self._work(work_id)
            lines = _read_source(io.BytesIO(data), suffix)
            row = self._find_source(work, name)
            if row is None:
                row = {'name': name, 'kind': '', 'lines': 0}
                work['sources'].append(row)
            row['lines'] = len(lines)
            path = self._path(folder, 'source', _source_name(row['name']))
            self._commit(folder, work, [(path, data)])
            return {**row, 'candidates': [{'line': i, 'text': lines[i]} for i in candidate_headings(lines)],
                    'preview': lines[:5]}

    def sources(self, work_id: str) -> list[dict]:
        with self.lock:
            return self._work(work_id)[1]['sources']

    def source_lines(self, work_id: str, name: str) -> list[str]:
        with self.lock:
            folder, work = self._work(work_id)
            path, _ = self._source(folder, work, name)
            return read_source(path)

    def source_text(self, work_id: str, name: str) -> str:
        return '\n'.join(self.source_lines(work_id, name))

    def mark_reference(self, work_id: str, name: str) -> None:
        with self.lock:
            folder, work = self._work(work_id)
            _, row = self._source(folder, work, name)
            row['kind'] = 'reference'
            self._commit(folder, work)

    def _sections(self, lines: list[str], headings: list[dict], stem: str) -> list[tuple[str, list[str]]]:
        if not isinstance(headings, list):
            raise WorkError('場景標題的清單格式不對。')
        titles = {}
        for heading in headings:
            index = heading.get('line') if isinstance(heading, dict) else None
            if type(index) is not int or not 0 <= index < len(lines) or index in titles:
                raise WorkError('場景標題選到了不存在或重複的行。')
            title = _text(heading.get('title', ''), '場景標題').strip() or lines[index]
            titles[index] = _stripped(title, '場景標題', 60)
        indexes = sorted(titles)
        if not indexes:
            return [(stem, lines)]
        sections = [(stem, lines[:indexes[0]])] if indexes[0] else []
        sections.extend((titles[start], lines[start + 1:end])
                        for start, end in zip(indexes, indexes[1:] + [len(lines)]))
        return sections

    def import_scenes(self, work_id: str, name: str, headings: list[dict], replace: bool = False,
                      volume: str | None = None, volume_title: str = '') -> list[str]:
        """`volume` is 'new' for a volume of its own or a volume's id to go at that volume's end;
        left out, the scenes join the last volume. A replacement stays where the old scenes were."""
        with self.lock:
            folder, work = self._work(work_id)
            path, row = self._source(folder, work, name)
            scenes = work['scenes']
            volumes = _volumes(work)
            old = [ident for ident in scenes if self._read_scene(folder, work, ident)['source'] == row['name']]
            if old and not replace:
                raise WorkError('這份稿子之前已經放到桌上了；要用新的取代，請再確認一次。')
            sections = self._sections(read_source(path), headings, path.stem)
            new, files = [], []
            used = set()
            for title, lines in sections:
                ident = _next_scene(work)
                scene = _new_scene(ident, title, row['name'])
                scene['paragraphs'] = [_new_paragraph(line, used) for line in lines]
                new.append(ident)
                files.append((self._scene_path(folder, ident), scene))
            position = scenes.index(old[0]) if old else len(scenes)
            if old:
                for item in volumes:
                    if item['first'] == old[0]:
                        item['first'] = new[0]
            elif volume in (None, 'new'):
                if volume == 'new' or not volumes:
                    title = _text(volume_title, '卷名').strip() or path.stem
                    volumes.append({'id': _volume_id(volumes), 'title': _stripped(title[:40], '卷名'),
                                    'first': new[0]})
            else:
                index = next((i for i, item in enumerate(volumes) if item['id'] == volume), None)
                if index is None:
                    raise WorkError('沒有這一卷。')
                if index + 1 < len(volumes):
                    position = scenes.index(volumes[index + 1]['first'])
            obsolete = set(old)
            work['scenes'] = scenes[:position] + new + [ident for ident in scenes[position:] if ident not in obsolete]
            work['volumes'] = volumes
            work['volumes'] = _volumes(work)
            row['kind'] = 'text'
            self._commit(folder, work, files, remove=(self._scene_path(folder, ident) for ident in old))
            return new

    def start_volume(self, work_id: str, scene_id: str, title: str) -> list[dict]:
        """A new volume begins at this scene; the scenes after it up to the next volume go with it."""
        with self.lock:
            folder, work = self._work(work_id)
            _checked_id(scene_id, _SCENE_ID, '沒有這個場景。')
            if scene_id not in work['scenes']:
                raise KeyError(scene_id)
            title = _stripped(title, '卷名', 40)
            rows = _volumes(work)
            if any(row['first'] == scene_id for row in rows):
                raise WorkError('這一場已經是一卷的開頭了。')
            work['volumes'] = rows + [{'id': _volume_id(rows), 'title': title, 'first': scene_id}]
            work['volumes'] = _volumes(work)
            self._commit(folder, work)
            return _volume_view(work)

    def _volume(self, work: dict, volume_id: str) -> tuple[list[dict], int]:
        _checked_id(volume_id, _VOLUME_ID, '沒有這一卷。')
        rows = _volumes(work)
        for index, row in enumerate(rows):
            if row['id'] == volume_id:
                return rows, index
        raise KeyError(volume_id)

    def rename_volume(self, work_id: str, volume_id: str, title: str) -> list[dict]:
        with self.lock:
            folder, work = self._work(work_id)
            rows, index = self._volume(work, volume_id)
            rows[index]['title'] = _stripped(title, '卷名', 40)
            work['volumes'] = rows
            self._commit(folder, work)
            return _volume_view(work)

    def merge_volume(self, work_id: str, volume_id: str) -> list[dict]:
        """The volume's scenes join the volume before it."""
        with self.lock:
            folder, work = self._work(work_id)
            rows, index = self._volume(work, volume_id)
            if not index:
                raise WorkError('最前面的一卷沒有上一卷可以併。')
            del rows[index]
            work['volumes'] = rows
            self._commit(folder, work)
            return _volume_view(work)

    def scene(self, work_id: str, scene_id: str) -> dict:
        with self.lock:
            folder, work = self._work(work_id)
            return _scene_view(self._read_scene(folder, work, scene_id))

    def rename_scene(self, work_id: str, scene_id: str, title: str) -> dict:
        with self.lock:
            folder, work = self._work(work_id)
            scene = self._read_scene(folder, work, scene_id)
            scene['title'] = _stripped(title, '場景標題', 60)
            return self._save_scene(folder, work, scene)

    def plan_scene(self, work_id: str, scene_id: str, beat: str | None = None, hook: str | None = None) -> dict:
        """What the scene is for in the story's design: the beat it carries, and the hook its
        last lines leave the reader on. Either may be empty."""
        with self.lock:
            folder, work = self._work(work_id)
            scene = self._read_scene(folder, work, scene_id)
            if beat is not None:
                scene['beat'] = _text(beat, '節拍', maximum=20).strip()
            if hook is not None:
                hook = _text(hook, '引子', maximum=200).strip()
                if '\n' in hook:
                    raise WorkError('引子只能有一行。')
                scene['hook'] = hook
            return self._save_scene(folder, work, scene)

    def measures(self, work_id: str) -> list[dict]:
        """How long each scene is, in manuscript order: its Chinese, the Japanese it has, and
        the Chinese that Japanese stands for, with the beat it is marked as."""
        with self.lock:
            folder, work = self._work(work_id)
            rows = []
            for ident in work['scenes']:
                scene = self._read_scene(folder, work, ident)
                rows.append({'id': ident, 'title': scene['title'], 'beat': scene.get('beat') or '', **_lengths(scene)})
            return rows

    def reorder_scenes(self, work_id: str, order: list[str]) -> list[str]:
        with self.lock:
            folder, work = self._work(work_id)
            message = '場景的順序要剛好包含現在的每一場，不能多也不能少。'
            if not isinstance(order, list):
                raise WorkError(message)
            for ident in order:
                _checked_id(ident, _SCENE_ID, '沒有這個場景。')
            if len(order) != len(work['scenes']) or set(order) != set(work['scenes']):
                raise WorkError(message)
            work['scenes'] = list(order)
            self._commit(folder, work)
            return work['scenes']

    def move_scene(self, work_id: str, scene_id: str, up: bool) -> list[str]:
        """One place up or down. Past the edge of its volume the scene stays where it is in the
        manuscript and joins the neighbouring volume instead; a volume left empty is gone."""
        with self.lock:
            folder, work = self._work(work_id)
            _checked_id(scene_id, _SCENE_ID, '沒有這個場景。')
            scenes = work['scenes']
            if scene_id not in scenes:
                raise KeyError(scene_id)
            rows = _volumes(work)
            starts = {row['first']: row['id'] for row in rows}
            home, current = [], ''
            for ident in scenes:
                current = starts.get(ident, current)
                home.append(current)
            at = scenes.index(scene_id)
            to = at - 1 if up else at + 1
            if not 0 <= to < len(scenes):
                raise WorkError('已經是最前面的一場了。' if up else '已經是最後一場了。')
            if home[at] == home[to]:
                scenes[at], scenes[to] = scenes[to], scenes[at]
            else:
                home[at] = home[to]
            first = {}
            for ident, volume in zip(scenes, home):
                first.setdefault(volume, ident)
            work['volumes'] = [{**row, 'first': first[row['id']]} for row in rows if row['id'] in first]
            work['volumes'] = _volumes(work)
            self._commit(folder, work)
            return work['scenes']

    def set_summary(self, work_id: str, scene_id: str, text: str) -> None:
        with self.lock:
            folder, work = self._work(work_id)
            scene = self._read_scene(folder, work, scene_id)
            scene['summary'] = _text(text, '場景摘要')
            self._save_scene(folder, work, scene)

    def new_scene(self, work_id: str, title: str, after: str = '') -> str:
        """An empty scene to be written on the desk: at the end of the manuscript, or right after
        the scene `after`, in that scene's volume."""
        with self.lock:
            folder, work = self._work(work_id)
            if after:
                _checked_id(after, _SCENE_ID, '沒有這個場景。')
                if after not in work['scenes']:
                    raise KeyError(after)
            ident = _next_scene(work)
            work['scenes'].insert(work['scenes'].index(after) + 1 if after else len(work['scenes']), ident)
            self._commit(folder, work, [(self._scene_path(folder, ident),
                                         _new_scene(ident, _stripped(title, '場景標題', 60), ''))])
            return ident

    def delete_scene(self, work_id: str, scene_id: str) -> list[str]:
        """The scene leaves the manuscript with its paragraphs, their versions and its reading lines.
        A volume that began with it begins with the scene after it, or goes when that was its only scene."""
        with self.lock:
            folder, work = self._work(work_id)
            self._read_scene(folder, work, scene_id)
            scenes = work['scenes']
            rows = _volumes(work)
            after = scenes[scenes.index(scene_id) + 1:][:1]
            for row in rows:
                if row['first'] == scene_id:
                    row['first'] = after[0] if after and all(other['first'] != after[0] for other in rows) else ''
            scenes.remove(scene_id)
            work['volumes'] = rows
            work['volumes'] = _volumes(work)
            lines = self._path(folder, 'lines', scene_id + '.json')
            self._commit(folder, work, remove=[self._scene_path(folder, scene_id)] + [lines] * lines.is_file())
            return work['scenes']

    def split_scene(self, work_id: str, scene_id: str, paragraph_id: str, title: str) -> str:
        with self.lock:
            folder, work = self._work(work_id)
            scene = self._read_scene(folder, work, scene_id)
            index = _paragraph_index(scene['paragraphs'], paragraph_id)
            if not index:
                raise WorkError('第一段前面沒有東西可以切，換一段當新場景的開頭。')
            title = _stripped(title, '場景標題', 60)
            ident = _next_scene(work)
            new = _new_scene(ident, title, scene['source'])
            new['paragraphs'] = scene['paragraphs'][index:]
            del scene['paragraphs'][index:]
            work['scenes'].insert(work['scenes'].index(scene_id) + 1, ident)
            self._commit(folder, work, [(self._scene_path(folder, ident), new),
                                        (self._scene_path(folder, scene_id), scene)])
            return ident

    def replace_span(self, work_id: str, scene_id: str, ids: list[str], texts: list[str], by: str) -> dict:
        with self.lock:
            folder, work = self._work(work_id)
            scene = self._read_scene(folder, work, scene_id)
            paragraphs = scene['paragraphs']
            if not isinstance(ids, list) or not ids:
                raise WorkError('先選至少一段。')
            positions = [_paragraph_index(paragraphs, ident) for ident in ids]
            start = positions[0]
            if positions != list(range(start, start + len(ids))):
                raise WorkError('只能選連在一起的段落。')
            if not isinstance(texts, list) or not texts:
                raise WorkError('段落不能是空的。')
            texts = [_stripped(text, '段落') for text in texts]
            by = _stripped(by, '修改者')
            used = _paragraph_ids(scene)
            _set_zh(paragraphs[start], texts[0], by)
            _remove_span(scene, start + 1, start + len(ids))
            paragraphs[start + 1:start + 1] = [_new_paragraph(text, used) for text in texts[1:]]
            return self._save_scene(folder, work, scene)

    def insert_after(self, work_id: str, scene_id: str, after: str | None, text: str, by: str) -> dict:
        with self.lock:
            folder, work = self._work(work_id)
            scene = self._read_scene(folder, work, scene_id)
            paragraphs = scene['paragraphs']
            index = 0 if after is None else _paragraph_index(paragraphs, after) + 1
            text = _stripped(text, '段落')
            _stripped(by, '修改者')
            paragraphs.insert(index, _new_paragraph(text, _paragraph_ids(scene)))
            return self._save_scene(folder, work, scene)

    def append(self, work_id: str, scene_id: str, texts: list[str], by: str) -> dict:
        """New paragraphs at the end of the scene: a draft of hers he took, or his own."""
        with self.lock:
            folder, work = self._work(work_id)
            scene = self._read_scene(folder, work, scene_id)
            if not isinstance(texts, list) or not texts:
                raise WorkError('段落不能是空的。')
            texts = [_stripped(text, '段落') for text in texts]
            _stripped(by, '修改者')
            used = _paragraph_ids(scene)
            scene['paragraphs'].extend(_new_paragraph(text, used) for text in texts)
            return self._save_scene(folder, work, scene)

    def remove(self, work_id: str, scene_id: str, paragraph_id: str) -> dict:
        with self.lock:
            folder, work = self._work(work_id)
            scene = self._read_scene(folder, work, scene_id)
            index = _paragraph_index(scene['paragraphs'], paragraph_id)
            _remove_span(scene, index, index + 1)
            return self._save_scene(folder, work, scene)

    def remove_span(self, work_id: str, scene_id: str, ids: list[str]) -> dict:
        """Takes out paragraphs that stand together; each can be put back like one taken out alone."""
        with self.lock:
            folder, work = self._work(work_id)
            scene = self._read_scene(folder, work, scene_id)
            if not isinstance(ids, list) or not ids:
                raise WorkError('先選至少一段。')
            positions = [_paragraph_index(scene['paragraphs'], ident) for ident in ids]
            if positions != list(range(positions[0], positions[0] + len(ids))):
                raise WorkError('只能選連在一起的段落。')
            _remove_span(scene, positions[0], positions[0] + len(ids))
            return self._save_scene(folder, work, scene)

    def restore_removed(self, work_id: str, scene_id: str, paragraph_id: str) -> dict:
        with self.lock:
            folder, work = self._work(work_id)
            scene = self._read_scene(folder, work, scene_id)
            paragraphs = scene['paragraphs']
            index = _paragraph_index(scene['removed'], paragraph_id)
            paragraph = scene['removed'].pop(index)
            after = paragraph.pop('after', None)
            position = next((i + 1 for i, p in enumerate(paragraphs) if p['id'] == after), len(paragraphs))
            paragraphs.insert(position, paragraph)
            return self._save_scene(folder, work, scene)

    def restore_version(self, work_id: str, scene_id: str, paragraph_id: str, index: int, by: str) -> dict:
        with self.lock:
            folder, work = self._work(work_id)
            scene = self._read_scene(folder, work, scene_id)
            paragraph = scene['paragraphs'][_paragraph_index(scene['paragraphs'], paragraph_id)]
            if type(index) is not int or not 0 <= index < len(paragraph['versions']):
                raise WorkError('沒有這個版本。')
            by = _stripped(by, '修改者')
            _set_zh(paragraph, paragraph['versions'][index]['zh'], by)
            return self._save_scene(folder, work, scene)

    def set_ja(self, work_id: str, scene_id: str, paragraph_id: str, ja: str, of: str) -> bool:
        with self.lock:
            folder, work = self._work(work_id)
            scene = self._read_scene(folder, work, scene_id)
            paragraph = scene['paragraphs'][_paragraph_index(scene['paragraphs'], paragraph_id)]
            ja = _text(ja, '日文稿')
            if text_hash(paragraph['zh']) != _text(of, '譯文對應的中文雜湊'):
                return False
            paragraph.update(ja=ja, ja_of=of)
            self._save_scene(folder, work, scene)
            return True

    def expire_ja(self, work_id: str, scene_id: str, ids: list[str] | None = None) -> dict:
        """The Japanese versions in the scene (of these paragraphs, when given) are no longer of
        their Chinese, so the next reading translates them again: the names or the way of
        translating changed, the Chinese did not. The old Japanese stays on the page, marked stale,
        until the new one replaces it."""
        with self.lock:
            folder, work = self._work(work_id)
            scene = self._read_scene(folder, work, scene_id)
            for paragraph in scene['paragraphs']:
                if paragraph['ja'] and (ids is None or paragraph['id'] in ids):
                    paragraph['ja_of'] = ''
            if ids is None and scene.get('title_ja'):
                scene['title_ja_of'] = ''
            return self._save_scene(folder, work, scene)

    def untitled(self, work_id: str) -> list[dict]:
        """The scenes whose title has no Japanese of the title as it stands."""
        with self.lock:
            folder, work = self._work(work_id)
            scenes = [self._read_scene(folder, work, ident) for ident in work['scenes']]
            return [{'id': s['id'], 'title': s['title'], 'summary': s['summary']} for s in scenes if not _title_ja(s)]

    def set_title_ja(self, work_id: str, scene_id: str, ja: str, of: str) -> bool:
        """False when the scene was renamed while its title was being translated."""
        with self.lock:
            folder, work = self._work(work_id)
            scene = self._read_scene(folder, work, scene_id)
            if text_hash(scene['title']) != _text(of, '譯文對應的標題雜湊'):
                return False
            scene.update(title_ja=_stripped(ja, '標題的日文', 60), title_ja_of=of)
            self._save_scene(folder, work, scene)
            return True

    def write_title_ja(self, work_id: str, scene_id: str, ja: str) -> dict:
        """The author's own Japanese for the scene's title as it stands; empty takes it away, to be
        translated again at the next export."""
        with self.lock:
            folder, work = self._work(work_id)
            scene = self._read_scene(folder, work, scene_id)
            ja = _text(ja, '標題的日文').strip()
            if ja:
                scene.update(title_ja=_text(ja, '標題的日文', maximum=60), title_ja_of=text_hash(scene['title']))
            else:
                scene.update(title_ja='', title_ja_of='')
            return self._save_scene(folder, work, scene)

    def bible(self, work_id: str, name: str) -> str:
        with self.lock:
            folder, _ = self._work(work_id)
            return _read_notes(self._path(folder, 'bible', _bible_name(name)))

    def write_bible(self, work_id: str, name: str, text: str) -> None:
        with self.lock:
            folder, work = self._work(work_id)
            path = self._path(folder, 'bible', _bible_name(name))
            self._commit(folder, work, [(path, _text(text, '設定集', maximum=400_000))])

    def entries(self, work_id: str, name: str) -> list[dict]:
        return _entries(self.bible(work_id, name))

    def add_entry(self, work_id: str, name: str, title: str, body: str) -> None:
        if name not in BIBLE_FILES[1:]:
            raise WorkError('這一頁不能加條目。')
        title, body = _stripped(title, '條目名稱'), _text(body, '條目內容')
        if title.splitlines() != [title]:
            raise WorkError('條目的名稱只能有一行。')
        with self.lock:
            folder, work = self._work(work_id)
            path = self._path(folder, 'bible', name)
            text = _with_entry(_read_notes(path), title, body)
            self._commit(folder, work, [(path, _text(text, '設定集', maximum=400_000))])

    def move_entry(self, work_id: str, name: str, title: str, step: int) -> None:
        """The entry changes places with the one `step` before (-1) or after (1) it on its page."""
        title = _stripped(title, '條目名稱')
        with self.lock:
            folder, work = self._work(work_id)
            path = self._path(folder, 'bible', _bible_name(name))
            text = _read_notes(path)
            sections = list(_entry_sections(text))
            at = next((n for n, (heading, _) in enumerate(sections) if heading[1].strip() == title), None)
            if at is None:
                raise KeyError(title)
            to = at + (1 if step > 0 else -1)
            if not 0 <= to < len(sections):
                return
            blocks = [text[heading.start():end].rstrip() + '\n' for heading, end in sections]
            blocks[at], blocks[to] = blocks[to], blocks[at]
            self._commit(folder, work, [(path, text[:sections[0][0].start()] + '\n'.join(blocks))])

    def place_entry(self, work_id: str, name: str, title: str, before: str = '', after: str = '') -> None:
        """The entry is moved to stand ahead of the one titled `before`, or behind the one titled `after`."""
        title, mark = _stripped(title, '條目名稱'), _stripped(before or after, '條目名稱')
        with self.lock:
            folder, work = self._work(work_id)
            path = self._path(folder, 'bible', _bible_name(name))
            text = _read_notes(path)
            sections = list(_entry_sections(text))
            titles = [heading[1].strip() for heading, _ in sections]
            if title not in titles or mark not in titles or mark == title:
                raise KeyError(title)
            blocks = [text[heading.start():end].rstrip() + '\n' for heading, end in sections]
            block = blocks.pop(titles.index(title))
            titles.remove(title)
            blocks.insert(titles.index(mark) + (0 if before else 1), block)
            self._commit(folder, work, [(path, text[:sections[0][0].start()] + '\n'.join(blocks))])

    def rename_entry(self, work_id: str, name: str, title: str, to: str) -> None:
        """The entry is called `to` from now on; its body and its place stay."""
        title, to = _stripped(title, '條目名稱'), _stripped(to, '條目名稱')
        if to.splitlines() != [to]:
            raise WorkError('條目的名稱只能有一行。')
        with self.lock:
            folder, work = self._work(work_id)
            path = self._path(folder, 'bible', _bible_name(name))
            text = _read_notes(path)
            sections = list(_entry_sections(text))
            if any(heading[1].strip() == to for heading, _ in sections):
                raise WorkError(f'已經有「{to}」這一條，換一個名稱。')
            heading = next((heading for heading, _ in sections if heading[1].strip() == title), None)
            if heading is None:
                raise KeyError(title)
            self._commit(folder, work, [(path, text[:heading.start(1)] + to + text[heading.end(1):])])

    def set_entry(self, work_id: str, name: str, title: str, body: str, before: str | None = None) -> None:
        """The entry's body becomes `body`; an entry that does not exist yet is added at the end,
        or ahead of the entry titled `before`."""
        if name not in BIBLE_FILES[1:]:
            raise WorkError('這一頁不能加條目。')
        title, body = _stripped(title, '條目名稱'), _stripped(body, '條目內容')
        if title.splitlines() != [title]:
            raise WorkError('條目的名稱只能有一行。')
        with self.lock:
            folder, work = self._work(work_id)
            path = self._path(folder, 'bible', name)
            text = _read_notes(path)
            for heading, end in _entry_sections(text):
                if heading[1].strip() == title:
                    after = text[end:]
                    text = text[:heading.end()] + '\n' + body + '\n' + ('\n' + after if after else '')
                    break
            else:
                at = next((heading.start() for heading, _ in _entry_sections(text) if before and heading[1].strip() == before), None)
                if at is None:
                    gap = '' if not text or text.endswith('\n\n') else '\n' if text.endswith('\n') else '\n\n'
                    text += gap + f'## {title}\n{body}\n'
                else:
                    text = text[:at] + f'## {title}\n{body}\n\n' + text[at:]
            self._commit(folder, work, [(path, _text(text, '設定集', maximum=400_000))])

    def remove_entry(self, work_id: str, name: str, title: str) -> None:
        """Takes the entry out of the file. KeyError when there is no entry of that title."""
        if name not in BIBLE_FILES[1:]:
            raise WorkError('這一頁不能加條目。')
        title = _stripped(title, '條目名稱')
        with self.lock:
            folder, work = self._work(work_id)
            path = self._path(folder, 'bible', name)
            text = _read_notes(path)
            for heading, end in _entry_sections(text):
                if heading[1].strip() == title:
                    # The last entry gone, the page does not end on the blank line that stood before it.
                    text = text[:heading.start()] + text[end:] if text[end:] else text[:heading.start()].rstrip('\n') + '\n'
                    self._commit(folder, work, [(path, text if text.strip() else '')])
                    return
            raise KeyError(title)

    # ---- books referred to -------------------------------------------------------------------
    def refs(self, work_id: str) -> list[dict]:
        """The books this work refers to: {id, title, author, owner, owner_name, upto}."""
        with self.lock:
            return [dict(row) for row in self._work(work_id)[1].get('refs', [])]

    def _ref(self, folder: Path, work: dict, ref_id: str) -> tuple[Path, dict]:
        _checked_id(ref_id, _REF_ID, '沒有這本參考書。')
        row = next((r for r in work.get('refs', []) if r['id'] == ref_id), None)
        if row is None:
            raise KeyError(ref_id)
        return self._path(folder, 'refs', ref_id + '.md'), row

    def add_ref(self, work_id: str, ref_id: str, title: str, author: str = '', owner: str = '',
                owner_name: str = '') -> dict:
        _checked_id(ref_id, _REF_ID, '沒有這本參考書。')
        with self.lock:
            folder, work = self._work(work_id)
            rows = work.setdefault('refs', [])
            if any(r['id'] == ref_id for r in rows):
                raise WorkError('這本書已經掛在這部作品上了。')
            if len(rows) >= MAX_REFS:
                raise WorkError(f'一部作品最多掛 {MAX_REFS} 本參考書。')
            row = {'id': ref_id, 'title': _stripped(title, '書名', 120), 'author': str(author or '')[:60],
                   'owner': owner, 'owner_name': owner_name, 'upto': 0}
            # Hung before and taken away: its cards were kept, and it goes on from where it was.
            path = self._path(folder, 'refs', ref_id + '.md')
            if kept := self._unshelve(work, ref_id, owner):
                row['upto'] = int(kept.get('upto') or 0)
            rows.append(row)
            self._path(folder, 'refs').mkdir(exist_ok=True)
            # Cards left by another book of this name are not this book's.
            self._commit(folder, work, remove=[path] if kept is None and path.exists() else [])
            return dict(row)

    @staticmethod
    def _unshelve(work: dict, ref_id: str, owner: str = '') -> dict | None:
        """The row of a book taken off this work earlier, taken out of what was put by; None when
        there is none. Another character's book of the same folder name is a different book."""
        kept = next((r for r in work.get('shelved', []) if r['id'] == ref_id and r.get('owner', '') == owner), None)
        # A different book by that name leaves nothing to go on from: its cards are not this one's.
        work['shelved'] = [r for r in work.get('shelved', []) if r['id'] != ref_id]
        if not work['shelved']:
            del work['shelved']
        return kept

    # ---- card collections that are no one's book -----------------------------------------------
    def compendia(self) -> list[dict]:
        """The collections there are: [{id, title, cards}]. One file each, `# title` then the cards."""
        rows = []
        try:
            files = sorted(self.compendia_dir.glob('*.md'))
        except OSError:
            return rows
        for path in files:
            if _REF_ID.fullmatch(path.stem):
                try:
                    title, cards = self._compendium(path.stem)
                except (KeyError, OSError, ValueError):
                    continue
                rows.append({'id': path.stem, 'title': title, 'cards': len(_entries(cards))})
        return rows

    def _compendium(self, ref_id: str) -> tuple[str, str]:
        """(its title, its cards as a page)."""
        _checked_id(ref_id, _REF_ID, '沒有這本圖鑑。')
        text = _read_notes(self.compendia_dir / (ref_id + '.md'))
        first = _SECTION.search(text)
        if first is None:
            raise KeyError(ref_id)
        head = re.match(r'\ufeff?# +([^\r\n]+)', text)
        return (head[1].strip() if head else ref_id)[:120], text[first.start():]

    def add_compendium(self, work_id: str, ref_id: str) -> dict:
        """The collection is hung on the work with a copy of its cards, his to change from then on."""
        title, cards = self._compendium(ref_id)
        with self.lock:
            folder, work = self._work(work_id)
            rows = work.setdefault('refs', [])
            if any(r['id'] == ref_id for r in rows):
                raise WorkError('這本圖鑑已經掛在這部作品上了。')
            if len(rows) >= MAX_REFS:
                raise WorkError(f'一部作品最多掛 {MAX_REFS} 本參考書。')
            row = {'id': ref_id, 'title': title, 'author': '', 'owner': '', 'owner_name': '', 'upto': 0,
                   'kind': 'compendium'}
            rows.append(row)
            self._path(folder, 'refs').mkdir(exist_ok=True)
            path = self._path(folder, 'refs', ref_id + '.md')
            # The copy he had changed before taking it away is kept as he left it.
            kept = self._unshelve(work, ref_id)
            self._commit(folder, work, [] if kept and kept.get('kind') == 'compendium' and path.exists() else [(path, cards)])
            return dict(row)

    # ---- the way a book is written, as cards she is handed every time --------------------------
    @staticmethod
    def style_id(book_id: str) -> str:
        return (COMPASS + book_id)[:80]

    def put_style(self, work_id: str, book_id: str, cards: list[tuple[str, str]]) -> dict:
        """The cards on how the book `book_id` (hung on this work) is written, as a compass of
        their own beside the book's cards. Hers until he has gone over them: a draft is not handed
        to anyone. Made again, the cards are replaced."""
        with self.lock:
            folder, work = self._work(work_id)
            _, book = self._ref(folder, work, book_id)
            ident = self.style_id(book_id)
            rows = work.setdefault('refs', [])
            row = next((r for r in rows if r['id'] == ident), None)
            if row is None:
                self._unshelve(work, ident, book.get('owner', ''))
                if len(rows) >= MAX_REFS:
                    raise WorkError(f'一部作品最多掛 {MAX_REFS} 本參考書。')
                row = {'id': ident, 'title': ('寫法：' + book['title'])[:120], 'author': book.get('author', ''),
                       'owner': book.get('owner', ''), 'owner_name': book.get('owner_name', ''), 'upto': 0,
                       'kind': 'style', 'of': book_id}
                rows.append(row)
            row['draft'] = True
            text = ''.join(f"## {_stripped(title, '卡片名稱').splitlines()[0]}\n{_text(body, '卡片內容').strip()}\n\n"
                           for title, body in cards)
            self._path(folder, 'refs').mkdir(exist_ok=True)
            self._commit(folder, work, [(self._path(folder, 'refs', ident + '.md'), _text(text, '寫法卡', maximum=400_000))])
            return dict(row)

    def _fresh_cards(self, path: Path, ref_id: str) -> list[dict]:
        """The cards the collection has that the work's copy has none of by that title."""
        try:
            cards = _entries(self._compendium(ref_id)[1])
        except (KeyError, OSError, ValueError):
            return []
        have = {e['title'] for e in _entries(_read_notes(path))}
        return [e for e in cards if e['title'] not in have]

    def fresh_cards(self, work_id: str, ref_id: str) -> int:
        with self.lock:
            folder, work = self._work(work_id)
            path, row = self._ref(folder, work, ref_id)
            return len(self._fresh_cards(path, ref_id)) if row.get('kind') == 'compendium' else 0

    def sync_compendium(self, work_id: str, ref_id: str) -> int:
        """The cards the collection has gained are added to the work's copy; the cards already
        there stay as he left them. How many were added."""
        with self.lock:
            folder, work = self._work(work_id)
            path, row = self._ref(folder, work, ref_id)
            if row.get('kind') != 'compendium':
                raise WorkError('這一本不是圖鑑。')
            fresh = self._fresh_cards(path, ref_id)
            if fresh:
                text = _read_notes(path)
                for card in fresh:
                    if text and not text.endswith('\n\n'):
                        text += '\n' if text.endswith('\n') else '\n\n'
                    text += f"## {card['title']}\n{card['body']}\n"
                self._commit(folder, work, [(path, _text(text, '參考卡', maximum=400_000))])
            return len(fresh)

    # ---- books every new work starts with ------------------------------------------------------
    def default_refs(self) -> list[dict]:
        """The books a new work is given from the start: [{id, owner}]."""
        try:
            rows = json.loads((self.root / 'defaults.json').read_text(encoding='utf-8')).get('refs', [])
            return [{'id': r['id'], 'owner': r['owner']} for r in rows
                    if isinstance(r.get('owner'), str) and _REF_ID.fullmatch(r.get('id') or '')]
        except (OSError, ValueError, AttributeError, KeyError, TypeError):
            return []

    def set_default_ref(self, work_id: str, ref_id: str, on: bool) -> None:
        """Whether the book hung on this work is hung on every work made from now on."""
        with self.lock:
            folder, work = self._work(work_id)
            _, row = self._ref(folder, work, ref_id)
            rows = [r for r in self.default_refs() if (r['id'], r['owner']) != (ref_id, row.get('owner', ''))]
            if on:
                if len(rows) >= MAX_REFS:
                    raise WorkError(f'預設掛上的書最多 {MAX_REFS} 本。')
                rows.append({'id': ref_id, 'owner': row.get('owner', '')})
            atomic_json(self.root / 'defaults.json', {'refs': rows}, indent=1)

    def _start_refs(self, folder: Path, work: dict) -> list[tuple[Path, str]]:
        """The default books for a work being made, each with the cards of the work that has
        gone furthest through it: (file, text) to write, the rows already put into `work`."""
        files = []
        for want in self.default_refs():
            best, cards = None, ''
            for other in sorted(self.root.iterdir()):
                if not _WORK_ID.fullmatch(other.name) or other == folder:
                    continue
                try:
                    _, theirs = self._work(other.name)
                    row = next(r for r in theirs.get('refs', []) if (r['id'], r.get('owner', '')) == (want['id'], want['owner']))
                    if best is None or int(row.get('upto') or 0) > int(best.get('upto') or 0):
                        best, cards = dict(row), _read_notes(self._path(other, 'refs', want['id'] + '.md'))
                except (StopIteration, OSError, ValueError, KeyError, TypeError):
                    continue
            # A collection no work has yet is taken from the collection itself.
            if best is None and not want['owner']:
                try:
                    title, cards = self._compendium(want['id'])
                    best = {'id': want['id'], 'title': title, 'author': '', 'owner': '', 'owner_name': '',
                            'upto': 0, 'kind': 'compendium'}
                except (KeyError, OSError, ValueError):
                    pass
            # A book no work has any more is not hung: there is nothing left to say what it is.
            if best is not None:
                work.setdefault('refs', []).append(best)
                if cards:
                    files.append((self._path(folder, 'refs', want['id'] + '.md'), cards))
        return files

    def remove_ref(self, work_id: str, ref_id: str) -> None:
        """The book is no longer referred to and its cards are handed to no one. They are put by
        with how far she had gone through it: hung again, the book is as it was."""
        with self.lock:
            folder, work = self._work(work_id)
            path, row = self._ref(folder, work, ref_id)
            # The cards on how the book is written stay hung: they are a direction of his own now.
            work['refs'].remove(row)
            self._unshelve(work, ref_id)
            if path.exists():
                work.setdefault('shelved', []).append(row)
            self._commit(folder, work)

    def rehang_style(self, work_id: str, ref_id: str) -> dict:
        """Cards on how a book is written that were taken off this work are hung again as they
        were. They need no book hung: a book's own cards come back by hanging the book."""
        _checked_id(ref_id, _REF_ID, '沒有這本參考書。')
        with self.lock:
            folder, work = self._work(work_id)
            row = next((r for r in work.get('shelved', []) if r['id'] == ref_id and r.get('kind') == 'style'), None)
            if row is None:
                raise KeyError(ref_id)
            rows = work.setdefault('refs', [])
            if len(rows) >= MAX_REFS:
                raise WorkError(f'一部作品最多掛 {MAX_REFS} 本參考書。')
            self._unshelve(work, ref_id)
            rows.append(row)
            self._commit(folder, work)
            return dict(row)

    def shelved(self, work_id: str) -> list[dict]:
        """The books taken off this work whose cards are kept: [{id, title, owner, kind, cards}]."""
        with self.lock:
            folder, work = self._work(work_id)
            return [{'id': r['id'], 'title': r.get('title', ''), 'owner': r.get('owner', ''), 'kind': r.get('kind', ''),
                     'cards': len(_entries(_read_notes(self._path(folder, 'refs', r['id'] + '.md'))))}
                    for r in work.get('shelved', [])]

    def discard_ref(self, work_id: str, ref_id: str) -> None:
        """The cards kept of a book taken off this work are deleted for good."""
        _checked_id(ref_id, _REF_ID, '沒有這本參考書。')
        with self.lock:
            folder, work = self._work(work_id)
            if not any(r['id'] == ref_id for r in work.get('shelved', [])):
                raise KeyError(ref_id)
            self._unshelve(work, ref_id)
            path = self._path(folder, 'refs', ref_id + '.md')
            self._commit(folder, work, remove=[path] if path.exists() else [])

    def ref_text(self, work_id: str, ref_id: str) -> str:
        with self.lock:
            folder, work = self._work(work_id)
            return _read_notes(self._ref(folder, work, ref_id)[0])

    def write_ref(self, work_id: str, ref_id: str, text: str) -> None:
        with self.lock:
            folder, work = self._work(work_id)
            path, row = self._ref(folder, work, ref_id)
            # What he has gone over and kept is his: her draft of it is in use from here on.
            row.pop('draft', None)
            self._commit(folder, work, [(path, _text(text, '參考卡', maximum=400_000))])

    def add_cards(self, work_id: str, ref_id: str, cards: list[tuple[str, str]], upto: int) -> None:
        """Cards made from the book up to segment `upto`: a card of a title already there is
        continued, not replaced."""
        with self.lock:
            folder, work = self._work(work_id)
            path, row = self._ref(folder, work, ref_id)
            text = _read_notes(path)
            for title, body in cards:
                # A blank line between cards, so the page he edits them on reads easily.
                if text and not text.endswith('\n\n'):
                    text += '\n' if text.endswith('\n') else '\n\n'
                text = _with_entry(text, _stripped(title, '卡片名稱').splitlines()[0], _text(body, '卡片內容'))
            row['upto'] = max(int(row.get('upto') or 0), upto)
            self._commit(folder, work, [(path, _text(text, '參考卡', maximum=400_000))])

    def ref_cards(self, work_id: str, ref_id: str) -> list[dict]:
        return _entries(self.ref_text(work_id, ref_id))

    def relevant_refs(self, work_id: str, texts: list[str], wanted: list[str] | None = None,
                      limit: int = 8000) -> tuple[list[dict], list[str]]:
        """The cards to hand her, within `limit` characters: [{書, 作者, 卡片}]. First those she
        asked for by name (`wanted`), then those whose name or an alias is used in each of `texts`
        in turn (what he said, what she said, the scene), and last the cards those cards name
        themselves, so what one card leads to is in her hands as well. Also the names she asked
        for that no card goes by."""
        with self.lock:
            found, taken, bodies, size = [], set(), [], 0
            books = [(row, self.ref_cards(work_id, row['id'])) for row in self.refs(work_id)
                     if not row['id'].startswith(COMPASS)]
            # A collection's card is short and says what the thing looks like: it is taken before
            # a book's card of the same name, so the books hung earlier do not crowd it out.
            books.sort(key=lambda book: book[0].get('kind') != 'compendium')

            def take(row, card) -> None:
                nonlocal size
                key = (row['id'], card['title'])
                part = f"## {card['title']}\n{card['body']}"
                if key in taken or size + len(part) > limit:
                    return
                size += len(part)
                taken.add(key)
                bodies.append(card['body'])
                book = next((f for f in found if f['id'] == row['id']), None)
                if book is None:
                    book = {'id': row['id'], '書': row['title'], '作者': row.get('author', ''), '卡片': []}
                    found.append(book)
                book['卡片'].append(part)

            def named(text: str) -> None:
                for row, cards in books:
                    for card in cards:
                        if any(alias in text for alias in card['names']):
                            take(row, card)

            missing = []
            for name in wanted or []:
                every = [(row, card) for row, cards in books for card in cards]
                # The card that goes by exactly this name; failing that, the ones whose name has it in it.
                hits = ([rc for rc in every if name == rc[1]['title'] or name in rc[1]['names']]
                        or [rc for rc in every if len(name) >= 2 and any(name in a or a in name for a in rc[1]['names'])][:3])
                for row, card in hits:
                    take(row, card)
                if not hits:
                    missing.append(name)
            for text in texts:
                if text:
                    named(text)
            for body in list(bodies):
                named(body)
            return found, missing

    def compass(self, work_id: str, limit: int = COMPASS_BUDGET) -> list[dict]:
        """The cards that are handed to her every time, whatever is being talked of: [{書, 卡片}]."""
        with self.lock:
            found, size = [], 0
            for row in self.refs(work_id):
                if not row['id'].startswith(COMPASS) or row.get('draft'):
                    continue
                parts = []
                for card in self.ref_cards(work_id, row['id']):
                    part = f"## {card['title']}\n{card['body']}"
                    if size + len(part) <= limit:
                        size += len(part)
                        parts.append(part)
                if parts:
                    found.append({'書': row['title'], '卡片': parts})
            return found

    def relevant(self, work_id: str, text: str, limit: int = 6000) -> str:
        text = _text(text, '比對文字')
        if type(limit) is not int or limit < 0:
            raise WorkError('字數上限不對。')
        with self.lock:
            parts, size = [], 0
            for name in ('characters.md', 'world.md'):
                for entry in self.entries(work_id, name):
                    if any(alias in text for alias in entry['names']):
                        part = f"## {entry['title']}\n{entry['body']}"
                        size += len(part) + (2 if parts else 0)
                        if size > limit:
                            return '\n\n'.join(parts)
                        parts.append(part)
            return '\n\n'.join(parts)

    def glossary(self, work_id: str) -> str:
        with self.lock:
            folder, _ = self._work(work_id)
            return _read_notes(self._path(folder, 'glossary.md'))

    def write_glossary(self, work_id: str, text: str) -> None:
        with self.lock:
            folder, work = self._work(work_id)
            self._commit(folder, work, [(self._path(folder, 'glossary.md'), _text(text, '術語表'))])

    def submission(self, work_id: str) -> dict | None:
        """What the posting form of a novel site asks for besides the text, or None before any."""
        with self.lock:
            folder, _ = self._work(work_id)
            try:
                sheet = json.loads(_read_notes(self._path(folder, 'submission.json')) or 'null')
                return {'ai': '', **sheet} if isinstance(sheet, dict) else None
            except ValueError:
                return None

    def write_submission(self, work_id: str, data: dict) -> dict:
        with self.lock:
            folder, work = self._work(work_id)
            sheet = _submission(data)
            self._commit(folder, work, [(self._path(folder, 'submission.json'), sheet)])
            return sheet

    def export_submission(self, work_id: str) -> str:
        """The kept sheet written out on its own, where the Japanese manuscript puts it too."""
        with self.lock:
            folder, work = self._work(work_id)
            sheet = self.submission(work_id)
            if not sheet:
                raise WorkError('投稿資料還沒有存，先存起來再匯出。')
            exports = self._path(folder, 'export')
            exports.mkdir(exist_ok=True)
            path = self._path(exports, SUBMISSION_FILE)
            self._commit(folder, work, [(path, submission_text(sheet))])
            return str(path)

    def scenario_text(self, work_id: str) -> str:
        """The scenario as the keeper reads it: the title, then each scene that has text under
        its own heading, a paragraph a line. '' when nothing is written yet."""
        with self.lock:
            folder, work = self._work(work_id)
            parts = []
            for ident in work['scenes']:
                scene = self._read_scene(folder, work, ident)
                lines = [p['zh'].strip() for p in scene['paragraphs'] if p['zh'].strip()]
                if lines:
                    parts.append(f'## {scene["title"]}\n' + '\n'.join(lines))
            return f'# {work["title"]}\n\n' + '\n\n'.join(parts) + '\n' if parts else ''

    # ---- a scenario for pixiv ------------------------------------------------------------------
    def _scenario(self, work_id: str) -> tuple[Path, dict]:
        folder, work = self._work(work_id)
        if work.get('kind') != SCENARIO:
            raise WorkError('這部作品不是跑團劇本。')
        return folder, work

    def pixiv_sheet(self, work_id: str) -> dict | None:
        """What pixiv's posting form asks for besides the text, or None before any is kept."""
        with self.lock:
            folder, _ = self._scenario(work_id)
            try:
                return cowrite_pixiv.sheet(json.loads(_read_notes(self._path(folder, PIXIV_SHEET)) or 'null'))
            except ValueError:
                return None

    def write_pixiv_sheet(self, work_id: str, data: dict) -> dict:
        with self.lock:
            folder, work = self._scenario(work_id)
            try:
                kept = cowrite_pixiv.sheet(data)
            except ValueError as exc:
                raise WorkError(str(exc)) from exc
            self._commit(folder, work, [(self._path(folder, PIXIV_SHEET), kept)])
            return kept

    def scenario_parts(self, work_id: str, edition: str) -> list[dict]:
        """The parts of the scenario that have text, and the Japanese each has: `fresh` while it
        is of the part as it stands, in that edition's names for the skills."""
        with self.lock:
            folder, work = self._scenario(work_id)
            parts = []
            for ident in work['scenes']:
                scene = self._read_scene(folder, work, ident)
                lines = [p['zh'].strip() for p in scene['paragraphs'] if p['zh'].strip()]
                if not lines:
                    continue
                kept = scene.get('pixiv') if isinstance(scene.get('pixiv'), dict) else {}
                of = part_hash(scene['title'], lines, edition)
                fresh = bool(kept.get('ja')) and kept.get('of') == of
                parts.append({'id': ident, 'title': scene['title'], 'lines': lines, 'of': of, 'fresh': fresh,
                              'ja': kept.get('ja') or '' if fresh else '',
                              'heading': cowrite_pixiv.HEADINGS.get(scene['title']) or (kept.get('heading') or '' if fresh else '')})
            return parts

    def set_part_ja(self, work_id: str, scene_id: str, of: str, ja: str, heading: str = '') -> None:
        """A part's Japanese, kept with what it is of: written on meanwhile, it is stale at once."""
        with self.lock:
            folder, work = self._scenario(work_id)
            scene = self._read_scene(folder, work, scene_id)
            scene['pixiv'] = {'ja': _stripped(ja, '這一節的日文'), 'of': _text(of, '譯文對應的雜湊'),
                              'heading': _text(heading, '這一節的日文標題', maximum=60).strip()}
            self._save_scene(folder, work, scene)

    def export_pixiv(self, work_id: str) -> dict:
        """The text and the sheet as they are pasted into pixiv's posting form. A part with no
        Japanese of what it says now is left out and named."""
        with self.lock:
            folder, work = self._scenario(work_id)
            kept = self.pixiv_sheet(work_id)
            if not kept:
                raise WorkError('投稿資料還沒有存，先存起來再匯出。')
            if not kept['ai']:
                raise WorkError('「AI生成作品」還沒選。pixiv 的投稿頁這一欄是必填，選好再匯出。')
            players = work.get('players')
            if not players:
                raise WorkError('還沒決定這份劇本給幾位探索者玩。先在匯出對話框選好人數。')
            parts = self.scenario_parts(work_id, kept['edition'])
            ready = [part for part in parts if part['fresh']]
            if not ready:
                raise WorkError('各節都還沒有日文版，沒有東西可以匯出。')
            for part in ready:
                part['heading'] = part['heading'] or part['title']
            output = self._path(folder, 'export', 'pixiv')
            output.mkdir(parents=True, exist_ok=True)
            text, caption = cowrite_pixiv.body(kept, players, ready), cowrite_pixiv.caption(kept, players)
            files = [(self._path(output, '本文.txt'), text), (self._path(output, SUBMISSION_FILE), cowrite_pixiv.sheet_text(kept, players))]
            self._commit(folder, work, files)
            return {'folder': str(output), 'files': [path.name for path, _ in files], 'chars': _chars(text),
                    'caption': len(caption), 'caption_most': cowrite_pixiv.CAPTION_MOST,
                    'missing': [part['title'] for part in parts if not part['fresh']]}

    def export(self, work_id: str, lang: str) -> dict:
        if lang not in ('ja', 'zh'):
            raise WorkError('只能匯出日文稿或中文稿。')
        with self.lock:
            folder, work = self._work(work_id)
            exports = self._path(folder, 'export')
            output = self._path(exports, lang)
            exports.mkdir(exist_ok=True)
            files, missing, all_scenes, untitled = [], [], [], []
            with TemporaryDirectory(dir=exports) as temporary:
                stage = Path(temporary) / 'new'
                stage.mkdir()
                volumes = _volume_view(work)
                order = iter(work['scenes'])
                # One volume keeps the flat layout; more than one gets a numbered folder each.
                numbered = [(f'{number:02d}-{_safe_title(volume["title"]).rstrip(". ")}/' if len(volumes) > 1 else '',
                             volume, position, next(order))
                            for number, volume in enumerate(volumes, 1)
                            for position in range(1, volume['scenes'] + 1)]
                for prefix, volume, position, ident in numbered:
                    scene = self._read_scene(folder, work, ident)
                    title = scene['title']
                    texts = []
                    for paragraph in scene['paragraphs']:
                        state = _ja_state(paragraph) if lang == 'ja' else 'fresh'
                        if state == 'fresh':
                            texts.append(paragraph[lang])
                        else:
                            missing.append({'scene': ident, 'title': title, 'paragraph': paragraph['id'], 'state': state})
                    # The Japanese manuscript goes under the scene's Japanese title when it has one.
                    heading = _title_ja(scene) if lang == 'ja' else title
                    if not heading:
                        untitled.append(title)
                        heading = title
                    content = re.sub(r'\r\n?', '\n', heading + '\n\n' + '\n\n'.join(texts))
                    name = f'{prefix}{position:03d}-{_safe_title(heading)[:40]}.txt'
                    (stage / name).parent.mkdir(exist_ok=True)
                    atomic_write(stage / name, content + ('\n' if texts else ''))
                    files.append(name)
                    if lang == 'zh':
                        opening = volume['title'] + '\n\n\n' if prefix and position == 1 else ''
                        all_scenes.append(opening + content.rstrip('\n'))

                combined = []
                if lang == 'zh':
                    title = _safe_title(work['title'])
                    if _device_name(title):
                        title = '_' + title
                    content = '\n\n\n'.join(all_scenes) + ('\n' if all_scenes else '')
                    combined.append((self._path(exports, title + '.txt'), content))
                # A game's script goes out as data as well: the rows of its tables, for the engine to read.
                data = None
                if lang == 'zh' and work.get('kind') == GAME:
                    sections = []
                    for ident in work['scenes']:
                        scene = self._read_scene(folder, work, ident)
                        rows, notes = game_rows([p['zh'] for p in scene['paragraphs']])
                        sections.append({'title': scene['title'], 'rows': rows, 'notes': notes})
                    data = {'path': self._path(exports, title + '.json'),
                            'rows': {s['title']: len(s['rows']) for s in sections if s['rows']},
                            'undecided': sum(UNDECIDED in value for s in sections for row in s['rows'] for value in row['fields'].values())}
                    data['text'] = json.dumps({'title': work['title'], 'sections': sections}, ensure_ascii=False, indent=1) + '\n'
                    combined.append((data['path'], data['text']))
                # What the posting form asks for goes out beside the Japanese manuscript.
                sheet = self.submission(work_id) if lang == 'ja' else None
                if sheet:
                    combined.append((self._path(exports, SUBMISSION_FILE), submission_text(sheet)))

                backup = Path(temporary) / 'old'
                if output.exists():
                    output.replace(backup)
                try:
                    stage.replace(output)
                    self._commit(folder, work, combined)
                except Exception:
                    if output.exists():
                        output.replace(stage)
                    if backup.exists():
                        backup.replace(output)
                    raise
            if data:
                # The copy in his game's project: the export stands without it, and says why it is missing.
                text, place = data.pop('text'), work.get('data_file')
                if place:
                    try:
                        atomic_write(Path(place), text)
                        data['copy'] = place
                    except OSError as exc:
                        data['copy_problem'] = f'{place} 寫不進去：{exc.strerror or exc}'
            return {'folder': str(output), 'files': files, 'missing': missing, 'untitled': untitled,
                    'submission': str(self._path(exports, SUBMISSION_FILE)) if sheet else '',
                    **({'data': {**data, 'path': str(data['path'])}} if data else {})}
