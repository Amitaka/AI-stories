"""Pre-written lines (characters/<id>/greetings.json over the defaults) and the time of day."""
from __future__ import annotations

import json
import logging
from pathlib import Path
import random
import time

from reply_format import LATIN
from story import CHINESE_ONLY, EMOTIONS

log = logging.getLogger('greetings')


def day_part(hour: int) -> str:
    """Which set of greetings an hour gets. Night is 1:00 to 5:00 only: its lines all tease the
    listener for being up late, so the evening set runs past midnight."""
    if 5 <= hour < 11:
        return 'morning'
    if 11 <= hour < 17:
        return 'afternoon'
    if hour >= 17 or hour < 1:
        return 'evening'
    return 'night'


def time_of_day(h: int) -> str:
    """The Chinese part of the day the prompts use for an hour."""
    return ('深夜' if h < 5 else '清晨' if h < 7 else '早上' if h < 11 else '中午' if h < 13
            else '下午' if h < 17 else '傍晚' if h < 19 else '晚上' if h < 23 else '深夜')


def now_note(t: time.struct_time | None = None) -> str:
    """The time line put in front of every message to Claude."""
    t = t or time.localtime()
    h = t.tm_hour
    part = time_of_day(h)
    weekday = '一二三四五六日'[t.tm_wday]
    return f'（現在時間：{t.tm_mon}月{t.tm_mday}日 星期{weekday} {part} {h % 12 or 12}:{t.tm_min:02d}）'


# Generic opening lines; each character overrides them with characters/<id>/greetings.json.
# Spoken lines are [emotion, Japanese, Chinese]; story mode is unvoiced Chinese per time of day.
DEFAULT_GREETINGS = {
    'discuss': {
        'open': [['curious', '聞き終わって、いまどんな気分？', '聽完之後，現在是什麼心情？']],
        'again': [['smile', '前に話したことも思い出しながら、続きを話そう。', '也想想上次聊到的事，我們接著聊吧。']],
    },
    'together': {
        'visit': {'default': [['smile', '一緒にお話を聞かせてもらうね。', '讓我一起聽故事吧。']]},
        'welcome': {'default': [['smile', 'いらっしゃい。一緒に聞きましょう。', '歡迎，一起聽吧。']]},
        # Arriving while no book is open: nothing is being told yet.
        'visit_idle': {'default': [['smile', '遊びに来たよ。お話が始まるまで、ここで待ってるね。', '我來玩了。故事開始之前，我在這裡等。']]},
        'welcome_idle': {'default': [['smile', 'いらっしゃい。本が決まったら、一緒に聞きましょう。', '歡迎。等書選好了，我們一起聽吧。']]},
        'leave': {'default': [['smile', 'そろそろ帰るね。また一緒に聞こう。', '我該回去了，下次再一起聽吧。']]},
        'farewell': {'default': [['smile', 'また来てね。お話の続きを楽しみに。', '下次再來吧，期待故事的後續。']]},
        # Going home before any book was opened: no story was heard.
        'leave_idle': {'default': [['smile', '今日はこのへんで帰るね。お話は、また今度聞かせて。', '今天先回去了。故事下次再講給我聽吧。']]},
        'farewell_idle': {'default': [['smile', 'また来てね。次は一緒にお話を聞きましょう。', '下次再來吧。到時候一起聽故事。']]},
        # Invited to play (跑團) with no game on the table yet, and going home before one started.
        'visit_table': {'default': [['smile', 'お邪魔します。今日は卓を囲むって聞いて、来たよ。', '打擾了。聽說今天要跑團，我就來了。']]},
        'welcome_table': {'default': [['smile', 'いらっしゃい。筋書きが決まったら、始めようね。', '歡迎。等劇本選好了就開始吧。']]},
        'leave_table': {'default': [['smile', '今日はこのへんで帰るね。卓は、また今度。', '今天先回去了。跑團下次再玩吧。']]},
        'farewell_table': {'default': [['smile', 'また来てね。次は一緒に卓を囲もう。', '下次再來吧。到時候一起跑一團。']]},
        # Going home after a game of AI 自動跑團: the guest played, the host kept the game.
        'leave_trpg': {'default': [['smile', '楽しい卓だったよ。そろそろ帰るね。', '這一團很好玩。我該回去了。']]},
        'farewell_trpg': {'default': [['smile', 'また来てね。次も一緒に卓を囲もう。', '下次再來吧，再一起跑一團。']]},
        'wrap': {'default': [['smile', 'お話の余韻を、ゆっくり楽しみましょう。', '讓我們慢慢享受故事的餘韻吧。']]},
    },
    # Spoken before telling a book again from the top; the first row of each kind is the line.
    'reread': {
        'done': [['smile', 'このお話、前にも聞かせたよね。もう一回、最初からいくよ。', '這個故事之前講給你聽過呢。那就再從頭講一次囉。']],
        'partial': [['smile', 'このお話、前は途中までだったよね。今度は最初からいくよ。', '這個故事上次講到一半呢。這次從頭開始囉。']],
    },
    # Answered to a remark made mid-story when the live reply fails or is too slow.
    'interject': [['smile', 'うん、聞いてるよ。そのこと、あとでゆっくり話そう。じゃあ、続きを読むね。',
                   '嗯，我聽到了。這件事等一下再慢慢聊。那我接著講囉。']],
    'story': {
        'emotion': 'smile',
        'morning': '早安！早上想聽什麼故事呢？直接跟我說就好，或是讓我推薦幾個也可以喔。',
        'afternoon': '午安～下午想聽什麼故事呢？直接跟我說就好，或是讓我推薦幾個也可以喔。',
        'evening': '晚上好～今晚想聽什麼故事呢？直接跟我說就好，或是讓我推薦幾個也可以喔。',
        'night': '這麼晚了，想聽什麼故事呢？直接跟我說就好，或是讓我推薦幾個也可以喔。',
        'choices': ['推薦幾個原創故事', '想聽なろう的小說', '想聽カクヨム的小說', '想聽溫馨一點的', '想聽有點恐怖的'],
    },
    'talk': {
        'morning': [['smile', 'おはよう！おしゃべりする？いいよ、なんでも話して。', '早安！要聊天嗎？好呀，想聊什麼都可以。'],
                    ['curious', 'ねえ、ちゃんと朝ごはん食べた？', '欸，早餐有好好吃嗎？']],
        'afternoon': [['smile', 'こんにちは！おしゃべりする？いいよ、なんでも話して。', '午安～要聊天嗎？好呀，想聊什麼都可以。'],
                      ['curious', 'ねえ、今日は何してたの？', '欸，今天都在忙什麼呀？']],
        'evening': [['smile', 'こんばんは！おしゃべりする？いいよ、なんでも話して。', '晚上好～要聊天嗎？好呀，想聊什麼都可以。'],
                    ['curious', 'ねえ、今日はどんな一日だった？', '欸，今天過得怎麼樣？']],
        'night': [['smile', 'こんな遅くまで起きてるの？おしゃべりする？いいよ、なんでも話して。', '這麼晚還醒著呀？要聊天嗎？好呀，想聊什麼都可以。'],
                  ['curious', 'ねえ、眠れないの？それともまだお仕事中？', '欸，是睡不著，還是還在忙呀？']],
        'choices': ['今天好累喔…', '陪我發呆一下', '聊聊你自己吧', '隨便聊點什麼'],
    },
    # Shown (not spoken) when a story finishes playing.
    'ending': {
        'novel_more': '今天就先講到這裡囉。後面還有很多喔……要繼續聽下去嗎？還是換個故事？',
        'novel_done': '這部小說到這裡就全部講完了！要換個故事嗎？',
        'original': '故事講完囉～還想聽後續的話，跟我說喔。',
    },
    # Said when the 跑團 tab is opened with no game on the table.
    'trpg': [['playful', 'ふたりで卓を囲もうか。進行役はわたしがやるね。', '就我們兩個來跑一團吧，主持人我來當。'],
             ['smile', '本棚の「跑團」でシナリオを選んだら、すぐ始められるよ。', '到書架的「跑團」選好劇本，馬上就能開始。']],
    # Her one line on the title screen, shown (not spoken) before the player starts: [Japanese, Chinese].
    'title': ['ゆっくり、お話を聞いていってね。', '慢慢聽個故事再走吧。'],
    # Status line under the chat while she uses the story tools; {n} is the part number.
    'status': {
        'write': '說書人在寫第 {n} 段…',
        'title': '說書人在幫故事取名字…',
        'search': '說書人在小說網站上找小說…',
        'fetch': '說書人在讀小說原文（要一點時間）…',
        'novel': '說書人在查小說資料…',
        'check': '檢查稿子、送去錄音…',
        'read': '說書人在翻資料…',
        'web': '說書人在網路上查資料…',
        'scenario': '說書人在偷偷寫劇本，不可以偷看…',
        'pixiv': '說書人在讀劇本…',
        'scout': '說書人在 pixiv 上挑劇本…',
    },
}
TALK_CHOICES = DEFAULT_GREETINGS['talk']['choices']


