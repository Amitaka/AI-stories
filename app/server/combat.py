"""The fights a table's server keeps: who stands against the investigators, how hurt each one is,
and the blows traded. The keeper only says who strikes whom with what; every die is thrown here.

    <foe id="g1" name="食屍鬼甲" hp="13" armor="0"/>      someone to fight comes onto the table
    <foe id="g1" change="-1d4"/>                           hurt or healed by something other than an investigator
    <foe id="g1" gone="yes"/>  <foe id="all" gone="yes"/>  leaves the table
    <attack who="guest" on="g1" skill="格鬥" damage="1d3+1d4"/>
    <strike by="g1" who="user" chance="45" damage="1d6+1d4" dodge="no"/>

`state['foes']` is the list; only names and a word for their condition ever leave the keeper's side.
"""
import random
import re

from trpg import judge, roll_dice, skill_target

TAGS = ('foe', 'attack', 'strike')
MAX_FOES = 12
MAX_STRIKES = 8
_ID = re.compile(r'[\w-]{1,12}')
_TERM = re.compile(r'[+-]?[^+-]+')
_DIE = re.compile(r'([+-]?)(\d*)[dD](\d+)')


def roll_sum(expr, rng=random, top=False) -> int:
    """'1d6+1d4', '2d6+1', '1d10+1+1d6' -> the total, never below 0; `top` takes every die's highest
    face. Raises ValueError for anything else."""
    expr = (expr or '').replace(' ', '').replace('＋', '+').replace('－', '-').replace('Ｄ', 'd').replace('ｄ', 'd')
    terms = _TERM.findall(expr)
    if not terms or ''.join(terms) != expr or len(terms) > 4:
        raise ValueError(expr)
    total = 0
    for term in terms:
        value = roll_dice(term, rng)
        die = _DIE.fullmatch(term)
        if top and die:
            value = int(die[2] or 1) * int(die[3]) * (-1 if die[1] == '-' else 1)
        total += value
    return max(0, total)


def condition(foe) -> str:
    if foe['hp'] <= 0:
        return '倒下'
    if foe['hp'] >= foe['hp_max']:
        return '沒受傷'
    return '受傷' if foe['hp'] * 2 > foe['hp_max'] else '重傷'


def public(foes) -> list[dict]:
    """What the players and the page may know: a name and how she looks."""
    return [{'name': foe['name'], 'state': condition(foe)} for foe in foes or ()]


def standing(foes) -> bool:
    return any(foe['hp'] > 0 for foe in foes or ())


def weapon(sheet, named, skill=None, damage=None):
    """The weapon on her sheet the keeper means: the one named, or with nothing said at all her bare
    hands. None for something picked up on the spot, which goes by the keeper's skill and damage."""
    carried = sheet.get('weapons') or ()
    named = (named or '').strip()
    if named:
        return next((w for w in carried if w['name'] == named), None) or \
            next((w for w in carried if w['name'] in named or named in w['name']), None)
    if not skill and not damage:
        return next((w for w in carried if w['name'] == '徒手'), None)
    return None


def _number(attr, key, low, high, default=None):
    raw = attr.get(key)
    if raw in (None, ''):
        if default is None:
            raise ValueError(key)
        return default
    return max(low, min(high, int(str(raw).strip().rstrip('%％'))))


