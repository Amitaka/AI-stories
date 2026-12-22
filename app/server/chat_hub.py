"""One event stream shared by every chat mode of a character."""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Callable

import chat
import chat_images
from chat import MODES, SPECS, CharacterChat
from discuss import DiscussMode
from providers import ProviderSettings, current_claude
from trpg import TrpgChat

STREAM_LIMIT = 600


class ChatHub:
    """One event stream for every mode. A page that has never polled (or fell behind, or the server
    restarted) gets a snapshot of every mode's saved conversation instead of the stream."""

    def __init__(self, root: Path, config: dict, on_voice: Callable[[list[dict], bool], None] | None = None,
                 on_publish: Callable[[str], None] | None = None):
        self.cond = threading.Condition()
        self.events: list[dict] = []
        self.next = 1
        self.on_voice = on_voice or (lambda lines, queue: None)
        # A book was published: queue its recordings.
        self.on_publish = on_publish or (lambda story_id: None)
        self.claude_path = config.get('claude_path')
        self._claude = chat.find_claude(self.claude_path)
        self.providers = config.get('provider_settings') or ProviderSettings(root, config)
        self.character_id = config.get('character_id', 'claude')
        # Every character's shelf ({'id', 'name', 'stories'}), for 撞書; the player fills it in.
        self.shelves: Callable[[], list[dict]] = lambda: []
        self.modes = {name: CharacterChat(self, root, config, SPECS[name]) for name in MODES if name not in ('discuss', 'trpg')}
        self.modes['discuss'] = DiscussMode(self, root, config)
        self.modes['trpg'] = TrpgChat(self, root, config)
        self.providers.hubs.append(self)

    @property
    def claude(self) -> str | None:
        self._claude = current_claude(self._claude, self.claude_path)
        return self._claude

    def mode(self, name: str) -> CharacterChat:
        return self.modes.get(name) or self.modes['story']

    def push(self, mode: str, event: dict, live: bool = True) -> dict:
        with self.cond:
            event['id'] = self.next
            event['mode'] = mode
            event.setdefault('at', time.strftime('%H:%M'))
            self.next += 1
            if live:
                self.events.append(event)
                if len(self.events) > STREAM_LIMIT:
                    self.events = self.events[-STREAM_LIMIT // 2:]
            self.cond.notify_all()
            return event

    def state(self) -> dict:
        return {
            'busy': {name: m.busy for name, m in self.modes.items()},
            'titles': {name: m.title for name, m in self.modes.items()},
            'statuses': {'discuss': self.modes['discuss'].status_text},
            'trpg': self.modes['trpg'].public(),
            'trpg_picks': (self.modes['trpg'].picks or {}).get('items', []),
            'ready': not self.providers.problem(self.providers.resolve(self.character_id), self.claude),
            'routing': {
                'allow_switch': self.providers.data['allow_character_switch'],
                'providers': [{'id': k, 'name': p['name']} for k, p in self.providers.data['providers'].items()],
                'active': {name: self.providers.resolve(self.character_id, {'discuss': 'talk'}.get(name, name))['id'] for name in MODES},
                # Whether a message in this mode may bring a picture: the player shows the button by it.
                'vision': {name: self.modes[name].sees_images() for name in chat_images.IMAGE_MODES},
            },
        }

    def poll(self, after: int, timeout: float = 20) -> dict:
        deadline = time.monotonic() + timeout
        with self.cond:
            oldest = self.events[0]['id'] if self.events else self.next
            if after <= 0 or after >= self.next or after < oldest - 1:
                events = sorted((e for m in self.modes.values() for e in m.log), key=lambda e: e['id'])
                return {'snapshot': True, 'events': events, 'cursor': self.next - 1, **self.state()}
            while True:
                new = [e for e in self.events if e['id'] > after]
                if new or time.monotonic() >= deadline:
                    return {'snapshot': False, 'events': new, 'cursor': max([after] + [e['id'] for e in new]), **self.state()}
                self.cond.wait(deadline - time.monotonic())

    def stop_all(self):
        for m in self.modes.values():
            m.stop()

