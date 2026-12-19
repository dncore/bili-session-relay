"""Cross-process single-owner lock for session maintenance."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import time


class LockTimeout(TimeoutError):
    """Another relay operation is still holding the session lock."""


def _lock_name(base):
    digest = hashlib.sha256(str(Path(base).resolve()).casefold().encode("utf-8")).hexdigest()[:32]
    return "Local\\BiliSessionRelay-" + digest


@contextmanager
def instance_lock(base, *, timeout=45.0):
    if os.name == "nt":
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel32.CreateMutexW
        create.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        create.restype = ctypes.c_void_p
        wait = kernel32.WaitForSingleObject
        wait.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        wait.restype = ctypes.c_uint32
        release = kernel32.ReleaseMutex
        release.argtypes = [ctypes.c_void_p]
        close = kernel32.CloseHandle
        close.argtypes = [ctypes.c_void_p]
        handle = create(None, False, _lock_name(base))
        if not handle:
            raise OSError("Unable to create relay lock")
        try:
            result = wait(handle, max(0, int(timeout * 1000)))
            if result not in (0, 0x80):
                raise LockTimeout("Another playback request is still running")
            try:
                yield
            finally:
                release(handle)
        finally:
            close(handle)
    else:
        import fcntl
        lock_path = Path(base) / ".relay.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with open(lock_path, "a+b") as handle:
            deadline = time.monotonic() + max(0.0, timeout)
            while True:
                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise LockTimeout("Another playback request is still running") from None
                    time.sleep(0.05)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
