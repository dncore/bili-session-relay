"""Local Bilibili web-session relay with on-demand pre-play renewal.

No daemon, watcher, polling loop or scheduled task is installed. A dedicated
browser profile is opened only for the duration of a login, status check or
browser-triggered potplayer:// playback request.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time

from .browser_api import BrowserProtocol, HOME
from .browse_window import make_keeper as make_geometry_keeper
from .browse_server import (
    BrowseService,
    DEFAULT_IDLE_TIMEOUT as BROWSE_DEFAULT_IDLE_TIMEOUT,
    DEFAULT_MAX_LIFETIME as BROWSE_DEFAULT_MAX_LIFETIME,
    DEFAULT_PORT as BROWSE_DEFAULT_PORT,
    make_server as make_browse_server,
    serve_until_idle as serve_browse_until_idle,
    server_url as browse_server_url,
)
from .danmaku_server import (
    DEFAULT_IDLE_TIMEOUT,
    DEFAULT_MAX_LIFETIME,
    DEFAULT_PORT as DANMAKU_DEFAULT_PORT,
    DanmakuServerError,
    ensure_server as ensure_danmaku_server,
    make_server as make_danmaku_server,
    serve_until_idle as serve_danmaku_until_idle,
    server_url as danmaku_server_url,
)
from .desktop import confirm_login, show_error_for
from .dpapi import _crypt
from .locking import LockTimeout, instance_lock
from .open_flow import perform_open
from .potplayer import (
    apply_danmaku_settings,
    clear_cookie,
    default_config,
    launch_potplayer,
    local_server_port,
    read_danmaku_config,
    read_danmaku_settings,
    restore_danmaku_config,
    sync_config,
    sync_danmaku_config,
)
from .protocol import cookie_value, needs_rotation, uid
from .qr_login import HeadlessQrLogin, LOGIN_URL, QrLoginWindow, QrUiUnavailable, REQUIRED_COOKIES, TOKEN_SCRIPT
from .potplayer_browser import install_browser, uninstall_browser
from .state import Engine, StateError
from .vault import CorruptStore, Vault


class BrowserUnavailable(RuntimeError):
    """Dedicated Chromium could not be started."""


def default_base():
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "BiliSessionRelay"


def tighten(base):
    base = Path(base)
    base.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        try:
            result = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, check=True)
            sid = next(csv.reader(io.StringIO(result.stdout.decode("mbcs").strip())))[-1].strip()
        except (OSError, subprocess.CalledProcessError, StopIteration):
            raise RuntimeError("Cannot read current-user SID") from None
        if not sid.startswith("S-1-"):
            raise RuntimeError("No current-user SID")
        acl = subprocess.run(
            ["icacls", str(base), "/inheritance:r", "/grant:r", "*%s:(OI)(CI)F" % sid, "*S-1-5-18:(OI)(CI)F", "/Q"],
            capture_output=True,
        )
        if acl.returncode:
            raise RuntimeError("Cannot restrict the dedicated directory")


def make_vault(base):
    return Vault(
        Path(base) / "credentials.vault",
        encrypt=lambda value: _crypt(value, True, "user"),
        decrypt=lambda value: _crypt(value, False, "user"),
    )


def context(pw, base, visible):
    exe = os.environ.get("BILI_BROWSER_PATH", r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    if not Path(exe).is_file():
        raise BrowserUnavailable("Chrome not found")
    return pw.chromium.launch_persistent_context(
        str(Path(base) / "chromium"),
        executable_path=exe,
        headless=not visible,
        args=[
            "--no-first-run",
            "--disable-extensions",
            "--disable-sync",
            "--disable-background-networking",
            "--no-default-browser-check",
        ],
    )


def _close_context(ctx):
    try:
        ctx.close()
    except Exception:
        pass


def login_cookies_present(ctx):
    try:
        names = {row["name"] for row in ctx.cookies(HOME)}
    except Exception:
        return False
    return set(REQUIRED_COOKIES) <= names


def login_token_present(page):
    try:
        if not str(page.url).startswith(HOME):
            return False
        return page.evaluate(TOKEN_SCRIPT) is True
    except Exception:
        return False


def session_logged_in(ctx, page):
    return login_cookies_present(ctx) and login_token_present(page)


def quick_login_ready(ctx, page, attempts=2, delay=0.45):
    happy = 0
    for index in range(max(1, attempts)):
        if session_logged_in(ctx, page):
            happy += 1
            if happy >= 2:
                return True
        else:
            happy = 0
        if index + 1 < attempts:
            time.sleep(delay)
    return False


def wait_for_login(ctx, page):
    happy = 0
    while True:
        time.sleep(2)
        try:
            if not ctx.pages:
                return False
            ok = session_logged_in(ctx, page)
        except Exception:
            return False
        happy = happy + 1 if ok else 0
        if happy >= 2:
            return True


def valid_initial_snapshot(snap):
    if not isinstance(snap, dict) or needs_rotation(snap.get("status")) is None:
        return False
    jar = snap.get("jar")
    if not isinstance(jar, dict) or not isinstance(jar.get("header"), str) or not isinstance(jar.get("pairs"), list):
        return False
    try:
        account = uid(jar["header"])
    except ValueError:
        return False
    if not snap.get("token") or snap.get("account") != account:
        return False
    return all(cookie_value(jar, name) for name in ("SESSDATA", "bili_jct", "DedeUserID"))


def login_snapshot(api, attempts=4):
    for index in range(attempts):
        try:
            snap = api.snapshot()
        except Exception:
            snap = None
        if valid_initial_snapshot(snap):
            return snap
        if index + 1 < attempts:
            time.sleep(0.8)
    return None


def export_session(base, record, config, no_sync):
    if no_sync:
        return "disabled"
    if not record.get("verified") or record.get("pending") is not None:
        return "not-confirmed"
    if config is None:
        return "config-not-found"
    try:
        return sync_config(config, record["jar"]["header"], backup_dir=Path(base) / "backups")
    except (OSError, ValueError):
        return "failed"


def complete_status(base, record, config, no_sync):
    sync = export_session(base, record, config, no_sync)
    state = "ready" if record.get("verified") and record.get("pending") is None else "pending"
    ok = sync in {"updated", "unchanged"} or (no_sync and sync == "disabled")
    if not ok:
        state = "sync-failed"
    return (0 if ok else 5), {"state": state, "generation": record["generation"], "sync": sync}


def confirm_now(api, engine):
    pending = engine.read()["pending"]
    try:
        reply = api.confirm(pending["old_token"])
        after = api.snapshot()
    except Exception:
        return "status-unconfirmed", None
    answer = engine.after_confirm(after, reply)
    if answer == "ready":
        return "ready", engine.read()
    return answer, None


def maintain_api(api, base, engine, config, no_sync):
    try:
        snap = api.snapshot()
    except Exception:
        return 4, {"state": "status-unconfirmed"}
    existing = engine.read()
    if existing is None:
        try:
            record = engine.start(snap)
        except (StateError, ValueError):
            return 3, {"state": "login-required"}
        return complete_status(base, record, config, no_sync)

    decision = engine.evaluate(snap.get("status"))
    if decision == "pending":
        resumed = engine.resume(snap)
        if resumed == "needs-confirm":
            answer, record = confirm_now(api, engine)
            if record is not None:
                return complete_status(base, record, config, no_sync)
            return 2, {"state": answer}
        if resumed == "official-complete":
            try:
                outcome = engine.after_official_refresh(snap)
            except StateError:
                return 2, {"state": "identity-mismatch"}
            if outcome == "ready":
                return complete_status(base, engine.read(), config, no_sync)
            return (3 if outcome == "authorization-revoked" else 2), {"state": outcome}
        return (3 if resumed == "authorization-revoked" else 2), {"state": resumed}
    if decision in {"expired", "login-required"}:
        return 3, {"state": decision}
    if decision == "unknown":
        return 4, {"state": "status-unconfirmed"}
    if decision == "current":
        try:
            record = engine.observe_current(snap)
        except StateError:
            return 3, {"state": "login-required"}
        return complete_status(base, record, config, no_sync)

    # decision == rotate. Bilibili's current correspond page performs the full
    # official refresh + confirmation in the dedicated browser. Persist an
    # intent first, let the official page work, then reconcile only a matching
    # new token/core pair with an explicit no-refresh status.
    before = snap
    try:
        path = api.correspond_path(before.get("timestamp"))
    except Exception:
        path = ""
    if not path:
        return 2, {"state": "rotation-refused"}
    try:
        engine.before_official_refresh(before)
    except StateError:
        return 2, {"state": "rotation-refused"}
    try:
        completed = api.official_refresh(path, before["token"])
    except Exception:
        completed = False
    try:
        after = api.snapshot()
    except Exception:
        return 4, {"state": "status-unconfirmed"}
    try:
        outcome = engine.after_official_refresh(after)
    except StateError:
        return 2, {"state": "identity-mismatch"}
    if outcome == "ready":
        return complete_status(base, engine.read(), config, no_sync)
    if not completed:
        try:
            engine.cancel_unstarted_official(after)
        except StateError:
            pass
    return (3 if outcome == "authorization-revoked" else 2), {"state": outcome}


def maintain(pw, base, engine, config, no_sync):
    ctx = context(pw, base, False)
    try:
        return maintain_api(BrowserProtocol(ctx.pages[0]), base, engine, config, no_sync)
    finally:
        _close_context(ctx)


LOGIN_FALLBACK = object()


def _finish_login(base, vault, engine, config, page, *, relogin, no_sync):
    api = BrowserProtocol(page)
    snap = login_snapshot(api)
    if snap is None:
        return 3, {"state": "login-incomplete"}
    if relogin and engine.read() is not None:
        if vault.path.exists():
            backups = Path(base) / "backups"
            backups.mkdir(parents=True, exist_ok=True)
            shutil.copy2(vault.path, backups / ("credentials.vault.before-relogin-%s.bin" % int(time.time())))
        vault.remove(engine.profile)
    if engine.read() is None:
        try:
            engine.start(snap)
        except (StateError, ValueError):
            return 3, {"state": "login-incomplete"}
    return maintain_api(api, base, engine, config, no_sync)


def _login_visible(pw, base, vault, engine, config, *, relogin, no_sync):
    ctx = context(pw, base, True)
    try:
        page = ctx.pages[0]
        page.goto(HOME, wait_until="domcontentloaded", timeout=45000)
        if sys.stdout is not None:
            print("专用 B 站窗口已打开；请在此扫码登录，成功后会自动关闭窗口。", flush=True)
        if not wait_for_login(ctx, page):
            return 3, {"state": "login-cancelled"}
        return _finish_login(base, vault, engine, config, page, relogin=relogin, no_sync=no_sync)
    finally:
        _close_context(ctx)


def existing_session_valid(page):
    """Confirm an apparently logged-in dedicated profile with Bilibili's own status."""
    try:
        snap = BrowserProtocol(page).snapshot()
    except Exception:
        return False
    return needs_rotation(snap.get("status")) is not None and bool(snap.get("jar"))


