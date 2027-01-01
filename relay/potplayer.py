"""Minimal, explicit export of the confirmed cookie and danmaku settings.

This is intentionally only a settings writer and launcher. It does not contain
Bilibili parsing or PotPlayer playback logic. Existing unrelated text is left
intact.
"""
from __future__ import annotations
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import urlsplit

COOKIE_PATTERN = re.compile(r'("cookie"\s*:\s*)"(?:[^"\\]|\\.)*"')
_LOCAL_SERVER = re.compile(r"^http://127\.0\.0\.1:(\d{1,5})/?$")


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


def launch_potplayer(argument, *, executable=None, spawn=None, replace_existing=False):
    """Launch PotPlayer directly with one pre-built http(s) URL (no shell).

    With replace_existing, existing instances of the exact configured player
    executable are asked to close first (after a timeout they are terminated),
    then a fresh instance is opened with ``/new``. This avoids PotPlayer's
    single-instance Bilibili parser getting stuck on a second video URL.
    """
    if not isinstance(argument, str) or not argument or "\x00" in argument:
        raise ValueError("Invalid playback argument")
    exe = Path(executable) if executable is not None else default_executable()
    if exe is None or not exe.is_file():
        raise FileNotFoundError("PotPlayerMini64.exe not found")
    if replace_existing and os.name == "nt":
        from .winplayer import close_running_processes
        try:
            close_running_processes(exe, timeout=3.0)
        except OSError:
            pass
    runner = spawn or subprocess.Popen
    command = [str(exe), "/new", argument] if replace_existing else [str(exe), argument]
    return runner(command, shell=False, close_fds=True)


def _parse_allow_comments(text):
    # Existing installations may use whole-line // comments; no values are rewritten except selected fields.
    return json.loads("\n".join(line for line in text.splitlines() if not re.match(r"^\s*//", line)))


def rendered_cookie(text, cookie, *, allow_empty=False):
    if not isinstance(cookie, str) or (not cookie and not allow_empty) or any(ch in cookie for ch in "\r\n\x00"):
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


def _inplace_write(path, data):
    with open(path, "r+b") as out:
        out.seek(0)
        out.write(data)
        out.truncate()
        out.flush()
        os.fsync(out.fileno())


