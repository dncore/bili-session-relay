"""Windows helpers for replacing a running PotPlayer instance safely.

PotPlayer's single-instance handoff can leave an existing instance stuck when a
second Bilibili URL is opened by the script parser. The relay therefore closes
previously running instances of the configured player first, then starts a
fresh instance with ``/new``.

Only processes whose full executable path matches the configured PotPlayer
executable are touched. Visible error dialogs and main windows are asked to
close with WM_CLOSE first; TerminateProcess is a last resort after a timeout.
"""
from __future__ import annotations

import ctypes
import os
import time

from ctypes import wintypes

_TH32CS_SNAPPROCESS = 0x00000002
_PROCESS_TERMINATE = 0x0001
_SYNCHRONIZE = 0x00100000
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_WAIT_TIMEOUT = 0x102
_WM_CLOSE = 0x0010
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


def _kernel32():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    kernel.Process32FirstW.restype = wintypes.BOOL
    kernel.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    kernel.Process32NextW.restype = wintypes.BOOL
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel.TerminateProcess.restype = wintypes.BOOL
    kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
    return kernel


def _same_image_pids(executable):
    """Return PIDs whose full image path equals the configured executable."""
    if os.name != "nt":
        return []
    target = os.path.normcase(os.path.realpath(str(executable)))
    kernel = _kernel32()
    snapshot = kernel.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == _INVALID_HANDLE_VALUE:
        return []
    pids = []
    entry = _PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
    try:
        more = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            handle = kernel.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, entry.th32ProcessID)
            if handle:
                try:
                    buffer = ctypes.create_unicode_buffer(32768)
                    length = wintypes.DWORD(len(buffer))
                    if kernel.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(length)):
                        actual = os.path.normcase(os.path.realpath(buffer.value))
                        if actual == target:
                            pids.append(int(entry.th32ProcessID))
                finally:
                    kernel.CloseHandle(handle)
            more = kernel.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel.CloseHandle(snapshot)
    return pids


def _close_windows_for_pids(pids):
    """Ask every visible top-level window of the given PIDs to close."""
    if os.name != "nt" or not pids:
        return 0
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL
    wanted = set(int(pid) for pid in pids)
    sent = 0

    @callback_type
    def callback(hwnd, _lparam):
        nonlocal sent
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in wanted and user32.IsWindowVisible(hwnd):
            name = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, name, len(name))
            klass = name.value
            if klass == "#32770" or klass.lower().startswith("potplayer"):
                if user32.PostMessageW(hwnd, _WM_CLOSE, 0, 0):
                    sent += 1
        return True

    user32.EnumWindows(callback, 0)
    return sent


def _living_pids(pids):
    if os.name != "nt" or not pids:
        return []
    kernel = _kernel32()
    alive = []
    for pid in pids:
        handle = kernel.OpenProcess(_SYNCHRONIZE, False, int(pid))
        if not handle:
            continue
        try:
            if kernel.WaitForSingleObject(handle, 0) == _WAIT_TIMEOUT:
                alive.append(int(pid))
        finally:
            kernel.CloseHandle(handle)
    return alive


def _terminate_pid(pid):
    if os.name != "nt":
        return False
    kernel = _kernel32()
    handle = kernel.OpenProcess(_PROCESS_TERMINATE | _SYNCHRONIZE, False, int(pid))
    if not handle:
        return False
    try:
        ok = bool(kernel.TerminateProcess(handle, 1))
        kernel.WaitForSingleObject(handle, 1000)
        return ok
    finally:
        kernel.CloseHandle(handle)


def close_running_processes(executable, *, timeout=3.0, same_image=None, close_windows=None, living=None, terminate=None, sleep=time.sleep, clock=time.monotonic):
    """Close all running instances of the configured executable path.

    Returns a small status dict for diagnostics/tests. Never touches processes
    with another executable path.
    """
    same_image = same_image or _same_image_pids
    close_windows = close_windows or _close_windows_for_pids
    living = living or _living_pids
    terminate = terminate or _terminate_pid
    pids = list(same_image(executable))
    if not pids:
        return {"found": 0, "closed": 0, "forced": 0}
    close_windows(set(pids))
    deadline = float(clock()) + max(0.0, float(timeout))
    while True:
        remaining = list(living(pids))
        if not remaining:
            return {"found": len(pids), "closed": len(pids), "forced": 0}
        if clock() >= deadline:
            break
        sleep(0.1)
        close_windows(set(remaining))
    remaining = list(living(pids))
    forced = 0
    for pid in remaining:
        if terminate(pid):
            forced += 1
    if forced:
        end = float(clock()) + 1.0
        while float(clock()) < end and living(pids):
            sleep(0.05)
    closed = len(pids) - len(living(pids))
    return {"found": len(pids), "closed": closed, "forced": forced}