def _login_headless_qr(pw, base, vault, engine, config, *, relogin, no_sync):
    ctx = context(pw, base, False)
    try:
        page = ctx.pages[0]
        page.goto(HOME, wait_until="domcontentloaded", timeout=45000)
        if quick_login_ready(ctx, page) and existing_session_valid(page):
            return _finish_login(base, vault, engine, config, page, relogin=relogin, no_sync=no_sync)
        page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=45000)
        probe = HeadlessQrLogin(ctx, page)
        initial_png = probe.wait_for_qr(timeout=15.0)
        if initial_png is None:
            if sys.stdout is not None:
                print("后台登录页未显示二维码，改用专用 Chrome 窗口。", flush=True)
            return LOGIN_FALLBACK
        try:
            window = QrLoginWindow(initial_png=initial_png)
        except QrUiUnavailable:
            if sys.stdout is not None:
                print("无法创建二维码小窗口，改用专用 Chrome 窗口。", flush=True)
            return LOGIN_FALLBACK
        action = window.run(poll=probe.poll, refresh=probe.refresh_qr)
        if action == "browser":
            return LOGIN_FALLBACK
        if action != "success":
            return 3, {"state": "login-cancelled"}
        return _finish_login(base, vault, engine, config, page, relogin=relogin, no_sync=no_sync)
    finally:
        _close_context(ctx)