def _atomic_write(path, text):
    path = Path(path)
    data = text.encode("utf-8")
    fd, staged = tempfile.mkstemp(prefix=".Bilibili_Config.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        try:
            os.replace(staged, path)
        except OSError as exc:
            # PotPlayer can keep its settings file open without delete sharing
            # while it is playing. Fall back to an in-place rewrite (the caller
            # has already made a first-write backup) instead of failing the
            # whole pre-play flow. The player will read it on next start.
            if getattr(exc, "winerror", None) not in (5, 32) and exc.errno not in (13,):
                raise
            original = path.read_bytes()
            try:
                _inplace_write(path, data)
            except OSError:
                try:
                    _inplace_write(path, original)
                except OSError:
                    pass
                raise
    finally:
        if os.path.exists(staged):
            os.unlink(staged)


def _backup(path, backup_dir, name):
    if backup_dir is None:
        return
    backup_dir = Path(backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / name
    if not backup.exists():
        backup.write_bytes(Path(path).read_bytes())


def sync_config(path, cookie, *, backup_dir):
    path = Path(path)
    original = path.read_text(encoding="utf-8-sig")
    old = _parse_allow_comments(original)
    if old.get("cookie") == cookie:
        return "unchanged"
    updated = rendered_cookie(original, cookie)
    _backup(path, backup_dir, "Bilibili_Config.initial.json")
    _atomic_write(path, updated)
    return "updated"


def clear_cookie(path, *, backup_dir):
    """Empty the cookie field so PotPlayer stops using the old session."""
    path = Path(path)
    original = path.read_text(encoding="utf-8-sig")
    old = _parse_allow_comments(original)
    if old.get("cookie") == "":
        return "unchanged"
    updated = rendered_cookie(original, "", allow_empty=True)
    _backup(path, backup_dir, "Bilibili_Config.before-logout.json")
    _atomic_write(path, updated)
    return "cleared"


def _validate_server(server):
    if not isinstance(server, str) or not server or len(server) > 2048:
        raise ValueError("Invalid danmaku server URL")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in server) or any(ch in server for ch in "\"'\\<>"):
        raise ValueError("Invalid danmaku server URL")
    parts = urlsplit(server)
    try:
        port = parts.port
    except ValueError:
        raise ValueError("Invalid danmaku server URL") from None
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("Invalid danmaku server URL")
    host = (parts.hostname or "").lower()
    if parts.scheme not in {"http", "https"} or not host or parts.username is not None or parts.password is not None:
        raise ValueError("Invalid danmaku server URL")
    if not re.fullmatch(r"[a-z0-9.-]+", host) or host.startswith(".") or host.endswith("."):
        raise ValueError("Invalid danmaku server host")
    if parts.scheme == "http" and host != "127.0.0.1":
        raise ValueError("Remote danmaku server must use HTTPS")
    if parts.query or parts.fragment:
        raise ValueError("Danmaku server URL cannot include query or fragment")


def local_server_port(server):
    if not isinstance(server, str):
        return None
    match = _LOCAL_SERVER.fullmatch(server)
    if not match:
        return None
    port = int(match.group(1))
    return port if 1 <= port <= 65535 else None


def is_local_danmaku_server(server):
    return local_server_port(server) is not None


def _matching_brace(text, opening):
    depth = 0
    index = opening
    in_string = False
    while index < len(text):
        ch = text[index]
        if in_string:
            if ch == "\\":
                index += 2
                continue
            if ch == '"':
                in_string = False
        else:
            if ch == '"':
                in_string = True
            elif ch == "/" and index + 1 < len(text) and text[index + 1] == "/":
                newline = text.find("\n", index + 2)
                if newline < 0:
                    raise ValueError("Unterminated comment")
                index = newline
                continue
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return index
        index += 1
    raise ValueError("Unterminated danmaku object")


def rendered_danmaku_config(text, server, *, enable=True):
    _validate_server(server)
    if not isinstance(enable, bool):
        raise ValueError("Danmaku enable setting must be boolean")
    matches = list(re.finditer(r'"danmaku"\s*:\s*\{', text))
    if len(matches) != 1:
        raise ValueError("PotPlayer config must have exactly one danmaku object")
    opening = matches[0].end() - 1
    closing = _matching_brace(text, opening)
    body = text[opening + 1:closing]
    server_pattern = re.compile(r'("server"\s*:\s*)"(?:[^"\\]|\\.)*"')
    server_matches = list(server_pattern.finditer(body))
    if len(server_matches) != 1:
        raise ValueError("Danmaku object must have exactly one server field")
    enable_pattern = re.compile(r'("enable"\s*:\s*)(true|false)')
    enable_matches = list(enable_pattern.finditer(body))
    if len(enable_matches) != 1:
        raise ValueError("Danmaku object must have exactly one enable field")
    new_body = server_pattern.sub(lambda m: m.group(1) + json.dumps(server, ensure_ascii=False), body, count=1)
    new_body = enable_pattern.sub(lambda m: m.group(1) + ("true" if enable else "false"), new_body, count=1)
    updated = text[:opening + 1] + new_body + text[closing:]
    before, after = _parse_allow_comments(text), _parse_allow_comments(updated)
    if not isinstance(before, dict) or not isinstance(before.get("danmaku"), dict) or not isinstance(after, dict):
        raise ValueError("Unsupported PotPlayer config format")
    expected = json.loads(json.dumps(before, ensure_ascii=False))
    expected["danmaku"]["server"] = server
    expected["danmaku"]["enable"] = enable
    if after != expected:
        raise ValueError("Unrelated PotPlayer settings would change")
    return updated


def sync_danmaku_config(path, server, *, enable=True, backup_dir=None):
    path = Path(path)
    original = path.read_text(encoding="utf-8-sig")
    old = _parse_allow_comments(original)
    danmaku = old.get("danmaku") if isinstance(old, dict) else None
    if isinstance(danmaku, dict) and danmaku.get("server") == server and danmaku.get("enable") is enable:
        return "unchanged"
    updated = rendered_danmaku_config(original, server, enable=enable)
    _backup(path, backup_dir, "Bilibili_Config.before-danmaku.json")
    _atomic_write(path, updated)
    return "updated"


def restore_danmaku_config(path, *, backup_dir):
    backup = Path(backup_dir) / "Bilibili_Config.before-danmaku.json"
    if not backup.is_file():
        raise FileNotFoundError("No danmaku backup to restore")
    original = _parse_allow_comments(backup.read_text(encoding="utf-8-sig"))
    danmaku = original.get("danmaku") if isinstance(original, dict) else None
    if not isinstance(danmaku, dict) or not isinstance(danmaku.get("server"), str) or not isinstance(danmaku.get("enable"), bool):
        raise ValueError("Danmaku backup is incomplete")
    path = Path(path)
    current = path.read_text(encoding="utf-8-sig")
    updated = rendered_danmaku_config(current, danmaku["server"], enable=danmaku["enable"])
    if updated == current:
        return "unchanged"
    _atomic_write(path, updated)
    return "restored"


def read_danmaku_config(path):
    try:
        data = _parse_allow_comments(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    danmaku = data.get("danmaku") if isinstance(data, dict) else None
    if not isinstance(danmaku, dict):
        return None
    server = danmaku.get("server")
    enable = danmaku.get("enable")
    if not isinstance(server, str) or not isinstance(enable, bool):
        return None
    return {"server": server, "enable": enable}
