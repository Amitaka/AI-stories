"""The spoken reply format: [emotion] / Japanese / Chinese blocks, <choices> and <title>."""
from __future__ import annotations

import hashlib
import logging
import re

from hant import rows_to_hant, to_hant
from story import CHINESE_ONLY, EMOTIONS

log = logging.getLogger('reply_format')

TAG = re.compile(r'\[([a-z_]+)\]\s*')
TAG_LINE = re.compile(r'^\[([a-z_]+)\]\s*')
CJK = re.compile(r'[぀-ヿ一-鿿]')
KANA = re.compile(r'[぀-ヿ]')
LATIN = re.compile(r'[A-Za-z]')


def _english(row: str) -> bool:
    """Mostly Latin letters: the model thinking out loud in English, even when it quotes a kana
    word ("ChatGPT's nickname チャッピー…"). Such a row is never a spoken line or its subtitle."""
    return len(LATIN.findall(row)) > len(CJK.findall(row))


HAN = re.compile(r'[一-鿿]')
# Characters Japanese does not write: a row with one is Chinese, whatever kana it quotes.
ZH_MARK = re.compile(CHINESE_ONLY.pattern[:-1] + '你這來會對與應樣點]')


def _spoken(row: str) -> bool:
    """A Japanese line. A Chinese subtitle that names something in kana (カクヨム, なろう) is not
    one: it has characters only Chinese writes, or hardly any kana for its length."""
    kana = len(KANA.findall(row))
    if not kana or _english(row):
        return False
    return not ZH_MARK.search(row) and kana * 5 >= len(CJK.findall(row))
WORD = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)?")
QUOTED = re.compile(r'「[^」]*」|『[^』]*』|《[^》]*》|〈[^〉]*〉|“[^”]*”|"[^"]*"')
MARKUP = re.compile(r'</?[a-z]+>|\[[a-z_]+\]|https?://\S+')


def _work_note(row: str) -> bool:
    """An English note the model writes to itself between tool calls, quoting a word from the
    book ("Use 「茜」 for consistency.", "Add ダメがね to glossary and check."). Quoted words and
    kana do not make it Chinese; her own Chinese has more Han characters than English words."""
    bare = QUOTED.sub(' ', MARKUP.sub(' ', row))
    words = len(WORD.findall(bare))
    return words >= 2 and words >= len(HAN.findall(bare))


def drop_work_notes(text: str) -> str:
    """Unvoiced text without the rows that are English notes to itself; '' when nothing is left."""
    rows = text.split('\n')
    kept = [row for row in rows if not _work_note(row)]
    if len(kept) == len(rows):
        return text
    return re.sub(r'\n\s*\n(\s*\n)+', '\n\n', '\n'.join(kept)).strip()
CHOICES = re.compile(r'<choices>(.*?)</choices>', re.S)
TITLE = re.compile(r'<title>(.*?)</title>', re.S)
BOOKS = re.compile(r'<books>(.*?)</books>', re.S | re.I)
MAX_BOOKS = 5
WORK_URL = re.compile(r'https://(?:ncode\.syosetu\.com|novel18\.syosetu\.com|kakuyomu\.jp)/[\w\-./]*')


def work_url(text: str) -> str:
    """The なろう or カクヨム address in `text`; '' for anything else, so a card never links elsewhere."""
    m = WORK_URL.search(text or '')
    return m.group(0) if m else ''


def parse_books(text: str) -> list[dict]:
    """The candidates in <books>: a row each of 書名｜來源・狀態・話數｜一句介紹｜網址, with * in
    front of the one she would pick herself. The source and the address may be left out."""
    books: list[dict] = []
    for block in BOOKS.findall(text):
        for row in block.splitlines():
            row = re.sub(r'^[-・\s]+', '', row.strip())
            pick = bool(re.match(r'(?:[*＊](?![*＊])|★)', row))  # ** is markdown bold, not her mark.
            fields = [f.strip().strip('*＊★').strip() for f in re.split(r'[|｜]', row)]
            url = next((work_url(f) for f in fields if work_url(f)), '')
            fields = [rows_to_hant(f) for f in fields if not re.match(r'\s*<?https?://', f)]
            title = (fields[0] if fields else '').removeprefix('《').removesuffix('》').strip()
            if not title:
                continue
            meta, hook = (fields[1], '｜'.join(fields[2:])) if len(fields) > 2 else ('', ''.join(fields[1:]))
            books.append({'title': title, 'meta': meta, 'hook': hook, 'url': url,
                          'pick': pick and not any(b['pick'] for b in books)})
    return books[:MAX_BOOKS]


def book_choice(book: dict) -> str:
    """What picking a candidate says for the listener."""
    return f"我想聽《{book['title']}》"


VOICE_KEY = re.compile(r'[0-9a-f]{12}')


