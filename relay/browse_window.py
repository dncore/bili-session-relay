"""Remember the PotPlayer list window geometry and restore it on start.

PotPlayer itself writes the list-window rectangle to its settings when it
exits cleanly. This keeper is a safety net for unclean exits (forced close,
crash): while the local page service runs it watches the window belonging to
PotPlayer's "直播/VOD 列表" panel and stores the last stable rectangle in the
relay state directory; the next time the service starts it puts the window
back where it was.

Optional "auto scale": PotPlayer moves the list window together with its main
window but keeps its pixel size. When enabled, the keeper also keeps the list
window proportional to the main window: after the main window is moved or
resized the list rectangle is derived from the relative geometry (offsets and
size as fractions of the main rectangle) captured last, clamped to the monitor
work area. The preference lives in the same state file.

Windows only. Every hook can be replaced for tests.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import time

WINDOW_TITLE = "直播/VOD 列表"
MAIN_CLASS_PREFIX = "PotPlayer"
STATE_NAME = "browse-window.json"
POLL_SECONDS = 0.5
SETTLE_SECONDS = 1.5
MIN_WIDTH = 220
MIN_HEIGHT = 240


def _user32():
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.EnumWindows.argtypes = [ctypes.c_void_p, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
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


def find_main_window(list_hwnd):
    """Visible main PotPlayer window of the same process as *list_hwnd*."""
    if os.name != "nt" or not list_hwnd:
        return None
    import ctypes
    from ctypes import wintypes

    user32 = _user32()
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(list_hwnd, ctypes.byref(pid))
    if not pid.value:
        return None
    found = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd, _lparam):
        other = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(other))
        if other.value == pid.value and int(hwnd) != int(list_hwnd):
            cls = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, cls, 64)
            if cls.value.startswith(MAIN_CLASS_PREFIX) and user32.IsWindowVisible(hwnd):
                found.append(int(hwnd))
        return True

    user32.EnumWindows(proto(callback), 0)
    return found[0] if found else None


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


def monitor_work_area(hwnd):
    """Work area (left, top, right, bottom) of the monitor nearest *hwnd*."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    user32 = _user32()
    user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.MonitorFromWindow.restype = wintypes.HMONITOR
    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.c_void_p]
    user32.GetMonitorInfoW.restype = wintypes.BOOL

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

    monitor = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
    if not monitor:
        return None
    info = MONITORINFO()
    info.cbSize = ctypes.sizeof(info)
    if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        return None
    work = info.rcWork
    if work.right - work.left < 200 or work.bottom - work.top < 200:
        return None
    return (int(work.left), int(work.top), int(work.right), int(work.bottom))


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


def ratio_of(rect, main):
    """List rectangle as fractions of the main rectangle (x, y, w, h)."""
    width = max(1, main[2] - main[0])
    height = max(1, main[3] - main[1])
    return (
        (rect[0] - main[0]) / width,
        (rect[1] - main[1]) / height,
        (rect[2] - rect[0]) / width,
        (rect[3] - rect[1]) / height,
    )


def scaled_rect(ratio, main):
    """Apply a relative geometry to a main rectangle."""
    width = max(1, main[2] - main[0])
    height = max(1, main[3] - main[1])
    rel_x, rel_y, rel_w, rel_h = ratio
    left = main[0] + rel_x * width
    top = main[1] + rel_y * height
    w = max(MIN_WIDTH, rel_w * width)
    h = max(MIN_HEIGHT, rel_h * height)
    return (int(round(left)), int(round(top)), int(round(left + w)), int(round(top + h)))


def clamp_rect(rect, area):
    """Shift/resize *rect* so it stays inside *area*."""
    left, top, right, bottom = rect
    area_left, area_top, area_right, area_bottom = area
    avail_w = max(1, area_right - area_left)
    avail_h = max(1, area_bottom - area_top)
    w = min(right - left, avail_w)
    h = min(bottom - top, avail_h)
    x = min(max(left, area_left), area_right - w)
    y = min(max(top, area_top), area_bottom - h)
    return (int(x), int(y), int(x + w), int(y + h))