def login_session(pw, base, vault, engine, config, *, relogin, no_sync, browser_window=False):
    if browser_window:
        return _login_visible(pw, base, vault, engine, config, relogin=relogin, no_sync=no_sync)
    result = _login_headless_qr(pw, base, vault, engine, config, relogin=relogin, no_sync=no_sync)
    if result is LOGIN_FALLBACK:
        return _login_visible(pw, base, vault, engine, config, relogin=relogin, no_sync=no_sync)
    return result


class BrowseQrLogin:
    """Background official QR login whose state the local browse page polls.

    start() returns immediately; a worker thread drives the dedicated headless
    profile and the official login page, then finalises the session exactly
    like the Tk QR panel. Only a state, a short message and the official QR
    PNG are exposed; cookie values never leave the worker.
    """

    def __init__(self, base, vault, engine, config, *, no_sync=False, timeout=300.0, lock_timeout=20.0):
        self.base = base
        self.vault = vault
        self.engine = engine
        self.config = config
        self.no_sync = bool(no_sync)
        self.timeout = float(timeout)
        self.lock_timeout = float(lock_timeout)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._state = "idle"
        self._message = ""
        self._png = None

    def start(self):
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return self._snapshot()
            self._stop.clear()
            self._state = "starting"
            self._message = "正在获取二维码…"
            self._png = None
            self._thread = threading.Thread(target=self._run, name="browse-qr-login", daemon=True)
            self._thread.start()
            return self._snapshot()

    def poll(self):
        with self._lock:
            return self._snapshot()

    def cancel(self):
        self._stop.set()
        with self._lock:
            if self._state in {"starting", "waiting", "scanned", "expired", "saving"}:
                self._state = "cancelled"
                self._message = "登录已取消"

    def _snapshot(self):
        return {"state": self._state, "message": self._message, "png": self._png}

    def _set(self, state, message="", png=None):
        with self._lock:
            self._state = state
            self._message = message
            if png:
                self._png = png

    def _run(self):
        try:
            from playwright.sync_api import sync_playwright, Error as BrowserError
        except ImportError:
            self._set("error", "缺少 Playwright 组件，无法在面板内登录")
            return
        try:
            with instance_lock(self.base, timeout=self.lock_timeout):
                with sync_playwright() as pw:
                    ctx = context(pw, self.base, False)
                    try:
                        self._drive(ctx)
                    finally:
                        _close_context(ctx)
        except LockTimeout:
            self._set("error", "正在处理其它会话任务，请稍后重试")
        except (BrowserError, BrowserUnavailable):
            self._set("error", "无法启动专用浏览器，请稍后重试")
        except CorruptStore:
            self._set("error", "本地会话存储异常，无法完成登录")
        except Exception:
            self._set("error", "登录过程出错，请重试")

    def _drive(self, ctx):
        page = ctx.pages[0]
        page.goto(HOME, wait_until="domcontentloaded", timeout=45000)
        if quick_login_ready(ctx, page) and existing_session_valid(page):
            self._set("saving", "已登录，正在保存会话…")
            code, status = _finish_login(self.base, self.vault, self.engine, self.config, page,
                                         relogin=True, no_sync=self.no_sync)
            self._finish(code, status)
            return
        page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=45000)
        probe = HeadlessQrLogin(ctx, page)
        png = probe.wait_for_qr(timeout=15.0)
        if png is None:
            self._set("error", "登录页没有显示二维码，请点击刷新重试")
            return
        self._set("waiting", "请使用手机哔哩哔哩 App 扫描二维码", png=png)
        deadline = time.monotonic() + self.timeout
        while not self._stop.is_set() and time.monotonic() < deadline:
            result = probe.poll() or {}
            state = result.get("state", "waiting")
            if state == "authenticated":
                self._set("saving", "登录成功，正在保存会话…")
                code, status = _finish_login(self.base, self.vault, self.engine, self.config, page,
                                             relogin=True, no_sync=self.no_sync)
                self._finish(code, status)
                return
            if state == "cancelled":
                self._set("cancelled", "登录已取消")
                return
            if state == "error":
                self._set("error", result.get("message") or "登录遇到问题，请重试")
                return
            if state == "expired":
                self._set("expired", "二维码已失效，正在刷新…")
                refreshed = probe.refresh_qr(timeout=12.0) or {}
                if self._stop.is_set():
                    break
                if refreshed.get("state") == "cancelled":
                    self._set("cancelled", "登录已取消")
                    return
                if refreshed.get("png"):
                    self._set("waiting", "请使用手机哔哩哔哩 App 扫描二维码", png=refreshed.get("png"))
                    continue
                self._set("error", refreshed.get("message") or "刷新二维码失败，请点击刷新重试")
                return
            if state == "scanned":
                self._set("scanned", result.get("message") or "已扫码，请在手机上确认登录", png=result.get("png"))
            else:
                self._set("waiting", result.get("message") or "请使用手机哔哩哔哩 App 扫描二维码", png=result.get("png"))
            self._stop.wait(0.35)
        if self._stop.is_set():
            self._set("cancelled", "登录已取消")
        else:
            self._set("expired", "二维码已过期，请点击刷新重试")

    def _finish(self, code, status):
        status = status if isinstance(status, dict) else {}
        if code == 0 and status.get("state") == "ready":
            self._set("success", "登录成功")
        else:
            self._set("error", "登录未完成，请重试")


