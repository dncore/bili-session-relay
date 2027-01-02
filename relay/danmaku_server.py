"""Transient loopback HTTP service for Bilibili danmaku and official subtitles.

The upstream PotPlayer Bilibili parser already supports a configurable
``danmaku.server``. This module serves the tiny endpoint it expects:

    GET /subtitle?...&cid=<cid>   -> ASS danmaku subtitle
    GET /subtitle?url=<url>       -> SRT converted from official subtitle JSON

It is not a daemon: the normal entrypoint starts it for one playback request
and it exits after a short idle period or its maximum lifetime.
"""
from __future__ import annotations

from collections import OrderedDict
import gzip
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import ProxyHandler, Request, build_opener, urlopen
import zlib

from .danmaku import (
    ASS_VERSION,
    DanmakuError,
    json_subtitle_to_srt,
    normalize_style,
    parse_xml,
    xml_to_ass,
)

SERVICE_NAME = "bili-session-relay-danmaku"
SERVICE_VERSION = 1
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 47291
DEFAULT_IDLE_TIMEOUT = 120.0
DEFAULT_MAX_LIFETIME = 1800.0
FETCH_TIMEOUT = 15.0
MAX_DOWNLOAD = 32 * 1024 * 1024
MAX_DECODED = 64 * 1024 * 1024
CACHE_TTL = 6 * 3600.0
_ALLOWED_SUBTITLE_HOSTS = ("hdslb.com", "bilibili.com", "bilibili.cn")
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
_LOCAL_OPENER = build_opener(ProxyHandler({}))


class DanmakuUnavailable(RuntimeError):
    """Upstream data could not be fetched or validated."""


class DanmakuServerError(RuntimeError):
    """The transient local HTTP service could not be started."""


def server_url(port):
    return "http://%s:%d" % (DEFAULT_HOST, int(port))


def _decode_body(raw, content_encoding):
    enc = (content_encoding or "").lower()
    attempts = []
    if "gzip" in enc:
        attempts.append(("gzip", gzip.decompress))
    if "deflate" in enc:
        attempts.append(("raw-deflate", lambda value: zlib.decompress(value, -zlib.MAX_WBITS)))
        attempts.append(("deflate", zlib.decompress))
    if not attempts:
        attempts = [
            ("identity", lambda value: value),
            ("gzip", gzip.decompress),
            ("raw-deflate", lambda value: zlib.decompress(value, -zlib.MAX_WBITS)),
            ("deflate", zlib.decompress),
        ]
    for _name, function in attempts:
        try:
            decoded = function(raw)
        except Exception:
            continue
        if len(decoded) > MAX_DECODED:
            raise DanmakuUnavailable("Upstream response is too large")
        return decoded
    if raw.lstrip().startswith(b"<"):
        return raw
    raise DanmakuUnavailable("Upstream response encoding is unsupported")


def fetch_url(url, *, headers=None, timeout=FETCH_TIMEOUT):
    """Fetch one public Bilibili resource with a bounded response size."""
    request_headers = {
        "User-Agent": _UA,
        "Referer": "https://www.bilibili.com/",
        "Accept": "*/*",
    }
    if headers:
        request_headers.update(headers)
    try:
        request = Request(url, headers=request_headers)
        with urlopen(request, timeout=timeout) as response:
            status = getattr(response, "status", None)
            if status != 200:
                raise DanmakuUnavailable("Upstream HTTP status %s" % status)
            chunks = []
            total = 0
            while True:
                chunk = response.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_DOWNLOAD:
                    raise DanmakuUnavailable("Upstream response is too large")
                chunks.append(chunk)
            raw = b"".join(chunks)
            return _decode_body(raw, response.headers.get("Content-Encoding"))
    except DanmakuUnavailable:
        raise
    except (OSError, URLError, ValueError):
        raise DanmakuUnavailable("Upstream request failed") from None


