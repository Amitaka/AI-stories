"""Stop the server once no player page is open, so closing the window replaces Stop-AI.

Each page reports every HEARTBEAT seconds and sends a goodbye beacon when it unloads. A page is
gone after STALE seconds without a report (long enough for a minimised window, whose timers the
browser may slow to once a minute), or LEAVE seconds after its goodbye (long enough for a reload
or a character switch to report again). A page the browser freezes (Edge puts a silent window to
sleep, e.g. while a story is paused) says so first and then counts as open until it resumes or
closes, so pausing never takes the voice model down. Nothing is stopped before the first report, so
a server started without a browser keeps running, and an unfinished Claude run (a story being
written) is waited for instead of cut off.
"""
from __future__ import annotations
import math
import threading
import time
from typing import Callable

HEARTBEAT = 15
STALE = 90
LEAVE = 10


class Presence:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self.lock = threading.Lock()
        self.pages: dict[str, float] = {}  # page id -> time after which it counts as closed
        self.seen = False

    def beat(self, page: str):
        with self.lock:
            self.pages[page] = self.clock() + STALE
            self.seen = True

    def sleep(self, page: str):
        """The browser is freezing this page: its heartbeat stops, but the player is still open."""
        with self.lock:
            self.pages[page] = math.inf
            self.seen = True

    def leave(self, page: str):
        with self.lock:
            if page in self.pages:
                self.pages[page] = min(self.pages[page], self.clock() + LEAVE)

    def open_pages(self) -> int:
        now = self.clock()
        with self.lock:
            self.pages = {p: until for p, until in self.pages.items() if until > now}
            return len(self.pages)

    def should_stop(self, busy: bool) -> bool:
        return self.seen and not busy and self.open_pages() == 0


def watch(presence: Presence, busy: Callable[[], bool], stop: Callable[[], None], interval: float = 2):
    def loop():
        while True:
            time.sleep(interval)
            if presence.should_stop(busy()):
                stop()
                return
    threading.Thread(target=loop, name='presence', daemon=True).start()