def load_greetings(path: str | Path | None) -> dict:
    """The character's greetings over the defaults, section by section; a broken file falls back."""
    data: dict = {}
    if path:
        try:
            data = json.loads(Path(path).read_text(encoding='utf-8'))
        except FileNotFoundError:
            pass
        except (OSError, json.JSONDecodeError) as exc:
            log.warning('greetings %s unreadable: %s', path, exc)
    if not isinstance(data, dict):
        data = {}
    merged = {}
    for key, default in DEFAULT_GREETINGS.items():
        own = data.get(key)
        if isinstance(default, dict):
            merged[key] = {**default, **own} if isinstance(own, dict) else dict(default)
        else:
            merged[key] = own if isinstance(own, list) and own else default
    return merged


def title_line(greetings: dict) -> list[str]:
    """The title screen's [Japanese, Chinese] line; a malformed one falls back to the default."""
    own = greetings.get('title')
    if isinstance(own, list) and len(own) == 2 and all(isinstance(x, str) and x.strip() for x in own):
        return own
    return DEFAULT_GREETINGS['title']


def _blocks(lines: list) -> str:
    return '\n\n'.join(f'[{emotion}]\n{ja}\n{zh}' for emotion, ja, zh in lines)


def story_greeting(part: str, greetings: dict | None = None) -> str:
    g = (greetings or DEFAULT_GREETINGS)['story']
    return f"[{g['emotion']}]\n{g[part]}\n<choices>{'|'.join(g['choices'])}</choices>"


def talk_greeting(part: str, greetings: dict | None = None) -> str:
    g = (greetings or DEFAULT_GREETINGS)['talk']
    return f"{_blocks(g[part])}\n<choices>{'|'.join(g['choices'])}</choices>"


def spoken_template(rows, fallback: list) -> list[dict]:
    """One pre-written [emotion, ja, zh] line from greetings.json, or from `fallback` when none of
    `rows` is usable."""
    valid = [v for v in rows if isinstance(v, list) and len(v) == 3
             and all(isinstance(x, str) and x.strip() for x in v) and v[0] in EMOTIONS
             and not CHINESE_ONLY.search(v[1]) and not LATIN.search(v[1])]
    emotion, ja, zh = random.choice(valid or fallback)
    return [{'emotion': emotion, 'ja': ja, 'zh': zh}]