def _normalize_subtitle_url(url):
    if not isinstance(url, str):
        raise DanmakuError("Missing subtitle URL")
    text = url.strip()
    if text.startswith("//"):
        text = "https:" + text
    try:
        parts = urlsplit(text)
        host = (parts.hostname or "").lower().rstrip(".")
        port = parts.port
    except ValueError:
        raise DanmakuError("Malformed subtitle URL") from None
    if parts.scheme.lower() not in {"http", "https"} or not host:
        raise DanmakuError("Unsupported subtitle URL")
    if parts.username is not None or parts.password is not None:
        raise DanmakuError("Credentials are not allowed in subtitle URLs")
    if port not in (None, 80, 443):
        raise DanmakuError("Non-standard subtitle URL port")
    if not any(host == domain or host.endswith("." + domain) for domain in _ALLOWED_SUBTITLE_HOSTS):
        raise DanmakuError("Subtitle URL host is not allowed")
    return "https://" + host + parts.path + (("?" + parts.query) if parts.query else "")


class DanmakuService:
    def __init__(self, cache_dir=None, *, fetch=None, clock=time.time, ttl=CACHE_TTL):
        self.cache_dir = Path(cache_dir) if cache_dir is not None else None
        self.fetch = fetch or fetch_url
        self.clock = clock
        self.ttl = float(ttl)
        self._locks_guard = threading.Lock()
        self._cid_locks = {}
        self._memory_lock = threading.Lock()
        self._memory = OrderedDict()

    def _cache_path(self, cid):
        if self.cache_dir is None:
            return None
        return self.cache_dir / "danmaku" / ("%s.xml" % cid)

    def _read_cache(self, cid):
        path = self._cache_path(cid)
        if path is None:
            return None
        try:
            if self.clock() - path.stat().st_mtime > self.ttl:
                return None
            text = path.read_text(encoding="utf-8")
            parse_xml(text)
            return text
        except (OSError, ValueError, UnicodeError):
            return None

    def _write_cache(self, cid, text):
        path = self._cache_path(cid)
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, staged = tempfile.mkstemp(prefix=".%s." % cid, suffix=".tmp", dir=str(path.parent))
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="") as out:
                    out.write(text)
                os.replace(staged, path)
            finally:
                if os.path.exists(staged):
                    os.unlink(staged)
        except OSError:
            pass

    def _fetch_xml(self, cid):
        errors = []
        for url in (
            "https://api.bilibili.com/x/v1/dm/list.so?oid=%s" % cid,
            "https://comment.bilibili.com/%s.xml" % cid,
        ):
            try:
                raw = self.fetch(url)
                if isinstance(raw, (bytes, bytearray)):
                    text = bytes(raw).decode("utf-8-sig")
                else:
                    text = str(raw)
                parse_xml(text)
                return text
            except Exception as exc:
                errors.append(type(exc).__name__)
        raise DanmakuUnavailable("Danmaku XML unavailable")

    def get_xml(self, cid):
        if not isinstance(cid, str) or not re.fullmatch(r"[0-9]{1,20}", cid):
            raise DanmakuError("Invalid danmaku cid")
        cached = self._read_cache(cid)
        if cached is not None:
            return cached
        with self._locks_guard:
            lock = self._cid_locks.setdefault(cid, threading.Lock())
        with lock:
            cached = self._read_cache(cid)
            if cached is not None:
                return cached
            text = self._fetch_xml(cid)
            self._write_cache(cid, text)
            return text

    def danmaku_ass(self, cid, style_options):
        style = normalize_style(**style_options)
        key_material = "%s|%s|%s" % (ASS_VERSION, cid, sorted(style.items()))
        key = hashlib.sha256(key_material.encode("utf-8")).hexdigest()
        with self._memory_lock:
            cached = self._memory.get(key)
            if cached is not None:
                self._memory.move_to_end(key)
                return cached
        xml = self.get_xml(cid)
        ass = xml_to_ass(xml, **style)
        with self._memory_lock:
            self._memory[key] = ass
            self._memory.move_to_end(key)
            while len(self._memory) > 16:
                self._memory.popitem(last=False)
        return ass

    def subtitle_srt(self, url):
        target = _normalize_subtitle_url(url)
        raw = self.fetch(target)
        return json_subtitle_to_srt(raw)


class DanmakuHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False
    allow_reuse_port = False

    def __init__(self, address, service, *, idle_timeout, max_lifetime, clock=time.monotonic, state_path=None, prefs_path=None):
        self.service = service
        self.idle_timeout = float(idle_timeout)
        self.max_lifetime = float(max_lifetime)
        self.clock = clock
        self.started_at = clock()
        self.last_activity = self.started_at
        # File written whenever PotPlayer asks for subtitles; other local
        # helpers (the browse page) read it to confirm playback started.
        self.state_path = Path(state_path) if state_path is not None else None
        # Page preferences (same-screen danmaku density lives here).
        self.prefs_path = Path(prefs_path) if prefs_path is not None else None
        super().__init__(address, DanmakuRequestHandler)

    def get_request(self):
        self.last_activity = self.clock()
        return super().get_request()


class DanmakuRequestHandler(BaseHTTPRequestHandler):
    server_version = "BiliSessionRelayDanmaku/1"

    def log_message(self, format, *args):
        return

    def _send(self, code, body=b"", content_type="text/plain; charset=utf-8", head=False):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if not head:
            try:
                self.wfile.write(body)
            except OSError:
                pass

    def do_HEAD(self):
        self._handle(head=True)

    def do_GET(self):
        self._handle(head=False)

    def _density(self):
        """Same-screen danmaku density chosen on the local browse page (default 1.0)."""
        path = getattr(self.server, "prefs_path", None)
        if path is None:
            return 1.0
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return 1.0
        value = data.get("density") if isinstance(data, dict) else None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return 1.0
        return float(value)

    def _record_playback(self, cid):
        path = getattr(self.server, "state_path", None)
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            staged = path.with_name("%s.%d.tmp" % (path.name, threading.get_ident()))
            staged.write_text(json.dumps({"cid": str(cid), "at": time.time()}), encoding="utf-8")
            os.replace(staged, path)
        except OSError:
            pass

    def _handle(self, head):
        parsed = urlsplit(self.path)
        if parsed.path == "/health":
            payload = json.dumps(
                {"ok": True, "service": SERVICE_NAME, "version": SERVICE_VERSION},
                separators=(",", ":"),
            )
            self._send(200, payload, "application/json; charset=utf-8", head)
            return
        if parsed.path != "/subtitle":
            self._send(404, "not-found", head=head)
            return
        query = parse_qs(parsed.query, keep_blank_values=True)
        def first(name):
            values = query.get(name)
            return values[0] if values else ""
        try:
            self._record_playback(first("cid") or first("url")[:64])
            subtitle_url = first("url")
            if subtitle_url:
                body = self.server.service.subtitle_srt(subtitle_url)
                self._send(200, body, head=head)
                return
            cid = first("cid")
            if not re.fullmatch(r"[0-9]{1,20}", cid):
                raise DanmakuError("Invalid cid")
            style = normalize_style(
                width=first("width") or 1920,
                height=first("height") or 1080,
                font=first("font") or "微软雅黑",
                font_size=first("font_size") or 30.0,
                opacity=first("alpha") or 0.8,
                display_area=first("display_area") or 0.8,
                duration_marquee=first("duration_marquee") or 15.0,
                duration_still=first("duration_still") or 15.0,
                density=self._density(),
            )
            body = self.server.service.danmaku_ass(cid, style)
            self._send(200, body, head=head)
        except DanmakuError as exc:
            self._send(400, str(exc), head=head)
        except DanmakuUnavailable:
            self._send(502, "danmaku-unavailable", head=head)
        except Exception:
            self._send(500, "internal-error", head=head)


PLAYBACK_STATE_NAME = "danmaku-playback.json"


def playback_state_path(base):
    return (Path(base) / "state" / PLAYBACK_STATE_NAME) if base is not None else None


BROWSE_PREFS_NAME = "browse-prefs.json"


def make_server(port=DEFAULT_PORT, *, host=DEFAULT_HOST, base=None, service=None, idle_timeout=DEFAULT_IDLE_TIMEOUT, max_lifetime=DEFAULT_MAX_LIFETIME, clock=time.monotonic, state_path=None, prefs_path=None):
    if service is None:
        cache_dir = (Path(base) / "cache" / "danmaku") if base is not None else None
        service = DanmakuService(cache_dir=cache_dir)
    if state_path is None:
        state_path = playback_state_path(base)
    if prefs_path is None and base is not None:
        prefs_path = Path(base) / "state" / BROWSE_PREFS_NAME
    return DanmakuHTTPServer((host, int(port)), service, idle_timeout=idle_timeout, max_lifetime=max_lifetime, clock=clock, state_path=state_path, prefs_path=prefs_path)


