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
    default_config,
    launch_potplayer,
    local_server_port,
    read_danmaku_config,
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
            return perform_open(
                args.target,
                maintain_once=maintain_once,
                login_once=login_once,
                launch=lambda argument: launch_potplayer(argument, replace_existing=True),
                ask_login=ask,
                prepare_danmaku=lambda: prepare_danmaku(base, config),
            )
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


def _browse_play_flow(args, base, vault, engine, config):
    """Build the on-demand renewal callbacks used by the local browse page."""

    def play(_url):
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
            # Same as the potplayer:// entry: make sure the local danmaku /
            # subtitle helper is up before PotPlayer opens the video.
            try:
                extra = prepare_danmaku(base, config)
            except Exception:
                extra = {"danmaku": "unavailable"}
            merged = dict(status)
            merged.update(extra if isinstance(extra, dict) else {"danmaku": "started"})
            return code, merged
        return code, status

    def login():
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

    return play, login


def browse_serve_mode(args, base, config):
    try:
        tighten(base)
        vault = make_vault(base)
        engine = Engine(vault, args.profile)
    except (OSError, RuntimeError, ValueError, CorruptStore):
        print_safe({"state": "storage-unavailable"}, 5)
        return 5
    play, login = _browse_play_flow(args, base, vault, engine, config)
    service = BrowseService(
        cookie=lambda: _browse_cookie(engine), play=play, login=login,
        icon_dir=Path(base) / "cache" / "icons", state_dir=Path(base) / "state",
    )
    idle = BROWSE_DEFAULT_IDLE_TIMEOUT if args.idle_timeout is None else args.idle_timeout
    lifetime = BROWSE_DEFAULT_MAX_LIFETIME if args.max_lifetime is None else args.max_lifetime
    port = BROWSE_DEFAULT_PORT if args.port is None else args.port
    keeper = make_geometry_keeper(Path(base) / "state") if args.watch_process else None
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