class GeometryKeeper:
    """Tracks the list window rectangle and persists the last stable value."""

    def __init__(self, path, *, find=None, get_rect=None, set_rect=None,
                 clock=time.monotonic, poll=POLL_SECONDS, settle=SETTLE_SECONDS,
                 find_main=None, work_area=None):
        self.path = Path(path) if path is not None else None
        self.find = find or find_list_windows
        self.get_rect = get_rect or get_window_rect
        self.set_rect = set_rect or set_window_rect
        self.find_main = find_main or find_main_window
        self.work_area = work_area or monitor_work_area
        self.clock = clock
        self.poll = float(poll)
        self.settle = float(settle)
        self._saved = self._load()
        self.auto_scale = bool(self._saved.get("auto_scale")) if self._saved else False
        self._applied = False
        self._last_rect = None
        self._stable_since = None
        self._last_tick = None
        self._follow_state = None

    # ----- storage ---------------------------------------------------------
    def _load(self):
        if self.path is None:
            return None
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        out = {}
        rect = data.get("rect")
        if isinstance(rect, list) and len(rect) == 4:
            try:
                rect = [int(v) for v in rect]
            except (TypeError, ValueError):
                rect = None
            if rect is not None and rect[2] > rect[0] and rect[3] > rect[1]:
                out["rect"] = rect
        if data.get("auto_scale") is True:
            out["auto_scale"] = True
        return out or None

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

    def _remember(self, rect):
        data = {"rect": list(rect)}
        if self.auto_scale:
            data["auto_scale"] = True
        if self._saved == data:
            return
        self._saved = data
        self._write()

    @property
    def saved_rect(self):
        if not self._saved:
            return None
        rect = self._saved.get("rect")
        return tuple(rect) if rect else None

    # ----- auto scale preference ------------------------------------------
    def get_auto_scale(self):
        return bool(self.auto_scale)

    def set_auto_scale(self, value):
        """Turn proportional following on/off; persists the choice."""
        value = bool(value)
        if value == self.auto_scale:
            return self.auto_scale
        self.auto_scale = value
        self._follow_state = None
        data = dict(self._saved) if isinstance(self._saved, dict) else {}
        if value:
            data["auto_scale"] = True
        else:
            data.pop("auto_scale", None)
        self._saved = data or None
        self._write()
        return self.auto_scale

    # ----- auto scale follow ------------------------------------------------
    def _follow(self, hwnd, rect):
        """Return the list rectangle after applying proportional following.

        Runs after every poll. PotPlayer itself already shifts the list window
        when the main window only moves, so a changed main rectangle is first
        noted and applied on the next poll: by then PotPlayer's own follow has
        happened and only a size change remains to be corrected.
        """
        if not self.auto_scale:
            self._follow_state = None
            return rect
        try:
            main_hwnd = self.find_main(hwnd)
        except Exception:
            main_hwnd = None
        if not main_hwnd:
            self._follow_state = None
            return rect
        try:
            main = tuple(int(v) for v in self.get_rect(main_hwnd))
        except Exception:
            return rect
        if not plausible(main) or (main[2] - main[0]) < 200 or (main[3] - main[1]) < 150:
            return rect  # minimized or transitional
        state = self._follow_state
        if state is None:
            self._follow_state = {"main": main, "rect": rect, "ratio": ratio_of(rect, main), "pending": False}
            return rect
        if main != state["main"]:
            state["main"] = main
            state["pending"] = True
            return rect
        if not state["pending"]:
            if rect != state["rect"]:
                state["rect"] = rect
                state["ratio"] = ratio_of(rect, main)
            return rect
        state["pending"] = False
        intended = scaled_rect(state["ratio"], main)
        target = intended
        try:
            area = self.work_area(main_hwnd)
        except Exception:
            area = None
        if area:
            target = clamp_rect(target, area)
        applied = target == rect
        if not applied:
            try:
                self.set_rect(hwnd, target)
                rect = target
                applied = True
            except Exception:
                applied = False
        state["rect"] = rect
        if applied and target == intended:
            # Not clamped: the ratio still describes the window exactly.
            state["ratio"] = ratio_of(rect, main)
        # When clamping kicked in the intended ratio is kept, so shrinking the
        # main window back to its earlier size restores the original spot.
        return rect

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
            self._follow_state = None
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
        if self.auto_scale:
            try:
                rect = self._follow(hwnd, rect)
            except Exception:
                pass
        if rect != self._last_rect:
            self._last_rect = rect
            self._stable_since = now
            return
        if self._stable_since is not None and now - self._stable_since >= self.settle:
            if self.saved_rect != rect:
                self._remember(rect)


def make_keeper(state_dir):
    """Keeper for the given relay state directory, or None off Windows."""
    if os.name != "nt" or state_dir is None:
        return None
    return GeometryKeeper(Path(state_dir) / STATE_NAME)