def serve_until_idle(server):
    """Serve requests and return after idle timeout or maximum lifetime."""
    server.timeout = 0.5
    try:
        while True:
            now = server.clock()
            if now - server.last_activity >= server.idle_timeout:
                break
            if now - server.started_at >= server.max_lifetime:
                break
            server.timeout = max(0.05, min(0.5, server.idle_timeout, server.max_lifetime))
            server.handle_request()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def health_payload(port, timeout=0.6):
    try:
        with _LOCAL_OPENER.open(server_url(port) + "/health", timeout=timeout) as response:
            if response.status != 200:
                return None
            payload = json.loads(response.read(4096).decode("utf-8"))
    except Exception:
        return None
    if isinstance(payload, dict) and payload.get("service") == SERVICE_NAME and payload.get("ok") is True:
        return payload
    return None


def is_healthy(port, timeout=0.6):
    return health_payload(port, timeout=timeout) is not None


def _port_available(port, host=DEFAULT_HOST):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind((host, int(port)))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def _windowless_python(executable=None):
    exe = executable or sys.executable
    if os.name == "nt":
        candidate = Path(exe).with_name("pythonw.exe")
        if candidate.is_file():
            return str(candidate)
    return str(exe)


def ensure_server(base, *, preferred_port=DEFAULT_PORT, idle_timeout=DEFAULT_IDLE_TIMEOUT, max_lifetime=DEFAULT_MAX_LIFETIME, attempts=20, startup_timeout=4.0, spawn=None, health_fn=None):
    """Return a healthy transient server URL, starting one if needed.

    Only loopback ports are considered. A non-relay process on the preferred
    port causes the next free port to be used and returned to the caller.
    """
    preferred_port = int(preferred_port)
    if not 1 <= preferred_port <= 65535:
        preferred_port = DEFAULT_PORT
    health_fn = health_fn or is_healthy
    spawn = spawn or subprocess.Popen
    entry = Path(__file__).resolve().parents[1] / "tools" / "danmaku_server.py"
    for port in range(preferred_port, min(65536, preferred_port + max(1, int(attempts)))):
        if health_fn(port):
            return {"url": server_url(port), "port": port, "started": False}
        if not _port_available(port):
            continue
        command = [
            _windowless_python(),
            str(entry),
            "--port", str(port),
            "--base", str(base),
            "--idle-timeout", str(float(idle_timeout)),
            "--max-lifetime", str(float(max_lifetime)),
        ]
        kwargs = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "close_fds": True,
        }
        if os.name == "nt":
            kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        try:
            process = spawn(command, **kwargs)
        except OSError:
            continue
        deadline = time.monotonic() + max(0.2, float(startup_timeout))
        while time.monotonic() < deadline:
            if health_fn(port):
                return {"url": server_url(port), "port": port, "started": True}
            poll = getattr(process, "poll", None)
            if poll is not None and poll() is not None:
                break
            time.sleep(0.05)
        terminate = getattr(process, "terminate", None)
        if terminate is not None:
            try:
                terminate()
            except OSError:
                pass
    raise DanmakuServerError("No free loopback port for danmaku service")


def run_server(port=DEFAULT_PORT, base=None, *, idle_timeout=DEFAULT_IDLE_TIMEOUT, max_lifetime=DEFAULT_MAX_LIFETIME, host=DEFAULT_HOST):
    server = make_server(port, host=host, base=base, idle_timeout=idle_timeout, max_lifetime=max_lifetime)
    try:
        serve_until_idle(server)
    except Exception:
        try:
            server.server_close()
        except Exception:
            pass
        raise


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--base", type=Path, default=None)
    parser.add_argument("--idle-timeout", type=float, default=DEFAULT_IDLE_TIMEOUT)
    parser.add_argument("--max-lifetime", type=float, default=DEFAULT_MAX_LIFETIME)
    args = parser.parse_args(argv)
    try:
        run_server(args.port, args.base, idle_timeout=args.idle_timeout, max_lifetime=args.max_lifetime, host=args.host)
    except OSError as exc:
        print("danmaku server could not bind: %s" % exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
