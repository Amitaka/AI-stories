"""A scenario written at the desk, made ready to be posted on pixiv as a クトゥルフ神話TRPG
scenario: the names the rulebook gives the skills, what the posting form asks for, and the
caption and the text as they are pasted. Nothing here posts anything."""
from __future__ import annotations

import re

# (as the desk's scenarios write it, the 6th edition's name, the 7th edition's name)
SKILLS = (
    ('觀察', '目星', '目星'), ('聆聽', '聞き耳', '聞き耳'), ('圖書館', '図書館', '図書館'),
    ('心理學', '心理学', '心理学'), ('說服', '説得', '説得'), ('話術', '言いくるめ', '言いくるめ'),
    ('信用', '信用', '信用'), ('開鎖', '鍵開け', '鍵開け'), ('隱密', '隠れる／忍び歩き', '隠密'),
    ('追蹤', '追跡', '追跡'), ('攀爬', '登攀', '登攀'), ('跳躍', '跳躍', '跳躍'), ('游泳', '水泳', '水泳'),
    ('閃避', '回避', '回避'), ('格鬥', 'こぶし（パンチ）', '近接戦闘（格闘）'), ('投擲', '投擲', '投擲'),
    ('急救', '応急手当', '応急手当'), ('醫學', '医学', '医学'), ('神秘學', 'オカルト', 'オカルト'),
    ('歷史', '歴史', '歴史'), ('電腦', 'コンピューター', 'コンピューター'), ('機械修理', '機械修理', '機械修理'),
    ('電器修理', '電気修理', '電気修理'), ('攝影', '写真術', '芸術／製作（写真）'), ('駕駛', '運転', '運転'),
    ('藝術', '芸術', '芸術／製作'), ('導航', 'ナビゲート', 'ナビゲート'),
    ('科學', '該当する学問技能（物理学・化学・生物学など）', '科学'),
)
ABILITIES = (
    ('力量', 'STR×5', 'STR'), ('體質', 'CON×5', 'CON'), ('敏捷', 'DEX×5', 'DEX'), ('意志', 'POW×5', 'POW'),
    ('幸運', '幸運', '幸運'), ('靈感', 'アイデア', 'アイデア'), ('知識', '知識', '知識'),
)
EDITIONS = {'6': 'クトゥルフ神話TRPG（第6版）', '7': '新クトゥルフ神話TRPG（第7版）'}
# The desk's names that are not Japanese as they stand: one left in a translation was not translated.
_LEFT = ('觀察', '聆聽', '圖書館', '心理學', '說服', '開鎖', '隱密', '追蹤', '閃避', '格鬥', '醫學', '神秘學',
         '歷史', '電腦', '電器修理', '攝影', '駕駛', '藝術', '導航', '科學', '體質', '靈感')
_ROLL = re.compile('判定|成功|失敗')

# The parts a desk scenario starts with -> the chapter each goes under.
HEADINGS = {'給玩家的導入': 'あらすじ', '真相': '背景（真相）', '登場人物': 'NPC', '場景': '本編',
            '線索鏈': '手がかりの流れ', '結局': 'エンディング', '主持提醒': 'KP向けの補足'}
