"""Story library: reads stories/<id>/meta.json and the part files under stories/<id>/parts/.

Part file format (see .claude/skills/ai-story/format.md):

    # 第一話　宛名のない手紙 | 第一話　無人收件的信

    [curious]
    ねえ、今夜はちょっと不思議なお話をしようかな。
    欸，今晚來講個有點不可思議的故事吧。

    ---

Blocks are separated by blank lines. A block is an optional [emotion] line, then one Japanese
line (spoken) and one Chinese line (subtitle). `---` is a scene break (a longer pause). Lines
starting with // are notes and are ignored. An emotion stays until the next tag changes it.
A line `[圖:ch_011_02.jpg]` shows that picture of the original from the next line on, until
`[圖:收]`, another picture, a scene break or the end of the part.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path

from voice_file import VOICE_EXT

EMOTIONS = {
    'neutral', 'happy', 'sad', 'angry', 'think', 'surprise', 'awkward', 'question', 'curious',
    'smile', 'fear', 'nervous', 'worry', 'playful', 'flabbergasted', 'expressionless', 'crying', 'unhappy',
}
SCENE_BREAK_PAUSE = 1.0
BLOCK_PAUSE = 0.35
HEADING_PAUSE = 1.2

_TAG = re.compile(r'^\[([a-z_]+)\]$')
_FIGURE = re.compile(r'^\[圖[:：]\s*(.*?)\s*\]$')
# A picture saved by tools/source_images.py, by its file name.
FIGURE_NAME = re.compile(r'ch_\d+_\d+\.(?:jpg|png|gif|webp)')
FIGURE_MEDIA_TYPES = {'.jpg': 'image/jpeg', '.png': 'image/png', '.gif': 'image/gif', '.webp': 'image/webp'}
FIGURE_FOLDER = 'img'
FIGURE_END = '收'
# Hanzi that do not occur in Japanese. In a spoken line they mean a Chinese subtitle word leaked in
# (e.g. 大哥哥 instead of お兄さん); the Japanese TTS reads them with a Chinese-like pronunciation.
# 這 (這う) and 還 (還元) are deliberately absent: they are ordinary Japanese.
# The bookshelf's folders (app/web/src/shelf.ts BOOK_CATEGORIES); meta.json "category" must be one of them; 其他 is for a book that fits none.
BOOK_CATEGORIES = ('恐怖・怪談', '推理・懸疑', '奇幻', '科幻', '戀愛', '人情・文學', '歷史・時代', '日常・喜劇', '哲學・思辨', '隨筆・評論', '其他')
CHINESE_ONLY = re.compile('[们們麼么說说嗎吗呢吧啊喔哥妳她沒没讓让嘛囉喵啦裡很歡这还]')


@dataclass
class Segment:
    index: int
    part: int
    ja: str
    zh: str
    emotion: str
    pause: float
    heading: dict | None = None
    # The picture of the original on screen while this line is read.
    figure: str | None = None

    @property
    def key(self) -> str:
        # The cache key covers what changes the audio, so edited lines are re-synthesised.
        return hashlib.sha1(f'{self.ja}\x00{self.emotion}'.encode('utf-8')).hexdigest()[:12]


@dataclass
class ParseIssue:
    part: int
    line: int
    message: str


@dataclass
class Story:
    id: str
    path: Path
    meta: dict
    segments: list[Segment] = field(default_factory=list)
    issues: list[ParseIssue] = field(default_factory=list)
    audio_profile: str = 'irodori'
    output_root: Path | None = None
    batches: list[int] = field(default_factory=lambda: [1])

    def summary(self) -> dict:
        ja_chars = sum(len(s.ja) for s in self.segments)
        return {
            **self.meta,
            'id': self.id,
            'segments': len(self.segments),
            'ja_chars': ja_chars,
            'est_minutes': round(estimate_seconds(self.segments) / 60, 1),
            'parts': part_headings(self.segments),
            'batches': self.batches,
        }

    def to_json(self) -> dict:
        return {
            **self.summary(),
            'items': [{**asdict(s), 'key': s.key} for s in self.segments],
            'issues': [asdict(i) for i in self.issues],
        }


# Approximate Japanese narration rate for planning; Irodori playback duration may differ.
JA_CHARS_PER_SECOND = 5.5


def estimate_seconds(segments: list[Segment]) -> float:
    return sum(len(s.ja) / JA_CHARS_PER_SECOND + s.pause for s in segments)


def part_headings(segments: list[Segment]) -> list[dict]:
    out = []
    for s in segments:
        if s.heading:
            out.append({**s.heading, 'part': s.part, 'start': s.index})
    return out


def parse_part(text: str, part: int, start_index: int, emotion: str = 'neutral') -> tuple[list[Segment], list[ParseIssue], str]:
    segments: list[Segment] = []
    issues: list[ParseIssue] = []
    heading: dict | None = None
    figure: str | None = None
    block: list[tuple[int, str]] = []

    def flush():
        nonlocal heading, emotion, block
        lines = block
        block = []
        if not lines:
            return
        m = _TAG.match(lines[0][1])
        if m:
            tag = m.group(1)
            if tag in EMOTIONS:
                emotion = tag
            else:
                issues.append(ParseIssue(part, lines[0][0], f'unknown emotion [{tag}]'))
            lines = lines[1:]
        if not lines:
            return
        if len(lines) != 2:
            issues.append(ParseIssue(part, lines[0][0], f'expected 2 lines (ja, zh), got {len(lines)}'))
            if len(lines) < 2:
                return
        ja, zh = lines[0][1], lines[1][1]
        segments.append(Segment(start_index + len(segments), part, ja, zh, emotion, BLOCK_PAUSE, heading, figure))
        heading = None

    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if line.startswith('//'):
            continue
        if line.startswith('# '):
            flush()
            ja, _, zh = line[2:].partition('|')
            heading = {'ja': ja.strip(), 'zh': (zh or ja).strip()}
            continue
        if line == '---':
            flush()
            figure = None
            if segments:
                segments[-1].pause = SCENE_BREAK_PAUSE
            continue
        shown = _FIGURE.match(line)
        if shown:
            flush()
            if shown[1] == FIGURE_END:
                figure = None
            elif FIGURE_NAME.fullmatch(shown[1]):
                figure = shown[1]
            else:
                issues.append(ParseIssue(part, n, f'[圖:…] 要寫原文附圖的檔名（例如 [圖:ch_011_02.jpg]）或 [圖:{FIGURE_END}]'))
            continue
        if not line:
            flush()
            continue
        block.append((n, line))
    flush()

    if segments and segments[0].heading:
        # A short silence before each part's opening line lets the heading card show.
        segments[0].pause = max(segments[0].pause, BLOCK_PAUSE)
    return segments, issues, emotion


def part_files(path: Path, meta: dict) -> list[Path]:
    """A book's parts in reading order: meta.json's list, or parts/ by number (100.txt follows 99.txt)."""
    if meta.get('parts'):
        return [path / p for p in meta['parts']]
    return sorted((path / 'parts').glob('*.txt'),
                  key=lambda f: (0, int(f.stem), f.name) if f.stem.isdecimal() else (1, 0, f.name))


def load_story(path: Path, audio_profile: str = 'irodori') -> Story:
    meta = json.loads((path / 'meta.json').read_text(encoding='utf-8'))
    story = Story(path.name, path, meta, audio_profile=audio_profile)
    files = part_files(path, meta)
    emotion = 'neutral'
    for part, file in enumerate(files, 1):
        segs, issues, emotion = parse_part(file.read_text(encoding='utf-8'), part, len(story.segments), emotion)
        story.segments += segs
        story.issues += issues
    story.batches = fetch_batches(path, files)
    return story


# A continuation writes its parts minutes apart; the next one comes after the user has listened.
BATCHES_FILE = 'batches.json'
BATCH_GAP_SECONDS = 30 * 60
# A serial that has caught up with its source gets a chapter or two at a time: those short
# sessions pile up in one 集 until it has this many parts.
BATCH_MIN_PARTS = 5


def _created(file: Path) -> float:
    stat = file.stat()
    return getattr(stat, 'st_birthtime', stat.st_ctime)


def fetch_batches(path: Path, part_files: list[Path]) -> list[int]:
    """First part number of each writing session, kept in batches.json once seen.

    Parts not yet recorded join the last session unless they were created more than
    BATCH_GAP_SECONDS after every part before them and it already has BATCH_MIN_PARTS.

    `at` is when the newest recorded part was created, as of the time it was recorded: a part
    rewritten since is a new file with a new creation time, and must not pull the next
    continuation into the session before it."""
    count = len(part_files)
    file = path / BATCHES_FILE
    try:
        saved = json.loads(file.read_text(encoding='utf-8'))
        starts, seen, at = saved['starts'], saved['parts'], saved.get('at')
        if (type(seen) is not int or not isinstance(starts, list) or not starts or starts[0] != 1
                or any(type(s) is not int for s in starts) or starts != sorted(set(starts))):
            raise ValueError
        if type(at) not in (int, float):
            at = None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        starts, seen, at = [1], 0, None
    recorded = (starts, seen, at)
    if seen > count:
        starts, seen = [s for s in starts if s <= count] or [1], count
    if count and (seen < count or at is None):
        try:
            times = [_created(f) for f in part_files]
        except OSError:
            return starts
        old = times[:seen]
        # Every recorded part newer than the record: the files were copied or checked out since,
        # and only their own times can be compared with the new parts'.
        if old and (at is None or min(old) > at):
            at = max(old)
        for i in range(max(seen, 1), count):
            before = max(times[seen:i] if at is None else [at, *times[seen:i]])
            if times[i] - before > BATCH_GAP_SECONDS and i + 1 - starts[-1] >= BATCH_MIN_PARTS:
                starts = [*starts, i + 1]
        at = max(times[seen:] if at is None else [at, *times[seen:]])
        seen = count
    if (starts, seen, at) != recorded and count:
        try:
            file.write_text(json.dumps({'starts': starts, 'parts': seen, 'at': at}), encoding='utf-8')
        except OSError:
            pass
    return starts


# Per-story glossary (see format.md "glossary.md"): every continuation reads it so names, places and
# terms keep one spoken form and one subtitle form across fetch batches and sessions.
GLOSSARY_FILE = 'glossary.md'
GLOSSARY_COLUMNS = ('原文', '日文稿', '中文字幕', '避免寫法', '說明')
_KANA = re.compile(r'[぀-ヿ]')
_KANJI = re.compile(r'[一-鿿]')
_EMPTY_CELL = {'', '—', '－', '-', '無'}
GLOSSARY_LIST_LIMIT = 20


@dataclass
class GlossaryEntry:
    line: int
    source: str
    ja: str
    zh: str
    avoid: list[str]
    note: str


def needs_glossary(meta: dict) -> bool:
    # Finished legacy books are only played back.
    return meta.get('kind') != 'relay'


def load_glossary(path: Path) -> tuple[list[GlossaryEntry], list[str]] | None:
    """Table rows of stories/<id>/glossary.md and format problems; None when the file is missing."""
    file = path / GLOSSARY_FILE
    if not file.is_file():
        return None
    entries, issues = [], []
    for number, raw in enumerate(file.read_text(encoding='utf-8').splitlines(), 1):
        line = raw.strip()
        if not line.startswith('|'):
            continue
        cells = [c.strip() for c in line.strip('|').split('|')]
        if tuple(cells) == GLOSSARY_COLUMNS or all(re.fullmatch(r':?-{3,}:?', c) for c in cells):
            continue
        where = f'glossary.md 第 {number} 行'
        if len(cells) != len(GLOSSARY_COLUMNS):
            issues.append(f'{where}：表格要有 {len(GLOSSARY_COLUMNS)} 欄（{"、".join(GLOSSARY_COLUMNS)}），'
                          f'內容裡不能有「|」')
            continue
        source, ja, zh, avoid, note = cells
        source = '' if source in _EMPTY_CELL else source
        if not ja or not zh:
            issues.append(f'{where}：日文稿與中文字幕都要填')
            continue
        if CHINESE_ONLY.search(ja):
            issues.append(f'{where}：日文稿「{ja}」混入中文字，會被念成中文發音')
        if _KANA.search(zh):
            issues.append(f'{where}：中文字幕「{zh}」不能有假名，請寫成中文譯名')
        forms = [w.strip() for w in re.split(r'[、,，/／]', avoid) if w.strip() not in _EMPTY_CELL]
        entries.append(GlossaryEntry(number, source, ja, zh, forms, note))
    seen: dict[str, GlossaryEntry] = {}
    for entry in entries:
        if entry.ja in seen and seen[entry.ja].zh != entry.zh:
            issues.append(f'glossary.md 第 {entry.line} 行：日文稿「{entry.ja}」在第 {seen[entry.ja].line} 行'
                          f'已對應「{seen[entry.ja].zh}」，同一個寫法只能有一種字幕')
        seen.setdefault(entry.ja, entry)
    correct = [form for entry in entries for form in (entry.ja, entry.zh)]
    for entry in entries:
        for form in entry.avoid:
            if len(form) < 2:
                issues.append(f'glossary.md 第 {entry.line} 行：避免寫法「{form}」太短，會誤抓其他詞')
            elif any(form in ok for ok in correct):
                issues.append(f'glossary.md 第 {entry.line} 行：避免寫法「{form}」是某個條目正確寫法的一部分，'
                              f'會誤抓正確的句子')
    return entries, issues


def glossary_issues(story: Story) -> list[str]:
    """Missing or malformed glossary, and lines that use a spelling the glossary rules out."""
    if not needs_glossary(story.meta):
        return []
    loaded = load_glossary(story.path)
    if loaded is None:
        return ['還沒有術語表 glossary.md：照 format.md 的「glossary.md」整理人名、地名與術語'
                '（續寫既有的書時，從已寫的段落與原文整理）後再驗稿。']
    entries, issues = loaded
    if issues:
        return issues
    found = []
    for entry in entries:
        spoken = list(entry.avoid)
        # A kanji name the script spells in kana so the TTS reads it right (貴弘 -> タカヒロ).
        if entry.source and entry.source != entry.ja and _KANJI.search(entry.source) and not _KANJI.search(entry.ja):
            spoken.append(entry.source)
        for s in story.segments:
            for form in spoken:
                if form in s.ja:
                    found.append(f'第 {s.part} 段日文寫成「{form}」，術語表是「{entry.ja}」：{s.ja[:40]}')
            for form in entry.avoid:
                if form in s.zh:
                    found.append(f'第 {s.part} 段字幕寫成「{form}」，術語表是「{entry.zh}」：{s.zh[:40]}')
    if len(found) > GLOSSARY_LIST_LIMIT:
        found = found[:GLOSSARY_LIST_LIMIT] + [f'另有 {len(found) - GLOSSARY_LIST_LIMIT} 句與術語表不一致。']
    return found


SHORT_SENTENCE = 10
SHORT_SENTENCE_MIN_COUNT = 20
SHORT_SENTENCE_EXAMPLES = 8
WORD_LIMIT_EXAMPLES = 12
QUOTE_MIN_BLOCKS = 20
SHORT_LINE = 15


def _short_sentences(ja: str) -> tuple[int, int]:
    """(sentences of at most SHORT_SENTENCE characters, all sentences) in one spoken line."""
    sentences = [re.sub(r'[、，\s「」『』]', '', s) for s in re.split(r'[。？！?!…]+', ja)]
    sentences = [s for s in sentences if s]
    return sum(len(s) <= SHORT_SENTENCE for s in sentences), len(sentences)


# A part whose ordinary words are spelled in hiragana (やみ for 闇, 地めん for 地面): the voice has to
# guess the word and its accent, so the same word comes out differently from line to line. Normal
# prose in the library sits near 30% and never under 18%.
KANJI_SHARE_MIN = 0.17
KANJI_SHARE_MIN_CHARS = 200
KANJI_SHARE_EXAMPLES = 3
_SCRIPT_KANJI = re.compile(r'[一-鿿々]')
_HIRAGANA = re.compile(r'[ぁ-ゖ]')


def kana_issues(story: Story) -> list[str]:
    """Parts whose Japanese lines have too few kanji among kanji and hiragana. Katakana is left
    out of the count: names the glossary spells in kana are right as they are. Parts with recorded
    audio are left alone, like the writing habit limits."""
    if not needs_glossary(story.meta):
        return []
    recorded = {p.name for p in (story.path.parents[1] / 'output' / 'stories' / story.id).glob('*/*' + VOICE_EXT)}
    parts: dict[int, list[Segment]] = {}
    for s in story.segments:
        parts.setdefault(s.part, []).append(s)
    found = []
    for part, segments in parts.items():
        if any(f'{s.index:04d}-{s.key}{VOICE_EXT}' in recorded for s in segments):
            continue
        counts = [(len(_SCRIPT_KANJI.findall(s.ja)), len(_HIRAGANA.findall(s.ja))) for s in segments]
        kanji, hiragana = sum(c[0] for c in counts), sum(c[1] for c in counts)
        if kanji + hiragana < KANJI_SHARE_MIN_CHARS or kanji / (kanji + hiragana) >= KANJI_SHARE_MIN:
            continue
        thin = sorted(zip(segments, counts), key=lambda pair: pair[1][0] / max(1, sum(pair[1])))
        found.append(f'第 {part} 段的日文行，漢字只佔漢字加平假名的 {kanji / (kanji + hiragana):.0%}，至少 {KANJI_SHARE_MIN:.0%}。'
                     f'普通的詞寫成了平假名，語音分不出是哪個詞，同一個詞每句念得不一樣：照一般日文小說的寫法把漢字寫回來'
                     f'（やみ→闇、かご→加護、地めん→地面），句子不用改寫，字幕不動；術語表定為假名的名字照舊。例如：'
                     + ' ／ '.join(s.ja[:40] for s, _ in thin[:KANJI_SHARE_EXAMPLES]))
    return found


def overuse_issues(story: Story) -> list[str]:
    """Parts that break a writing habit limit from the character's character.json: a pet word said
    too often ("word_limits": {word: times per part, or {"limit": times, "hint": how to fix}}), her
    room named in a Japanese line by its Chinese name when it has a Japanese one ("room_ja"), too
    few lines where someone speaks ("quote_lines": fewest lines with 「 in a part of at least
    QUOTE_MIN_BLOCKS blocks), lines all of one length ("short_lines": fewest lines of at most
    SHORT_LINE characters in such a part), too many or too few pauses ("commas_per_sentence":
    highest average of 、 per sentence in such a part, or [lowest, highest]), or too many clipped
    sentences
    ("short_sentence_share": highest share of sentences of at most SHORT_SENTENCE characters).
    Parts with recorded audio are left alone: fixing them would re-record lines the listener may
    already have heard. "source_share" caps the whole adaptation's spoken length against the
    original it covers, recorded or not: a rewrite that keeps one line would otherwise skip it."""
    character = story.path.parents[1]
    try:
        config = json.loads((character / 'character.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    limits = config.get('word_limits') or {}
    room, room_ja = config.get('room'), config.get('room_ja')
    share = config.get('short_sentence_share')
    quotes = config.get('quote_lines')
    short_lines = config.get('short_lines')
    commas = config.get('commas_per_sentence')
    recorded = {p.name for p in (character / 'output' / 'stories' / story.id).glob('*/*' + VOICE_EXT)}
    parts: dict[int, list[Segment]] = {}
    for s in story.segments:
        parts.setdefault(s.part, []).append(s)
    found = []
    for part, segments in parts.items():
        if any(f'{s.index:04d}-{s.key}{VOICE_EXT}' in recorded for s in segments):
            continue
        if room and room_ja and room != room_ja and (lines := [s.ja for s in segments if room in s.ja]):
            found.append(f'第 {part} 段的日文行寫了「{room}」，那是中文名，語音念不出固定的音。日文行改成「{room_ja}」，'
                         f'字幕照舊寫「{room}」：' + ' ／ '.join(line[:40] for line in lines[:WORD_LIMIT_EXAMPLES]))
        for word, limit in limits.items():
            hint = '留下最需要的，其餘換別的接法或拆成兩句，意思不變'
            if isinstance(limit, dict):
                limit, hint = limit.get('limit', 0), limit.get('hint') or hint
            lines = [s.ja for s in segments if word in s.ja]
            count = sum(line.count(word) for line in lines)
            if count > limit:
                found.append(f'第 {part} 段「{word}」出現 {count} 次，每段最多 {limit} 次。{hint}：'
                             + ' ／ '.join(line[:40] for line in lines[:WORD_LIMIT_EXAMPLES]))
        spoken_lines = sum('「' in s.ja for s in segments)
        if quotes and len(segments) >= QUOTE_MIN_BLOCKS and spoken_lines < quotes:
            found.append(f'第 {part} 段只有 {spoken_lines} 句帶「」的台詞，至少 {quotes} 句。這樣是在摘要劇情：'
                         f'挑有對話、爭執或心聲的地方，讓人物自己開口說兩到四句，保留原本的口氣，'
                         f'不用一句敘述帶過。')
        if len(segments) >= QUOTE_MIN_BLOCKS:
            brief = sum(len(s.ja) <= SHORT_LINE for s in segments)
            if short_lines and brief < short_lines:
                found.append(f'第 {part} 段只有 {brief} 行不到 {SHORT_LINE} 個字，至少 {short_lines} 行。每一行都差不多長，'
                             f'念起來是平的：在轉折、反應和台詞的地方放短短一句，其他行該長就長，'
                             f'不要每行都修成同樣的長度。')
            sentences = sum(len([x for x in re.split(r'[。？！?!…]+', s.ja) if x.strip('「」『』 ')]) for s in segments)
            pauses = sum(s.ja.count('、') for s in segments)
            fewest, commas_max = commas if isinstance(commas, list) else (0, commas)
            if commas and sentences and pauses / sentences < fewest:
                long = sorted((s.ja for s in segments if '、' not in s.ja), key=len, reverse=True)
                found.append(f'第 {part} 段平均每句只有 {pauses / sentences:.2f} 個讀點，至少 {fewest:.2f} 個。讀點幾乎都拿掉了，'
                             f'長句念起來沒有換氣的地方：在接續詞後面、長的修飾語後面、列舉的項目之間照自然的日文加回「、」，'
                             f'短句不用加。沒有讀點的長句：'
                             + ' ／ '.join(line[:40] for line in long[:SHORT_SENTENCE_EXAMPLES]))
            commas = commas_max
            if commas and sentences and pauses / sentences > commas:
                heavy = sorted((s.ja for s in segments), key=lambda line: -line.count('、'))
                found.append(f'第 {part} 段平均每句 {pauses / sentences:.2f} 個讀點，最多 {commas:.2f} 個。讀點太多，'
                             f'語音會一頓一頓：拿掉短主語後面的「、」（彼女は、→彼女は），一句裡留一個停頓，'
                             f'還是太長就拆成兩句。讀點最多的幾行：'
                             + ' ／ '.join(line[:40] for line in heavy[:SHORT_SENTENCE_EXAMPLES]))
        if not share:
            continue
        counts = [_short_sentences(s.ja) for s in segments]
        short, total = sum(c[0] for c in counts), sum(c[1] for c in counts)
        if total >= SHORT_SENTENCE_MIN_COUNT and short / total > share:
            clipped = [s.ja for s, c in sorted(zip(segments, counts), key=lambda pair: -pair[1][0]) if c[0]]
            found.append(f'第 {part} 段有 {short / total:.0%} 的句子不到 {SHORT_SENTENCE} 個字，最多 {share:.0%}。'
                         f'講劇情的句子要聽得出是誰、做了什麼、和前一句什麼關係：補上主語與連接詞，'
                         f'把相鄰的碎句併成完整的一句，內容不變；她自己的反應可以留短句。例如：'
                         + ' ／ '.join(line[:40] for line in clipped[:SHORT_SENTENCE_EXAMPLES]))
    limit = config.get('source_share')
    source = _source_chars(story) if limit else 0
    spoken = sum(len(s.ja) for s in story.segments)
    if source and spoken / source > limit:
        found.append(f'說書稿日文 {spoken} 字，是原文 {source} 字的 {spoken / source:.0%}，最多 {limit:.0%}。'
                     f'這樣是把原文逐段重講了一遍：只留主線和最有意思的例子，相近的段落併成一兩句，'
                     f'用她自己的話濃縮，反應照平常的份量。')
    return found


# A book retold from a work written elsewhere, by kind: the key of `source` that names the work,
# what that name looks like, and what its folder under _sources is prefixed with. `cowrite` is a
# work from the writing desk (works/<id>), put there by the desk rather than fetched.
ADAPTED = {'syosetu': ('ncode', r'[0-9A-Za-z]+', ''), 'kakuyomu': ('work_id', r'[0-9]+', 'kakuyomu-'),
           'cowrite': ('work_id', r'[0-9]{8}-[0-9a-f]{6}', 'cowrite-')}
# The desk's manuscripts are Chinese, which says in a character what Japanese says in more.
ZH_TO_JA = 1.6


def source_ref(meta: dict) -> tuple[str, str, str] | None:
    """(key, code, folder under _sources) of the work an adaptation was made from; None for other
    books and for a source that does not name its work properly."""
    found = ADAPTED.get(meta.get('kind')) if isinstance(meta, dict) else None
    source = meta.get('source') if found else None
    if not isinstance(source, dict):
        return None
    key, pattern, prefix = found
    code = source.get(key)
    if not isinstance(code, str) or not re.fullmatch(pattern, code):
        return None
    return key, code, prefix + code


def source_folder(path: Path, meta: dict) -> Path | None:
    """Where the fetched original of an adaptation is kept; None for other books."""
    ref = source_ref(meta)
    return path.parent / '_sources' / ref[2] if ref else None


def figure_file(path: Path, name: str) -> Path | None:
    """A book's picture `name`: the copy kept with the book, or None."""
    if not isinstance(name, str) or not FIGURE_NAME.fullmatch(name):
        return None
    file = path / FIGURE_FOLDER / name
    return file if file.is_file() else None


