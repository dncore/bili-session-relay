"""Remember the PotPlayer list window geometry and restore it on start.

PotPlayer itself writes the list-window rectangle to its settings when it
exits cleanly. This keeper is a safety net for unclean exits (forced close,
crash): while the local page service runs it watches the window belonging to
PotPlayer's "直播/VOD 列表" panel and stores the last stable rectangle in the
relay state directory; the next time the service starts it puts the window
back where it was.

Windows only. Every hook can be replaced for tests.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import time

WINDOW_TITLE = "直播/VOD 列表"
STATE_NAME = "browse-window.json"
POLL_SECONDS = 0.5
SETTLE_SECONDS = 1.5


def _user32():
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.EnumWindows.argtypes = [ctypes.c_void_p, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    return user32


def find_list_windows():
    """Top-level window handles titled like PotPlayer's list panel."""
    if os.name != "nt":
        return []
    import ctypes
    from ctypes import wintypes

    user32 = _user32()
    found = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd, _lparam):
        buf = ctypes.create_unicode_buffer(128)
        user32.GetWindowTextW(hwnd, buf, 128)
        if buf.value == WINDOW_TITLE:
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            found.append(int(hwnd))
        return True

    user32.EnumWindows(proto(callback), 0)
    return found


def get_window_rect(hwnd):
    if os.name != "nt":
        raise OSError("Windows only")
    import ctypes
    from ctypes import wintypes

    rect = wintypes.RECT()
    if not _user32().GetWindowRect(hwnd, ctypes.byref(rect)):
        raise OSError("GetWindowRect failed")
    return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))


def set_window_rect(hwnd, rect):
    if os.name != "nt":
        raise OSError("Windows only")
    left, top, right, bottom = (int(v) for v in rect)
    ok = _user32().SetWindowPos(hwnd, None, left, top, right - left, bottom - top,
                                0x0004 | 0x0010 | 0x0200)  # NOZORDER | NOACTIVATE | NOOWNERZORDER
    if not ok:
        raise OSError("SetWindowPos failed")


def plausible(rect):
    """Reject minimized windows (x/y around -32000) and tiny rectangles."""
    try:
        left, top, right, bottom = (int(v) for v in rect)
    except (TypeError, ValueError):
        return False
    if left < -1000 or top < -1000:
        return False
    if right - left < 160 or bottom - top < 120:
        return False
    return True


class GeometryKeeper:
    """Tracks the list window rectangle and persists the last stable value."""

    def __init__(self, path, *, find=None, get_rect=None, set_rect=None,
                 clock=time.monotonic, poll=POLL_SECONDS, settle=SETTLE_SECONDS):
        self.path = Path(path) if path is not None else None
        self.find = find or find_list_windows
        self.get_rect = get_rect or get_window_rect
        self.set_rect = set_rect or set_window_rect
        self.clock = clock
        self.poll = float(poll)
        self.settle = float(settle)
        self._saved = self._load()
        self._applied = False
        self._last_rect = None
        self._stable_since = None
        self._last_tick = None

    # ----- storage ---------------------------------------------------------
    def _load(self):
        if self.path is None:
            return None
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        rect = data.get("rect") if isinstance(data, dict) else None
        if not isinstance(rect, list) or len(rect) != 4:
            return None
        try:
            rect = [int(v) for v in rect]
        except (TypeError, ValueError):
            return None
        if rect[2] <= rect[0] or rect[3] <= rect[1]:
            return None
        return {"rect": rect}

    def _write(self):
        if self.path is None or self._saved is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            staged = self.path.with_name(self.path.name + ".tmp")
            staged.write_text(json.dumps(self._saved), encoding="utf-8")
            os.replace(staged, self.path)
        except OSError:
            pass

    @property
    def saved_rect(self):
        return tuple(self._saved["rect"]) if self._saved else None

    # ----- loop ------------------------------------------------------------
    def tick(self, now=None):
        """Call regularly (about twice a second). Never raises."""
        now = self.clock() if now is None else float(now)
        if self._last_tick is not None and now - self._last_tick < self.poll:
            return
        self._last_tick = now
        try:
            handles = list(self.find() or [])
        except Exception:
            return
        if not handles:
            return
        hwnd = handles[0]
        try:
            rect = tuple(int(v) for v in self.get_rect(hwnd))
        except Exception:
            return
        if not plausible(rect):
            return  # minimized (off-screen) or a nonsense rectangle
        if not self._applied:
            self._applied = True
            saved = self.saved_rect
            if saved is not None and saved != rect:
                try:
                    self.set_rect(hwnd, saved)
                    rect = saved
                except Exception:
                    pass
            self._last_rect = rect
            self._stable_since = now
            return
        if rect != self._last_rect:
            self._last_rect = rect
            self._stable_since = now
            return
        if self._stable_since is not None and now - self._stable_since >= self.settle:
            if self.saved_rect != rect:
                self._saved = {"rect": list(rect)}
                self._write()


def make_keeper(state_dir):
    """Keeper for the given relay state directory, or None off Windows."""
    if os.name != "nt" or state_dir is None:
        return None
    return GeometryKeeper(Path(state_dir) / STATE_NAME)
