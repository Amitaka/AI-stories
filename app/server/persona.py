"""A character's own files as the prompts use them: persona.md, relations.md, character.json and
the mode specs."""
from __future__ import annotations

import json
from pathlib import Path
import re

_GAG = re.compile(r'```gag\s*\n.*?\n```', re.S)


def mode_path(cfg: dict, mode: str) -> Path:
    return Path(cfg['project_root']) / f'.claude/skills/ai-story/{mode}-mode.md'


def card(cfg: dict, ident: str) -> tuple[str, str]:
    """A character's display name and room, from her character.json. `cfg` is her own config."""
    path = Path(cfg['persona_path']).with_name('character.json')
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return data.get('name', ident), data.get('room', '')
    except (OSError, ValueError):
        return ident, ''


def _sections(path: Path) -> list[str]:
    try:
        text = path.read_text(encoding='utf-8')
    except FileNotFoundError:
        return []
    return re.split(r'^##\s+', text, flags=re.M)[1:]


def relation(path: Path, other: str) -> str:
    """The section about `other` in a relations.md, heading line included."""
    return next((s for s in _sections(path) if s.splitlines()[0].strip() == other), '')


def relation_labels(path: Path) -> dict:
    result = {}
    for section in _sections(path):
        match = re.search(r'^標籤[:：][ \t]*(.*)$', section, re.M)
        if match:
            result[section.splitlines()[0].strip()] = match[1].strip()
    return result


def others(cfg: dict) -> str:
    """Her relations.md as she sees the other four, without gag declarations or the file's preamble."""
    sections = _sections(Path(cfg['persona_path']).with_name('relations.md'))
    return '\n'.join('### ' + _GAG.sub('', s).strip() + '\n' for s in sections).strip()


def solo_system(cfg: dict, mode: str, with_others: bool = False) -> str:
    """The system prompt of a one-off line the host speaks alone. `with_others` adds who the other
    characters are to her, so she knows them when the listener names one."""
    spec = mode_path(cfg, mode).read_text(encoding='utf-8')
    persona = Path(cfg['persona_path']).read_text(encoding='utf-8')
    known = others(cfg) if with_others else ''
    known = f'\n\n## 其他人物（你眼中的她們；她們不在這個房間）\n{known}' if known else ''
    return f'{spec}\n\n{persona}{known}'


def pair_system(cfg: dict, mode: str, speaker: str, other, role: str) -> str:
    """The system prompt of one turn in a mode where characters meet: the speaker's own persona and
    only her relations.md section about `other` (the sections, when `other` is several ids),
    without gag declarations. `cfg` is the speaker's."""
    spec = mode_path(cfg, mode).read_text(encoding='utf-8')
    persona_path = Path(cfg['persona_path'])
    persona = persona_path.read_text(encoding='utf-8')
    about = '\n\n'.join(_GAG.sub('', relation(persona_path.with_name('relations.md'), o)).strip()
                        for o in ([other] if isinstance(other, str) else other))
    return (f'{spec}\n\n## 本回合人物 {speaker}\n{role}\n\n{persona}'
            f'\n\n## 關於對方\n{about}')
