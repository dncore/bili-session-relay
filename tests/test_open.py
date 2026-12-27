"""Offline orchestration tests for pre-play renewal and launch ordering."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from relay.open_flow import perform_open


class OpenFlowTests(unittest.TestCase):
    CAMERA = "potplayer://https://www.bilibili.com/video/BV1GJ411x7h7?p=1&t=3"
    CAMERA_TARGET = "https://www.bilibili.com/video/BV1GJ411x7h7?p=1&t=3"

    def test_bilibili_syncs_before_launch_and_preserves_argument(self):
        calls = []
        def maintain():
            calls.append("maintain")
            return 0, {"state": "ready", "generation": 2, "sync": "updated"}
        def launch(arg):
            calls.append(("launch", arg))
        code, status = perform_open(
            self.CAMERA,
            maintain_once=maintain,
            login_once=None,
            launch=launch,
        )
        self.assertEqual(code, 0)
        self.assertTrue(status["launched"])
        self.assertEqual(status["sync"], "updated")
        self.assertEqual(calls, ["maintain", ("launch", self.CAMERA_TARGET)])

    def test_requires_confirmed_config_sync(self):
        for sync in ("config-not-found", "failed", "disabled", "not-confirmed"):
            launched = []
            code, status = perform_open(
                self.CAMERA,
                maintain_once=lambda s=sync: (0, {"state": "ready", "sync": s}),
                login_once=None,
                launch=launched.append,
            )
            self.assertEqual(code, 5, sync)
            self.assertEqual(status["state"], "sync-failed", sync)
            self.assertFalse(status["launched"])
            self.assertEqual(launched, [])

    def test_maintain_failure_does_not_launch(self):
        for code_in, state in ((3, "expired"), (4, "status-unconfirmed"), (2, "pending")):
            launched = []
            code, status = perform_open(
                self.CAMERA,
                maintain_once=lambda c=code_in, s=state: (c, {"state": s, "sync": "unchanged"}),
                login_once=None,
                launch=launched.append,
            )
            self.assertEqual(code, code_in)
            self.assertEqual(status["state"], state)
            self.assertFalse(status["launched"])
            self.assertEqual(launched, [])

    def test_login_prompt_declined_does_not_launch(self):
        launched = []
        prompt = []
        code, status = perform_open(
            self.CAMERA,
            maintain_once=lambda: (3, {"state": "login-required"}),
            login_once=lambda: (_ for _ in ()).throw(AssertionError("login should not run")),
            launch=launched.append,
            ask_login=lambda state: prompt.append(state) or False,
        )
        self.assertEqual(code, 3)
        self.assertEqual(status["state"], "login-declined")
        self.assertEqual(prompt, ["login-required"])
        self.assertEqual(launched, [])

    def test_login_success_then_launch(self):
        calls = []
        def maintain():
            calls.append("maintain")
            return 3, {"state": "login-required"}
        def login():
            calls.append("login")
            return 0, {"state": "ready", "generation": 0, "sync": "updated"}
        def launch(arg):
            calls.append(("launch", arg))
        code, status = perform_open(
            self.CAMERA,
            maintain_once=maintain,
            login_once=login,
            launch=launch,
            ask_login=lambda state: calls.append(("ask", state)) or True,
        )
        self.assertEqual(code, 0)
        self.assertTrue(status["launched"])
        self.assertEqual(
            calls,
            ["maintain", ("ask", "login-required"), "login", ("launch", self.CAMERA_TARGET)],
        )

    def test_login_cancelled_stays_silent_and_does_not_launch(self):
        launched = []
        code, status = perform_open(
            self.CAMERA,
            maintain_once=lambda: (3, {"state": "login-required"}),
            login_once=lambda: (3, {"state": "login-cancelled"}),
            launch=launched.append,
            ask_login=lambda state: True,
        )
        self.assertEqual(code, 3)
        self.assertEqual(status["state"], "login-cancelled")
        self.assertFalse(status["launched"])
        self.assertEqual(launched, [])

    def test_non_bilibili_is_forwarded_without_session_work(self):
        launched = []
        raw = "potplayer://https://example.com/watch?v=1&x=a%26b"
        def maintain():
            raise AssertionError("must not maintain non-Bilibili target")
        code, status = perform_open(
            raw,
            maintain_once=maintain,
            login_once=None,
            launch=launched.append,
        )
        self.assertEqual(code, 0)
        self.assertEqual(status["state"], "forwarded")
        self.assertTrue(status["launched"])
        self.assertEqual(launched, ["https://example.com/watch?v=1&x=a%26b"])

    def test_invalid_target_does_not_launch(self):
        launched = []
        code, status = perform_open(
            "file:///C:/Windows/win.ini",
            maintain_once=lambda: self.fail("must not maintain"),
            login_once=None,
            launch=launched.append,
        )
        self.assertEqual(code, 2)
        self.assertEqual(status["state"], "unsupported-url")
        self.assertEqual(launched, [])

    def test_launch_failure_reports_player_unavailable(self):
        def fail_launch(_arg):
            raise FileNotFoundError("PotPlayerMini64.exe not found")
        code, status = perform_open(
            self.CAMERA,
            maintain_once=lambda: (0, {"state": "ready", "generation": 0, "sync": "unchanged"}),
            login_once=None,
            launch=fail_launch,
        )
        self.assertEqual(code, 5)
        self.assertEqual(status["state"], "player-unavailable")
        self.assertFalse(status["launched"])
        self.assertEqual(status["sync"], "unchanged")

    def test_spoofed_bilibili_host_is_not_given_session_treatment(self):
        launched = []
        raw = "potplayer://https://www.bilibili.com.evil.example/video/BV1"
        code, status = perform_open(
            raw,
            maintain_once=lambda: self.fail("must not maintain spoofed host"),
            login_once=None,
            launch=launched.append,
        )
        self.assertEqual(code, 0)
        self.assertEqual(status["state"], "forwarded")
        self.assertEqual(launched, ["https://www.bilibili.com.evil.example/video/BV1"])

    def test_cli_accepts_notify_before_or_after_target(self):
        from relay.cli import build_parser
        parser = build_parser()
        for argv in (["open-url", self.CAMERA, "--notify"], ["open-url", "--notify", self.CAMERA]):
            args = parser.parse_intermixed_args(argv)
            self.assertEqual(args.mode, "open-url")
            self.assertEqual(args.target, self.CAMERA)
            self.assertTrue(args.notify)

    def test_protocol_notification_only_fires_for_failures(self):
        import contextlib
        import io
        import tempfile
        import relay.cli as cli
        seen = []
        original = cli.show_error_for
        cli.show_error_for = seen.append
        try:
            with tempfile.TemporaryDirectory() as tmp:
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(cli._fail_open(tmp, {"state": "ready", "launched": True}, 0, True), 0)
                    self.assertEqual(seen, [])
                    self.assertEqual(cli._fail_open(tmp, {"state": "login-required"}, 3, True), 3)
                    self.assertEqual([x["state"] for x in seen], ["login-required"])
        finally:
            cli.show_error_for = original

    def test_danmaku_preparation_runs_between_sync_and_launch(self):
        calls = []
        def maintain():
            calls.append("maintain")
            return 0, {"state": "ready", "generation": 1, "sync": "updated"}
        def prepare():
            calls.append("prepare")
            return {"danmaku": "started"}
        def launch(arg):
            calls.append(("launch", arg))
        code, status = perform_open(
            self.CAMERA,
            maintain_once=maintain,
            login_once=None,
            launch=launch,
            prepare_danmaku=prepare,
        )
        self.assertEqual(code, 0)
        self.assertEqual(status["danmaku"], "started")
        self.assertTrue(status["launched"])
        self.assertEqual(calls, ["maintain", "prepare", ("launch", self.CAMERA_TARGET)])

    def test_danmaku_failure_does_not_block_playback(self):
        launched = []
        def prepare():
            raise RuntimeError("local subtitle helper unavailable")
        code, status = perform_open(
            self.CAMERA,
            maintain_once=lambda: (0, {"state": "ready", "sync": "unchanged"}),
            login_once=None,
            launch=launched.append,
            prepare_danmaku=prepare,
        )
        self.assertEqual(code, 0)
        self.assertEqual(status["danmaku"], "unavailable")
        self.assertTrue(status["launched"])
        self.assertEqual(launched, [self.CAMERA_TARGET])

    def test_danmaku_not_started_when_session_is_not_ready(self):
        prepared = []
        code, status = perform_open(
            self.CAMERA,
            maintain_once=lambda: (3, {"state": "expired"}),
            login_once=None,
            launch=lambda _arg: self.fail("must not launch"),
            prepare_danmaku=lambda: prepared.append(True) or {"danmaku": "started"},
        )
        self.assertEqual(code, 3)
        self.assertEqual(prepared, [])

    def test_danmaku_not_started_for_non_bilibili_target(self):
        prepared = []
        launched = []
        code, status = perform_open(
            "potplayer://https://example.com/watch?v=1",
            maintain_once=lambda: self.fail("must not maintain"),
            login_once=None,
            launch=launched.append,
            prepare_danmaku=lambda: prepared.append(True) or {"danmaku": "started"},
        )
        self.assertEqual(code, 0)
        self.assertEqual(status["state"], "forwarded")
        self.assertEqual(prepared, [])
        self.assertEqual(len(launched), 1)


if __name__ == "__main__":
    unittest.main()
