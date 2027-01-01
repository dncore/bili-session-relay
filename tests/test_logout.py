"""Offline tests for local logout and the in-page QR login controller."""
import contextlib
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from relay.vault import Vault
from relay.state import Engine
from relay.potplayer import clear_cookie

CONFIG = '{\n // comment kept\n "cookie": "old-cookie",\n "danmaku": {"enable": false}\n}'


class LogoutTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.vault = Vault(self.base / "credentials.vault", encrypt=lambda b: b[::-1], decrypt=lambda b: b[::-1])
        self.engine = Engine(self.vault, "main")
        self.vault.put("main", {"account": "123", "jar": {"header": "SESSDATA=x; bili_jct=y"},
                                "refresh_token": "t", "verified": True, "pending": None,
                                "generation": 1, "profile": "main"})
        self.config = self.base / "Bilibili_Config.json"
        self.config.write_text(CONFIG, encoding="utf-8")
        profile = self.base / "chromium" / "Default"
        profile.mkdir(parents=True)
        (profile / "Cookies").write_text("x", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_logout_clears_vault_cookie_and_profile(self):
        import relay.cli as cli
        code, out = cli.logout_session(self.base, self.vault, self.engine, self.config)
        self.assertEqual(code, 0)
        self.assertEqual(out["state"], "logged-out")
        self.assertEqual(out["vault"], "removed")
        self.assertEqual(out["config"], "cleared")
        self.assertEqual(out["profile"], "cleared")
        self.assertIsNone(self.vault.read("main"))
        text = self.config.read_text(encoding="utf-8")
        self.assertIn('"cookie": ""', text)
        self.assertIn('"danmaku": {"enable": false}', text)
        self.assertIn("// comment kept", text)
        self.assertFalse((self.base / "chromium").exists())
        backups = list((self.base / "backups").glob("credentials.vault.before-logout-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(len(list((self.base / "backups").glob("Bilibili_Config.before-logout.json"))), 1)

    def test_logout_twice_is_idempotent(self):
        import relay.cli as cli
        cli.logout_session(self.base, self.vault, self.engine, self.config)
        code, out = cli.logout_session(self.base, self.vault, self.engine, self.config)
        self.assertEqual(code, 0)
        self.assertEqual(out["state"], "logged-out")
        self.assertEqual(out["config"], "unchanged")
        self.assertEqual(out["profile"], "unchanged")

    def test_logout_without_config_or_profile(self):
        import relay.cli as cli
        code, out = cli.logout_session(self.base, self.vault, self.engine, None)
        self.assertEqual(code, 0)
        self.assertEqual(out["config"], "unchanged")
        self.assertEqual(self.config.read_text(encoding="utf-8"), CONFIG)

    def test_clear_cookie_requires_an_existing_cookie_field(self):
        with self.assertRaises(OSError):
            clear_cookie(self.base / "missing.json", backup_dir=None)
        path = self.base / "other.json"
        path.write_text('{"other": 1}', encoding="utf-8")
        with self.assertRaises(ValueError):
            clear_cookie(path, backup_dir=None)
        self.assertEqual(path.read_text(encoding="utf-8"), '{"other": 1}')
        # An already empty cookie is left untouched.
        path.write_text('{"cookie": ""}', encoding="utf-8")
        self.assertEqual(clear_cookie(path, backup_dir=None), "unchanged")


def _import_cli():
    import relay.cli as cli
    return cli


class InPageQrControllerTests(unittest.TestCase):
    def _patches(self, cli, drive):
        class FakePlaywrightManager:
            def __enter__(self):
                return object()

            def __exit__(self, *args):
                return False

        fake_module = types.SimpleNamespace(sync_playwright=lambda: FakePlaywrightManager(), Error=RuntimeError)
        worker = type("Worker", (cli.BrowseQrLogin,), {"_drive": drive})
        patches = [
            mock.patch.dict(sys.modules, {"playwright.sync_api": fake_module}),
            mock.patch.object(cli, "context", lambda pw, base, visible: object()),
            mock.patch.object(cli, "_close_context", lambda ctx: None),
            mock.patch.object(cli, "instance_lock", lambda base, timeout=None: contextlib.nullcontext()),
        ]
        return worker, patches

    def test_start_poll_cancel_round_trip(self):
        cli = _import_cli()
        entered = threading.Event()
        calls = []

        def drive(self, ctx):
            calls.append(1)
            self._set("waiting", "请扫码", png=b"\x89PNG\r\n\x1a\n" + b"\x00" * 8)
            entered.set()
            while not self._stop.wait(0.02):
                pass
            self._set("cancelled", "登录已取消")

        worker, patches = self._patches(cli, drive)
        for p in patches:
            p.start()
        try:
            controller = worker(None, None, None, None)
            self.assertEqual(controller.poll()["state"], "idle")
            controller.start()
            self.assertTrue(entered.wait(3))
            snap = controller.poll()
            self.assertEqual(snap["state"], "waiting")
            self.assertTrue(snap["png"].startswith(b"\x89PNG"))
            # A second start while running returns the same worker.
            again = controller.start()
            self.assertEqual(again["state"], "waiting")
            self.assertEqual(len(calls), 1)
            controller.cancel()
            deadline = time.time() + 3
            while time.time() < deadline and controller.poll()["state"] != "cancelled":
                time.sleep(0.02)
            self.assertEqual(controller.poll()["state"], "cancelled")
        finally:
            for p in patches:
                p.stop()

    def test_finish_maps_session_result_to_success_or_error(self):
        cli = _import_cli()
        controller = cli.BrowseQrLogin(None, None, None, None)
        controller._finish(0, {"state": "ready"})
        self.assertEqual(controller.poll()["state"], "success")
        controller._finish(3, {"state": "login-incomplete"})
        self.assertEqual(controller.poll()["state"], "error")
        controller._finish(0, {"state": "sync-failed"})
        self.assertEqual(controller.poll()["state"], "error")


if __name__ == "__main__":
    unittest.main()