def logout_session(base, vault, engine, config, *, no_sync=False):
    """Forget the local session: vault record, PotPlayer cookie, browser profile."""
    out = {"state": "logged-out", "vault": "unchanged", "config": "unchanged", "profile": "unchanged"}
    base = Path(base)
    try:
        record = engine.read()
    except CorruptStore:
        record = None
    if record is not None and vault.path.exists():
        try:
            backups = base / "backups"
            backups.mkdir(parents=True, exist_ok=True)
            shutil.copy2(vault.path, backups / ("credentials.vault.before-logout-%s.bin" % int(time.time())))
        except OSError:
            pass
    try:
        vault.remove(engine.profile)
        out["vault"] = "removed"
    except CorruptStore:
        out["state"] = "invalid-vault"
        return 5, out
    if config is not None and not no_sync:
        try:
            out["config"] = clear_cookie(config, backup_dir=base / "backups")
        except (OSError, ValueError):
            out["config"] = "failed"
    profile = (base / "chromium").resolve()
    if profile.parent == base.resolve() and profile.name == "chromium":
        try:
            shutil.rmtree(profile)
            out["profile"] = "cleared"
        except FileNotFoundError:
            out["profile"] = "unchanged"
        except OSError:
            out["profile"] = "failed"
    if out["config"] == "failed":
        out["state"] = "logged-out-partial"
    return 0, out


def status_mode(pw, base):
    ctx = context(pw, base, False)
    try:
        try:
            snap = BrowserProtocol(ctx.pages[0]).snapshot()
        except Exception:
            return 4, {"state": "status-unconfirmed"}
        status = snap["status"] or {}
        data = snap["status"].get("data") if isinstance(snap["status"], dict) else None
        return 0, {
            "state": "authenticated" if status.get("code") == 0 else "not-authenticated",
            "refresh": data.get("refresh") if isinstance(data, dict) else None,
            "token_present": bool(snap["token"]),
            "cookie_present": bool(snap["jar"]),
        }
    finally:
        _close_context(ctx)


def print_safe(status, code):
    line = json.dumps({"exit": code, **status}, ensure_ascii=False)
    if sys.stdout is not None:
        print(line, flush=True)


def prepare_danmaku(base, config):
    """Start the transient loopback subtitle helper only when configured."""
    if config is None:
        return {"danmaku": "config-not-found"}
    settings = read_danmaku_config(config)
    if settings is None:
        return {"danmaku": "not-configured"}
    if not settings["enable"]:
        return {"danmaku": "disabled"}
    preferred = local_server_port(settings["server"])
    if preferred is None:
        return {"danmaku": "external"}
    try:
        idle_timeout = float(os.environ.get("BILI_DANMAKU_IDLE_TIMEOUT", DEFAULT_IDLE_TIMEOUT))
        max_lifetime = float(os.environ.get("BILI_DANMAKU_MAX_LIFETIME", DEFAULT_MAX_LIFETIME))
        result = ensure_danmaku_server(
            base,
            preferred_port=preferred,
            idle_timeout=idle_timeout,
            max_lifetime=max_lifetime,
        )
    except (OSError, ValueError, DanmakuServerError):
        return {"danmaku": "unavailable"}
    if result["url"] != settings["server"]:
        try:
            sync_danmaku_config(config, result["url"], enable=True, backup_dir=Path(base) / "backups")
        except (OSError, ValueError):
            return {"danmaku": "unavailable"}
    return {"danmaku": "started" if result["started"] else "running"}


