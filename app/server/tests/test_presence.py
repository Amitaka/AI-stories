import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from presence import LEAVE, STALE, Presence


class PresenceTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.presence = Presence(clock=lambda: self.now)

    def test_never_stops_before_any_page_reported(self):
        self.now = 10_000
        self.assertFalse(self.presence.should_stop(busy=False))

    def test_closed_page_stops_after_leave_grace(self):
        self.presence.beat('a')
        self.presence.leave('a')
        self.now = LEAVE - 1
        self.assertFalse(self.presence.should_stop(busy=False))
        self.now = LEAVE + 1
        self.assertTrue(self.presence.should_stop(busy=False))

    def test_reload_reports_again_before_grace_ends(self):
        self.presence.beat('old')
        self.presence.leave('old')
        self.now = 2
        self.presence.beat('new')
        self.now = LEAVE + 1
        self.assertFalse(self.presence.should_stop(busy=False))

    def test_silent_page_counts_as_closed_only_after_stale(self):
        self.presence.beat('a')
        self.now = 60  # a minimised window may report only once a minute
        self.assertFalse(self.presence.should_stop(busy=False))
        self.now = STALE + 1
        self.assertTrue(self.presence.should_stop(busy=False))

    def test_another_open_page_keeps_server(self):
        self.presence.beat('a')
        self.presence.beat('b')
        self.presence.leave('a')
        self.now = LEAVE + 1
        self.assertFalse(self.presence.should_stop(busy=False))

    def test_waits_for_unfinished_run(self):
        self.presence.beat('a')
        self.presence.leave('a')
        self.now = LEAVE + 1
        self.assertFalse(self.presence.should_stop(busy=True))
        self.assertTrue(self.presence.should_stop(busy=False))

    def test_leave_never_extends_a_page(self):
        self.presence.beat('a')
        self.now = STALE - 1
        self.presence.leave('a')
        self.now = STALE + 1
        self.assertTrue(self.presence.should_stop(busy=False))

    def test_sleeping_page_keeps_server_until_it_closes(self):
        self.presence.beat('a')
        self.presence.sleep('a')
        self.now = 24 * 3600  # paused overnight, heartbeat frozen
        self.assertFalse(self.presence.should_stop(busy=False))
        self.presence.leave('a')
        self.now += LEAVE + 1
        self.assertTrue(self.presence.should_stop(busy=False))

    def test_resumed_page_counts_on_heartbeats_again(self):
        self.presence.sleep('a')
        self.now = 1000
        self.presence.beat('a')
        self.now += STALE + 1
        self.assertTrue(self.presence.should_stop(busy=False))


if __name__ == '__main__':
    unittest.main()