def adopt_figures(story: Story) -> list[str]:
    """Copy the pictures the parts name from the fetched original into the book's own folder, so
    the book keeps them when the original is fetched again or cleared. Returns what is wrong: a
    part names a picture that is in neither place."""
    found = []
    origin = source_folder(story.path, story.meta)
    for name in dict.fromkeys(s.figure for s in story.segments if s.figure):
        if figure_file(story.path, name):
            continue
        fetched = origin / FIGURE_FOLDER / name if origin else None
        if fetched and fetched.is_file() and fetched.stat().st_size <= 8 * 1024 * 1024:
            (story.path / FIGURE_FOLDER).mkdir(exist_ok=True)
            shutil.copyfile(fetched, story.path / FIGURE_FOLDER / name)
        else:
            part = next(s.part for s in story.segments if s.figure == name)
            found.append(f'第 {part} 段的 [圖:{name}] 找不到這張圖。檔名照原文裡「［原文附圖：img/檔名］」寫的抄，'
                         f'只寫檔名；原文沒有這張圖就把這一行刪掉。')
    return found


def _source_chars(story: Story) -> int:
    """Characters of the fetched original that the story covers; 0 when it is not an adaptation or
    a covered chapter is missing from _sources."""
    source = story.meta.get('source')
    if not isinstance(source, dict):
        return 0
    ref = source_ref(story.meta)
    covered = source.get('chapters_covered')
    if not ref or not isinstance(covered, list) or len(covered) != 2 or not all(type(n) is int for n in covered):
        return 0
    code = ref[2]
    total = 0
    for chapter in range(covered[0], covered[1] + 1):
        try:
            text = (story.path.parent / '_sources' / str(code) / f'ch_{chapter:03d}.txt').read_text(encoding='utf-8')
        except OSError:
            return 0
        total += len(re.sub(r'\s', '', text))
    return round(total * ZH_TO_JA) if story.meta.get('kind') == 'cowrite' else total


