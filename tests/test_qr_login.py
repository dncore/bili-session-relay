"""Offline tests for the lightweight headless QR login panel."""
import base64
import struct
import sys
import unittest
from pathlib import Path
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from relay.qr_login import (
    HOME_URL,
    LOGIN_URL,
    PNG_SIGNATURE,
    QrLoginWindow,
    QrUiUnavailable,
    HeadlessQrLogin,
    classify_login_text,
    _digest_cookies,
    decode_qr_data_url,
)


def make_png(width=140, height=140):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    raw = b"".join(b"\x00" + b"\xff" * width for _ in range(height))
    return PNG_SIGNATURE + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


PNG = make_png()


class QrHelpersTests(unittest.TestCase):
    def test_decode_valid_data_url_and_reject_other_input(self):
        src = "data:image/png;base64," + base64.b64encode(PNG).decode("ascii")
        self.assertEqual(decode_qr_data_url(src), PNG)
        for bad in (None, "", "https://example.com/qr.png", "data:image/jpeg;base64," + base64.b64encode(PNG).decode("ascii"),
                    "data:image/png;base64,AAAA", "data:image/png;base64," + base64.b64encode(b"not png" * 200).decode("ascii"),
                    "data:image/png;base64," + base64.b64encode(make_png(40, 40)).decode("ascii"),
                    "data:image/png;base64," + base64.b64encode(make_png(1400, 1400)).decode("ascii")):
            self.assertIsNone(decode_qr_data_url(bad), str(bad)[:60])

    def test_classify_official_page_text(self):
        self.assertEqual(classify_login_text("使用手机 哔哩哔哩客户端\n扫码登录\n或扫码立即下载"), "waiting")
        for text in ("扫描成功\n请在手机上确认", "扫码成功，请在手机上确认登录", "Scan successful\nPlease confirm on your phone"):
            self.assertEqual(classify_login_text(text), "scanned", text)
        for text in ("二维码已失效\n点击刷新", "二维码失效 点击刷新", "QR code expired\nClick to refresh"):
            self.assertEqual(classify_login_text(text), "expired", text)

    def test_cookie_digest_only_tracks_core_cookie_values(self):
        base = [{"name": "SESSDATA", "value": "a"}, {"name": "DedeUserID", "value": "1"}, {"name": "bili_jct", "value": "b"}]
        other = base + [{"name": "buvid3", "value": "session-noise"}]
        changed = [{"name": "SESSDATA", "value": "new"}, {"name": "DedeUserID", "value": "1"}, {"name": "bili_jct", "value": "b"}]
        self.assertEqual(_digest_cookies(base), _digest_cookies(other))
        self.assertNotEqual(_digest_cookies(base), _digest_cookies(changed))


class FakeLocator:
    def __init__(self, page):
        self.page = page
    def inner_text(self, timeout=0):
        return self.page.text


class FakeContext:
    def __init__(self, jar=None, token=False):
        self.jar = list(jar or [])
        self.token = token
        self.pages = [1]
    def cookies(self, url):
        return list(self.jar)


class FakePage:
    def __init__(self, ctx):
        self.ctx = ctx
        self.url = LOGIN_URL
        self.text = "使用手机 哔哩哔哩客户端 扫码登录"
        self.closed = False
        self.gotos = []
    def is_closed(self):
        return self.closed
    def locator(self, selector):
        return FakeLocator(self)
    def evaluate(self, script):
        return self.ctx.token
    def goto(self, url, wait_until=None, timeout=None):
        self.gotos.append(url)
        self.url = url
        if url == LOGIN_URL:
            self.text = "使用手机 哔哩哔哩客户端 扫码登录"
        else:
            self.text = ""
        return self