OPENING = '給玩家的導入'
RATINGS = ('全年齢', 'R-18', 'R-18G')
AI = {'yes': 'はい', 'no': 'いいえ'}
# What the author allows of the scenario: his own to say, a line each in the caption.
TERMS = {
    'remix': ('可以改編', 'シナリオの改変はご自由にどうぞ。'),
    'replay': ('可以公開 replay 與直播', 'リプレイ・セッション動画の公開や配信はご自由にどうぞ。'),
    'credit': ('公開時註明劇本名與作者', '公開の際はシナリオ名と作者名の記載をお願いします。'),
    'noclaim': ('禁止自稱作者、轉載與再發布', '自作発言・無断転載・再配布はご遠慮ください。'),
    'nospoil': ('公開場合請勿劇透', '公開の場でのネタバレにはご配慮ください。'),
    'report': ('使用報告隨意', '利用報告は任意です。'),
}
TITLE_MOST, INTRO_MOST, LINE_MOST, TAG_MOST, TAGS_MOST, CAPTION_MOST = 100, 1000, 60, 30, 10, 3000
# The notice the publisher's guideline for fan works asks every fan scenario to carry, as it words it.
NOTICE = ('本作は、「株式会社アークライト」及び「株式会社KADOKAWA」が権利を有する『クトゥルフ神話TRPG』シリーズの二次創作物です。\n'
          'Call of Cthulhu is copyright ©1981, 2015, 2019 by Chaosium Inc. ;all rights reserved. Arranged by Arclight Inc.\n'
          'Call of Cthulhu is a registered trademark of Chaosium Inc.\n'
          'PUBLISHED BY KADOKAWA CORPORATION　「クトゥルフ神話TRPG」「新クトゥルフ神話TRPG」')
RULE = '--------'
KEEPER_ONLY = '※ここから先はKP向けの情報です。プレイヤーとして遊ぶ予定の方は読まないでください。'


def _column(edition: str) -> int:
    return 2 if edition == '7' else 1


def skills_table(edition: str) -> list[str]:
    """What her prompt says each of the desk's skills and abilities is called in that edition."""
    return [f'{row[0]} → {row[_column(edition)]}' for row in SKILLS + ABILITIES]


def left_in_chinese(ja: str) -> str:
    """A skill still under the desk's own name in a translation, or ''."""
    return next((name for name in _LEFT if name in ja), '')


def recommended(text: str, edition: str) -> list[str]:
    """The skills the scenario asks rolls of most, by the edition's names: what it recommends."""
    counts = {}
    for line in text.splitlines():
        if _ROLL.search(line):
            for row in SKILLS:
                if row[0] in line:
                    counts[row] = counts.get(row, 0) + 1
    rows = sorted(counts, key=lambda row: -counts[row])
    often = [row for row in rows if counts[row] >= 2] or rows[:3]
    return [row[_column(edition)] for row in often[:5]]


def players_word(players: dict) -> str:
    low, high = players['min'], players['max']
    return f'{low}人' if low == high else f'{low}～{high}人'


def _line(value, label: str, most: int, need: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(f'{label}要是文字。')
    value = re.sub(r'\s+', ' ', value).strip()
    if need and not value:
        raise ValueError(f'{label}還沒填。')
    if len(value) > most:
        raise ValueError(f'{label}最多 {most} 字，現在有 {len(value)} 字。')
    return value


def tags_of(value) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(tag, str) for tag in value):
        raise ValueError('標籤的格式不對。')
    tags = [tag.strip().lstrip('#＃') for tag in value if tag.strip()]
    if not 1 <= len(tags) <= TAGS_MOST:
        raise ValueError(f'標籤 1～{TAGS_MOST} 個。')
    if any(len(tag) > TAG_MOST or re.search(r'\s', tag) for tag in tags) or len(set(tags)) != len(tags):
        raise ValueError(f'標籤每個 {TAG_MOST} 字以內，不能有空格，也不能重複。')
    return tags


