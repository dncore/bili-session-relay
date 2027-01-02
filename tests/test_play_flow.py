"""Offline tests for the browse play-flow check cache (no browser, no network)."""
import contextlib
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from relay import cli, progress
from relay.state import Engine
from relay.vault import Vault


class _FakePlaywrightManager:
    def __enter__(self):
        return object()

    def __exit__(self, *args):
        return False


def _record(generation=1, verified=True, pending=None):
    return {"account": "123", "jar": {"header": "SESSDATA=x; bili_jct=y"}, "refresh_token": "t",
            "verified": verified, "pending": pending, "generation": generation, "profile": "main"}


class PlayFlowCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.vault = Vault(self.base / "credentials.vault", encrypt=lambda b: b[::-1], decrypt=lambda b: b[::-1])
        self.engine = Engine(self.vault, "main")
        self.vault.put("main", _record())
        self.maintain = mock.Mock(return_value=(0, {"state": "ready", "generation": 1, "sync": "unchanged"}))
        self.danmaku = mock.Mock(return_value={"danmaku": "running"})
        self.login_session = mock.Mock(return_value=(0, {"state": "ready"}))
        self.logout_session = mock.Mock(return_value=(0, {"state": "logged-out"}))
        self.reporter = mock.Mock(return_value=True)
        fake_module = types.SimpleNamespace(sync_playwright=lambda: _FakePlaywrightManager(), Error=RuntimeError)
        self.patches = [
            mock.patch.dict(sys.modules, {"playwright.sync_api": fake_module}),
            mock.patch.object(cli, "maintain", self.maintain),
            mock.patch.object(cli, "prepare_danmaku", self.danmaku),
            mock.patch.object(cli, "instance_lock", lambda base, timeout=None: contextlib.nullcontext()),
            mock.patch.object(cli, "login_session", self.login_session),
            mock.patch.object(cli, "logout_session", self.logout_session),
            mock.patch.object(progress, "spawn_reporter", self.reporter),
        ]
        for patch in self.patches:
            patch.start()
        self.addCleanup(self._cleanup)
        args = types.SimpleNamespace(lock_timeout=45.0, no_sync=False)
        self.play, self.login, self.logout, _qr = cli._browse_play_flow(args, self.base, self.vault, self.engine, None)

    def _cleanup(self):
        for patch in reversed(self.patches):
            patch.stop()
        self.tmp.cleanup()

    def test_first_play_checks_then_a_recent_play_reuses_the_result(self):
        code, status = self.play("https://www.bilibili.com/video/BV1Fake00001")
        self.assertEqual(code, 0)
        self.assertEqual(status["state"], "ready")
        self.assertEqual(status["sync"], "unchanged")
        self.assertNotIn("cached", status)
        self.assertEqual(status["danmaku"], "running")
        self.assertEqual(self.maintain.call_count, 1)

        code, status = self.play("https://www.bilibili.com/video/BV1Fake00002")
        self.assertEqual(code, 0)
        self.assertTrue(status["cached"])            # no second headless-browser check
        self.assertEqual(status["state"], "ready")
        self.assertEqual(status["sync"], "unchanged")
        self.assertEqual(status["generation"], 1)
        self.assertEqual(status["danmaku"], "running")
        self.assertEqual(self.maintain.call_count, 1)
        self.assertEqual(self.danmaku.call_count, 2)  # the danmaku helper is ensured either way

    def test_a_new_generation_invalidates_the_cache(self):
        self.play("u")
        self.assertEqual(self.maintain.call_count, 1)
        self.vault.put("main", _record(generation=2))   # e.g. a rotation happened elsewhere
        self.maintain.return_value = (0, {"state": "ready", "generation": 2, "sync": "updated"})
        code, status = self.play("u2")
        self.assertEqual(self.maintain.call_count, 2)
        self.assertNotIn("cached", status)
        self.assertEqual(status["generation"], 2)
        # ... and the fresh result is trusted again
        code, status = self.play("u3")
        self.assertEqual(self.maintain.call_count, 2)
        self.assertTrue(status["cached"])
        self.assertEqual(status["generation"], 2)

    def test_cache_expires_after_the_recheck_window(self):
        self.play("u")
        with mock.patch.object(cli, "BROWSE_PLAY_RECHECK_SECONDS", -1.0):
            code, status = self.play("u2")
        self.assertEqual(self.maintain.call_count, 2)
        self.assertNotIn("cached", status)

    def test_a_failed_check_is_never_cached(self):
        self.maintain.return_value = (3, {"state": "login-required"})
        code, status = self.play("u")
        self.assertEqual(code, 3)
        self.assertEqual(status["state"], "login-required")
        self.assertEqual(self.maintain.call_count, 1)
        self.maintain.return_value = (0, {"state": "ready", "generation": 1, "sync": "unchanged"})
        code, status = self.play("u2")
        self.assertEqual(self.maintain.call_count, 2)
        self.assertNotIn("cached", status)

    def test_busy_or_browser_errors_are_not_cached(self):
        self.maintain.side_effect = cli.LockTimeout("busy")
        code, status = self.play("u")
        self.assertEqual(code, 5)
        self.assertEqual(status["state"], "busy")
        self.maintain.side_effect = None
        self.maintain.return_value = (0, {"state": "ready", "generation": 1, "sync": "unchanged"})
        code, status = self.play("u2")
        self.assertEqual(self.maintain.call_count, 2)
        self.assertNotIn("cached", status)

    def test_login_and_logout_forget_the_cache(self):
        self.play("u")
        self.assertEqual(self.maintain.call_count, 1)
        self.assertEqual(self.login()[0], 0)
        self.play("u2")
        self.assertEqual(self.maintain.call_count, 2)
        self.assertEqual(self.logout()[0], 0)
        self.play("u3")
        self.assertEqual(self.maintain.call_count, 3)

    def test_unverified_pending_or_missing_record_is_not_trusted(self):
        self.play("u")
        self.assertEqual(self.maintain.call_count, 1)
        # a pending record must be re-checked
        self.vault.put("main", _record(pending={"kind": "rotate", "since": 1}))
        self.play("u2")
        self.assertEqual(self.maintain.call_count, 2)
        # an unverified record must be re-checked
        self.vault.put("main", _record(verified=False))
        self.play("u3")
        self.assertEqual(self.maintain.call_count, 3)
        # a removed record must be re-checked (and fails normally)
        self.vault.remove("main")
        self.maintain.return_value = (3, {"state": "login-required"})
        code, status = self.play("u4")
        self.assertEqual(code, 3)
        self.assertEqual(self.maintain.call_count, 4)

    def test_a_successful_play_starts_the_progress_reporter(self):
        url = "https://www.bilibili.com/video/BV1Fake00001"
        code, status = self.play(url)
        self.assertEqual(code, 0)
        self.assertEqual(self.reporter.call_args_list, [mock.call(self.base, url)])
        # the cached fast path starts one too (it is still a new playback)
        url2 = "https://www.bilibili.com/video/BV1Fake00002?p=2"
        code, status = self.play(url2)
        self.assertTrue(status["cached"])
        self.assertEqual(self.reporter.call_args_list[-1], mock.call(self.base, url2))
        self.assertEqual(self.reporter.call_count, 2)

    def test_a_failed_check_never_starts_the_reporter(self):
        self.maintain.return_value = (3, {"state": "login-required"})
        code, status = self.play("https://www.bilibili.com/video/BV1Fake00001")
        self.assertEqual(code, 3)
        self.assertEqual(self.reporter.call_count, 0)
        self.maintain.return_value = (0, {"state": "ready", "generation": 1, "sync": "failed"})
        code, status = self.play("https://www.bilibili.com/video/BV1Fake00001")
        self.assertEqual(status.get("sync"), "failed")
        self.assertEqual(self.reporter.call_count, 0)

    def test_a_reporter_failure_never_breaks_playback(self):
        self.reporter.side_effect = OSError("cannot spawn")
        code, status = self.play("https://www.bilibili.com/video/BV1Fake00001")
        self.assertEqual(code, 0)
        self.assertEqual(status["state"], "ready")

    def test_danmaku_failure_still_reports_ready(self):
        self.danmaku.side_effect = RuntimeError("boom")
        code, status = self.play("u")
        self.assertEqual(code, 0)
        self.assertEqual(status["state"], "ready")
        self.assertEqual(status["danmaku"], "unavailable")
        # the cached path degrades the same way
        code, status = self.play("u2")
        self.assertEqual(code, 0)
        self.assertTrue(status["cached"])
        self.assertEqual(status["danmaku"], "unavailable")


if __name__ == "__main__":
    unittest.main()