def record_run_log(base, status, code):
    try:
        base = Path(base)
        if not base.exists():
            return
        logs = base / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        path = logs / "on-demand.log"
        if path.exists() and path.stat().st_size > 1048576:
            try:
                os.replace(path, logs / "on-demand.old.log")
            except OSError:
                pass
        row = {
            "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "exit": code,
            "state": status.get("state"),
            "generation": status.get("generation"),
            "sync": status.get("sync"),
            "launched": status.get("launched"),
            "mode": status.get("mode"),
            "danmaku": status.get("danmaku"),
        }
        with open(path, "a", encoding="utf-8") as out:
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _fail_open(base, status, code, notify):
    record_run_log(base, status, code)
    if notify and code != 0:
        try:
            show_error_for(status)
        except Exception:
            pass
    print_safe(status, code)
    return code


def _open_with_browser(args, base, vault, engine, config):
    try:
        from playwright.sync_api import sync_playwright, Error as BrowserError
    except ImportError:
        return 5, {"state": "playwright-missing"}
    try:
        with sync_playwright() as pw:
            def maintain_once():
                return maintain(pw, base, engine, config, args.no_sync)

            def login_once():
                return login_session(pw, base, vault, engine, config, relogin=True, no_sync=args.no_sync)

            ask = (lambda _state: confirm_login()) if args.notify else None
            code, status = perform_open(
                args.target,
                maintain_once=maintain_once,
                login_once=login_once,
                launch=lambda argument: launch_potplayer(argument, replace_existing=True),
                ask_login=ask,
                prepare_danmaku=lambda: prepare_danmaku(base, config),
            )
            if code == 0 and isinstance(status, dict) and status.get("mode") == "bilibili":
                try:
                    from .progress import spawn_reporter
                    spawn_reporter(base, args.target)
                except Exception:
                    pass
            return code, status
    except (BrowserError, BrowserUnavailable):
        return 4, {"state": "browser-unavailable"}
    except (CorruptStore, ValueError):
        return 5, {"state": "invalid-vault"}


def open_url_mode(args, base, config):
    if not args.target:
        return _fail_open(base, {"state": "unsupported-url", "launched": False}, 2, args.notify)
    try:
        with instance_lock(base, timeout=args.lock_timeout):
            try:
                tighten(base)
                vault = make_vault(base)
                engine = Engine(vault, args.profile)
            except (OSError, RuntimeError, ValueError, CorruptStore):
                code, status = 5, {"state": "storage-unavailable", "launched": False}
            else:
                try:
                    code, status = _open_with_browser(args, base, vault, engine, config)
                except Exception:
                    code, status = 5, {"state": "internal-error", "launched": False}
    except LockTimeout:
        code, status = 5, {"state": "busy", "launched": False}
    return _fail_open(base, status, code, args.notify)


def _regular_locked(args, base, config):
    try:
        tighten(base)
        vault = make_vault(base)
        engine = Engine(vault, args.profile)
    except (OSError, RuntimeError, ValueError, CorruptStore):
        return 5, {"state": "storage-unavailable"}
    if args.mode == "export":
        try:
            record = engine.read()
        except CorruptStore:
            return 5, {"state": "invalid-vault"}
        if record is None:
            return 3, {"state": "login-required"}
        sync = export_session(base, record, config, args.no_sync)
        code = 0 if sync in {"updated", "unchanged", "disabled"} else 5
        return code, {"state": "ready" if record.get("verified") else "expired", "sync": sync}
    try:
        from playwright.sync_api import sync_playwright, Error as BrowserError
    except ImportError:
        return 5, {"state": "playwright-missing"}
    try:
        with sync_playwright() as pw:
            if args.mode == "login":
                return login_session(
                    pw, base, vault, engine, config,
                    relogin=args.relogin, no_sync=args.no_sync,
                    browser_window=args.browser_window,
                )
            if args.mode == "status":
                return status_mode(pw, base)
            return maintain(pw, base, engine, config, args.no_sync)
    except (BrowserError, BrowserUnavailable):
        return 4, {"state": "browser-unavailable"}
    except (CorruptStore, ValueError):
        return 5, {"state": "invalid-vault"}


def regular_mode(args, base, config):
    try:
        with instance_lock(base, timeout=args.lock_timeout):
            code, status = _regular_locked(args, base, config)
    except LockTimeout:
        code, status = 5, {"state": "busy"}
    print_safe(status, code)
    return code