def sheet(data) -> dict:
    """The sheet as it is kept. What he has not chosen yet (whether an AI made it) may wait; the
    export will not."""
    if not isinstance(data, dict):
        raise ValueError('投稿資料的格式不對。')
    intro = data.get('intro')
    if not isinstance(intro, str) or not intro.strip():
        raise ValueError('あらすじ還沒填。')
    if len(intro.strip()) > INTRO_MOST:
        raise ValueError(f'あらすじ最多 {INTRO_MOST} 字，現在有 {len(intro.strip())} 字。')
    edition, rating, ai = data.get('edition') or '6', data.get('rating') or RATINGS[0], data.get('ai') or ''
    if edition not in EDITIONS:
        raise ValueError('規則書的版本只有第 6 版與第 7 版。')
    if rating not in RATINGS:
        raise ValueError('年齡限制只有全年齢、R-18、R-18G。')
    if ai not in ('', *AI):
        raise ValueError('AI 生成作品只能選是或不是。')
    terms = data.get('terms') or []
    if not isinstance(terms, list) or any(term not in TERMS for term in terms):
        raise ValueError('使用條件的格式不對。')
    zh = data.get('zh') or ''
    if not isinstance(zh, str) or len(zh) > 3000:
        raise ValueError('中文對照最多 3000 字。')
    return {'title': _line(data.get('title'), '標題', TITLE_MOST, need=True), 'intro': intro.strip(),
            'stage': _line(data.get('stage') or '', '舞台', LINE_MOST), 'style': _line(data.get('style') or '', '形式', LINE_MOST),
            'time': _line(data.get('time') or '', 'プレイ時間', LINE_MOST), 'skills': _line(data.get('skills') or '', '推奨技能', 120),
            'lost': _line(data.get('lost') or '', 'ロスト率', LINE_MOST), 'edition': edition,
            'tags': tags_of(data.get('tags')), 'rating': rating, 'ai': ai,
            'terms': [term for term in TERMS if term in terms], 'zh': zh.strip()}


def _about(kept: dict, players: dict) -> str:
    rows = [('舞台', kept['stage']), ('形式', kept['style']), ('推奨人数', players_word(players)), ('プレイ時間', kept['time']),
            ('推奨技能', kept['skills']), ('ロスト率', kept['lost']), ('対応ルール', EDITIONS[kept['edition']])]
    text = '■概要\n' + '\n'.join(f'{label}：{value}' for label, value in rows if value)
    if kept['terms']:
        text += '\n\n■ご利用について\n' + '\n'.join('・' + TERMS[term][1] for term in kept['terms'])
    return text


def caption(kept: dict, players: dict) -> str:
    """What stands under the title on the work's page: only what a player may know."""
    return f'{kept["intro"]}\n\n{_about(kept, players)}\n\n{RULE}\n{NOTICE}\n{RULE}'


def _laid_out(ja: str) -> str:
    """A part's lines as plain text: a list keeps its marks, and a line that is not of the list
    stands off from the list before it."""
    rows = []
    for line in ja.splitlines():
        item = line.startswith('- ')
        if not item and rows and rows[-1].startswith('・'):
            rows.append('')
        rows.append('・' + line[2:] if item else line)
    return '\n'.join(rows)


def body(kept: dict, players: dict, parts: list[dict]) -> str:
    """The text as it is pasted: a chapter a part, and a page break before what only the keeper reads."""
    front = [f'{kept["title"]}', f'[chapter:はじめに]\n{_about(kept, players)}']
    rest = list(parts)
    if rest and rest[0]['title'] == OPENING:
        front.append(f'[chapter:{rest[0]["heading"]}]\n{_laid_out(rest[0]["ja"])}')
        rest = rest[1:]
    front.append(KEEPER_ONLY)
    back = [f'[chapter:{part["heading"]}]\n{_laid_out(part["ja"])}' for part in rest]
    back.append(f'{RULE}\n{NOTICE}')
    return '\n\n'.join(front) + '\n[newpage]\n' + '\n\n'.join(back) + '\n'


def sheet_text(kept: dict, players: dict) -> str:
    """Each field under the name the posting form gives it."""
    rows = [('タイトル', kept['title']), ('キャプション', caption(kept, players)), ('タグ', '\n'.join(kept['tags'])),
            ('年齢制限', kept['rating']), ('AI生成作品', AI.get(kept['ai'], '（還沒選）')),
            ('オリジナル作品', '不勾（這是『クトゥルフ神話TRPG』的二次創作；pixiv 沒有明說這類劇本算不算，由你判斷）'),
            ('本文', '貼「本文.txt」的全部內容。[chapter:…] 會變成目次，[newpage] 是換頁。')]
    text = '\n\n'.join(f'【{label}】\n{value}' for label, value in rows)
    return text + (f'\n\n【中文對照】\n{kept["zh"]}' if kept['zh'] else '') + '\n'