def validate(tags, foes, seats):
    """Refuse what could not be carried out, in words the keeper can act on. `seats` are the values
    `who` may take once the table has put them into its own names."""
    known = {foe['id'] for foe in foes or ()}
    strikes = 0
    for name, attr in tags:
        if name == 'foe':
            ident = attr.get('id', '')
            if ident == 'all' and attr.get('gone'):
                known.clear()
            elif not _ID.fullmatch(ident) or ident == 'all':
                raise ValueError('<foe> 要有 id（英數字，12 字以內），例如 <foe id="g1" name="食屍鬼甲" hp="13"/>')
            elif attr.get('gone'):
                known.discard(ident)
            elif ident in known:
                # Named again without a change: she is already there, and stays as she is.
                try:
                    roll_dice(attr.get('change', '0'), random.Random(0))
                except ValueError:
                    raise ValueError(f'<foe id="{ident}"> 的 change 要是 -3、-1d4 這種寫法') from None
            else:
                try:
                    _number(attr, 'hp', 1, 300)
                    _number(attr, 'armor', 0, 20, 0)
                except ValueError:
                    raise ValueError(f'<foe id="{ident}"> 第一次出場要寫 name 和 hp（數字），armor 可以不寫') from None
                if not attr.get('name', '').strip():
                    raise ValueError(f'<foe id="{ident}"> 第一次出場要寫 name')
                known.add(ident)
                if len(known) > MAX_FOES:
                    raise ValueError(f'場上最多 {MAX_FOES} 個對手；多的合成一群，或等前面的倒下再上場')
        elif name == 'attack':
            if attr.get('who') not in seats:
                raise ValueError('<attack> 要寫是誰的探索者出手（who）')
            if attr.get('on') not in known:
                raise ValueError(f'<attack> 的 on 要是場上對手的 id（現在有：{"、".join(sorted(known)) or "沒有對手，先用 <foe> 讓她上場"}）')
            try:
                roll_sum(attr.get('damage') or '1d3', random.Random(0))
            except ValueError:
                raise ValueError('<attack> 的 damage 要是 1d3、1d8+1d4 這種寫法') from None
        elif name == 'strike':
            strikes += 1
            if strikes > MAX_STRIKES:
                raise ValueError(f'一則最多 {MAX_STRIKES} 個 <strike>')
            if attr.get('who') not in seats:
                raise ValueError('<strike> 要寫打的是誰的探索者（who），一次一位')
            if attr.get('by') not in known:
                raise ValueError(f'<strike> 的 by 要是場上對手的 id（現在有：{"、".join(sorted(known)) or "沒有"}）')
            try:
                _number(attr, 'chance', 1, 99)
                roll_sum(attr.get('damage', ''), random.Random(0))
            except ValueError:
                raise ValueError('<strike> 要寫 chance（命中率，數字）和 damage（例如 1d6+1d4）') from None