def setup_mode(args, base, config):
    try:
        with instance_lock(base, timeout=args.lock_timeout):
            tighten(base)
            from . import handler
            if args.mode == "install-handler":
                python_exe = sys.executable
                if os.name == "nt":
                    candidate = Path(python_exe).with_name("pythonw.exe")
                    if candidate.is_file():
                        python_exe = str(candidate)
                entry = Path(__file__).resolve().parents[1] / "tools" / "potplayer_handler.py"
                code, status = 0, handler.install_handler(base, python_exe, entry)
            elif args.mode == "uninstall-handler":
                code, status = 0, handler.uninstall_handler(base)
            elif args.mode == "install-danmaku":
                if config is None:
                    code, status = 5, {"state": "config-not-found"}
                else:
                    url = danmaku_server_url(DANMAKU_DEFAULT_PORT if args.port is None else args.port)
                    sync = sync_danmaku_config(config, url, enable=True, backup_dir=Path(base) / "backups")
                    code, status = 0, {"state": "danmaku-installed", "server": url, "sync": sync}
            elif args.mode == "uninstall-danmaku":
                if config is None:
                    code, status = 5, {"state": "config-not-found"}
                else:
                    sync = restore_danmaku_config(config, backup_dir=Path(base) / "backups")
                    code, status = 0, {"state": "danmaku-uninstalled", "sync": sync}
            elif args.mode == "install-browser":
                if config is None:
                    code, status = 5, {"state": "config-not-found"}
                else:
                    code, status = 0, install_browser(base, config, port=args.browse_port)
            elif args.mode == "uninstall-browser":
                code, status = 0, uninstall_browser(base)
    except LockTimeout:
        code, status = 5, {"state": "busy"}
    except (OSError, ValueError, RuntimeError) as exc:
        code, status = 5, {"state": "handler-failed", "detail": str(exc)}
    print_safe(status, code)
    return code


def _browse_cookie(engine):
    try:
        record = engine.read()
    except CorruptStore:
        return ""
    if record is None or record.get("verified") is not True or record.get("pending") is not None:
        return ""
    jar = record.get("jar") if isinstance(record.get("jar"), dict) else {}
    header = jar.get("header")
    return header if isinstance(header, str) else ""


# A successful on-demand check is trusted for this many seconds: clicking a few
# videos in a row (or the auto-next page) then skips the headless-browser check
# that otherwise costs a few seconds on every click. Any login / logout / failed
# check clears it, and a change of the vault record (generation) invalidates it.
BROWSE_PLAY_RECHECK_SECONDS = 60.0


def _browse_play_flow(args, base, vault, engine, config):
    """Build the on-demand renewal callbacks used by the local browse page."""
    checked = {"at": 0.0, "generation": None}

    def forget_check():
        checked["at"] = 0.0
        checked["generation"] = None

    def recently_checked():
        """True when a check succeeded moments ago and the record has not changed since."""
        if checked["at"] <= 0.0:
            return False
        if time.monotonic() - checked["at"] > BROWSE_PLAY_RECHECK_SECONDS:
            return False
        try:
            record = engine.read()
        except CorruptStore:
            return False
        return (record is not None and record.get("verified") is True and record.get("pending") is None
                and record.get("generation") == checked["generation"])

    def start_danmaku():
        # Same as the potplayer:// entry: make sure the local danmaku /
        # subtitle helper is up before PotPlayer opens the video.
        try:
            extra = prepare_danmaku(base, config)
        except Exception:
            extra = {"danmaku": "unavailable"}
        return extra if isinstance(extra, dict) else {"danmaku": "started"}

    def note_playing(url):
        # Transient: reads PotPlayer's position and sends the web heartbeat until it ends.
        try:
            from .progress import spawn_reporter
            spawn_reporter(base, url)
        except Exception:
            pass

    def play(_url):
        if recently_checked():
            # Session confirmed a moment ago and unchanged since: skip the
            # headless-browser round trip, just report the cached outcome.
            merged = {"state": "ready", "sync": "unchanged", "generation": checked["generation"], "cached": True}
            merged.update(start_danmaku())
            note_playing(_url)
            return 0, merged
        try:
            from playwright.sync_api import sync_playwright, Error as BrowserError
        except ImportError:
            return 5, {"state": "playwright-missing"}
        try:
            with instance_lock(base, timeout=args.lock_timeout):
                with sync_playwright() as pw:
                    code, status = maintain(pw, base, engine, config, args.no_sync)
        except LockTimeout:
            return 5, {"state": "busy"}
        except (BrowserError, BrowserUnavailable):
            return 4, {"state": "browser-unavailable"}
        except (CorruptStore, ValueError):
            return 5, {"state": "invalid-vault"}
        if code == 0 and isinstance(status, dict) and status.get("sync") in {"updated", "unchanged"}:
            checked["at"] = time.monotonic()
            checked["generation"] = status.get("generation")
            merged = dict(status)
            merged.update(start_danmaku())
            note_playing(_url)
            return code, merged
        forget_check()
        return code, status

    def login():
        forget_check()
        try:
            from playwright.sync_api import sync_playwright, Error as BrowserError
        except ImportError:
            return 5, {"state": "playwright-missing"}
        try:
            with instance_lock(base, timeout=args.lock_timeout):
                with sync_playwright() as pw:
                    return login_session(pw, base, vault, engine, config, relogin=True, no_sync=args.no_sync)
        except LockTimeout:
            return 5, {"state": "busy"}
        except (BrowserError, BrowserUnavailable):
            return 4, {"state": "browser-unavailable"}
        except (CorruptStore, ValueError):
            return 5, {"state": "invalid-vault"}

    def logout():
        forget_check()
        try:
            with instance_lock(base, timeout=args.lock_timeout):
                return logout_session(base, vault, engine, config, no_sync=args.no_sync)
        except LockTimeout:
            return 5, {"state": "busy"}
        except (OSError, ValueError):
            return 5, {"state": "logout-failed"}

    qr = BrowseQrLogin(base, vault, engine, config, no_sync=args.no_sync, lock_timeout=args.lock_timeout)
    return play, login, logout, qr


