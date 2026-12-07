"""Declarative relationship gags; only playback acknowledgements mutate their state."""
import hashlib
import json
from pathlib import Path
import re
from storage import atomic_json
import threading

_locks_guard = threading.Lock()
_locks = {}


def lock_for(path):
    with _locks_guard:
        return _locks.setdefault(path.resolve(), threading.RLock())


def declarations(section):
    result = []
    for raw in re.findall(r'```gag\s*\n(.*?)\n```', section, re.S):
        try:
            gag = json.loads(raw)
            if (not isinstance(gag, dict) or not all(isinstance(gag.get(k), str) and gag[k] for k in ('id', 'speaker', 'match'))
                    or not isinstance(gag.get('stages'), list)):
                continue
            gag['stages'] = sorted([s for s in gag['stages'] if isinstance(s, dict)
                                    and type(s.get('min')) is int and isinstance(s.get('note'), str)], key=lambda s: s['min'])
            if not isinstance(gag.get('subtitle'), str):
                gag.pop('subtitle', None)
            once = gag.get('once', {})
            if not (type(once.get('at')) is int and isinstance(once.get('self'), str) and isinstance(once.get('partner'), str)):
                gag['once'] = {}
            result.append(gag)
        except (ValueError, TypeError, AttributeError):
            pass
    return result


def read(path):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(data, dict) and isinstance(data.get('gags'), dict):
            return data
    except (OSError, ValueError):
        pass
    return {'gags': {}}


def state(data, ident):
    value = data['gags'].get(ident, {})
    if (not isinstance(value, dict) or type(value.get('count', 0)) is not int or value.get('count', 0) < 0
            or type(value.get('surrendered', False)) is not bool):
        value = {}
    return {'count': value.get('count', 0), 'surrendered': value.get('surrendered', False),
            'partner_pending': value.get('partner_pending') is True}


def write(path, data):
    atomic_json(path, data, indent=2)


def direction(gag, is_owner):
    """Which way the nickname points. After seeing the partner say it every few lines, a model
    otherwise starts using its own nickname to address the partner."""
    word = f'「{gag["match"]}」' + (f'（字幕「{gag["subtitle"]}」）' if gag.get('subtitle') else '')
    if is_owner:
        return (f'{word}是對方叫你的暱稱，指的是你自己，不是對方的名字。'
                '你稱呼對方時照「關於對方」裡的稱呼，絕對不要用這個暱稱叫她。')
    return f'{word}是你叫對方的暱稱，只用來叫對方，不是你自己的名字。'


class Gags:
    def __init__(self, lookup, section):
        self.lookup, self.section = lookup, section

    def pair(self, a, b):
        result = []
        for owner, partner in ((a, b), (b, a)):
            persona = Path(self.lookup(owner).cfg['persona_path'])
            for gag in declarations(self.section(persona.with_name('relations.md'), partner)):
                if gag['speaker'] == partner:
                    result.append((owner, partner, persona.with_name('relations-state.json'), gag))
        return result

    def context(self, speaker, other, include_once=True, used_events=()):
        notes, events = [], []
        for owner, partner, path, gag in self.pair(speaker, other):
            with lock_for(path):
                current = state(read(path), gag['id'])
            stages = [s for s in gag['stages'] if s['min'] <= current['count']]
            note = stages[-1]['note'] if stages else ''
            once = gag.get('once', {})
            event = {'owner': owner, 'id': gag['id'], 'kind': 'self' if speaker == owner else 'partner'}
            if speaker == owner:
                pending = once and current['count'] >= once['at'] and not current['surrendered']
            elif current['surrendered']:
                note = '對方已不再抗議這個稱呼，可以偶爾提起，但不要每次都提。'
                pending = once and current['partner_pending']
            else:
                note = '依自己的關係卡稱呼對方，接住對方目前的反應，不預演尚未發生的投降。'
                pending = False
            if include_once and pending and event not in used_events:
                note = once[event['kind']]
                events.append(event)
            notes.append({'id': gag['id'], '稱呼方向': direction(gag, speaker == owner), 'note': note})
        signature = hashlib.sha256(json.dumps([notes, events], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        return {'notes': notes, 'gag_signature': signature, 'gag_events': events}

    def acknowledge(self, a, b, line):
        for owner, partner, path, gag in self.pair(a, b):
            with lock_for(path):
                data = read(path)
                current = state(data, gag['id'])
                changed = False
                if line['speaker'] == gag['speaker']:
                    count = line['ja'].count(gag['match'])
                    current['count'] += count
                    changed = bool(count)
                if line.get('turn_end'):
                    for event in line.get('gag_events', []):
                        if event.get('owner') != owner or event.get('id') != gag['id']:
                            continue
                        if (event.get('kind') == 'self' and line['speaker'] == owner and not current['surrendered']
                                and current['count'] >= gag.get('once', {}).get('at', float('inf'))):
                            current.update(surrendered=True, partner_pending=True)
                            changed = True
                        elif event.get('kind') == 'partner' and line['speaker'] == partner and current['partner_pending']:
                            current['partner_pending'] = False
                            changed = True
                if changed:
                    saved = dict(current)
                    if not saved['partner_pending']:
                        saved.pop('partner_pending')
                    data['gags'][gag['id']] = saved
                    write(path, data)