class Library:
    def __init__(self, root: Path, audio_profile: str = 'irodori', output_root: Path | None = None):
        self.root = root
        self.audio_profile = audio_profile
        self.output_root = output_root
        self._cache: dict[str, tuple[float, Story]] = {}

    def _stamp(self, path: Path) -> float:
        files = [path / 'meta.json', *(path / 'parts').glob('*.txt')]
        return max((f.stat().st_mtime for f in files if f.exists()), default=0)

    def get(self, story_id: str) -> Story:
        path = self.root / story_id
        if not (path / 'meta.json').is_file() or path.parent != self.root:
            raise KeyError(story_id)
        stamp = self._stamp(path)
        cached = self._cache.get(story_id)
        if cached and cached[0] == stamp:
            return cached[1]
        story = load_story(path, self.audio_profile)
        story.output_root = self.output_root
        self._cache[story_id] = (stamp, story)
        return story

    def ids(self) -> list[str]:
        return [p.name for p in self.root.iterdir() if (p / 'meta.json').is_file() and not p.name.startswith('_')]

    def list(self) -> list[dict]:
        out = []
        for story_id in self.ids():
            try:
                story = self.get(story_id)
            except Exception as e:  # a half-written story should not hide the rest
                out.append({'id': story_id, 'title': story_id, 'error': str(e)})
                continue
            item = story.summary()
            item['progress'] = read_progress(story.path)
            item['audio_ready'] = count_ready(story)
            out.append(item)
        out.sort(key=lambda s: (s.get('progress') or {}).get('updated', s.get('created', '')), reverse=True)
        return out


