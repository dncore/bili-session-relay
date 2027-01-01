"""Tests for the list-window geometry keeper (fake window hooks, no real windows)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from relay.browse_window import GeometryKeeper, STATE_NAME


class GeometryKeeperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / STATE_NAME
        self.rect = [100, 100, 600, 700]
        self.found = [111]
        self.applied = []

    def tearDown(self):
        self.tmp.cleanup()

    def keeper(self, **kwargs):
        def find():
            return list(self.found)

        def get_rect(hwnd):
            return tuple(self.rect)

        def set_rect(hwnd, rect):
            self.applied.append((hwnd, tuple(rect)))
            self.rect = list(rect)

        params = dict(find=find, get_rect=get_rect, set_rect=set_rect, poll=0.5, settle=1.5)
        params.update(kwargs)
        return GeometryKeeper(self.path, **params)

    def test_records_stable_rectangle_after_settling(self):
        k = self.keeper()
        k.tick(0.0)   # first sighting: applies saved (none) and starts timing
        self.assertFalse(self.path.exists())
        k.tick(0.5)
        self.assertFalse(self.path.exists())   # not stable long enough yet
        k.tick(1.0)
        self.assertFalse(self.path.exists())
        k.tick(2.0)
        self.assertTrue(self.path.exists())
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data["rect"], [100, 100, 600, 700])

    def test_resize_restarts_the_settle_window(self):
        k = self.keeper()
        k.tick(0.0); k.tick(0.5); k.tick(1.0); k.tick(2.0)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["rect"], [100, 100, 600, 700])
        self.rect = [150, 120, 800, 900]
        k.tick(2.5)   # changed -> timer restarts
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["rect"], [100, 100, 600, 700])
        k.tick(3.0)
        k.tick(3.6)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["rect"], [100, 100, 600, 700])
        k.tick(4.2)   # stable for >= 1.5s after the change
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["rect"], [150, 120, 800, 900])

    def test_restores_saved_rectangle_on_next_start(self):
        self.path.write_text(json.dumps({"rect": [40, 60, 500, 800]}), encoding="utf-8")
        self.rect = [0, 0, 200, 200]   # what PotPlayer (or a fresh window) would use
        k = self.keeper()
        k.tick(0.0)
        self.assertEqual(self.applied, [(111, (40, 60, 500, 800))])
        self.assertEqual(self.rect, [40, 60, 500, 800])
        # Not re-applied on later ticks, and no write loop after restoring.
        k.tick(0.5); k.tick(1.0); k.tick(2.0)
        self.assertEqual(len(self.applied), 1)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["rect"], [40, 60, 500, 800])

    def test_no_window_or_missing_state_is_harmless(self):
        k = self.keeper()
        self.found = []
        k.tick(0.0); k.tick(1.0)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.applied, [])
        self.found = [111]
        k.tick(2.0)   # first sighting after appearing
        self.assertEqual(self.applied, [])
        # Corrupt state file is ignored rather than crashing.
        self.path.write_text("not json", encoding="utf-8")
        k2 = self.keeper()
        k2.tick(10.0)
        self.assertEqual(self.applied, [])
        self.path.write_text(json.dumps({"rect": [1, 2, 3]}), encoding="utf-8")
        k3 = self.keeper()
        k3.tick(20.0)
        self.assertEqual(self.applied, [])

    def test_minimized_rectangle_is_ignored(self):
        self.rect = [-32000, -32000, -31700, -31600]
        k = self.keeper()
        for now in (0.0, 0.5, 1.0, 2.0, 3.0):
            k.tick(now)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.applied, [])

    def test_poll_requests_are_throttled(self):
        calls = []
        def find():
            calls.append(1)
            return [111]
        k = self.keeper(find=find)
        k.tick(0.0); k.tick(0.1); k.tick(0.2); k.tick(0.4)
        self.assertEqual(len(calls), 1)
        k.tick(0.5)
        self.assertEqual(len(calls), 2)

    def test_windows_helpers_are_exposed(self):
        from relay import browse_window
        self.assertEqual(browse_window.WINDOW_TITLE, "直播/VOD 列表")
        self.assertTrue(callable(browse_window.find_list_windows))
        self.assertTrue(callable(browse_window.make_keeper))


if __name__ == "__main__":
    unittest.main()
