"""Native tool definitions and the operations allowed in a character's library."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import NamedTemporaryFile

import chat_images
from story import ADAPTED, BOOK_CATEGORIES, CHINESE_ONLY, source_ref, adopt_figures, glossary_issues, kana_issues, load_story, overuse_issues, part_files

UNSPEAKABLE = re.compile(r'[()（）\[\]【】※★☆♪♡♥→←#＃*＊_~〜]|https?://|[\U0001F300-\U0001FAFF☀-➿]')
PART_PATH = r'[\w-]+/parts/\d{2,3}\.txt'
GLOSSARY_PATH = r'[\w-]+/glossary\.md'
SOURCE_CHUNK_LIMIT = 2000
CHUNKED_SOURCE_PROVIDERS = frozenset({'antigravity', 'grok-build'})
# Transports whose model sees a picture returned by an MCP tool. Claude Code reads the file itself.
SOURCE_IMAGE_PROVIDERS = frozenset({'codex'})
SOURCE_IMAGE_PATH = r'_sources/[\w-]+/img/ch_\d+_\d+\.(?:jpg|png|gif|webp)'
NO_SOURCE_IMAGE = '這個接口看不到圖片。照規格裡「看不到圖」的做法：依前後文講，並說明原文這裡附了一張圖。'


STORY_TOOL_GUIDANCE = '''
使用播放器提供的故事工具（CLI 的 ai_story MCP 或 API 的函式）。規格中的 Read、Write、
tools/ai-story syosetu、tools/ai-story kakuyomu 和 tools/ai-story check 分別用
read_file、write_file、novel、kakuyomu 和 check_story。
用 list_files 找書庫檔案，用 delete_request 刪除處理過的續寫請求。所有 path 都以目前人物的
stories/ 為根，傳入像 故事ID/meta.json 或 _sources/小說代碼/ch_001.txt 的相對路徑。
只用播放器提供的這組工具；請求需要使用者選擇時，用 <choices> 回覆；
推薦或提出幾本書讓他挑時，照規格用 <books> 列出候選。
請把角色的對話直接以繁體中文回覆。故事稿請用工具寫入，長篇逐段儲存並檢查。
CLI 的工作目錄是播放器準備的空資料夾，書庫只透過這組工具讀寫，這是正常狀態。
回覆會顯示成人物對使用者說的話，只談故事本身，不提目錄、工具、存檔方式或其他工作細節。
'''

STORY_EDIT_GUIDANCE = ('修正已存檔的段落時，使用播放器的 edit_file，傳入書庫相對路徑、old_text、new_text。'
                       'old_text 必須逐字相符且只出現一次。編輯後用 check_story 驗稿。')

GROK_EDIT_GUIDANCE = '同一回合對同一段落的 edit_file 失敗兩次後，須改用 write_file 重寫整段，再用 check_story 驗稿。'
GROK_PART_REWRITE_ERROR = '本回合此段 edit_file 已失敗兩次，請改用 write_file 重寫整段，再用 check_story 驗稿。'

SOURCE_READ_GUIDANCE = ('小說原文用 ai_story 的 read_source，path 為 _sources/小說代碼/ch_NNN.txt，'
                        'offset 從 0 開始，limit 最多 2000 字元。照回傳的 next_offset 接著讀，'
                        '直到 eof 為 true 才讀完該話。read_file 遇到長原文也只回傳第一塊，'
                        '不可當成全文；請用 read_source 讀完，不要改用 shell 或 PowerShell。')

SOURCE_IMAGE_GUIDANCE = ('原文裡的「［原文附圖：img/檔名］」用 ai_story 的 view_image 看，'
                         'path 為 _sources/小說代碼/img/檔名。')

ANTIGRAVITY_NOVEL_GUIDANCE = ('改編小說時，依使用者指定的範圍抓取原文；未指定時照 info 的字數與話數算出平均每話字數，'
                            '抓夠講這次長度的原文（1 小時約 4 萬字，其他長度同比例），不固定話數；'
                            '離完結或一章劇情的結尾只差幾話時直接抓到結尾。'
                            '每寫完一個新 part，先把新出現的人名、地名與術語補進 故事ID/glossary.md，'
                            '一再出現的人物身上新講到的事（職業、身分、大事）記進他那一列說明欄的「已講過：」，'
                            '再把 source.chapters_covered 更新為實際寫到的話數，用 check_story 驗稿上架。'
                            '第一段上架的通知是進度回報。這批原文尚未寫完時，通知後繼續用工具讀原文及寫稿。')


STORY_RETRY = ('（播放器自動接續目前的點故事請求）剛才那一輪在稿子上架前就中斷了，使用者還在等。'
               '已經抓好的原文不用重抓，接著把還沒讀的原文讀完、把稿子寫完，用 check_story 上架。'
               '只用 ai_story 的工具：不要用 shell 指令，也不要用內建的檔案工具。'
               '寫稿用 ai_story 的 write_file，參數是 path 與 text，text 放整段稿子。'
               '不必為中斷道歉或說明，寫好第一段照平常告訴使用者可以開始聽。')


@dataclass(frozen=True)
class SourceImage:
    """A picture from the fetched original, as the bytes handed to the model."""
    data: bytes
    mime: str


@dataclass(frozen=True)
class NovelProgress:
    story_id: str
    source_folder: str
    covered: int
    batch_end: int


STORY_TOOL_SPECS = {
    'list_files': ('列出目前人物的書庫檔案。段落多的書，parts/ 合成一行，寫出第一段與最後一段的檔名和段數。', {}),
    'read_file': ('讀取書稿或小說原文。', {'path': {'type': 'string'}}),
    'read_source': ('分塊讀取小說原文；offset 是從 0 起算的字元位置，limit 為 1～2000。'
                    '用 next_offset 續讀到 eof=true，不可省略中間內容。',
                    {'path': {'type': 'string'}, 'offset': {'type': 'integer', 'minimum': 0},
                     'limit': {'type': 'integer', 'minimum': 1, 'maximum': SOURCE_CHUNK_LIMIT}}),
    'view_image': ('看小說原文附的圖。path 為 _sources/小說代碼/img/檔名，'
                   '檔名照原文裡「［原文附圖：img/檔名］」寫的。',
                   {'path': {'type': 'string'}}),
    'write_file': ('寫入 meta.json、parts/NN.txt 或 glossary.md 的完整內容。',
                   {'path': {'type': 'string'}, 'text': {'type': 'string'}}),
    'edit_file': ('在已存檔的故事段落或 glossary.md 內局部替換原文。old_text 必須完全相符且只出現一次，'
                  '修完請用 check_story 驗稿。',
                  {'path': {'type': 'string'}, 'old_text': {'type': 'string'}, 'new_text': {'type': 'string'}}),
    'delete_request': ('刪除已處理的 故事ID/request.json。', {'path': {'type': 'string'}}),
    'check_story': ('檢查稿件並上架、預錄；如果有問題會回報修正項目。', {'id': {'type': 'string'}}),
    'novel': ('小說家工具，支援 genres/search/info/fetch。args 是子命令及參數，例如 '
              '["fetch","n2710db","--from","1","--to","10"]。fetch 的 --out 由播放器設定。',
              {'args': {'type': 'array', 'items': {'type': 'string'}}}),
    'kakuyomu': ('カクヨム工具，支援 genres/search/info/fetch。args 是子命令及參數，例如 '
                 '["fetch","1234567890","--from","1","--to","10"]。fetch 的 --out 由播放器設定。',
                 {'args': {'type': 'array', 'items': {'type': 'string'}}}),
}


NO_NOTES = '（這本書還沒有讀後筆記。）'


def listing(files: list[str]) -> list[str]:
    """Library paths with a book's numbered parts folded into one line. A shelf of long serials
    otherwise runs to thousands of lines, more than a CLI hands its model in one piece."""
    parts: dict[str, list[str]] = {}
    for name in files:
        if re.fullmatch(PART_PATH, name):
            parts.setdefault(name.split('/')[0], []).append(name.rsplit('/', 1)[1])
    out, folded = [], set()
    for name in files:
        book = name.split('/')[0]
        if not re.fullmatch(PART_PATH, name) or len(parts[book]) <= 3:
            out.append(name)
        elif book not in folded:
            folded.add(book)
            names = sorted(parts[book], key=lambda n: int(n[:-4]))
            out.append(f'{book}/parts/{names[0]} ～ {names[-1]}（共 {len(names)} 段）')
    return out


def story_tool_definitions(provider_kind=None):
    return [
        {'name': name, 'description': description,
         'inputSchema': {'type': 'object', 'properties': properties, 'required': list(properties),
                         'additionalProperties': False}}
        for name, (description, properties) in STORY_TOOL_SPECS.items()
        if (name != 'read_source' or provider_kind in CHUNKED_SOURCE_PROVIDERS)
        and (name != 'view_image' or provider_kind in SOURCE_IMAGE_PROVIDERS)
    ]


class StoryTools:
    def __init__(self, root: Path, folder: Path, on_publish, env: dict, runner, on_tool=None, on_error=None):
        self.root, self.folder = root, folder.resolve()
        self.on_publish, self.env, self.runner = on_publish, env, runner
        self.on_tool = on_tool
        self.on_error = on_error
        self.grok_build = runner.provider['kind'] == 'grok-build'
        self.chunked_source = runner.provider['kind'] in CHUNKED_SOURCE_PROVIDERS
        self.source_images = runner.provider['kind'] in SOURCE_IMAGE_PROVIDERS
        self.source_accessed = False
        self.wrote_part = False
        self.published_story = False
        self.last_error = ''
        self._new_parts: set[str] = set()
        self._changed_parts: set[str] = set()
        # StoryTools belongs to one player turn, including resumed CLI sessions.
        self._edit_failures: dict[Path, int] = {}
        self.novel_progress: NovelProgress | None = None

    def path(self, value: str) -> Path:
        if not isinstance(value, str) or '\\' in value or ':' in value:
            raise ValueError('書庫路徑格式錯誤。')
        relative = Path(value)
        path = (self.folder / relative).resolve()
        if relative.is_absolute() or '..' in relative.parts or not path.is_relative_to(self.folder):
            raise ValueError('禁止存取本人物書庫以外的檔案或對話紀錄。')
        parts = (*relative.parts, *path.relative_to(self.folder).parts)
        if any(part.startswith('_') and part != '_sources' for part in parts):
            raise ValueError('禁止存取本人物書庫以外的檔案或對話紀錄。')
        return path

    def _validate_parts(self, ident, meta):
        folder = self.path(ident)
        parts = meta.get('parts') or [f'parts/{part.name}' for part in part_files(folder, {})]
        if not isinstance(parts, list):
            raise ValueError('故事段落清單格式錯誤。')
        for part in parts:
            if not isinstance(part, str) or Path(part).is_absolute():
                raise ValueError('段落必須使用本故事內的相對路徑。')
            target = self.path(f'{ident}/{part}')
            if target.suffix != '.txt' or not target.is_relative_to(folder):
                raise ValueError('段落必須使用本故事內的文字檔。')
        return parts

    def _novel_progress(self, ident: str, meta: dict) -> NovelProgress | None:
        source = meta.get('source')
        if not isinstance(source, dict):
            return None
        ref = source_ref(meta)
        covered = source.get('chapters_covered')
        if not ref or not isinstance(covered, list) or len(covered) != 2 or type(covered[1]) is not int:
            return None
        id_key, code, source_folder = ref
        try:
            manifest = json.loads(self.path(f'_sources/{source_folder}/meta.json').read_text(encoding='utf-8'))
            fetched = manifest['fetched_range']
            start, end = fetched['from'], fetched['to']
        except (OSError, ValueError, KeyError, TypeError):
            return None
        if manifest.get(id_key) == code and type(start) is int and type(end) is int and 1 <= start <= covered[1] <= end:
            return NovelProgress(ident, source_folder, covered[1], end)
        return None

    def _save_text(self, path, text):
        if not isinstance(text, str) or len(text) > 256000:
            raise ValueError('書稿內容過大或格式錯誤。')
        path.parent.mkdir(parents=True, exist_ok=True)
        draft_path = None
        try:
            with NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as draft:
                draft_path = Path(draft.name)
                draft.write(text)
            self.runner.check()
            draft_path.replace(path)
        finally:
            if draft_path:
                draft_path.unlink(missing_ok=True)

    def report_error(self, name, reason):
        if self.chunked_source and self.on_error:
            self.on_error(f'擋下了 {str(name)[:80]}：{reason}')

    def _read_source(self, rel, offset, limit):
        path = self.path(rel)
        if not re.fullmatch(r'_sources/[\w-]+/ch_\d+\.txt', rel) or path.stat().st_size > 8 * 1024 * 1024:
            raise ValueError('只能分塊讀取本人物的小說原文，檔案上限 8 MB。')
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= SOURCE_CHUNK_LIMIT:
            raise ValueError('offset 須為非負整數，limit 須為 1～2000。')
        text = path.read_text(encoding='utf-8')
        if offset > len(text):
            raise ValueError('offset 超過原文字數。')
        end = min(offset + limit, len(text))
        self.source_accessed = True
        return {'path': rel, 'offset': offset, 'next_offset': end, 'total_chars': len(text),
                'eof': end == len(text), 'text': text[offset:end]}

    def execute(self, name: str, args: dict):
        if not self.chunked_source:
            return self._execute(name, args)
        # The model usually recovers from a tool error, so it is only shown if the turn ends without a story.
        try:
            result = self._execute(name, args)
            self.last_error = ''  # She got past whatever failed before.
            return result
        except ValueError as exc:
            self.last_error = f'{name}：{str(exc)[:200]}'
            raise
        except OSError as exc:
            message = '找不到檔案，或沒有權限讀寫。'
            self.last_error = f'{name}：{message}'
            raise ValueError(message) from exc

    def _execute(self, name: str, args: dict):
        self.runner.check()
        if name not in STORY_TOOL_SPECS or (name == 'read_source' and not self.chunked_source):
            raise ValueError('不支援的故事工具。')
        if name == 'view_image' and not self.source_images:
            raise ValueError(NO_SOURCE_IMAGE)
        if not isinstance(args, dict) or args.keys() != STORY_TOOL_SPECS[name][1].keys():
            raise ValueError('故事工具參數格式錯誤。')
        if self.on_tool:
            self.on_tool(name, args)
        if name == 'list_files':
            return listing([p.relative_to(self.folder).as_posix() for p in self.folder.rglob('*')
                            if p.is_file() and p.suffix in ('.md', '.txt', '.json')
                            and not any(part.startswith('_') for part in p.relative_to(self.folder).parts)
                            and 'audio' not in p.parts])[:1000]
        if name == 'read_file':
            path = self.path(args['path'])
            if 'discuss' in path.relative_to(self.folder).parts and not re.fullmatch(r'[\w-]+/discuss/notes\.md', args['path']):
                raise ValueError('只能讀取讀後筆記，不能存取討論紀錄。')
            if path.name == 'notes.md' and path.parent.name == 'discuss' and not path.exists():
                return NO_NOTES  # Asked for on every continuation; most books have none.
            if self.chunked_source and re.fullmatch(r'_sources/[\w-]+/ch_\d+\.txt', args['path']):
                chunk = self._read_source(args['path'], 0, SOURCE_CHUNK_LIMIT)
                return chunk['text'] if chunk['eof'] else chunk
            if re.fullmatch(SOURCE_IMAGE_PATH, args['path']):
                raise ValueError('圖片用 view_image 看。' if self.source_images else NO_SOURCE_IMAGE)
            if path.suffix not in ('.md', '.txt', '.json') or path.stat().st_size > 512000:
                raise ValueError('不支援的檔案種類或檔案過大。')
            return path.read_text(encoding='utf-8')
        if name == 'view_image':
            path = self.path(args['path'])
            if not re.fullmatch(SOURCE_IMAGE_PATH, args['path']) or path.stat().st_size > 8 * 1024 * 1024:
                raise ValueError('只能看小說原文附的圖，path 為 _sources/小說代碼/img/檔名。')
            try:
                # Re-encoded and shrunk: the file came from the web.
                data, ext = chat_images.normalize(path.read_bytes())
            except ValueError as exc:
                raise ValueError('這張圖打不開，依前後文講。') from exc
            self.source_accessed = True
            return SourceImage(data, chat_images.MEDIA_TYPES[ext])
        if name == 'read_source':
            return self._read_source(args['path'], args['offset'], args['limit'])
        if name == 'edit_file':
            rel = args['path']
            path = self.path(rel)
            if not re.fullmatch(rf'{PART_PATH}|{GLOSSARY_PATH}', rel) or path != self.folder / rel:
                raise ValueError('只能局部修改本人物書庫中既有的故事段落或術語表。')
            track_failures = self.grok_build and re.fullmatch(PART_PATH, rel)
            if track_failures and self._edit_failures.get(path, 0) >= 2:
                raise ValueError(GROK_PART_REWRITE_ERROR)
            try:
                old, new = args['old_text'], args['new_text']
                if not isinstance(old, str) or not old or not isinstance(new, str):
                    raise ValueError('請提供非空的舊文字與替換文字。')
                if path.stat().st_size > 512000:
                    raise ValueError('書稿內容過大。')
                text = path.read_text(encoding='utf-8')
                start = text.find(old)
                if start == -1 or text.find(old, start + 1) != -1:
                    raise ValueError('舊文字必須剛好出現一次。請重讀段落並提供更精確的原文。')
                self._save_text(path, text[:start] + new + text[start + len(old):])
            except (ValueError, OSError) as exc:
                if track_failures:
                    self._edit_failures[path] = self._edit_failures.get(path, 0) + 1
                    if self._edit_failures[path] >= 2:
                        raise ValueError(GROK_PART_REWRITE_ERROR) from exc
                raise
            if self.chunked_source and re.fullmatch(PART_PATH, rel):
                self.wrote_part = True
                self._changed_parts.add(rel)
            return {'ok': True}
        if name in ('write_file', 'delete_request'):
            rel = args['path']
            path = self.path(rel)
            if name == 'delete_request':
                if not re.fullmatch(r'[\w-]+/request\.json', rel):
                    raise ValueError('只能刪除續寫請求。')
                path.unlink(missing_ok=True)
                return {'ok': True}
            if not re.fullmatch(rf'(?:[\w-]+/meta\.json|{PART_PATH}|{GLOSSARY_PATH})', rel):
                raise ValueError('只能寫入故事稿、故事資料或術語表。')
            text = args['text']
            if not isinstance(text, str) or len(text) > 256000:
                raise ValueError('書稿內容過大或格式錯誤。')
            if path.name == 'meta.json':
                meta = json.loads(text)
                if not isinstance(meta, dict) or not meta.get('title') or meta.get('kind') not in ('original', 'relay', *ADAPTED):
                    raise ValueError('故事資料缺少 title 或有效 kind。')
                self._validate_parts(rel.split('/')[0], meta)
            new_part = re.fullmatch(PART_PATH, rel) and not path.exists()
            self._save_text(path, text)
            self._edit_failures.pop(path, None)
            if self.chunked_source and re.fullmatch(PART_PATH, rel):
                self.wrote_part = True
                self._changed_parts.add(rel)
            if new_part:
                self._new_parts.add(rel)
            return {'ok': True}
        if name == 'check_story':
            ident = args['id']
            if not re.fullmatch(r'[\w-]+', ident) or ident.startswith('_'):
                raise ValueError('故事 ID 格式錯誤。')
            folder = self.path(ident)
            meta = json.loads(self.path(f'{ident}/meta.json').read_text(encoding='utf-8'))
            if not all(meta.get(k) for k in ('title', 'kind', 'summary')):
                raise ValueError('故事資料缺少 title、kind 或 summary。')
            if meta.get('category') not in BOOK_CATEGORIES:
                raise ValueError(f'meta.json 的 category 要是以下其中一個：{"、".join(BOOK_CATEGORIES)}。')
            if meta['kind'] == 'syosetu' and not (meta.get('source') or {}).get('ncode'):
                raise ValueError('小說改編缺少 source.ncode。')
            if meta['kind'] == 'kakuyomu':
                source = meta.get('source')
                code = source.get('work_id') if isinstance(source, dict) else None
                if not isinstance(code, str) or not re.fullmatch(r'[0-9]+', code):
                    raise ValueError('小說改編缺少有效的 source.work_id。')
            if meta['kind'] == 'cowrite' and not source_ref(meta):
                raise ValueError('創作桌作品的改編缺少有效的 source.work_id（照 _sources/cowrite-…/meta.json 的 work_id 寫）。')
            parts = self._validate_parts(ident, meta)
            story = load_story(folder)
            issues = [f'{i.part}:{i.line} {i.message}' for i in story.issues]
            if not story.segments:
                issues.append('沒有可播放的段落。')
            if any(len(s.ja) > 90 for s in story.segments):
                issues.append('日文句子超過 90 字，請拆句。')
            if any(UNSPEAKABLE.search(s.ja) or not re.search(r'[぀-ヿ一-鿿]', s.ja) for s in story.segments):
                issues.append('日文包含無法朗讀的符號或沒有日文。')
            mixed = [s for s in story.segments if CHINESE_ONLY.search(s.ja)]
            for s in mixed[:8]:
                issues.append(f'第 {s.part} 段日文混入中文「{"".join(sorted(set(CHINESE_ONLY.findall(s.ja))))}」，'
                              f'會被念成中文發音，請改寫成日文（稱呼用角色書的日文寫法）：{s.ja[:40]}')
            if len(mixed) > 8:
                issues.append(f'另有 {len(mixed) - 8} 句日文混入中文。')
            if any(re.search(r'[぀-ヿ]', s.zh) and not re.search(r'[一-鿿]', s.zh) for s in story.segments):
                issues.append('中文字幕疑似仍是日文。')
            issues += adopt_figures(story)
            issues += glossary_issues(story)
            issues += kana_issues(story)
            issues += overuse_issues(story)
            if issues:
                return {'ok': False, 'issues': issues}
            self.runner.check()
            self.on_publish(ident)
            if self.chunked_source:
                playable = {f'{ident}/{parts[seg.part - 1]}' for seg in story.segments}
                self.published_story |= bool(self._changed_parts & playable)
            if self._new_parts and meta['kind'] in ADAPTED:
                playable = {f'{ident}/{parts[seg.part - 1]}' for seg in story.segments}
                checked = self._new_parts & playable
                if checked:
                    self._new_parts.difference_update(checked)
                    self.novel_progress = self._novel_progress(ident, meta)
            return {'ok': True, 'summary': story.summary()}
        if name in ('novel', 'kakuyomu'):
            argv = args['args']
            if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
                raise ValueError('小說家工具參數格式錯誤。')
            if argv[0] not in ('genres', 'search', 'info', 'fetch') or any(a.split('=')[0] in ('--out', '--force') for a in argv):
                raise ValueError('不支援的小說家操作。')
            kakuyomu = name == 'kakuyomu'
            if argv[0] in ('info', 'fetch') and kakuyomu:
                if len(argv) < 2 or not re.fullmatch(r'[0-9]+', argv[1]):
                    raise ValueError('小說代碼格式錯誤。')
            if argv[0] == 'fetch':
                pattern = r'[0-9]+' if kakuyomu else r'n\d+[a-z]+'
                if len(argv) < 2 or not re.fullmatch(pattern, argv[1]):
                    raise ValueError('小說代碼格式錯誤。')
                source_folder = f'kakuyomu-{argv[1]}' if kakuyomu else argv[1]
                argv = [*argv, '--out', str(self.path(f'_sources/{source_folder}'))]
            # Existing CLI validates novel URLs and arguments. No shell interprets model input.
            proc = self.runner.tool_proc = subprocess.Popen(
                [sys.executable, str(self.root / ('tools/kakuyomu.py' if kakuyomu else 'tools/syosetu.py')), *argv],
                cwd=self.root, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                encoding='utf-8', errors='replace', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            try:
                self.runner.check()
                out, err = proc.communicate(timeout=180)
                self.runner.check()
                if proc.returncode:
                    raise ValueError('小說家查詢失敗，請檢查參數或稍後再試。')
                if self.chunked_source and argv[0] == 'fetch':
                    self.source_accessed = True
                return out[:100000]
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
                self.runner.tool_proc = None