def resolve(state, tags, seats, rng):
    """Carry the fight's tags out in the order written. `seats` maps a seat to (sheet, speaker,
    alive); the keeper's own lines are shown under `state`'s host by the caller's `host` entry.
    Returns (dice lines, what the keeper is told, whether any blow was thrown)."""
    foes = state.setdefault('foes', [])
    by_id = {foe['id']: foe for foe in foes}
    lines, told, fought = [], [], False
    attacked, dodged = set(), set()
    host = seats['host']

    def show(speaker, text):
        lines.append({'dice': True, 'speaker': speaker, 'emotion': 'neutral', 'ja': '', 'zh': text, 'key': ''})

    for name, attr in tags:
        if name == 'foe':
            ident = attr.get('id', '')
            if attr.get('gone'):
                left = list(foes) if ident == 'all' else [f for f in foes if f['id'] == ident]
                for foe in left:
                    foes.remove(foe)
                    by_id.pop(foe['id'], None)
                continue
            foe = by_id.get(ident)
            if foe and 'change' not in attr:
                continue
            if foe:
                before = foe['hp']
                delta = roll_dice(attr['change'], rng)
                foe['hp'] = max(0, min(foe['hp_max'], before + delta))
                told.append(f'（戰鬥・已經算好）{foe["name"]} HP {attr["change"]} → {delta:+d}，{before} → {foe["hp"]}。')
                show(host, f'{foe["name"]} {delta:+d}（{condition(foe)}）')
            elif len(foes) < MAX_FOES:
                hp = _number(attr, 'hp', 1, 300)
                foe = {'id': ident, 'name': ' '.join(attr['name'].split())[:12], 'hp': hp, 'hp_max': hp,
                       'armor': _number(attr, 'armor', 0, 20, 0)}
                foes.append(foe)
                by_id[ident] = foe
        elif name == 'attack':
            seat, foe = attr['who'], by_id.get(attr.get('on'))
            sheet, speaker, alive = seats[seat]
            if not foe or seat in attacked or not alive():
                continue
            attacked.add(seat)
            if foe['hp'] <= 0:
                told.append(f'（戰鬥）{foe["name"]} 已經倒下，{sheet["name"]} 這一下沒有對象，不算出手。')
                continue
            fought = True
            # A weapon on her sheet brings its own skill and damage; anything else is the keeper's call.
            own = weapon(sheet, attr.get('weapon'), attr.get('skill'), attr.get('damage'))
            label, target = skill_target(sheet, own['skill'] if own else attr.get('skill', ''), attr.get('target', ''))
            target = max(1, min(99, target + max(-50, min(50, int(attr.get('bonus') or 0)))))
            rolled = rng.randint(1, 100)
            verdict = judge(rolled, target)
            shown = f'🎲 {label}（{target}）→ {rolled}　{verdict}'
            note = f'（戰鬥・已經算好）{sheet["name"]} 用 {label}（{target}）攻擊 {foe["name"]}：擲出 {rolled}，{verdict}。'
            if rolled <= target:
                expr = own['damage'] if own else attr.get('damage') or '1d3'
                raw = roll_sum(expr, rng, top=verdict == '大成功')
                dealt, before = max(0, raw - foe['armor']), foe['hp']
                foe['hp'] = max(0, before - dealt)
                shown += f'　{foe["name"]} −{dealt}（{condition(foe)}）'
                note += (f'傷害 {expr}{"（大成功，取最大值）" if verdict == "大成功" else ""} → {raw}'
                         + (f'，裝甲擋掉 {raw - dealt}' if raw != dealt else '')
                         + f'，{foe["name"]} HP {before} → {foe["hp"]}{"，倒下了" if foe["hp"] <= 0 else ""}。')
            show(speaker, shown + f'（{sheet["name"]}）')
            told.append(note)
        elif name == 'strike':
            seat, foe = attr['who'], by_id.get(attr.get('by'))
            sheet, speaker, alive = seats[seat]
            if not foe:
                continue
            if foe['hp'] <= 0:
                told.append(f'（戰鬥）{foe["name"]} 已經倒下，這次對 {sheet["name"]} 的攻擊沒有發生。')
                continue
            if not alive():
                told.append(f'（戰鬥）{sheet["name"]} 已經退場，{foe["name"]} 的這一下沒有對象。')
                continue
            fought = True
            chance, rolled = _number(attr, 'chance', 1, 99), rng.randint(1, 100)
            verdict = judge(rolled, chance)
            show(host, f'🎲 {foe["name"]}的攻擊（{chance}）→ {rolled}　{verdict}')
            note = f'（戰鬥・已經算好）{foe["name"]} 攻擊 {sheet["name"]}（命中率 {chance}）：擲出 {rolled}，{verdict}。'
            if rolled > chance:
                told.append(note)
                continue
            shown = ''
            if attr.get('dodge', '').strip().lower() in ('no', 'false', '0') or seat in dodged:
                note += f'{sheet["name"]} {"這一輪已經閃過一次，來不及再閃" if seat in dodged else "沒有機會閃避"}。'
            else:
                dodged.add(seat)
                label, target = skill_target(sheet, '閃避')
                tried = rng.randint(1, 100)
                dodge = judge(tried, target)
                shown = f'🎲 {label}（{target}）→ {tried}　{dodge}　'
                note += f'{sheet["name"]} {label}（{target}）擲出 {tried}，{dodge}。'
                if tried <= target:
                    show(speaker, shown.rstrip('　') + f'（{sheet["name"]}）')
                    told.append(note + '躲開了，沒有受傷。')
                    continue
            raw = roll_sum(attr['damage'], rng, top=verdict == '大成功')
            before = sheet['hp']
            sheet['hp'] = max(0, before - raw)
            show(speaker, shown + f'HP −{raw}（{before} → {sheet["hp"]}）（{sheet["name"]}）')
            told.append(note + f'傷害 {attr["damage"]} → {raw}，{sheet["name"]} HP {before} → {sheet["hp"]}'
                        + ('，倒下退場。' if sheet['hp'] <= 0 else '。'))
    if fought:
        told.append('請照這些結果描述這一輪的戰鬥。結果已經定了，不要重擲，也不要改。')
    return lines, told, fought