class HeadlessProbeTests(unittest.TestCase):
    def make(self, jar=None, token=False):
        ctx = FakeContext(jar, token)
        page = FakePage(ctx)
        ticks = {"now": 100.0}
        probe = HeadlessQrLogin(ctx, page, extract_qr=lambda p: PNG, classify=classify_login_text,
                                sleep=lambda s: None, clock=lambda: ticks["now"], confirm_timeout=25.0)
        return ctx, page, probe, ticks

    def test_waiting_scanned_and_expired_states_with_qr(self):
        ctx, page, probe, ticks = self.make()
        result = probe.poll()
        self.assertEqual(result["state"], "waiting")
        self.assertEqual(result["png"], PNG)
        page.text = "扫描成功 请在手机上确认"
        self.assertEqual(probe.poll()["state"], "scanned")
        page.text = "二维码已失效 点击刷新"
        self.assertEqual(probe.poll()["state"], "expired")

    def test_closed_page_is_cancelled(self):
        ctx, page, probe, ticks = self.make()
        page.closed = True
        self.assertEqual(probe.poll()["state"], "cancelled")
        page.closed = False
        ctx.pages = []
        self.assertEqual(probe.poll()["state"], "cancelled")

    def test_scan_sets_cookies_navigates_home_and_requires_stable_token(self):
        ctx, page, probe, ticks = self.make()
        self.assertEqual(probe.poll()["state"], "waiting")
        ctx.jar = [{"name": "SESSDATA", "value": "new-s"}, {"name": "DedeUserID", "value": "123"}, {"name": "bili_jct", "value": "new-j"}]
        ctx.token = True
        result = probe.poll()
        self.assertEqual(result["state"], "scanned")
        self.assertIn(HOME_URL, page.gotos)
        self.assertEqual(probe.poll()["state"], "authenticated")

    def test_stale_cookies_do_not_count_until_values_change(self):
        old = [{"name": "SESSDATA", "value": "old-s"}, {"name": "DedeUserID", "value": "123"}, {"name": "bili_jct", "value": "old-j"}]
        ctx, page, probe, ticks = self.make(jar=old, token=False)
        page.text = "扫描成功 请在手机上确认"
        self.assertEqual(probe.poll()["state"], "scanned")
        self.assertEqual(page.gotos, [])
        ctx.jar = [{"name": "SESSDATA", "value": "new-s"}, {"name": "DedeUserID", "value": "123"}, {"name": "bili_jct", "value": "new-j"}]
        ctx.token = True
        self.assertEqual(probe.poll()["state"], "scanned")
        self.assertEqual(page.gotos, [HOME_URL])
        self.assertEqual(probe.poll()["state"], "authenticated")

    def test_missing_token_after_login_times_out(self):
        ctx, page, probe, ticks = self.make()
        ctx.jar = [{"name": "SESSDATA", "value": "s"}, {"name": "DedeUserID", "value": "123"}, {"name": "bili_jct", "value": "j"}]
        ctx.token = False
        self.assertEqual(probe.poll()["state"], "scanned")
        ticks["now"] += 26
        result = probe.poll()
        self.assertEqual(result["state"], "error")
        self.assertIn("令牌", result["message"])

    def test_refresh_qr_reloads_login_and_updates_png(self):
        ctx, page, probe, ticks = self.make()
        page.url = HOME_URL
        result = probe.refresh_qr(timeout=5)
        self.assertEqual(result["state"], "waiting")
        self.assertEqual(result["png"], PNG)
        self.assertEqual(page.url, LOGIN_URL)

    def test_existing_session_valid_requires_explicit_status_and_jar(self):
        from unittest import mock
        import relay.cli as cli
        class FakeProtocol:
            def __init__(self, snap): self.snap = snap
            def snapshot(self): return self.snap
        good = {"status": {"code": 0, "data": {"refresh": False}}, "jar": {"header": "x"}}
        bad = {"status": {"code": -101, "data": None}, "jar": None}
        with mock.patch.object(cli, "BrowserProtocol", lambda page: FakeProtocol(good)):
            self.assertTrue(cli.existing_session_valid(object()))
        with mock.patch.object(cli, "BrowserProtocol", lambda page: FakeProtocol(bad)):
            self.assertFalse(cli.existing_session_valid(object()))

    def test_login_session_falls_back_to_visible_chrome_window(self):
        from unittest import mock
        import relay.cli as cli
        with mock.patch.object(cli, "_login_headless_qr", return_value=cli.LOGIN_FALLBACK), \
             mock.patch.object(cli, "_login_visible", return_value=(0, {"state": "ready"})) as visible:
            result = cli.login_session(None, None, None, None, None, relogin=False, no_sync=False)
            self.assertEqual(result, (0, {"state": "ready"}))
            visible.assert_called_once()
        with mock.patch.object(cli, "_login_headless_qr") as headless, \
             mock.patch.object(cli, "_login_visible", return_value=(0, {"state": "ready"})) as visible:
            result = cli.login_session(None, None, None, None, None, relogin=False, no_sync=False, browser_window=True)
            self.assertEqual(result[1]["state"], "ready")
            visible.assert_called_once()
            headless.assert_not_called()


class QrWindowTests(unittest.TestCase):
    def test_parser_accepts_browser_window_flag(self):
        from relay.cli import build_parser
        args = build_parser().parse_intermixed_args(["login", "--browser-window"])
        self.assertTrue(args.browser_window)

    def test_window_renders_zoomed_qr_and_cancel_action(self):
        try:
            window = QrLoginWindow(initial_png=PNG)
        except QrUiUnavailable as exc:
            self.skipTest("Tk display unavailable: %s" % exc)
        try:
            window.root.update()
            self.assertEqual(window.photo_size, (280, 280))
            self.assertEqual(window.action, None)
            self.assertIn("扫描", window.status_label.cget("text"))
            width = window.root.winfo_width()
            height = window.root.winfo_height()
            self.assertTrue(320 <= width <= 600 and 400 <= height <= 800, (width, height))
            window._cancel()
            window.root.update()
            self.assertEqual(window.action, "cancel")
        finally:
            window._destroy()


if __name__ == "__main__":
    unittest.main()