def voice_key(ja: str, emotion: str) -> str:
    """Same key as story.Segment.key, so the same sentence is never recorded twice."""
    return hashlib.sha1(f'{ja}\x00{emotion}'.encode('utf-8')).hexdigest()[:12]


def _rows(text: str) -> list[tuple[int, str]]:
    """Rows in order with the number of their block (blocks are split by blank lines)."""
    rows: list[tuple[int, str]] = []
    for number, block in enumerate(re.split(r'\n\s*\n', text)):
        rows += [(number, r.strip()) for r in block.splitlines() if r.strip() and not r.strip().startswith('//')]
    return rows


def _untag(row: str) -> str:
    return TAG.sub(lambda m: '' if m.group(1) in EMOTIONS else m.group(0), row).strip()


def split_layout(text: str) -> tuple[list[tuple[str, str]], list[str]] | None:
    """A reply that speaks every Japanese line first and puts the subtitles together after the
    last one, instead of under each line: ([(emotion, Japanese)], [Chinese]) in order, or None
    for any other layout. The two lists pair up by position when they are the same length."""
    body = TITLE.sub('', CHOICES.sub('', text)).strip()
    rows, emotion = [], 'neutral'
    sizes: dict[int, int] = {}
    for number, row in _rows(body):
        m = TAG_LINE.match(row)
        if m and m.group(1) in EMOTIONS:
            emotion = m.group(1)
        row = _untag(row)
        if row:
            rows.append((number, emotion, row))
            sizes[number] = sizes.get(number, 0) + 1

    spoken = _spoken
    lead = 0
    while lead < len(rows) and sizes[rows[lead][0]] == 1 and spoken(rows[lead][2]):
        lead += 1
    if not lead:
        return None  # The first line has its subtitle under it: the usual layout.
    if lead < len(rows) and spoken(rows[lead][2]):
        lead += 1  # The last Japanese line, with every subtitle right under it.
    ja = [(emotion, row) for _, emotion, row in rows[:lead]]
    zh = [row for _, _, row in rows[lead:]]
    if len(ja) < 2 or not zh or any(_english(row) for row in zh):
        return None
    if len(zh) != len(ja) and any(_spoken(row) for row in zh):
        return None  # Pairs after a line that lost its subtitle, not a block of subtitles.
    return ja, zh


def swapped_layout(text: str) -> list[tuple[str, str, str]] | None:
    """A reply whose every pair is written subtitle first, the Japanese line under it:
    [(emotion, Japanese, Chinese)] in order, or None for any other layout."""
    body = BOOKS.sub('', TITLE.sub('', CHOICES.sub('', text))).strip()
    rows, emotion = [], 'neutral'
    for _, row in _rows(body):
        m = TAG_LINE.match(row)
        if m and m.group(1) in EMOTIONS:
            emotion = m.group(1)
        row = _untag(row)
        if row:
            rows.append((emotion, row))
    if not rows or len(rows) % 2:
        return None
    pairs = []
    for (emotion, zh), (_, ja) in zip(rows[::2], rows[1::2]):
        if _spoken(zh) or _english(zh) or not HAN.search(zh) or not _spoken(ja):
            return None
        pairs.append((emotion, ja, zh))
    return pairs