# ----- browse page settings (video autoplay / danmaku style) -----------------
BROWSE_PREFS_NAME = "browse-prefs.json"
ON_ENDED_CHOICES = ("pause", "next")
DENSITY_RANGE = (0.2, 1.0)
DANMAKU_STYLE_KEYS = ("enable", "font", "fontSize", "opacity", "displayArea", "stayTime")
DANMAKU_FALLBACK = {"enable": False, "font": "微软雅黑", "fontSize": 30.0, "opacity": 0.8, "displayArea": 0.8, "stayTime": 15.0}


def browse_prefs_path(base):
    return Path(base) / "state" / BROWSE_PREFS_NAME


def read_browse_prefs(base):
    """Relay-side page preferences: what to do at the end of a video, danmaku density."""
    try:
        data = json.loads(browse_prefs_path(base).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    on_ended = data.get("onEnded")
    if on_ended not in ON_ENDED_CHOICES:
        on_ended = "pause"
    density = data.get("density")
    if isinstance(density, bool) or not isinstance(density, (int, float)) or not (DENSITY_RANGE[0] <= float(density) <= DENSITY_RANGE[1]):
        density = 1.0
    report = data.get("reportProgress")
    if not isinstance(report, bool):
        report = True
    related = data.get("autoRelated")
    if not isinstance(related, bool):
        related = False                     # off unless the user switches it on
    return {"onEnded": on_ended, "density": round(float(density), 3), "reportProgress": report,
            "autoRelated": related}


def write_browse_prefs(base, prefs):
    path = browse_prefs_path(base)
    path.parent.mkdir(parents=True, exist_ok=True)
    staged = path.with_name(path.name + ".tmp")
    staged.write_text(json.dumps(prefs), encoding="utf-8")
    os.replace(staged, path)


def browse_settings(base, config):
    """Settings shown on the local page: video playback + danmaku style."""
    prefs = read_browse_prefs(base)
    danmaku = read_danmaku_settings(config) if config is not None else None
    danmaku = danmaku or DANMAKU_FALLBACK
    return {
        "video": {"onEnded": prefs["onEnded"], "reportProgress": prefs["reportProgress"],
                  "autoRelated": prefs["autoRelated"]},
        "danmaku": {
            "enable": bool(danmaku["enable"]),
            "font": danmaku["font"],
            "fontSize": float(danmaku["fontSize"]),
            "opacity": float(danmaku["opacity"]),
            "displayArea": float(danmaku["displayArea"]),
            "stayTime": float(danmaku["stayTime"]),
            "density": prefs["density"],
        },
    }


def update_browse_settings(base, config, payload):
    """Apply a partial settings update from the page and return the new settings.

    Video preferences live in state/browse-prefs.json; the danmaku style is
    written into the danmaku block of Bilibili_Config.json (the parser picks
    it up on the next play without a restart).
    """
    if not isinstance(payload, dict):
        raise ValueError("Invalid settings")
    video = payload.get("video")
    danmaku = payload.get("danmaku")
    if video is not None and not isinstance(video, dict):
        raise ValueError("Invalid video settings")
    if danmaku is not None and not isinstance(danmaku, dict):
        raise ValueError("Invalid danmaku settings")
    prefs = read_browse_prefs(base)
    changed_prefs = False
    if video is not None and "onEnded" in video:
        value = video.get("onEnded")
        if value not in ON_ENDED_CHOICES:
            raise ValueError("Invalid onEnded")
        if prefs["onEnded"] != value:
            prefs["onEnded"] = value
            changed_prefs = True
    if video is not None and "reportProgress" in video:
        value = video.get("reportProgress")
        if not isinstance(value, bool):
            raise ValueError("Invalid reportProgress")
        if prefs["reportProgress"] != value:
            prefs["reportProgress"] = value
            changed_prefs = True
    if video is not None and "autoRelated" in video:
        value = video.get("autoRelated")
        if not isinstance(value, bool):
            raise ValueError("Invalid autoRelated")
        if prefs["autoRelated"] != value:
            prefs["autoRelated"] = value
            changed_prefs = True
    style_updates = {}
    if danmaku is not None:
        for key, value in danmaku.items():
            if key == "density":
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not (DENSITY_RANGE[0] <= float(value) <= DENSITY_RANGE[1]):
                    raise ValueError("Invalid density")
                value = round(float(value), 3)
                if abs(prefs["density"] - value) > 1e-9:
                    prefs["density"] = value
                    changed_prefs = True
            elif key in DANMAKU_STYLE_KEYS:
                style_updates[key] = value
            else:
                raise ValueError("Unknown danmaku setting")
    if style_updates:
        if config is None:
            raise ValueError("Bilibili config not found")
        apply_danmaku_settings(config, style_updates, backup_dir=Path(base) / "backups")
    if changed_prefs:
        write_browse_prefs(base, prefs)
    return browse_settings(base, config)


def browse_serve_mode(args, base, config):
    try:
        tighten(base)
        vault = make_vault(base)
        engine = Engine(vault, args.profile)
    except (OSError, RuntimeError, ValueError, CorruptStore):
        print_safe({"state": "storage-unavailable"}, 5)
        return 5
    play, login, logout, qr = _browse_play_flow(args, base, vault, engine, config)
    keeper = make_geometry_keeper(Path(base) / "state") if args.watch_process else None
    service = BrowseService(
        cookie=lambda: _browse_cookie(engine), play=play, login=login, logout=logout, login_qr=qr,
        icon_dir=Path(base) / "cache" / "icons", state_dir=Path(base) / "state",
        window=keeper,
        settings_get=lambda: browse_settings(base, config),
        settings_set=lambda payload: update_browse_settings(base, config, payload),
    )
    idle = BROWSE_DEFAULT_IDLE_TIMEOUT if args.idle_timeout is None else args.idle_timeout
    lifetime = BROWSE_DEFAULT_MAX_LIFETIME if args.max_lifetime is None else args.max_lifetime
    port = BROWSE_DEFAULT_PORT if args.port is None else args.port
    try:
        server = make_browse_server(port, service=service, idle_timeout=idle, max_lifetime=lifetime,
                                    watch_process=args.watch_process, keeper=keeper)
    except (OSError, RuntimeError, ValueError):
        print_safe({"state": "storage-unavailable"}, 5)
        return 5
    print_safe({"state": "browse-serving", "url": browse_server_url(server.server_address[1])}, 0)
    serve_browse_until_idle(server)
    return 0


def danmaku_serve_mode(args, base):
    try:
        tighten(base)
        server = make_danmaku_server(
            DANMAKU_DEFAULT_PORT if args.port is None else args.port,
            base=base,
            idle_timeout=DEFAULT_IDLE_TIMEOUT if args.idle_timeout is None else args.idle_timeout,
            max_lifetime=DEFAULT_MAX_LIFETIME if args.max_lifetime is None else args.max_lifetime,
        )
    except (OSError, RuntimeError, ValueError):
        print_safe({"state": "storage-unavailable"}, 5)
        return 5
    port = server.server_address[1]
    print_safe({"state": "danmaku-serving", "url": danmaku_server_url(port)}, 0)
    serve_danmaku_until_idle(server)
    return 0


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "mode",
        choices=[
            "login",
            "status",
            "maintain",
            "export",
            "open-url",
            "install-handler",
            "uninstall-handler",
            "install-danmaku",
            "uninstall-danmaku",
            "install-browser",
            "uninstall-browser",
            "danmaku-serve",
            "browse-serve",
        ],
    )
    parser.add_argument("target", nargs="?", help="potplayer://... or http(s) URL for open-url")
    parser.add_argument("--base", type=Path, default=default_base())
    parser.add_argument("--profile", default="main")
    parser.add_argument("--config", type=Path, default=None, help="PotPlayer Bilibili_Config.json (auto-detected if omitted)")
    parser.add_argument("--no-sync", action="store_true")
    parser.add_argument("--relogin", action="store_true")
    parser.add_argument("--browser-window", action="store_true", help="login: use a visible dedicated Chrome window instead of the small QR panel")
    parser.add_argument("--notify", action="store_true", help="show native dialogs for protocol failures/login")
    parser.add_argument("--lock-timeout", type=float, default=45.0)
    parser.add_argument("--port", type=int, default=None, help="loopback port (default: 47291 danmaku, 47292 browse)")
    parser.add_argument("--browse-port", type=int, default=47292, help="loopback port of the local browse page")
    parser.add_argument("--watch-process", default=None, help="browse-serve: exit when this process image is gone (e.g. PotPlayerMini64.exe)")
    parser.add_argument("--idle-timeout", type=float, default=None)
    parser.add_argument("--max-lifetime", type=float, default=None)
    return parser


def main(argv=None):
    parser = build_parser()
    parse = getattr(parser, "parse_intermixed_args", parser.parse_args)
    args = parse(argv)
    try:
        base = args.base.expanduser().resolve()
    except OSError:
        print_safe({"state": "invalid-base"}, 2)
        return 2
    if base == base.anchor or base.is_file():
        print_safe({"state": "invalid-base"}, 2)
        return 2
    config = args.config.expanduser().resolve() if args.config else default_config()
    if args.mode == "open-url":
        return open_url_mode(args, base, config)
    if args.mode in {"install-handler", "uninstall-handler", "install-danmaku", "uninstall-danmaku", "install-browser", "uninstall-browser"}:
        return setup_mode(args, base, config)
    if args.mode == "danmaku-serve":
        return danmaku_serve_mode(args, base)
    if args.mode == "browse-serve":
        return browse_serve_mode(args, base, config)
    return regular_mode(args, base, config)


if __name__ == "__main__":
    raise SystemExit(main())
