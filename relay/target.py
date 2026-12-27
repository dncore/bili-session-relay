"""Pure URL handling for the local potplayer:// relay."""
from __future__ import annotations

import re
from urllib.parse import unquote, urlsplit

BILIBILI_DOMAINS = ("bilibili.com", "b23.tv", "bili2233.cn")
_MAX_URL = 16384
_WRAPPER = re.compile(r"(?i)^potplayer://(.*)$", re.S)
_HTTP = re.compile(r"(?i)^https?://")


class TargetError(ValueError):
    """The argument is not a supported http(s) playback URL."""


def _has_control(value):
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _parse_http(candidate):
    if not _HTTP.match(candidate) or _has_control(candidate) or "\\" in candidate:
        raise TargetError("Only http(s) URLs are accepted")
    try:
        parts = urlsplit(candidate)
        hostname = parts.hostname
        parts.port  # rejects malformed ports such as host:444.evil.example
    except ValueError:
        raise TargetError("Malformed URL") from None
    if parts.scheme.lower() not in {"http", "https"} or not hostname:
        raise TargetError("Malformed URL")
    return parts


def _repair_http(candidate):
    """Repair wrappers canonicalized by browsers (e.g. https//host)."""
    if _HTTP.match(candidate):
        return candidate
    match = re.match(r"(?i)^(https?)//(.*)$", candidate, re.S)
    if match:
        return match.group(1).lower() + "://" + match.group(2)
    match = re.match(r"(?i)^(https?):/+?(.*)$", candidate, re.S)
    if match:
        return match.group(1).lower() + "://" + match.group(2)
    if candidate.startswith("//"):
        return "https:" + candidate
    if re.match(r"(?i)^(?:[\w-]+\.)*(?:bilibili\.com|b23\.tv|bili2233\.cn)(?:/|$)", candidate):
        return "https://" + candidate
    return None


def unwrap_target(raw):
    """Return (inner http(s) target, was_potplayer_wrapper)."""
    if not isinstance(raw, str):
        raise TargetError("URL must be text")
    text = raw.strip()
    if not text or len(text) > _MAX_URL or _has_control(text):
        raise TargetError("Empty or unsafe URL")
    match = _WRAPPER.match(text)
    if not match:
        _parse_http(text)
        return text, False
    rest = match.group(1)
    target = _repair_http(rest)
    if target is None:
        decoded = unquote(rest)
        if _has_control(decoded) or "\\" in decoded:
            raise TargetError("Unsafe wrapped URL")
        target = _repair_http(decoded)
    if target is None or _has_control(target) or "\\" in target:
        raise TargetError("Unsupported potplayer target")
    _parse_http(target)
    return target, True


def playback_argument(raw):
    """Return the validated inner http(s) URL for direct PotPlayer launch.

    PotPlayerMini64.exe accepts a normal http(s) URL directly. Passing the
    ``potplayer://`` wrapper through to the executable causes PotPlayer's
    single-instance handoff to fail when another PotPlayer is already open,
    so the wrapper is removed before process launch.
    """
    target, _wrapped = unwrap_target(raw)
    return target


def bilibili_target(raw):
    """Return the validated inner Bilibili URL, or None for other hosts."""
    target, _wrapped = unwrap_target(raw)
    try:
        parts = urlsplit(target)
        host = (parts.hostname or "").rstrip(".").lower()
        parts.port
    except ValueError:
        return None
    if parts.username is not None or parts.password is not None:
        return None
    if any(host == domain or host.endswith("." + domain) for domain in BILIBILI_DOMAINS):
        return target
    return None