def parse_reply(text: str, voiced: bool) -> dict:
    """The character's reply -> a chat event. Emotion tags set the face and are hidden; <choices> become
    buttons; <books> become candidate cards; <title> names a TRPG scenario. In voiced modes, blocks of [emotion] / Japanese / Chinese
    (the story format) become spoken lines; anything else is shown as plain text."""
    choices: list[str] = []
    for c in CHOICES.findall(text):
        choices += [rows_to_hant(s.strip()) for s in c.split('|') if s.strip()]
    text = CHOICES.sub('', text)
    books = parse_books(text)
    text = BOOKS.sub('', text)
    titles = [rows_to_hant(t.strip()) for t in TITLE.findall(text) if t.strip()]
    text = TITLE.sub('', text).strip()
    event: dict = {'type': 'hinata', 'choices': choices}
    if books:
        event['books'] = books
    if titles:
        event['title'] = titles[-1]

    if not voiced:
        tags = [t for t in TAG.findall(text) if t in EMOTIONS]
        event['emotion'] = tags[0] if tags else None
        text = TAG.sub(lambda m: '' if m.group(1) in EMOTIONS else m.group(0), text).strip()
        # She talks in Chinese here; a Japanese line above its Chinese is the 閒聊 format carried
        # over, and only the Chinese is hers to show. All Japanese stays: there is nothing else.
        rows = text.split('\n')
        kept = [row for row in rows if not _spoken(row)]
        if len(kept) < len(rows) and any(HAN.search(row) for row in kept):
            log.info('dropped Japanese rows from a Chinese reply: %s', [r for r in rows if _spoken(r)][:5])
            text = re.sub(r'\n\s*\n(\s*\n)+', '\n\n', '\n'.join(kept)).strip()
        event['text'] = rows_to_hant(text)
        return event

    lines: list[dict] = []
    shown: list[str] = []
    emotion = 'neutral'
    first: str | None = None

    untag = _untag

    def tagged(row: str) -> bool:
        m = TAG_LINE.match(row)
        return bool(m and m.group(1) in EMOTIONS)

    # Rows in order with their block; models sometimes drop the blank lines between blocks or put
    # one between every row, so a Japanese row pairs with the Chinese row after it either way.
    rows = _rows(text)
    split = split_layout(text)
    if split:
        ja, zh = split
        event['emotion'] = ja[0][0]
        if len(ja) == len(zh):
            # Every line first, then every subtitle: the same lines, paired up by position.
            lines = [{'key': voice_key(row, emotion), 'ja': row, 'zh': to_hant(sub), 'emotion': emotion}
                     for (emotion, row), sub in zip(ja, zh)]
            shown = [line['zh'] for line in lines]
        else:
            # Subtitles are missing: which line each belongs to is a guess, so nothing is spoken.
            log.warning('subtitles apart from their lines and not one each: %d lines, %d subtitles', len(ja), len(zh))
            shown = [rows_to_hant(row) for _, row in ja] + [rows_to_hant(row) for row in zh]
        event['lines'] = lines
        event['text'] = '\n'.join(shown)
        return event
    swapped = swapped_layout(text)
    if swapped:
        # Each subtitle above its line instead of under it: the same pairs, the right way round.
        lines = [{'key': voice_key(ja, emotion), 'ja': ja, 'zh': to_hant(zh), 'emotion': emotion}
                 for emotion, ja, zh in swapped]
        event['emotion'] = swapped[0][0]
        event['lines'] = lines
        event['text'] = '\n'.join(line['zh'] for line in lines)
        return event
    sizes: dict[int, int] = {}
    for number, row in rows:
        if untag(row):
            sizes[number] = sizes.get(number, 0) + 1
    i = 0
    while i < len(rows):
        number, row = rows[i]
        if tagged(row):
            m = TAG_LINE.match(row)
            emotion = m.group(1)
            first = first or emotion
            row = row[m.end():].strip()
        row = untag(row)
        if not row:
            i += 1
            continue
        if _spoken(row) and i + 1 < len(rows) and not tagged(rows[i + 1][1]):
            following, nxt = rows[i + 1]
            zh = untag(nxt)
            # A two-row block is a pair even if its second row reads as Japanese.
            if zh and not _english(zh) and (not _spoken(zh) or (following == number and sizes.get(number) == 2)):
                zh = to_hant(zh)  # some models slip into simplified Chinese now and then
                lines.append({'key': voice_key(row, emotion), 'ja': row, 'zh': zh, 'emotion': emotion})
                shown.append(zh)
                i += 2
                continue
        shown.append(rows_to_hant(row))
        i += 1
    if lines and len(shown) > len(lines):
        # She answered in blocks; loose text around them is the model thinking out loud
        # ("keep format strictly…"), not something the character says.
        log.info('dropped loose text: %s', [r for r in shown if r not in {l['zh'] for l in lines}][:5])
        shown = [l['zh'] for l in lines]
    event['emotion'] = first
    event['lines'] = lines
    event['text'] = '\n'.join(shown)
    return event


def check_spoken(lines: list[dict], shortest: int = 4, longest: int = 60) -> None:
    """Raises ValueError, worded for the retry prompt, when a Japanese line cannot be spoken.
    A line may carry `said`, what the voice is handed in its place: letters are looked for there."""
    for line in lines:
        ja = line['ja']
        if not shortest <= len(ja) <= longest:
            raise ValueError(f'日文每句 {shortest}～{longest} 字，這句有 {len(ja)} 字：{ja}')
        if LATIN.search(line.get('said') or ja):
            raise ValueError(f'日文行不能有英文字母，人名要寫片假名：{ja}')
        if bad := CHINESE_ONLY.search(ja):
            raise ValueError(f'日文行出現只屬於中文的字「{bad.group()}」：{ja}')


def validate_spoken(text: str, what: str, most: int = 2, shortest: int = 4, longest: int = 60) -> list[dict]:
    """A short spoken reply -> its lines: one to `most` blocks, no choices. `what` names the
    reply in the error. Raises ValueError when off-format."""
    if '<choices' in text:
        raise ValueError(f'{what}不能有選項')
    lines = parse_reply(text, voiced=True)['lines']
    if not 1 <= len(lines) <= most:
        raise ValueError(f'需要 1～{most} 個區塊（情緒標籤＋日文＋中文），這次有 {len(lines)} 個')
    check_spoken(lines, shortest, longest)
    return lines
