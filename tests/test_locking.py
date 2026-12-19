"""Cross-thread test for the OS-backed single-owner mutex."""
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from relay.locking import LockTimeout, instance_lock


class LockTests(unittest.TestCase):
    def test_second_owner_times_out_then_acquires_after_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            held = threading.Event()
            release = threading.Event()
            outcome = {}

            def holder():
                with instance_lock(tmp, timeout=2):
                    held.set()
                    release.wait(2)

            thread = threading.Thread(target=holder)
            thread.start()
            self.assertTrue(held.wait(2))
            try:
                with self.assertRaises(LockTimeout):
                    with instance_lock(tmp, timeout=0.1):
                        self.fail("lock should not be available")
                release.set()
                thread.join(2)
                with instance_lock(tmp, timeout=2):
                    outcome["acquired"] = True
                self.assertTrue(outcome["acquired"])
            finally:
                release.set()
                thread.join(2)


if __name__ == "__main__":
    unittest.main()
