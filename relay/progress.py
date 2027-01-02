"""Report PotPlayer playback progress to Bilibili (the web player's own heartbeat).

While a Bilibili video plays in PotPlayer, a small transient reporter reads the
real playback position from the player (the community-documented WM_USER
message 0x5004, milliseconds - the same one PotPlayer control scripts use) and
sends the heartbeat the official web page sends:
POST /x/click-interface/web/heartbeat with the relay's account cookie.

That is what moves "continue watching" on the account: the next play (here or
on any other device) resumes where PotPlayer stopped, and a video watched to
the end is marked finished (played_time = -1) so it starts over next time.

The reporter is not a service: it is started on demand by a play request (the
list page or the potplayer:// entry), polls once a second, exits when the
PotPlayer window is gone or another play takes over, and never runs otherwise.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid
from urllib.parse import quote, urlencode
from urllib.request import ProxyHandler, Request, build_opener

HEARTBEAT_URL = "https://api.bilibili.com/x/click-interface/web/heartbeat"
API = "https://api.bilibili.com"
VIDEO_PAGE = "https://www.bilibili.com/video/"
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
_OPENER = build_opener(ProxyHandler({}))

# play_type values of the web heartbeat
PLAY_PLAYING, PLAY_START, PLAY_PAUSE, PLAY_RESUME, PLAY_END = 0, 1, 2, 3, 4
EVENT_NAMES = {PLAY_PLAYING: "beat", PLAY_START: "start", PLAY_PAUSE: "pause",
               PLAY_RESUME: "resume", PLAY_END: "end"}

HEARTBEAT_INTERVAL = 15.0     # seconds between heartbeats while playing (the web player uses 15 s)
END_SLACK_SECONDS = 1.0       # within this distance of the duration counts as watched to the end
DURATION_TOLERANCE = 5.0      # player total vs API duration: same item when this close
SEEK_JUMP_SECONDS = 4         # a jump this large is reported at once instead of at the next beat
PAUSE_AFTER_SECONDS = 2       # position unchanged this long = paused
SESSION_NAME = "progress-session.json"
LOG_NAME = "progress.log"

_BVID = re.compile(r"(BV[0-9A-Za-z]{10})")
_PAGE = re.compile(r"[?&]p=(\d+)")


# ----- small pure helpers ---------------------------------------------------

def parse_video_ref(url):
    """(bvid, page) of a Bilibili video URL (potplayer:// wrappers and ?p=N included)."""
    text = url if isinstance(url, str) else ""
    match = _BVID.search(text)
    if not match:
        return None, 1
    page = 1
    found = _PAGE.search(text)
    if found:
        try:
            page = max(1, int(found.group(1)))
        except ValueError:
            page = 1
    return match.group(1), page


def cookie_value(cookie, name):
    """Value of one cookie from an 'a=1; b=2' header ('' when absent)."""
    for part in str(cookie or "").split(";"):
        key, sep, value = part.strip().partition("=")
        if sep and key == name:
            return value.strip()
    return ""


def heartbeat_form(*, aid, bvid, cid, mid, csrf, played_time, play_type=PLAY_PLAYING, duration=None,
                   session="", started_at=None, realtime=None, now=None, referer=""):
    """Form body of one web heartbeat (POST x-www-form-urlencoded).

    ``played_time`` is the position in seconds; -1 means watched to the end.
    """
    now = time.time() if now is None else float(now)
    played = int(played_time)
    real = max(0, int(realtime if realtime is not None else 0))
    form = {
        "aid": "" if aid is None else str(aid),
        "bvid": bvid or "",
        "cid": "" if cid is None else str(cid),
        "mid": "" if mid is None else str(mid),
        "csrf": csrf or "",
        "played_time": str(played),
        "realtime": str(real),
        "real_played_time": str(real),
        "start_ts": str(int(started_at if started_at is not None else now)),
        "type": "3",
        "dt": "2",
        "play_type": str(int(play_type)),
        "last_play_progress_time": str(played),
        "max_play_progress_time": str(played),
        "session": session or "",
        "spmid": "333.788.0.0",
        "from_spmid": "333.999.0.0",
        "web_location": "1315873",
        "outer": "0",
    }
    if duration:
        form["video_duration"] = str(int(duration))
    if referer:
        form["refer_url"] = referer
    return form


# ----- the state machine ----------------------------------------------------

class ProgressReporter:
    """Turns a stream of PotPlayer positions into web-heartbeat forms.

    Pure logic: the caller feeds ``observe`` real position samples and sends
    whatever forms it returns; ``finish`` gives the closing heartbeat.
    """

    def __init__(self, *, aid, bvid, cid, duration, mid, csrf, page=1, referer="",
                 session="", interval=HEARTBEAT_INTERVAL, now=time.time):
        self.aid = aid
        self.bvid = bvid
        self.cid = cid
        self.duration = int(duration) if duration else None
        self.mid = mid
        self.csrf = csrf
        self.page = page
        self.referer = referer or (VIDEO_PAGE + (bvid or ""))
        self.session = session or uuid.uuid4().hex
        self.interval = float(interval)
        self.now = now
        self.started = False
        self.finished = False
        self.paused = False
        self.start_ts = None
        self._last_pos = None
        self._sent_pos = None
        self._sent_at = None
        self._still = 0

    def _form(self, played_time, play_type):
        now = float(self.now())
        real = 0 if self.start_ts is None else max(0, int(now - self.start_ts))
        return heartbeat_form(aid=self.aid, bvid=self.bvid, cid=self.cid, mid=self.mid, csrf=self.csrf,
                              played_time=played_time, play_type=play_type, duration=self.duration,
                              session=self.session, started_at=self.start_ts or now, realtime=real,
                              now=now, referer=self.referer)

    def matches(self, total_ms):
        """False when the player's total duration shows this is some other item."""
        if not total_ms or not self.duration:
            return True
        try:
            total_s = float(total_ms) / 1000.0
        except (TypeError, ValueError):
            return True
        if total_s <= 0:
            return True
        return abs(total_s - self.duration) <= DURATION_TOLERANCE

    def observe(self, pos_ms, total_ms=None):
        """Take one position sample; return the forms that should be sent now."""
        out = []
        if self.finished or pos_ms is None:
            return out
        try:
            pos_ms = int(pos_ms)
        except (TypeError, ValueError):
            return out
        if pos_ms < 0:
            return out
        pos = pos_ms // 1000
        now = float(self.now())

        if not self.started:
            if pos <= 0:
                return out                      # nothing playing yet (or still loading)
            self.started = True
            self.start_ts = now
            self._last_pos = pos
            self._sent_pos = pos
            self._sent_at = now
            out.append(self._form(pos, PLAY_START))
            return out

        if pos == self._last_pos:
            self._still += 1
            if self._still >= PAUSE_AFTER_SECONDS and not self.paused:
                self.paused = True
                self._sent_pos = pos
                self._sent_at = now
                out.append(self._form(pos, PLAY_PAUSE))
            return out

        self._still = 0
        self._last_pos = pos
        if self.paused:                         # playback resumed (or seeked while paused)
            self.paused = False
            self._sent_pos = pos
            self._sent_at = now
            out.append(self._form(pos, PLAY_RESUME))
            return out
        if self.duration and pos >= self.duration - END_SLACK_SECONDS:
            self.finished = True
            self._sent_pos = pos
            self._sent_at = now
            out.append(self._form(-1, PLAY_END))   # -1 = watched to the end (official convention)
            return out
        elapsed = max(0.0, now - self._sent_at)
        # A seek: the position moved further ahead (or behind) than wall-clock time
        # explains. Drift is ~0 at 1x, ~elapsed at 2x, and only a jump clears the
        # threshold (at least SEEK_JUMP_SECONDS, and more than 1.25 x elapsed).
        drift = (pos - self._sent_pos) - elapsed
        if abs(drift) >= max(SEEK_JUMP_SECONDS, elapsed * 1.25) or elapsed >= self.interval:
            self._sent_pos = pos
            self._sent_at = now
            out.append(self._form(pos, PLAY_PLAYING))
        return out

    def finish(self):
        """Closing form when playback ends early (player closed, another play took over)."""
        out = []
        if self.started and not self.finished and self._last_pos:
            out.append(self._form(self._last_pos, PLAY_END))
        self.finished = True
        return out


# ----- talking to the network and the vault ----------------------------------

def post_heartbeat(form, cookie, *, opener=None, timeout=10.0):
    """Send one heartbeat; returns Bilibili's code (0 = accepted)."""
    data = urlencode(form).encode("utf-8")
    headers = {
        "User-Agent": _UA,
        "Referer": form.get("refer_url") or "https://www.bilibili.com/",
        "Origin": "https://www.bilibili.com",
        "Content-Type": "application/x-www-form-urlencoded",
        "Cookie": cookie,
    }
    request = Request(HEARTBEAT_URL, data=data, headers=headers)
    open_it = opener or _OPENER
    with open_it.open(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8", "replace"))
    return payload.get("code") if isinstance(payload, dict) else None


def resolve_video(bvid, page, *, cookie, fetch=None):
    """aid / cid / duration of one part, from the public view API."""
    from .browse_server import _fetch_json
    fetch = fetch or _fetch_json
    try:
        payload = fetch(API + "/x/web-interface/view?bvid=" + quote(bvid), cookie)
    except Exception:
        return None
    if not isinstance(payload, dict) or payload.get("code") != 0:
        return None
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    pages = data.get("pages") if isinstance(data.get("pages"), list) else []
    chosen = None
    for row in pages:
        if isinstance(row, dict) and row.get("page") == page:
            chosen = row
            break
    if chosen is None:
        return None
    try:
        aid = int(data.get("aid"))
        cid = int(chosen.get("cid"))
        duration = int(chosen.get("duration") or 0)
    except (TypeError, ValueError):
        return None
    if not aid or not cid:
        return None
    return {"aid": aid, "cid": cid, "duration": duration or None}


def vault_cookie(base):
    """The account cookie header from the relay's own (DPAPI) vault."""
    try:
        from .cli import _browse_cookie, make_vault
        from .state import Engine
        return _browse_cookie(Engine(make_vault(base), "main")) or ""
    except Exception:
        return ""


# ----- the loop ---------------------------------------------------------------

def run_session(reporter, *, read_position, post, token_ok=None, log=None,
                sleep=time.sleep, monotonic=time.monotonic, poll=1.0,
                window_wait=120.0, lost_after=3):
    """Feed the reporter from ``read_position`` until the playback ends.

    ``read_position()`` returns ``(position_ms, total_ms)`` of the PotPlayer
    window, or ``None`` when no player window is there. ``post(form)`` sends
    one heartbeat. Returns a small summary dict.
    """
    began = monotonic()
    sent = 0
    misses = 0

    def deliver(forms):
        nonlocal sent
        for form in forms:
            sent += 1
            try:
                code = post(form)
            except Exception as exc:        # a network hiccup must never end the session
                code = "error:" + type(exc).__name__
            if log is not None:
                try:
                    log(EVENT_NAMES.get(int(form.get("play_type", 0)), "beat"),
                        played_time=form.get("played_time"), play_type=form.get("play_type"), code=code)
                except Exception:
                    pass

    while True:
        if token_ok is not None and not token_ok():
            deliver(reporter.finish())                       # a newer play took over
            return {"reason": "takeover", "sent": sent}
        sample = read_position()
        if sample is None:
            if reporter.started:
                misses += 1
                if misses >= lost_after:                     # the player window is gone
                    deliver(reporter.finish())
                    return {"reason": "player-closed", "sent": sent}
            elif monotonic() - began >= window_wait:
                return {"reason": "no-player", "sent": sent}
            sleep(poll)
            continue
        misses = 0
        cur, total = sample
        if not reporter.matches(total):
            if reporter.started:                              # some other item is playing now
                deliver(reporter.finish())
                return {"reason": "other-video", "sent": sent}
            if monotonic() - began >= window_wait:
                return {"reason": "never-started", "sent": sent}
            sleep(poll)
            continue
        forms = reporter.observe(cur, total)
        if forms:
            deliver(forms)
        if reporter.finished:
            return {"reason": "ended", "sent": sent}
        if not reporter.started and monotonic() - began >= window_wait:
            return {"reason": "never-started", "sent": sent}
        sleep(poll)


# ----- the PotPlayer window (Windows only) ------------------------------------

Q_CURRENT_TIME = 0x5004
Q_TOTAL_TIME = 0x5002
_WM_USER = 0x0400
_SMTO_ABORTIFHUNG = 0x0002

_user32_cache = None


def _user32():
    global _user32_cache
    if _user32_cache is not None:
        return _user32_cache
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.EnumWindows.argtypes = [ctypes.c_void_p, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                                           wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
    user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t
    _user32_cache = (user32, ctypes, wintypes)
    return _user32_cache


def find_player_window():
    """Handle of PotPlayer's main window, or None.

    The main window's class starts with "PotPlayer" and its title is
    "PotPlayer" (idle) or "<item> - PotPlayer" (playing). The F8 list window
    is titled 直播/VOD 列表 and is skipped, and so are other tool windows.
    """
    if os.name != "nt":
        return None
    user32, ctypes, wintypes = _user32()
    found = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd, _lparam):
        cls = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(hwnd, cls, 64)
        if cls.value.startswith("PotPlayer") and user32.IsWindowVisible(hwnd):
            title = ctypes.create_unicode_buffer(300)
            user32.GetWindowTextW(hwnd, title, 300)
            if title.value == "PotPlayer" or title.value.endswith(" - PotPlayer"):
                found.append(int(hwnd))
        return True

    user32.EnumWindows(proto(callback), 0)
    return found[0] if found else None


def query_player(hwnd, code, timeout_ms=500):
    """Ask PotPlayer one WM_USER question (0x5004 current time, 0x5002 total, ms)."""
    if os.name != "nt" or not hwnd:
        return None
    user32, ctypes, _wintypes = _user32()
    result = ctypes.c_size_t(0)
    ok = user32.SendMessageTimeoutW(hwnd, _WM_USER, code, 0, _SMTO_ABORTIFHUNG, int(timeout_ms), ctypes.byref(result))
    if not ok:
        return None
    return int(result.value)


def read_player_position():
    """(position_ms, total_ms) of the playing PotPlayer item, or None when no window."""
    hwnd = find_player_window()
    if not hwnd:
        return None
    current = query_player(hwnd, Q_CURRENT_TIME)
    if current is None:
        return None
    total = query_player(hwnd, Q_TOTAL_TIME) or 0
    return max(0, current), max(0, total)


# ----- state files, logs, spawning -------------------------------------------

def session_path(base):
    return Path(base) / "state" / SESSION_NAME


def read_session_token(base):
    try:
        data = json.loads(session_path(base).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return str(data.get("token") or "") if isinstance(data, dict) else ""


def log_event(base, event, **fields):
    try:
        logs = Path(base) / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        path = logs / LOG_NAME
        if path.exists() and path.stat().st_size > 1048576:
            try:
                os.replace(path, path.with_name("progress.old.log"))
            except OSError:
                pass
        row = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "event": event}
        row.update(fields)
        with open(path, "a", encoding="utf-8") as out:
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


def windowless_python(executable=None):
    exe = executable or sys.executable
    if os.name == "nt":
        candidate = Path(exe).with_name("pythonw.exe")
        if candidate.is_file():
            return str(candidate)
    return str(exe)


def report_enabled(base):
    """The page setting 同步观看进度到 B 站账号 (on unless switched off)."""
    try:
        from .cli import read_browse_prefs
        return bool(read_browse_prefs(base).get("reportProgress", True))
    except Exception:
        return True


def spawn_reporter(base, url, *, spawn=None, now=None):
    """Start the transient progress reporter for a playback about to begin.

    Returns True when a reporter was started. Never raises: progress reporting
    must not get in the way of playing.
    """
    if os.name != "nt":
        return False
    bvid, page = parse_video_ref(url)
    if not bvid:
        return False
    try:
        if not report_enabled(base):
            return False
        base = Path(base)
        state = base / "state"
        state.mkdir(parents=True, exist_ok=True)
        token = uuid.uuid4().hex
        staged = state / (SESSION_NAME + ".tmp")
        staged.write_text(json.dumps({"token": token, "bvid": bvid, "page": page,
                                      "at": int(now if now is not None else time.time())}), encoding="utf-8")
        os.replace(staged, state / SESSION_NAME)
        entry = Path(__file__).resolve().parents[1] / "tools" / "progress_reporter.py"
        command = [windowless_python(), str(entry), "--base", str(base), "--bvid", bvid,
                   "--page", str(page), "--token", token]
        kwargs = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "close_fds": True}
        kwargs["creationflags"] = 0x00000008 | 0x00000200      # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        (spawn or subprocess.Popen)(command, **kwargs)
    except Exception:
        return False
    return True


# ----- process entry ----------------------------------------------------------

def _parse_args(argv):
    import argparse
    parser = argparse.ArgumentParser(prog="bili-progress-reporter", add_help=True)
    parser.add_argument("--base", default="")
    parser.add_argument("--bvid", required=True)
    parser.add_argument("--page", type=int, default=1)
    parser.add_argument("--token", default="")
    parser.add_argument("--interval", type=float, default=HEARTBEAT_INTERVAL)
    parser.add_argument("--poll", type=float, default=1.0)
    parser.add_argument("--window-wait", type=float, default=120.0)
    return parser.parse_args(argv)


def main(argv=None):
    """Run one reporting session (started by spawn_reporter as pythonw)."""
    args = _parse_args(argv)
    base = Path(args.base) if args.base else Path(os.environ.get("LOCALAPPDATA", ".")) / "BiliSessionRelay"
    token = args.token or read_session_token(base)

    def log(event, **fields):
        log_event(base, event, bvid=args.bvid, page=args.page, **fields)

    if not re.fullmatch(r"BV[0-9A-Za-z]{10}", args.bvid or ""):
        return 0
    cookie = vault_cookie(base)
    csrf = cookie_value(cookie, "bili_jct")
    mid = cookie_value(cookie, "DedeUserID")
    if not cookie or not csrf or not mid:
        log("skip", reason="no-session")
        return 0
    meta = resolve_video(args.bvid, args.page, cookie=cookie)
    if not meta:
        log("skip", reason="no-video-info")
        return 0
    reporter = ProgressReporter(aid=meta["aid"], bvid=args.bvid, cid=meta["cid"], duration=meta["duration"],
                                mid=mid, csrf=csrf, page=args.page, interval=args.interval)
    log("begin", aid=meta["aid"], cid=meta["cid"], duration=meta["duration"])
    summary = run_session(
        reporter,
        read_position=read_player_position,
        post=lambda form: post_heartbeat(form, cookie),
        token_ok=(lambda: read_session_token(base) == token) if token else None,
        log=log,
        poll=args.poll,
        window_wait=args.window_wait,
    )
    log("done", reason=summary.get("reason"), sent=summary.get("sent"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