def audio_folder(story: Story) -> Path:
    if story.output_root is not None:
        return story.output_root / 'stories' / story.id / story.audio_profile
    return story.path / 'audio' / story.audio_profile


def audio_path(story: Story, seg: Segment) -> Path:
    return audio_folder(story) / f'{seg.index:04d}-{seg.key}{VOICE_EXT}'


def count_ready(story: Story) -> int:
    folder = audio_folder(story)
    if not folder.is_dir():
        return 0
    have = {p.name for p in folder.glob('*' + VOICE_EXT)}
    return sum(1 for s in story.segments if audio_path(story, s).name in have)


def tidy_audio(story: Story) -> set[str]:
    """Match the recordings to the script after a part was rewritten or edited. A line whose words
    did not change keeps its recording even when its number moved (lines were added or removed
    before it); recordings no line uses any more are deleted. Returns the file names in use."""
    folder = audio_folder(story)
    wanted = {audio_path(story, s).name: s for s in story.segments}
    if not folder.is_dir():
        return set(wanted)
    have = {p.name for p in folder.glob('*' + VOICE_EXT)}
    spare: dict[str, list[str]] = {}
    for name in sorted(have - wanted.keys()):
        spare.setdefault(name[:-len(VOICE_EXT)].partition('-')[2], []).append(name)
    kept: dict[str, str] = {s.key: name for name, s in wanted.items() if name in have}
    for name, seg in wanted.items():
        if name in have:
            continue
        try:
            if spare.get(seg.key):
                (folder / spare[seg.key].pop()).replace(folder / name)
            elif seg.key in kept:
                shutil.copyfile(folder / kept[seg.key], folder / name)
            else:
                continue
        except OSError:
            continue
        kept[seg.key] = name
    for names in spare.values():
        for name in names:
            try:
                (folder / name).unlink()
            except OSError:  # still being served; the next tidy takes it
                pass
    return set(wanted)


def read_progress(path: Path) -> dict | None:
    f = path / 'progress.json'
    if not f.is_file():
        return None
    try:
        return json.loads(f.read_text(encoding='utf-8'))
    except json.JSONDecodeError:
        return None


def write_progress(path: Path, data: dict) -> None:
    (path / 'progress.json').write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
