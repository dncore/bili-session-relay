"""Minimal, explicit export of the confirmed cookie to PotPlayer's selected JSON settings.

This is intentionally only a settings writer and launcher. It does not contain
Bilibili parsing or PotPlayer playback logic. Existing non-cookie text is left intact.
"""
from __future__ import annotations
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

COOKIE_PATTERN = re.compile(r'("cookie"\s*:\s*)"(?:[^"\\]|\\.)*"')


def default_config():
    candidates = []
    configured = os.environ.get("BILI_POTPLAYER_CONFIG")
    if configured:
        candidates.append(Path(configured))
    for env in ("ProgramFiles", "ProgramFiles(x86)"):
        if os.environ.get(env):
            candidates.append(Path(os.environ[env]) / "DAUM" / "PotPlayer" / "Extension" / "Media" / "PlayParse" / "Bilibili_Config.json")
    return next((p for p in candidates if p.is_file()), None)


def default_executable():
    configured = os.environ.get("BILI_POTPLAYER_EXE")
    if configured:
        return Path(configured)
    for env in ("ProgramFiles", "ProgramFiles(x86)"):
        if os.environ.get(env):
            candidate = Path(os.environ[env]) / "DAUM" / "PotPlayer" / "PotPlayerMini64.exe"
            if candidate.is_file():
                return candidate
    return None


def launch_potplayer(argument, *, executable=None, spawn=None):
    """Launch PotPlayer directly with one pre-built argument (no shell)."""
    if not isinstance(argument, str) or not argument or "\x00" in argument:
        raise ValueError("Invalid playback argument")
    exe = Path(executable) if executable is not None else default_executable()
    if exe is None or not exe.is_file():
        raise FileNotFoundError("PotPlayerMini64.exe not found")
    runner = spawn or subprocess.Popen
    return runner([str(exe), argument], shell=False, close_fds=True)


def _parse_allow_comments(text):
    # Existing installations may use whole-line // comments; no values are rewritten except cookie.
    return json.loads("\n".join(line for line in text.splitlines() if not re.match(r"^\s*//", line)))


def rendered_cookie(text, cookie):
    if not isinstance(cookie, str) or not cookie or any(ch in cookie for ch in "\r\n\x00"):
        raise ValueError("Invalid cookie header for configuration")
    matches = list(COOKIE_PATTERN.finditer(text))
    if len(matches) != 1:
        raise ValueError("PotPlayer config must have exactly one cookie field")
    updated = COOKIE_PATTERN.sub(lambda m: m.group(1) + json.dumps(cookie, ensure_ascii=False), text, count=1)
    before, after = _parse_allow_comments(text), _parse_allow_comments(updated)
    if not isinstance(before, dict) or not isinstance(after, dict):
        raise ValueError("Unsupported PotPlayer config format")
    if after.get("cookie") != cookie:
        raise ValueError("Cookie roundtrip verification failed")
    before["cookie"] = cookie
    if before != after:
        raise ValueError("Unrelated PotPlayer settings would change")
    return updated


def sync_config(path, cookie, *, backup_dir):
    path = Path(path)
    original = path.read_text(encoding="utf-8-sig")
    old = _parse_allow_comments(original)
    if old.get("cookie") == cookie:
        return "unchanged"
    updated = rendered_cookie(original, cookie)
    backup = None
    if backup_dir is not None:
        backup_dir = Path(backup_dir)
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup = backup_dir / "Bilibili_Config.initial.json"
        if not backup.exists():
            backup.write_bytes(path.read_bytes())
    fd, staged = tempfile.mkstemp(prefix=".Bilibili_Config.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as out:
            out.write(updated)
            out.flush()
            os.fsync(out.fileno())
        os.replace(staged, path)
    finally:
        if os.path.exists(staged):
            os.unlink(staged)
    return "updated"
