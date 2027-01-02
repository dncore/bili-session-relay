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


class AutoScaleTests(unittest.TestCase):
    """Proportional following of PotPlayer's main window (fake window hooks)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / STATE_NAME
        # list 400x600 parked just left of a 1000x600 main window (same top, same height)
        self.list_rect = [1100, 100, 1500, 700]
        self.main_rect = [1500, 100, 2500, 700]
        self.sets = []

    def tearDown(self):
        self.tmp.cleanup()

    def keeper(self, **kwargs):
        def find():
            return [111]

        def get_rect(hwnd):
            return tuple(self.main_rect if hwnd == 222 else self.list_rect)

        def set_rect(hwnd, rect):
            self.sets.append((hwnd, tuple(rect)))
            self.list_rect = list(rect)

        params = dict(find=find, get_rect=get_rect, set_rect=set_rect, poll=0.5, settle=1.5,
                      find_main=lambda hwnd: 222, work_area=lambda hwnd: (0, 0, 4000, 2000))
        params.update(kwargs)
        return GeometryKeeper(self.path, **params)

    def prime(self, k):
        """First sighting + one stable tick so following has a baseline."""
        k.tick(0.0)
        k.tick(0.5)

    def test_off_by_default_and_no_scaling(self):
        k = self.keeper()
        self.assertFalse(k.get_auto_scale())
        self.prime(k)
        self.main_rect = [1500, 100, 2800, 700]      # main wider by 300
        k.tick(1.0); k.tick(1.5); k.tick(2.0)
        self.assertEqual(self.list_rect, [1100, 100, 1500, 700])
        self.assertEqual(self.sets, [])

    def test_resize_scales_the_list_window_proportionally(self):
        k = self.keeper()
        self.assertTrue(k.set_auto_scale(True))
        self.prime(k)
        # Main width 1000 -> 1500, height 600 -> 900 (left/top unchanged).
        self.main_rect = [1500, 100, 3000, 1000]
        k.tick(1.0)       # change noticed; PotPlayer's own follow gets a moment to run
        self.assertEqual(self.sets, [])
        k.tick(1.5)       # applied on the next poll
        self.assertEqual(len(self.sets), 1)
        hwnd, rect = self.sets[0]
        self.assertEqual(hwnd, 111)
        # offsets and size keep their fractions of the main rectangle
        self.assertAlmostEqual((rect[0] - 1500) / 1500, (1100 - 1500) / 1000, places=2)
        self.assertAlmostEqual((rect[2] - rect[0]) / 1500, 400 / 1000, places=2)
        self.assertAlmostEqual((rect[3] - rect[1]) / 900, 600 / 600, places=2)
        self.assertEqual(self.list_rect, list(rect))
        # Stable afterwards: nothing else is moved.
        k.tick(2.0); k.tick(2.5); k.tick(3.5)
        self.assertEqual(len(self.sets), 1)

    def test_pure_move_is_left_to_potplayer(self):
        k = self.keeper()
        k.set_auto_scale(True)
        self.prime(k)
        # Main moves right/down; PotPlayer shifts the list by the same delta.
        self.main_rect = [1600, 150, 2600, 750]
        self.list_rect = [1200, 150, 1600, 750]
        k.tick(1.0); k.tick(1.5); k.tick(2.0)
        self.assertEqual(self.sets, [])
        self.assertEqual(self.list_rect, [1200, 150, 1600, 750])

    def test_move_without_potplayer_follow_is_corrected(self):
        k = self.keeper()
        k.set_auto_scale(True)
        self.prime(k)
        self.main_rect = [1600, 150, 2600, 750]
        k.tick(1.0); k.tick(1.5)
        self.assertEqual(self.list_rect, [1200, 150, 1600, 750])

    def test_manual_drag_reanchors_the_ratio(self):
        k = self.keeper()
        k.set_auto_scale(True)
        self.prime(k)
        # User moves the list window by hand (main unchanged): 400 wide, offset -200 from main.
        self.list_rect = [1300, 100, 1700, 700]
        k.tick(1.0); k.tick(1.5)
        self.assertEqual(self.sets, [])
        # Now main width doubles: the ratio captured after the drag is used.
        self.main_rect = [1500, 100, 3500, 700]
        k.tick(2.0); k.tick(2.5)
        self.assertEqual(len(self.sets), 1)
        rect = self.sets[0][1]
        self.assertEqual(rect, (1100, 100, 1900, 700))
        self.assertAlmostEqual((rect[2] - rect[0]) / 2000, 400 / 1000, places=2)
        self.assertAlmostEqual((rect[0] - 1500) / 2000, (1300 - 1500) / 1000, places=2)

    def test_scaled_rectangle_is_clamped_to_the_work_area(self):
        k = self.keeper(work_area=lambda hwnd: (0, 0, 1200, 700))
        k.set_auto_scale(True)
        self.prime(k)
        # Maximise-like main rect: scaling would push the list far off to the left/bottom.
        self.main_rect = [0, 0, 1920, 1080]
        k.tick(1.0); k.tick(1.5)
        self.assertEqual(len(self.sets), 1)
        left, top, right, bottom = self.sets[0][1]
        self.assertGreaterEqual(left, 0)
        self.assertGreaterEqual(top, 0)
        self.assertLessEqual(right, 1200)
        self.assertLessEqual(bottom, 700)

    def test_shrinking_back_after_a_clamped_resize_restores_the_original_spot(self):
        k = self.keeper(work_area=lambda hwnd: (0, 0, 2000, 900))
        k.set_auto_scale(True)
        self.prime(k)
        original = list(self.list_rect)
        # main grows so much that the proportional list would leave the work area bottom
        self.main_rect = [1500, 100, 3000, 1000]
        k.tick(1.0); k.tick(1.5)
        clamped = list(self.list_rect)
        self.assertEqual(clamped[3], 900)                 # bottom pinned to the work area
        self.assertLess(clamped[1], 100)                  # had to move up
        # back to the original size: the intended ratio is still known
        self.main_rect = [1500, 100, 2500, 700]
        k.tick(2.0); k.tick(2.5)
        self.assertEqual(self.list_rect, original)

    def test_minimized_main_window_is_ignored(self):
        k = self.keeper()
        k.set_auto_scale(True)
        self.prime(k)
        self.main_rect = [-32000, -32000, -31000, -31400]
        for now in (1.0, 1.5, 2.0, 2.5):
            k.tick(now)
        self.assertEqual(self.sets, [])
        self.assertEqual(self.list_rect, [1100, 100, 1500, 700])

    def test_missing_main_window_is_harmless(self):
        k = self.keeper(find_main=lambda hwnd: None)
        k.set_auto_scale(True)
        self.prime(k)
        self.main_rect = [1500, 100, 3000, 1000]
        k.tick(1.0); k.tick(1.5); k.tick(2.0)
        self.assertEqual(self.sets, [])

    def test_preference_is_persisted_and_restored(self):
        k = self.keeper()
        self.prime(k)
        k.tick(1.0); k.tick(2.0)
        k.set_auto_scale(True)
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertTrue(data["auto_scale"])
        self.assertEqual(data["rect"], [1100, 100, 1500, 700])
        again = self.keeper()
        self.assertTrue(again.get_auto_scale())
        again.set_auto_scale(False)
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertNotIn("auto_scale", data)
        self.assertEqual(data["rect"], [1100, 100, 1500, 700])
        self.assertFalse(self.keeper().get_auto_scale())

    def test_preference_survives_before_any_geometry_is_known(self):
        k = self.keeper()
        k.set_auto_scale(True)
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data, {"auto_scale": True})
        again = self.keeper()
        self.assertTrue(again.get_auto_scale())
        self.assertIsNone(again.saved_rect)
        # Geometry gets recorded on top of the preference.
        again.tick(0.0); again.tick(1.0); again.tick(2.0)
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data["rect"], [1100, 100, 1500, 700])
        self.assertTrue(data["auto_scale"])

    def test_ratio_helpers(self):
        from relay.browse_window import ratio_of, scaled_rect, clamp_rect
        main = (1000, 500, 2000, 1100)      # 1000 x 600
        rect = (600, 500, 1000, 1100)       # just left of main, same height
        r = ratio_of(rect, main)
        self.assertAlmostEqual(r[0], -0.4)
        self.assertAlmostEqual(r[2], 0.4)
        self.assertEqual(scaled_rect(r, (1000, 500, 3000, 1700)), (200, 500, 1000, 1700))
        self.assertEqual(scaled_rect(r, main), rect)
        # Minimum size wins over a tiny scale.
        small = scaled_rect(r, (1000, 500, 1100, 560))
        self.assertGreaterEqual(small[2] - small[0], 220)
        self.assertGreaterEqual(small[3] - small[1], 240)
        self.assertEqual(clamp_rect((-50, -20, 350, 680), (0, 0, 1920, 1080)), (0, 0, 400, 700))
        self.assertEqual(clamp_rect((1800, 900, 2200, 1400), (0, 0, 1920, 1080)), (1520, 580, 1920, 1080))

    def test_windows_helpers_are_exposed(self):
        from relay import browse_window
        self.assertTrue(callable(browse_window.find_main_window))
        self.assertTrue(callable(browse_window.monitor_work_area))


if __name__ == "__main__":
    unittest.main()
