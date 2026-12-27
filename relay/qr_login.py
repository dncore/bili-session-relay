"""Headless official Bilibili QR login with a small local QR panel.

The official login page is loaded in the dedicated headless browser profile.
The page itself generates and polls the QR code. This module only extracts the
official QR PNG and displays it in a compact Tk window; scanning and phone
confirmation remain entirely on Bilibili's official page.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import re
import struct
import time
from urllib.parse import urlsplit

LOGIN_URL = "https://passport.bilibili.com/login"
HOME_URL = "https://www.bilibili.com/"
REQUIRED_COOKIES = ("SESSDATA", "DedeUserID", "bili_jct")
TOKEN_SCRIPT = (
    "() => {const v=localStorage.getItem('ac_time_value');"
    "return typeof v==='string' && /^[A-Za-z0-9_-]{20,256}$/.test(v);}"
)
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
QR_SELECTOR = ".login-scan__qrcode"
QR_IMG_SELECTOR = ".login-scan__qrcode img"
QR_CANVAS_SELECTOR = ".login-scan__qrcode canvas"


class QrUiUnavailable(RuntimeError):
    """The local QR panel could not be created."""


def _png_dimensions(png):
    if not isinstance(png, (bytes, bytearray)) or len(png) < 33:
        return None
    data = bytes(png)
    if not data.startswith(PNG_SIGNATURE) or data[12:16] != b"IHDR":
        return None
    width, height = struct.unpack(">II", data[16:24])
    return int(width), int(height)


def decode_qr_data_url(src):
    """Decode an official data:image/png;base64 QR image, or return None."""
    if not isinstance(src, str) or not src.startswith("data:image/png;base64,"):
        return None
    payload = src.split(",", 1)[1]
    if len(payload) < 200 or len(payload) > 2_000_000:
        return None
    try:
        png = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError):
        return None
    size = _png_dimensions(png)
    if size is None:
        return None
    width, height = size
    if not (80 <= width <= 1200 and 80 <= height <= 1200 and width == height):
        return None
    return png


def classify_login_text(text):
    """Classify visible text from the official login page."""
    raw = str(text or "")
    compact = re.sub(r"\s+", "", raw)
    lower = raw.lower()
    if (
        "请在手机上确认" in compact
        or "扫描成功" in compact
        or "扫码成功" in compact
        or "请在手机确认" in compact
        or "confirm on your phone" in lower
        or "scan successful" in lower
    ):
        return "scanned"
    if (
        "二维码失效" in compact
        or "二维码已失效" in compact
        or "二维码过期" in compact
        or "点击刷新" in compact
        or "qr code expired" in lower
        or "click to refresh" in lower
    ):
        return "expired"
    return "waiting"


def _digest_cookies(rows):
    """Hash only core login cookie values; never returns secret material."""
    wanted = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        name = row.get("name")
        if name in REQUIRED_COOKIES:
            wanted[name] = str(row.get("value", ""))
    text = ";".join("%s=%s" % (name, wanted.get(name, "")) for name in REQUIRED_COOKIES)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _has_required(rows):
    names = {row.get("name") for row in rows or [] if isinstance(row, dict)}
    return set(REQUIRED_COOKIES) <= names


def extract_qr_from_page(page):
    """Return official QR PNG bytes from the current login page, or None."""
    try:
        image = page.locator(QR_IMG_SELECTOR)
        if image.count() > 0:
            src = image.first.get_attribute("src", timeout=1500)
            png = decode_qr_data_url(src)
            if png is not None:
                return png
    except Exception:
        pass
    try:
        data_url = page.evaluate(
            """() => { const c = document.querySelector('.login-scan__qrcode canvas');
                return c && typeof c.toDataURL === 'function' ? c.toDataURL('image/png') : ''; }"""
        )
        png = decode_qr_data_url(data_url)
        if png is not None:
            return png
    except Exception:
        pass
    try:
        box = page.locator(QR_SELECTOR).first.bounding_box(timeout=1000)
        if box and box.get("width", 0) >= 100 and box.get("height", 0) >= 100:
            png = page.locator(QR_SELECTOR).first.screenshot(type="png", timeout=2500)
            size = _png_dimensions(png)
            if size is not None and 80 <= size[0] <= 1200 and size[0] == size[1]:
                return png
    except Exception:
        pass
    return None


def _on_login_page(url):
    try:
        parts = urlsplit(str(url or ""))
        return parts.hostname == "passport.bilibili.com" and parts.path.startswith("/login")
    except ValueError:
        return False


class HeadlessQrLogin:
    """Poll a dedicated login page and expose UI-friendly state without secrets."""

    def __init__(
        self,
        ctx,
        page,
        *,
        extract_qr=extract_qr_from_page,
        classify=classify_login_text,
        sleep=time.sleep,
        clock=time.monotonic,
        confirm_timeout=25.0,
    ):
        self.ctx = ctx
        self.page = page
        self.extract_qr = extract_qr
        self.classify = classify
        self.sleep = sleep
        self.clock = clock
        self.confirm_timeout = float(confirm_timeout)
        self._initial_digest = _digest_cookies(self._cookies() or [])
        self._confirming = False
        self._confirming_since = None
        self._happy = 0
        self._last_home_navigation = 0.0

    def _cookies(self):
        try:
            rows = self.ctx.cookies(HOME_URL)
        except Exception:
            return None
        return rows if isinstance(rows, list) else None

    def _closed(self):
        try:
            if not getattr(self.ctx, "pages", [1]):
                return True
        except Exception:
            return True
        is_closed = getattr(self.page, "is_closed", None)
        if callable(is_closed):
            try:
                return bool(is_closed())
            except Exception:
                return True
        return False

    def _token_ok(self):
        try:
            if not str(getattr(self.page, "url", "")).startswith(HOME_URL):
                return False
            return self.page.evaluate(TOKEN_SCRIPT) is True
        except Exception:
            return False

    def _page_text(self):
        try:
            return self.page.locator("body").inner_text(timeout=900)
        except Exception:
            return ""

    def _reset_baseline(self):
        self._initial_digest = _digest_cookies(self._cookies() or [])
        self._confirming = False
        self._confirming_since = None
        self._happy = 0
        self._last_home_navigation = 0.0

    def poll(self):
        if self._closed():
            return {"state": "cancelled"}
        rows = self._cookies()
        if rows is None:
            return {"state": "waiting", "message": "无法读取登录状态，稍后重试…"}
        required = _has_required(rows)
        changed = required and _digest_cookies(rows) != self._initial_digest
        left_login = not _on_login_page(getattr(self.page, "url", ""))
        if not self._confirming and required and (changed or left_login):
            self._confirming = True
            self._confirming_since = self.clock()
        if self._confirming:
            url = str(getattr(self.page, "url", ""))
            if not url.startswith(HOME_URL):
                now = self.clock()
                if now - self._last_home_navigation >= 2.0:
                    self._last_home_navigation = now
                    try:
                        self.page.goto(HOME_URL, wait_until="domcontentloaded", timeout=15000)
                    except Exception:
                        return {"state": "scanned", "message": "登录成功，正在打开 B 站…"}
            if self._token_ok():
                self._happy += 1
                if self._happy >= 2:
                    return {"state": "authenticated"}
                return {"state": "scanned", "message": "登录成功，正在确认会话…"}
            self._happy = 0
            if self._confirming_since is not None and self.clock() - self._confirming_since > self.confirm_timeout:
                return {"state": "error", "message": "登录已返回，但未找到会话令牌。请刷新二维码重试，或打开浏览器窗口。"}
            return {"state": "scanned", "message": "已登录，正在等待会话令牌…"}

        text = self._page_text()
        status = self.classify(text)
        png = self.extract_qr(self.page)
        result = {"state": "waiting", "png": png}
        if status == "scanned":
            result["state"] = "scanned"
            result["message"] = "已扫码，请在手机上确认登录"
        elif status == "expired":
            result["state"] = "expired"
            result["message"] = "二维码已失效，正在刷新…"
        elif png is None:
            result["message"] = "正在获取二维码…"
        else:
            result["message"] = "请使用手机哔哩哔哩 App 扫描二维码"
        return result

    def wait_for_qr(self, timeout=15.0):
        deadline = self.clock() + float(timeout)
        while self.clock() < deadline:
            if self._closed():
                return None
            png = self.extract_qr(self.page)
            if png is not None:
                self._reset_baseline()
                return png
            self.sleep(0.3)
        return None

    def refresh_qr(self, timeout=12.0):
        try:
            self.page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=20000)
        except Exception:
            return {"state": "error", "message": "刷新二维码失败，请点“刷新二维码”或“打开浏览器窗口”。"}
        deadline = self.clock() + float(timeout)
        while self.clock() < deadline:
            if self._closed():
                return {"state": "cancelled"}
            png = self.extract_qr(self.page)
            if png is not None:
                self._reset_baseline()
                return {"state": "waiting", "png": png, "message": "请使用手机哔哩哔哩 App 扫描二维码"}
            self.sleep(0.3)
        return {"state": "error", "message": "刷新二维码超时，请点“刷新二维码”重试。"}


class QrLoginWindow:
    """Small always-on-top Tk window that renders the official QR code."""

    TITLE = "B 站扫码登录"
    STATUS_COLORS = {
        "waiting": "#1f2937",
        "scanned": "#0b6bcb",
        "expired": "#b45309",
        "success": "#15803d",
        "error": "#b91c1c",
    }
    STATUS_DEFAULT = {
        "waiting": "请使用手机哔哩哔哩 App 扫描二维码",
        "scanned": "已扫码，请在手机上确认登录",
        "expired": "二维码已失效，正在刷新…",
        "success": "登录成功，正在保存会话并同步配置…",
        "error": "登录遇到问题，请点“刷新二维码”重试。",
    }
    EXPIRED_REFRESH_SECONDS = 2.5

    def __init__(self, *, initial_png=None, interval_ms=350):
        try:
            import tkinter as tk
        except Exception as exc:
            raise QrUiUnavailable("Tk is not available") from exc
        self._tk = tk
        try:
            self.root = tk.Tk()
        except Exception as exc:
            raise QrUiUnavailable("Cannot create Tk window") from exc
        self.root.withdraw()
        self.root.title("B 站扫码登录 · Bilibili Session Relay")
        self.root.configure(bg="#ffffff")
        self.root.resizable(False, False)
        self.action = None
        self._destroyed = False
        self._photo = None
        self._png_hash = None
        self._interval_ms = max(150, int(interval_ms))
        self._poll = None
        self._refresh = None
        self._errors = 0
        self._last_refresh = 0.0
        self._status_kind = "waiting"
        self.photo_size = None
        self._build(tk)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        if initial_png is not None:
            self.show_qr(initial_png)
        self.set_status("waiting")
        self._center()

    def _build(self, tk):
        root = self.root
        card = tk.Frame(root, bg="#ffffff")
        card.pack(padx=22, pady=18)
        tk.Label(
            card,
            text="哔哩哔哩扫码登录",
            bg="#ffffff",
            fg="#111827",
            font=("Microsoft YaHei UI", 15, "bold"),
        ).pack(pady=(0, 2))
        tk.Label(
            card,
            text="仅用于本机专用会话 · 后台登录页",
            bg="#ffffff",
            fg="#6b7280",
            font=("Microsoft YaHei UI", 9),
        ).pack(pady=(0, 12))
        qr_box = tk.Frame(card, bg="#ffffff", highlightbackground="#dfe3ec", highlightthickness=1, width=296, height=296)
        qr_box.pack()
        qr_box.pack_propagate(False)
        self.qr_label = tk.Label(qr_box, bg="#ffffff", text="正在获取二维码…", fg="#6b7280", font=("Microsoft YaHei UI", 10))
        self.qr_label.pack(expand=True)
        self.status_label = tk.Label(
            card,
            text="",
            bg="#ffffff",
            fg=self.STATUS_COLORS["waiting"],
            font=("Microsoft YaHei UI", 10, "bold"),
            wraplength=330,
        )
        self.status_label.pack(pady=(14, 5))
        tk.Label(
            card,
            text="不会打开完整浏览器，也不会读取日常 Chrome 的 Cookie\n手机扫码与确认均由 B 站官方登录页完成",
            bg="#ffffff",
            fg="#6b7280",
            font=("Microsoft YaHei UI", 9),
            justify="center",
        ).pack(pady=(0, 12))
        buttons = tk.Frame(card, bg="#ffffff")
        buttons.pack()
        button_font = ("Microsoft YaHei UI", 9)
        self.refresh_button = tk.Button(
            buttons, text="刷新二维码", command=self._manual_refresh,
            bg="#eef2f7", fg="#1f2937", activebackground="#e2e8f0", activeforeground="#111827",
            relief="flat", bd=0, highlightthickness=0, padx=12, pady=6, font=button_font, cursor="hand2",
        )
        self.refresh_button.pack(side="left", padx=(0, 8))
        self.browser_button = tk.Button(
            buttons, text="打开浏览器窗口", command=self._use_browser,
            bg="#eef2f7", fg="#1f2937", activebackground="#e2e8f0", activeforeground="#111827",
            relief="flat", bd=0, highlightthickness=0, padx=12, pady=6, font=button_font, cursor="hand2",
        )
        self.browser_button.pack(side="left", padx=(0, 8))
        self.cancel_button = tk.Button(
            buttons, text="取消", command=self._cancel,
            bg="#fb7299", fg="#ffffff", activebackground="#e75d86", activeforeground="#ffffff",
            relief="flat", bd=0, highlightthickness=0, padx=12, pady=6, font=button_font, cursor="hand2",
        )
        self.cancel_button.pack(side="left")

    def _center(self):
        try:
            self.root.update_idletasks()
            width = max(360, self.root.winfo_reqwidth())
            height = self.root.winfo_reqheight()
            screen_w = self.root.winfo_screenwidth()
            screen_h = self.root.winfo_screenheight()
            x = max(0, (screen_w - width) // 2)
            y = max(40, (screen_h - height) // 3)
            self.root.geometry("%dx%d+%d+%d" % (width, height, x, y))
            self.root.deiconify()
            self.root.lift()
            try:
                self.root.attributes("-topmost", True)
            except Exception:
                pass
        except Exception:
            pass

    def show_qr(self, png):
        if not png:
            return False
        digest = hashlib.sha256(bytes(png)).hexdigest()
        if digest == self._png_hash:
            return True
        try:
            data = base64.b64encode(bytes(png)).decode("ascii")
            photo = self._tk.PhotoImage(data=data)
            if photo.width() < 220:
                factor = max(1, min(2, 280 // max(1, photo.width())))
                photo = photo.zoom(factor, factor)
            self._photo = photo
            self.photo_size = (photo.width(), photo.height())
            self.qr_label.configure(image=photo, text="")
            self._png_hash = digest
            return True
        except Exception:
            self._png_hash = None
            return False

    def set_status(self, kind, message=None):
        kind = kind if kind in self.STATUS_COLORS else "waiting"
        self._status_kind = kind
        text = message or self.STATUS_DEFAULT.get(kind, self.STATUS_DEFAULT["waiting"])
        try:
            self.status_label.configure(text=text, fg=self.STATUS_COLORS[kind])
        except Exception:
            pass

    def _apply_refresh(self):
        if self.action is not None or self._refresh is None:
            return
        try:
            result = self._refresh() or {}
        except Exception:
            result = {"state": "error", "message": "刷新二维码失败，请重试或打开浏览器窗口。"}
        if result.get("state") == "cancelled":
            self.finish("cancel")
            return
        if result.get("png") and not self.show_qr(result["png"]):
            self.set_status("error", "无法显示新的二维码，请打开浏览器窗口。")
            return
        self.set_status(result.get("state", "waiting"), result.get("message"))

    def _manual_refresh(self):
        if self.action is not None:
            return
        self.set_status("waiting", "正在刷新二维码…")
        try:
            self.root.update_idletasks()
        except Exception:
            pass
        self._last_refresh = time.monotonic()
        self._apply_refresh()

    def _use_browser(self):
        self.finish("browser", "正在打开专用 Chrome 窗口…", delay_ms=180)

    def _cancel(self):
        self.finish("cancel")

    def _on_close(self):
        self.finish("cancel")

    def _tick(self):
        if self.action is not None or self._destroyed:
            return
        try:
            result = self._poll() or {} if self._poll else {}
            self._errors = 0
        except Exception:
            self._errors += 1
            if self._errors >= 5:
                self.set_status("error", "读取登录状态失败，请点“刷新二维码”或“打开浏览器窗口”。")
            if self.action is None and not self._destroyed:
                self.root.after(self._interval_ms, self._tick)
            return
        state = result.get("state", "waiting")
        png = result.get("png")
        if png and not self.show_qr(png):
            self.set_status("error", "无法显示新的二维码，请打开浏览器窗口。")
        elif state == "authenticated":
            self.set_status("success")
            self.finish("success", delay_ms=280)
            return
        elif state == "cancelled":
            self.finish("cancel")
            return
        elif state == "error":
            self.set_status("error", result.get("message"))
        elif state == "expired":
            self.set_status("expired", result.get("message"))
            now = time.monotonic()
            if now - self._last_refresh >= self.EXPIRED_REFRESH_SECONDS:
                self._last_refresh = now
                self._apply_refresh()
                if self.action is not None or self._destroyed:
                    return
        elif state == "scanned":
            self.set_status("scanned", result.get("message"))
        else:
            self.set_status("waiting", result.get("message"))
        if self.action is None and not self._destroyed:
            self.root.after(self._interval_ms, self._tick)

    def finish(self, action, message=None, *, delay_ms=0):
        if self.action is not None:
            return
        self.action = action
        if message:
            kind = "success" if action == "success" else "waiting"
            self.set_status(kind, message)
        if delay_ms > 0:
            try:
                self.root.update_idletasks()
                self.root.after(int(delay_ms), self._destroy)
            except Exception:
                self._destroy()
        else:
            self._destroy()

    def _destroy(self):
        if self._destroyed:
            return
        self._destroyed = True
        try:
            self.root.destroy()
        except Exception:
            pass

    def run(self, *, poll, refresh):
        """Run the modal panel; returns success, cancel or browser."""
        self._poll = poll
        self._refresh = refresh
        self.root.after(self._interval_ms, self._tick)
        try:
            self.root.mainloop()
        finally:
            self._destroy()
        return self.action or "cancel"
