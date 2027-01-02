"""Transient loopback page service for the PotPlayer Bilibili browser panel.

The PotPlayer extension (Bilibili Browser) loads this local page inside its
WebView2 panel. The page lists Bilibili feeds (home, dynamic, favourites,
history, related, search) using the relay's own session, and hands a clicked
video back to PotPlayer only after the same on-demand renewal as the protocol
entry has run and the fresh cookie has been written to Bilibili_Config.json.

It is not a daemon: the extension starts it on demand, and it exits after an
idle timeout or its maximum lifetime.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import base64
import hashlib
import html
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import threading
import time
from urllib.error import URLError
from urllib.parse import parse_qs, quote, urlencode, urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from . import browse_icons

SERVICE_NAME = "bili-session-relay-browse"
PLAYBACK_STATE_NAME = "danmaku-playback.json"
SERVICE_VERSION = 1
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 47292
DEFAULT_IDLE_TIMEOUT = 300.0
DEFAULT_MAX_LIFETIME = 8 * 3600.0
FETCH_TIMEOUT = 12.0
MAX_RESPONSE = 4 * 1024 * 1024
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_API = "https://api.bilibili.com"
_PAGE = Path(__file__).resolve().with_name("browse_page.html")
_OPENER = build_opener(ProxyHandler({}))
_TAG = re.compile(r"<[^>]+>")
_BVID = re.compile(r"^BV[0-9A-Za-z]{10}$")
_VIDEO_PREFIX = "https://www.bilibili.com/video/"
_MEDIA_HOSTS = ("hdslb.com", "bilibili.com", "bilivideo.com", "bilivideo.cn", "biliimg.com")
ENDED_SLACK = 1.5
VIDEO_CACHE_SIZE = 24
_TOPIC = re.compile(r"#([^#\s][^#]{0,39})#")
# Permutation table used to derive the daily WBI signature key from nav's wbi_img.
_WBI_MIXIN_TAB = (
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
    33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40,
    61, 26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11,
    36, 20, 34, 44, 52,
)


class BrowseError(ValueError):
    """A caller-supplied parameter is invalid."""


class BrowseUnavailable(RuntimeError):
    """Bilibili or the stored session could not answer."""


class BrowseServerError(RuntimeError):
    """The transient local page service could not be started."""


def server_url(port):
    return "http://%s:%d" % (DEFAULT_HOST, int(port))


def _fetch_json(url, cookie):
    headers = {
        "User-Agent": _UA,
        "Referer": "https://www.bilibili.com/",
        "Accept": "application/json",
    }
    if cookie:
        headers["Cookie"] = cookie
    try:
        request = Request(url, headers=headers)
        with _OPENER.open(request, timeout=FETCH_TIMEOUT) as response:
            raw = response.read(MAX_RESPONSE + 1)
    except (OSError, URLError, ValueError):
        raise BrowseUnavailable("bilibili request failed") from None
    if len(raw) > MAX_RESPONSE:
        raise BrowseUnavailable("bilibili response is too large")
    try:
        payload = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        raise BrowseUnavailable("bilibili response is not json") from None
    return payload


def _clean(value):
    if not isinstance(value, str):
        return ""
    return html.unescape(_TAG.sub("", value)).strip()


def _cover(value):
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if text.startswith("//"):
        text = "https:" + text
    elif text.startswith("http://"):
        text = "https://" + text[7:]
    if not text.startswith("https://"):
        return ""
    host = (urlsplit(text).hostname or "").lower()
    if not any(host == d or host.endswith("." + d) for d in _MEDIA_HOSTS):
        return ""
    return text


def _seconds(value):
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return max(0, int(value))
    if not isinstance(value, str):
        return 0
    text = value.strip()
    if not text:
        return 0
    if text.isdigit():
        return int(text)
    total = 0
    for part in text.split(":"):
        try:
            number = int(float(part))
        except ValueError:
            return 0
        total = total * 60 + number
    return total


def _digits(value, field):
    text = str(value or "").strip()
    if not text.isdigit():
        raise BrowseError("Invalid %s" % field)
    return text


def _count(value):
    """Coerce an API count (int or numeric string) to int, or None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return max(0, int(value))
    if isinstance(value, str):
        text = value.strip().replace(",", "")
        if text.isdigit():
            return int(text)
    return None


def _epoch(value):
    """Coerce an API timestamp to positive int epoch seconds, or None."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _mid(value):
    if isinstance(value, bool) or value is None:
        return None
    text = str(value).strip()
    return int(text) if text.isdigit() else None


def _item(*, bvid, title, cover, author="", duration=None, mid=None, progress=None,
          views=None, danmaku=None, likes=None, pubdate=None, viewed_at=None,
          tag="", vertical=None, page=None):
    url = _VIDEO_PREFIX + bvid
    if isinstance(page, int) and not isinstance(page, bool) and page > 1:
        url += "?p=%d" % page
    return {
        "bvid": bvid,
        "url": url,
        "title": _clean(title),
        "cover": _cover(cover),
        "author": _clean(author),
        "mid": _mid(mid),
        "duration": _seconds(duration),
        "progress": progress,
        "views": _count(views),
        "danmaku": _count(danmaku),
        "likes": _count(likes),
        "pubdate": _epoch(pubdate),
        "viewed_at": _epoch(viewed_at),
        "tag": _clean(tag),
        "vertical": vertical,
    }


def _is_vertical(dimension):
    """True/False for a Bilibili dimension object, None when unknown."""
    if not isinstance(dimension, dict):
        return None
    try:
        width = int(dimension.get("width") or 0)
        height = int(dimension.get("height") or 0)
    except (TypeError, ValueError):
        return None
    if width <= 0 or height <= 0:
        return None
    return height > width


def resume_seconds(last_play_time, last_play_cid, cid, duration=None):
    """Bilibili's own "continue where you left off" rule, in seconds (0 = start over).

    The web player reads two fields of /x/player/wbi/v2: last_play_time (milliseconds
    the account had reached, account-wide - progress synced from another device counts)
    and last_play_cid (the part that position belongs to). ``0`` means no record and a
    negative value (e.g. ``-1000``) means watched to the end: both start from the
    beginning. A position recorded for a different part is not applied to this one.
    """
    if isinstance(last_play_time, bool) or last_play_time is None:
        return 0
    try:
        millis = int(last_play_time)
    except (TypeError, ValueError):
        return 0
    if millis <= 0:
        return 0
    if not cid or str(last_play_cid) != str(cid):
        return 0
    seconds = millis // 1000
    if seconds <= 0:
        return 0
    if isinstance(duration, (int, float)) and not isinstance(duration, bool) and duration > 0 and seconds >= duration:
        return 0
    return int(seconds)


def _video_ref(url):
    """Return (bvid, page) for a canonical Bilibili video URL."""
    parts = urlsplit(url)
    bvid = parts.path.rsplit("/", 1)[-1]
    if not _BVID.match(bvid):
        raise BrowseError("Unsupported url")
    page = 1
    try:
        values = parse_qs(parts.query).get("p") if parts.query else None
    except ValueError:
        values = None
    if values and values[0].isdigit():
        page = max(1, int(values[0]))
    return bvid, page


def _topics_from(dynamic):
    """Hashtags (#话题#) that Bilibili shows as the video's related topics."""
    if not isinstance(dynamic, str) or "#" not in dynamic:
        return []
    out = []
    for match in _TOPIC.finditer(dynamic):
        name = match.group(1).strip()
        if name and name not in out and len(out) < 12:
            out.append(name)
    return out


def _reply_view(row, *, previews=2):
    """Normalise one comment (and a few nested replies) for the playing panel."""
    if not isinstance(row, dict):
        return None
    member = row.get("member") if isinstance(row.get("member"), dict) else {}
    content = row.get("content") if isinstance(row.get("content"), dict) else {}
    control = row.get("reply_control") if isinstance(row.get("reply_control"), dict) else {}
    message = content.get("message")
    message = _clean(message) if isinstance(message, str) else ""
    nested = []
    if previews:
        for sub_row in (row.get("replies") or [])[:previews]:
            view = _reply_view(sub_row, previews=0)
            if view is not None:
                nested.append(view)
    return {
        "rpid": str(row.get("rpid") or ""),
        "uname": str(member.get("uname") or ""),
        "mid": _mid(member.get("mid")),
        "face": _cover(member.get("avatar")),
        "message": message[:2000],
        "like": _count(row.get("like")) or 0,
        "ctime": _epoch(row.get("ctime")),
        "rcount": _count(row.get("rcount")) or 0,
        "replies": nested,
        "location": str(control.get("location") or "")[:40],
    }


class BrowseService:
    """Normalises Bilibili web APIs for the local page and relays play requests."""

    def __init__(self, *, cookie, play=None, login=None, logout=None, login_qr=None, fetch=None,
                 page_path=None, icon_dir=None, state_dir=None, clock=time.time, window=None,
                 settings_get=None, settings_set=None):
        self.cookie = cookie if callable(cookie) else (lambda: str(cookie or ""))
        self.play = play
        self.login = login
        self.logout = logout
        self.login_qr = login_qr
        self.window = window
        self.settings_get = settings_get
        self.settings_set = settings_set
        self.fetch = fetch or _fetch_json
        self.page_path = Path(page_path) if page_path is not None else _PAGE
        self.icon_dir = Path(icon_dir) if icon_dir is not None else None
        self.state_dir = Path(state_dir) if state_dir is not None else None
        self.clock = clock
        self._play_lock = threading.Lock()
        self._ready_at = None
        self._ready_url = ""
        self._play = None
        self._videos = {}
        self._vcache = None
        self._wbi = None

    # ----- Bilibili reads -------------------------------------------------
    def _call(self, path):
        payload = self.fetch(_API + path, self.cookie())
        if not isinstance(payload, dict):
            raise BrowseUnavailable("bilibili response invalid")
        return payload

    def _data(self, path):
        payload = self._call(path)
        if payload.get("code") != 0:
            raise BrowseUnavailable("bilibili code %s" % payload.get("code"))
        data = payload.get("data")
        if data is None:
            return {}
        if not isinstance(data, (dict, list)):
            raise BrowseUnavailable("bilibili data invalid")
        return data

    def _nav(self):
        payload = self._call("/x/web-interface/nav")
        if payload.get("code") != 0:
            return None
        data = payload.get("data")
        if isinstance(data, dict) and data.get("isLogin"):
            return data
        return None

    def session(self):
        data = self._nav()
        if data is None:
            return {"state": "login-required"}
        level = None
        info = data.get("level_info")
        if isinstance(info, dict):
            level = info.get("current_level")
        vip = ""
        label = data.get("vip_label")
        if data.get("vipStatus") == 1:
            vip = _clean(label.get("text") or "") if isinstance(label, dict) else ""
            if not vip:
                vip = "大会员"
        coins = data.get("money")
        if isinstance(coins, bool) or not isinstance(coins, (int, float)):
            coins = None
        return {
            "state": "ready",
            "uname": data.get("uname") or "",
            "mid": data.get("mid"),
            "face": _cover(data.get("face")),
            "level": level,
            "vip": vip,
            "coins": coins,
        }

    # ----- WBI signing (public web API signature) --------------------------
    def _wbi_mixin(self):
        """Return the daily WBI mixin key, fetching it through nav once."""
        now = self.clock()
        cached = self._wbi
        if cached is not None and now < cached[1]:
            return cached[0]
        payload = self._call("/x/web-interface/nav")
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        images = data.get("wbi_img") if isinstance(data.get("wbi_img"), dict) else {}
        img_key = str(images.get("img_url") or "").rsplit("/", 1)[-1].split(".")[0]
        sub_key = str(images.get("sub_url") or "").rsplit("/", 1)[-1].split(".")[0]
        raw = img_key + sub_key
        if len(raw) < 64:
            return None
        mixin = "".join(raw[index] for index in _WBI_MIXIN_TAB)[:32]
        self._wbi = (mixin, now + 3600.0)
        return mixin

    def _signed_data(self, path, params):
        """GET a WBI-protected API path with the signed query string."""
        mixin = self._wbi_mixin()
        if not mixin:
            raise BrowseUnavailable("bilibili signature unavailable")
        cleaned = {}
        for key, value in params.items():
            text = str(value)
            cleaned[key] = "".join(ch for ch in text if ch not in "!'()*")
        cleaned["wts"] = str(int(self.clock()))
        query = urlencode(sorted(cleaned.items()))
        signature = hashlib.md5((query + mixin).encode("utf-8")).hexdigest()
        return self._data(path + "?" + query + "&w_rid=" + signature)

    def feed(self, kind, *, cursor="", q="", folder="", bvid="", mid="", set_id="", vertical=False):
        cursor = (cursor or "").strip()
        if kind == "home":
            result = self._home(cursor)
        elif kind == "dynamic":
            result = self._dynamic(cursor)
        elif kind == "favorites":
            result = self._favorites(cursor, folder, q)
        elif kind == "favfolders":
            result = self._favfolders()
        elif kind == "history":
            result = self._history(cursor)
        elif kind == "related":
            result = self._related(bvid)
        elif kind == "search":
            result = self._search(cursor, q)
        elif kind == "author":
            result = self._author_arcs(_digits(mid, "mid"), cursor, q)
        elif kind == "author_sets":
            result = self._author_sets(_digits(mid, "mid"))
        elif kind == "author_set":
            result = self._author_set(_digits(mid, "mid"), set_id, cursor)
        else:
            raise BrowseError("Unknown feed kind")
        if vertical and result.get("items"):
            self._fill_vertical(result["items"])
        return result

    # ----- portrait / landscape detection ---------------------------------
    def _dimension_of(self, bvid):
        """Look up one video's width/height through the public pagelist API."""
        payload = self.fetch(_API + "/x/player/pagelist?bvid=" + quote(bvid), self.cookie())
        if not isinstance(payload, dict) or payload.get("code") != 0:
            return None
        pages = payload.get("data")
        if not isinstance(pages, list) or not pages or not isinstance(pages[0], dict):
            return None
        return pages[0].get("dimension")

    def _fill_vertical(self, items):
        """Attach a vertical flag (True/False/None) to every item.

        Feeds that already carry a dimension (related) are used directly; the
        rest are resolved in parallel through pagelist and remembered in a
        small on-disk cache so the same video is only looked up once.
        """
        cache = self._vertical_cache()
        pending = []
        for item in items:
            if item.get("vertical") is not None:
                continue
            known = cache.get(item["bvid"])
            if known is not None:
                item["vertical"] = known
            else:
                pending.append(item["bvid"])
        if pending:
            def work(bvid):
                try:
                    return bvid, _is_vertical(self._dimension_of(bvid))
                except Exception:
                    return bvid, None

            workers = min(6, len(pending))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for bvid, flag in pool.map(work, pending):
                    if flag is None:
                        continue
                    cache[bvid] = flag
                    for item in items:
                        if item["bvid"] == bvid:
                            item["vertical"] = flag
            self._save_vertical_cache(cache)

    def _vertical_cache(self):
        if self._vcache is None:
            self._vcache = {}
            path = self._vertical_cache_path()
            if path is not None and path.is_file():
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(data, dict):
                        self._vcache = {k: bool(v) for k, v in data.items() if isinstance(k, str)}
                except (OSError, ValueError):
                    self._vcache = {}
        return self._vcache

    def _vertical_cache_path(self):
        return (self.state_dir / "vertical-cache.json") if self.state_dir is not None else None

    def _save_vertical_cache(self, cache):
        path = self._vertical_cache_path()
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            staged = path.with_name(path.name + ".tmp")
            staged.write_text(json.dumps(cache), encoding="utf-8")
            os.replace(staged, path)
        except OSError:
            pass

    def _home(self, cursor):
        page = int(_digits(cursor or "1", "cursor"))
        if page < 1:
            page = 1
        data = self._data(
            "/x/web-interface/index/top/feed/rcmd?fresh_type=3&feed_version=V8&ps=20"
            "&fresh_idx=%d&fresh_idx_1h=%d" % (page, page)
        )
        items = []
        for row in data.get("item") or []:
            if not isinstance(row, dict):
                continue
            bvid = row.get("bvid") or ""
            if not _BVID.match(bvid):
                continue
            stat = row.get("stat") if isinstance(row.get("stat"), dict) else {}
            owner = row.get("owner") if isinstance(row.get("owner"), dict) else {}
            reason = row.get("rcmd_reason") if isinstance(row.get("rcmd_reason"), dict) else {}
            tag = ""
            if row.get("is_followed") in (1, True):
                tag = "已关注"
            elif reason.get("content"):
                tag = reason.get("content")
            items.append(_item(
                bvid=bvid, title=row.get("title"), cover=row.get("pic"),
                author=owner.get("name"), mid=owner.get("mid"),
                duration=row.get("duration"),
                views=stat.get("view"), danmaku=stat.get("danmaku"), likes=stat.get("like"),
                pubdate=row.get("pubdate"), tag=tag,
            ))
        return {"items": items, "next": str(page + 1)}

    def _dynamic(self, cursor):
        path = "/x/polymer/web-dynamic/v1/feed/all?timezone_offset=-480&type=video"
        if cursor:
            path += "&offset=" + quote(cursor, safe="")
        data = self._data(path)
        items = []
        for entry in data.get("items") or []:
            if not isinstance(entry, dict):
                continue
            modules = entry.get("modules") if isinstance(entry.get("modules"), dict) else {}
            dynamic = modules.get("module_dynamic") if isinstance(modules.get("module_dynamic"), dict) else {}
            major = dynamic.get("major") if isinstance(dynamic.get("major"), dict) else {}
            archive = major.get("archive") if isinstance(major.get("archive"), dict) else {}
            bvid = archive.get("bvid") or ""
            if not _BVID.match(bvid):
                continue
            author = modules.get("module_author") if isinstance(modules.get("module_author"), dict) else {}
            stat = archive.get("stat") if isinstance(archive.get("stat"), dict) else {}
            items.append(_item(
                bvid=bvid, title=archive.get("title"), cover=archive.get("cover"),
                author=author.get("name"), mid=author.get("mid"),
                duration=archive.get("duration_text"),
                views=stat.get("play"), danmaku=stat.get("danmaku"),
                pubdate=author.get("pub_ts"),
            ))
        nxt = data.get("offset") if data.get("has_more") else None
        return {"items": items, "next": str(nxt) if nxt else None}

    def _favfolders(self):
        data = self._nav()
        if data is None:
            raise BrowseUnavailable("login required")
        mid = data.get("mid")
        payload = self._data("/x/v3/fav/folder/created/list-all?up_mid=%s" % quote(str(mid)))
        folders = []
        for row in payload.get("list") or []:
            if not isinstance(row, dict) or row.get("id") is None:
                continue
            folders.append({
                "id": str(row.get("id")),
                "title": _clean(row.get("title")),
                "count": row.get("media_count") or 0,
            })
        return {"folders": folders, "items": [], "next": None}

    def _favorites(self, cursor, folder, keyword=""):
        folder = _digits(folder, "folder")
        page = int(_digits(cursor or "1", "cursor"))
        if page < 1:
            page = 1
        path = "/x/v3/fav/resource/list?media_id=%s&pn=%d&ps=20&platform=web" % (folder, page)
        keyword = (keyword or "").strip()
        if keyword:
            path += "&keyword=" + quote(keyword)
        data = self._data(path)
        items = []
        for row in data.get("medias") or []:
            if not isinstance(row, dict):
                continue
            bvid = row.get("bvid") or ""
            if not _BVID.match(bvid):
                continue
            upper = row.get("upper") if isinstance(row.get("upper"), dict) else {}
            stats = row.get("cnt_info") if isinstance(row.get("cnt_info"), dict) else {}
            items.append(_item(
                bvid=bvid, title=row.get("title"), cover=row.get("cover"),
                author=upper.get("name"), mid=upper.get("mid"),
                duration=row.get("duration"),
                views=stats.get("play"), danmaku=stats.get("danmaku"),
                pubdate=row.get("pubtime") or row.get("ctime"),
            ))
        return {"items": items, "next": str(page + 1) if data.get("has_more") else None}

    def _history(self, cursor):
        max_token, view_at = "0", "0"
        if cursor:
            parts = cursor.split(",", 1)
            if len(parts) != 2:
                raise BrowseError("Invalid cursor")
            max_token, view_at = _digits(parts[0], "cursor"), _digits(parts[1], "cursor")
        data = self._data(
            "/x/web-interface/history/cursor?max=%s&view_at=%s&business=archive&ps=20"
            % (max_token, view_at)
        )
        items = []
        for row in data.get("list") or []:
            if not isinstance(row, dict):
                continue
            history = row.get("history") if isinstance(row.get("history"), dict) else {}
            bvid = history.get("bvid") or ""
            if not _BVID.match(bvid):
                continue
            items.append(_item(
                bvid=bvid, title=row.get("title"), cover=row.get("cover"),
                author=row.get("author_name"), mid=row.get("author_mid"),
                duration=row.get("duration"), progress=row.get("progress"),
                viewed_at=row.get("view_at"), page=_count(history.get("page")),
            ))
        nxt = None
        point = data.get("cursor") if isinstance(data.get("cursor"), dict) else {}
        if items and point.get("max") is not None and point.get("view_at") is not None:
            nxt = "%s,%s" % (point.get("max"), point.get("view_at"))
        return {"items": items, "next": nxt}

    def _related(self, bvid):
        bvid = (bvid or "").strip()
        if not _BVID.match(bvid):
            raise BrowseError("Invalid bvid")
        payload = self._call("/x/web-interface/archive/related?bvid=" + quote(bvid))
        if payload.get("code") != 0:
            raise BrowseUnavailable("bilibili code %s" % payload.get("code"))
        rows = payload.get("data")
        items = []
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            candidate = row.get("bvid") or ""
            if not _BVID.match(candidate):
                continue
            owner = row.get("owner") if isinstance(row.get("owner"), dict) else {}
            stat = row.get("stat") if isinstance(row.get("stat"), dict) else {}
            items.append(_item(
                bvid=candidate, title=row.get("title"), cover=row.get("pic"),
                author=owner.get("name"), mid=owner.get("mid"),
                duration=row.get("duration"),
                views=stat.get("view"), danmaku=stat.get("danmaku"), likes=stat.get("like"),
                pubdate=row.get("pubdate"),
                vertical=_is_vertical(row.get("dimension")),
            ))
        return {"items": items, "next": None}

    def _search(self, cursor, q):
        keyword = (q or "").strip()
        if not keyword:
            raise BrowseError("Missing query")
        page = int(_digits(cursor or "1", "cursor"))
        if page < 1:
            page = 1
        data = self._data(
            "/x/web-interface/search/type?search_type=video&keyword=%s&page=%d"
            % (quote(keyword), page)
        )
        rows = data.get("result")
        items = []
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            bvid = row.get("bvid") or ""
            if not _BVID.match(bvid):
                continue
            items.append(_item(
                bvid=bvid, title=row.get("title"), cover=row.get("pic"),
                author=row.get("author"), mid=row.get("mid"),
                duration=row.get("duration"),
                views=row.get("play"), danmaku=row.get("video_review"), likes=row.get("like"),
                pubdate=row.get("pubdate"),
            ))
        total = data.get("numPages") or 0
        nxt = str(page + 1) if isinstance(total, int) and page < total else None
        return {"items": items, "next": nxt}

    # ----- author space -----------------------------------------------------
    def _author_arcs(self, mid, cursor, keyword):
        page = int(_digits(cursor or "1", "cursor"))
        if page < 1:
            page = 1
        params = {"mid": mid, "ps": 30, "pn": page, "order": "pubdate", "platform": "web"}
        keyword = (keyword or "").strip()
        if keyword:
            params["keyword"] = keyword
        data = self._signed_data("/x/space/wbi/arc/search", params)
        listing = data.get("list") if isinstance(data.get("list"), dict) else {}
        rows = listing.get("vlist") if isinstance(listing.get("vlist"), list) else []
        items = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            bvid = row.get("bvid") or ""
            if not _BVID.match(bvid):
                continue
            items.append(_item(
                bvid=bvid, title=row.get("title"), cover=row.get("pic"),
                author=row.get("author"), mid=row.get("mid"),
                duration=row.get("length"),
                views=row.get("play"), danmaku=row.get("review"),
                pubdate=row.get("created"),
            ))
        page_info = data.get("page") if isinstance(data.get("page"), dict) else {}
        total = page_info.get("count")
        nxt = str(page + 1) if isinstance(total, int) and page * 30 < total else None
        return {"items": items, "next": nxt}

    def _author_sets(self, mid):
        data = self._data(
            "/x/polymer/web-space/seasons_series_list?mid=%s&page_num=1&page_size=20" % quote(mid)
        )
        lists = data.get("items_lists") if isinstance(data.get("items_lists"), dict) else {}
        sets = []
        for kind, field, id_field in (
            ("season", "seasons_list", "season_id"),
            ("series", "series_list", "series_id"),
        ):
            for row in lists.get(field) or []:
                if not isinstance(row, dict):
                    continue
                meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
                ident = meta.get(id_field)
                if ident is None:
                    continue
                sets.append({
                    "type": kind,
                    "id": str(ident),
                    "title": _clean(meta.get("name") or meta.get("title") or ""),
                    "count": _count(meta.get("total")) or 0,
                    "cover": _cover(meta.get("cover")),
                })
        return {"sets": sets, "items": [], "next": None}

    def _author_set(self, mid, set_id, cursor):
        raw = str(set_id or "").strip()
        kind, _, ident = raw.partition(":")
        ident = _digits(ident, "set")
        page = int(_digits(cursor or "1", "cursor"))
        if page < 1:
            page = 1
        if kind == "season":
            data = self._data(
                "/x/polymer/web-space/seasons_archives_list?mid=%s&season_id=%s&page_num=%d&page_size=30&sort_reverse=false"
                % (quote(mid), ident, page)
            )
        elif kind == "series":
            data = self._data(
                "/x/series/archives?mid=%s&series_id=%s&only_normal=true&sort=desc&pn=%d&ps=30"
                % (quote(mid), ident, page)
            )
        else:
            raise BrowseError("Invalid set")
        rows = data.get("archives")
        page_info = data.get("page") if isinstance(data.get("page"), dict) else {}
        total = page_info.get("total")
        items = []
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            bvid = row.get("bvid") or ""
            if not _BVID.match(bvid):
                continue
            stat = row.get("stat") if isinstance(row.get("stat"), dict) else {}
            items.append(_item(
                bvid=bvid, title=row.get("title"), cover=row.get("pic"),
                duration=row.get("duration"),
                views=stat.get("view"), danmaku=stat.get("danmaku"),
                pubdate=row.get("pubdate") or row.get("ctime"),
            ))
        nxt = str(page + 1) if isinstance(total, int) and page * 30 < total else None
        return {"items": items, "next": nxt}

    # ----- video metadata (playing panel) -----------------------------------
    def video(self, bvid):
        """Normalised view metadata: title, description, topics/tags, pages."""
        return self._video_meta(bvid)

    def _video_meta(self, bvid):
        bvid = (bvid or "").strip() if isinstance(bvid, str) else ""
        if not _BVID.match(bvid):
            raise BrowseError("Invalid bvid")
        cached = self._videos.get(bvid)
        if cached is not None:
            return cached
        payload = self._call("/x/web-interface/view/detail?bvid=" + quote(bvid))
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        view = data.get("View") if isinstance(data.get("View"), dict) else None
        tags = data.get("Tags") if isinstance(data.get("Tags"), list) else []
        if payload.get("code") != 0 or not view:
            view = self._data("/x/web-interface/view?bvid=" + quote(bvid))
            tags = []
        owner = view.get("owner") if isinstance(view.get("owner"), dict) else {}
        stat = view.get("stat") if isinstance(view.get("stat"), dict) else {}
        pages = []
        for row in view.get("pages") or []:
            if not isinstance(row, dict):
                continue
            pages.append({
                "cid": str(row.get("cid") or ""),
                "page": _count(row.get("page")) or (len(pages) + 1),
                "part": _clean(row.get("part"))[:200],
                "duration": _seconds(row.get("duration")),
            })
        meta = {
            "bvid": bvid,
            "aid": _count(view.get("aid")),
            "cid": str(view.get("cid") or ""),
            "title": _clean(view.get("title"))[:300],
            "desc": _clean(view.get("desc"))[:4000],
            "cover": _cover(view.get("pic")),
            "duration": _seconds(view.get("duration")),
            "pubdate": _epoch(view.get("pubdate")),
            "tname": _clean(view.get("tname") or view.get("tname_v2") or "")[:40],
            "owner": {
                "name": _clean(owner.get("name"))[:80],
                "mid": _mid(owner.get("mid")),
                "face": _cover(owner.get("face")),
            },
            "stat": {
                "view": _count(stat.get("view")),
                "danmaku": _count(stat.get("danmaku")),
                "reply": _count(stat.get("reply")),
                "like": _count(stat.get("like")),
                "favorite": _count(stat.get("favorite")),
                "coin": _count(stat.get("coin")),
                "share": _count(stat.get("share")),
            },
            "pages": pages,
            "tags": [
                {"id": _mid(tag.get("tag_id")), "name": _clean(tag.get("tag_name"))[:60]}
                for tag in tags if isinstance(tag, dict) and tag.get("tag_name")
            ][:30],
            "topics": _topics_from(view.get("dynamic")),
        }
        self._videos[bvid] = meta
        while len(self._videos) > VIDEO_CACHE_SIZE:
            self._videos.pop(next(iter(self._videos)))
        return meta

    def comments(self, bvid, *, sort="hot", cursor=""):
        """Comment page: sort=hot (最热) or new (最新); cursor is the API offset."""
        if sort not in {"hot", "new"}:
            raise BrowseError("Invalid sort")
        meta = self._video_meta(bvid)
        aid = meta.get("aid")
        if not aid:
            raise BrowseUnavailable("video has no aid")
        cursor = cursor if isinstance(cursor, str) else ""
        if cursor and (len(cursor) > 600 or not re.fullmatch(r"[A-Za-z0-9+/=_-]+", cursor)):
            raise BrowseError("Invalid cursor")
        mode = 3 if sort == "hot" else 2
        path = "/x/v2/reply/main?type=1&oid=%d&mode=%d&next=0&ps=20" % (aid, mode)
        if cursor:
            path += "&pagination_str=" + quote(json.dumps({"offset": cursor}, separators=(",", ":")))
        data = self._data(path)
        rows = data.get("replies") if isinstance(data.get("replies"), list) else []
        point = data.get("cursor") if isinstance(data.get("cursor"), dict) else {}
        nested = point.get("pagination_reply") if isinstance(point.get("pagination_reply"), dict) else {}
        next_offset = nested.get("next_offset") if isinstance(nested.get("next_offset"), str) else ""
        has_more = bool(next_offset) and not point.get("is_end", False)
        items = [view for view in (_reply_view(row) for row in rows) if view is not None]
        return {
            "sort": sort,
            "total": _count(point.get("all_count")) or 0,
            "items": items,
            "next": next_offset if has_more else None,
        }

    def replies(self, bvid, root, *, cursor=""):
        """Nested replies (楼中楼) of one top-level comment."""
        meta = self._video_meta(bvid)
        aid = meta.get("aid")
        if not aid:
            raise BrowseUnavailable("video has no aid")
        root = str(root or "").strip()
        if not root.isdigit():
            raise BrowseError("Invalid root")
        page = int(_digits(cursor or "1", "cursor"))
        if page < 1:
            page = 1
        data = self._data(
            "/x/v2/reply/reply?type=1&oid=%s&root=%s&ps=10&pn=%d" % (aid, root, page)
        )
        rows = data.get("replies") if isinstance(data.get("replies"), list) else []
        items = [view for view in (_reply_view(row, previews=0) for row in rows) if view is not None]
        info = data.get("page") if isinstance(data.get("page"), dict) else {}
        total = _count(info.get("count")) or 0
        return {"root": root, "total": total, "items": items, "next": str(page + 1) if page * 10 < total else None}

    # ----- page settings (video autoplay / danmaku style) -------------------
    def settings(self):
        if self.settings_get is None:
            return {"ok": True, "available": False}
        try:
            data = self.settings_get()
        except Exception:
            return {"ok": True, "available": False}
        return {"ok": True, "available": True, **(data if isinstance(data, dict) else {})}

    def set_settings(self, payload):
        if self.settings_set is None:
            return {"ok": False, "state": "unavailable", "available": False}
        if not isinstance(payload, dict):
            raise BrowseError("Invalid settings")
        try:
            data = self.settings_set(payload)
        except ValueError as exc:
            raise BrowseError(str(exc) or "Invalid settings")
        except OSError:
            return {"ok": False, "state": "write-failed"}
        return {"ok": True, "available": True, **(data if isinstance(data, dict) else {})}

    # ----- resume position (Bilibili's own record) --------------------------
    def resume_point(self, bvid, page=1):
        """Seconds Bilibili's web player would resume this video / part at (0 = start).

        Reads the account's progress through /x/player/wbi/v2 - the same response the
        web player uses for "continue watching" - so a position saved from another
        device is honoured even if PotPlayer never played the video.
        """
        bvid = (bvid or "").strip() if isinstance(bvid, str) else ""
        if not _BVID.match(bvid):
            raise BrowseError("Invalid bvid")
        if isinstance(page, bool):
            raise BrowseError("Invalid page")
        try:
            page = int(page)
        except (TypeError, ValueError):
            raise BrowseError("Invalid page") from None
        if page < 1:
            raise BrowseError("Invalid page")
        meta = self._video_meta(bvid)
        cid, duration = "", None
        for row in (meta.get("pages") or []):
            if row.get("page") == page:
                cid, duration = str(row.get("cid") or ""), row.get("duration")
                break
        if not cid:
            return {"seconds": 0, "page": page, "duration": None}
        aid = meta.get("aid")
        if not aid:
            return {"seconds": 0, "page": page, "duration": duration}
        data = self._signed_data("/x/player/wbi/v2", {"aid": aid, "cid": cid})
        seconds = resume_seconds(data.get("last_play_time"), data.get("last_play_cid"), cid, duration)
        return {"seconds": seconds, "page": page, "duration": duration}

    # ----- playback relay -------------------------------------------------
    def play_url(self, url):
        if not isinstance(url, str) or not url.startswith(_VIDEO_PREFIX):
            raise BrowseError("Unsupported url")
        if any(ch.isspace() for ch in url) or len(url) > 512:
            raise BrowseError("Unsupported url")
        bvid, page = _video_ref(url)
        if self.play is None:
            raise BrowseUnavailable("playback helper unavailable")
        with self._play_lock:
            code, status = self.play(url)
        status = status if isinstance(status, dict) else {}
        ok = code == 0
        if ok:
            self._ready_at = self.clock()
            self._ready_url = url
            self._play = {"bvid": bvid, "page": page, "at": self._ready_at}
        result = {
            "ok": ok,
            "state": status.get("state") or ("ready" if ok else "error"),
            "sync": status.get("sync"),
        }
        if "danmaku" in status:
            result["danmaku"] = status.get("danmaku")
        return result

    # ----- playback confirmation -----------------------------------------
    def playback_signal(self):
        """Epoch seconds of the last subtitle request from PotPlayer, or None.

        PotPlayer's Bilibili parser requests the danmaku/subtitle file from the
        local danmaku service as soon as it starts a video, so that request is
        the signal that playback actually began.
        """
        if self.state_dir is None:
            return None
        path = self.state_dir / PLAYBACK_STATE_NAME
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError:
            return None
        try:
            payload = json.loads(raw)
            value = float(payload.get("at"))
        except (ValueError, TypeError, AttributeError):
            return None
        return value if value > 0 else None

    def _page_info(self, bvid, page):
        """(duration seconds, number of pages) of the playing video, when known."""
        try:
            meta = self._video_meta(bvid)
        except Exception:
            return None, None
        pages = meta.get("pages") or []
        for item in pages:
            if item.get("page") == page and item.get("duration"):
                return item["duration"], (len(pages) or None)
        return (meta.get("duration") or None), (len(pages) or None)

    def play_status(self):
        """Playback state of the most recent play request.

        ``playing`` turns true when PotPlayer asks for the subtitle file after
        the request; ``ended`` is a best-effort estimate: the page duration
        counted from that moment (pausing or seeking makes it approximate).
        """
        ready = self._ready_at
        info = self._play if isinstance(self._play, dict) else {}
        if ready is None:
            return {"ok": True, "playing": False, "pending": False, "elapsed": None,
                    "bvid": None, "page": None, "page_count": None, "duration": None, "started_at": None, "ended": False}
        now = self.clock()
        elapsed = max(0.0, now - ready)
        signal = self.playback_signal()
        started = signal is not None and signal >= ready - 1.0
        duration = None
        page_count = None
        if started and info.get("bvid"):
            duration, page_count = self._page_info(info.get("bvid"), info.get("page") or 1)
        ended = bool(started and duration and (now - signal) >= duration + ENDED_SLACK)
        playing = bool(started and not ended)
        return {
            "ok": True,
            "playing": playing,
            "pending": not playing,
            "elapsed": round(elapsed, 3),
            "bvid": info.get("bvid"),
            "page": info.get("page"),
            "page_count": page_count,
            "duration": duration,
            "started_at": signal if started else None,
            "ended": ended,
        }

    def login_now(self):
        if self.login is None:
            raise BrowseUnavailable("login helper unavailable")
        with self._play_lock:
            code, status = self.login()
        status = status if isinstance(status, dict) else {}
        return {"ok": code == 0, "state": status.get("state") or ("ready" if code == 0 else "error")}

    def logout_now(self):
        """Forget the local session: vault record, PotPlayer cookie and profile."""
        if self.logout is None:
            raise BrowseUnavailable("logout helper unavailable")
        with self._play_lock:
            code, status = self.logout()
        status = status if isinstance(status, dict) else {}
        return {"ok": code == 0, "state": status.get("state") or ("logged-out" if code == 0 else "error")}

    # ----- list window preferences (auto scale) ------------------------------
    def window_state(self):
        """Current window-following preference and whether it can be changed."""
        if self.window is None:
            return {"ok": True, "available": False, "auto_scale": False}
        try:
            return {"ok": True, "available": True, "auto_scale": bool(self.window.get_auto_scale())}
        except Exception:
            return {"ok": True, "available": False, "auto_scale": False}

    def set_window_auto_scale(self, value):
        if not isinstance(value, bool):
            raise BrowseError("Invalid auto_scale")
        if self.window is None:
            return {"ok": False, "state": "unavailable", "available": False, "auto_scale": False}
        try:
            self.window.set_auto_scale(value)
            return {"ok": True, "available": True, "auto_scale": bool(self.window.get_auto_scale())}
        except Exception:
            return {"ok": False, "state": "unavailable", "available": False, "auto_scale": False}

    # ----- in-page QR login ------------------------------------------------
    def login_qr_start(self):
        if self.login_qr is None:
            raise BrowseUnavailable("login helper unavailable")
        return self._qr_view(self.login_qr.start())

    def login_qr_poll(self):
        if self.login_qr is None:
            raise BrowseUnavailable("login helper unavailable")
        return self._qr_view(self.login_qr.poll())

    def login_qr_cancel(self):
        if self.login_qr is not None:
            try:
                self.login_qr.cancel()
            except Exception:
                pass
        return {"ok": True, "state": "cancelled"}

    @staticmethod
    def _qr_view(result):
        result = result if isinstance(result, dict) else {}
        state = result.get("state") or "waiting"
        view = {"ok": state != "error", "state": state, "message": result.get("message") or ""}
        png = result.get("png")
        if isinstance(png, (bytes, bytearray)) and png:
            view["png"] = "data:image/png;base64," + base64.b64encode(bytes(png)).decode("ascii")
        return view


class BrowseHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False
    allow_reuse_port = False

    def __init__(self, address, service, *, idle_timeout, max_lifetime, clock=time.monotonic,
                 watch_process=None, watch=None, keeper=None):
        self.service = service
        self.idle_timeout = float(idle_timeout)
        self.max_lifetime = float(max_lifetime)
        self.clock = clock
        self.started_at = clock()
        self.last_activity = self.started_at
        self.watch_process = watch_process
        self.watch = watch or process_running
        # Optional GeometryKeeper for PotPlayer's list window (Windows only).
        self.keeper = keeper
        super().__init__(address, BrowseRequestHandler)

    def get_request(self):
        self.last_activity = self.clock()
        return super().get_request()


class BrowseRequestHandler(BaseHTTPRequestHandler):
    server_version = "BiliSessionRelayBrowse/1"

    def log_message(self, format, *args):
        return

    def _send(self, code, body=b"", content_type="application/json; charset=utf-8", head=False, cache=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache or "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if not head:
            try:
                self.wfile.write(body)
            except OSError:
                pass

    def _json(self, code, payload, head=False):
        self._send(code, json.dumps(payload, ensure_ascii=False), head=head)

    def _host_ok(self):
        host = (self.headers.get("Host") or "").strip().lower()
        port = self.server.server_address[1]
        return host in {"127.0.0.1:%d" % port, "localhost:%d" % port, "127.0.0.1", "localhost"}

    def do_HEAD(self):
        self._handle_get(head=True)

    def do_GET(self):
        self._handle_get(head=False)

    def _handle_get(self, head):
        if not self._host_ok():
            self._json(403, {"ok": False, "state": "forbidden"}, head)
            return
        parsed = urlsplit(self.path)
        if parsed.path in {"/", "/index.html"}:
            try:
                page = self.server.service.page_path.read_text(encoding="utf-8")
            except OSError:
                self._json(500, {"ok": False, "state": "page-missing"}, head)
                return
            self._send(200, page, "text/html; charset=utf-8", head)
            return
        if parsed.path == "/health":
            self._json(200, {"ok": True, "service": SERVICE_NAME, "version": SERVICE_VERSION}, head)
            return
        if parsed.path == "/api/ping":
            self._json(200, {"ok": True}, head)
            return
        if parsed.path == "/api/play-status":
            try:
                self._json(200, self.server.service.play_status(), head)
            except Exception:
                self._json(500, {"ok": False, "state": "internal-error"}, head)
            return
        if parsed.path == "/api/login/qr":
            try:
                self._json(200, self.server.service.login_qr_poll(), head)
            except BrowseUnavailable as exc:
                self._json(502, {"ok": False, "state": "unavailable", "detail": str(exc)}, head)
            except Exception:
                self._json(500, {"ok": False, "state": "internal-error"}, head)
            return
        if parsed.path == "/api/window":
            try:
                self._json(200, self.server.service.window_state(), head)
            except Exception:
                self._json(500, {"ok": False, "state": "internal-error"}, head)
            return
        if parsed.path == "/api/settings":
            try:
                self._json(200, self.server.service.settings(), head)
            except Exception:
                self._json(500, {"ok": False, "state": "internal-error"}, head)
            return
        if parsed.path == "/api/resume":
            query = parse_qs(parsed.query, keep_blank_values=True)
            page = (query.get("page") or ["1"])[0] or "1"
            try:
                if not page.isdigit():
                    raise BrowseError("Invalid page")
                payload = self.server.service.resume_point((query.get("bvid") or [""])[0], int(page))
                self._json(200, {"ok": True, **payload}, head)
            except BrowseError as exc:
                self._json(400, {"ok": False, "state": "bad-request", "detail": str(exc)}, head)
            except BrowseUnavailable as exc:
                self._json(502, {"ok": False, "state": "unavailable", "detail": str(exc)}, head)
            except Exception:
                self._json(500, {"ok": False, "state": "internal-error"}, head)
            return
        if parsed.path in {"/api/video", "/api/comments", "/api/replies"}:
            query = parse_qs(parsed.query, keep_blank_values=True)

            def first(name):
                values = query.get(name)
                return values[0] if values else ""

            try:
                if parsed.path == "/api/video":
                    payload = {"video": self.server.service.video(first("bvid"))}
                elif parsed.path == "/api/comments":
                    payload = self.server.service.comments(
                        first("bvid"), sort=first("sort") or "hot", cursor=first("cursor"))
                else:
                    payload = self.server.service.replies(first("bvid"), first("root"), cursor=first("cursor"))
                self._json(200, {"ok": True, **payload}, head)
            except BrowseError as exc:
                self._json(400, {"ok": False, "state": "bad-request", "detail": str(exc)}, head)
            except BrowseUnavailable as exc:
                self._json(502, {"ok": False, "state": "unavailable", "detail": str(exc)}, head)
            except Exception:
                self._json(500, {"ok": False, "state": "internal-error"}, head)
            return
        if parsed.path.startswith("/icons/"):
            raw_name = parsed.path[len("/icons/"):]
            name = raw_name[:-4] if raw_name.endswith(".svg") else raw_name
            if name == browse_icons.BRAND_NAME:
                raw, ctype = browse_icons.brand_icon(self.server.service.icon_dir)
                self._send(200, raw, ctype, head, cache="max-age=86400")
                return
            svg = browse_icons.glyph(name)
            if svg is not None:
                # Glyphs change with the code, not with the URL history: never let a
                # cached copy outlive the running service (the page still adds ?r=).
                self._send(200, svg, "image/svg+xml", head, cache="no-store")
                return
            self._json(404, {"ok": False, "state": "not-found"}, head)
            return
        if parsed.path == "/api/session":
            try:
                payload = self.server.service.session()
                self._json(200, {"ok": True, **payload}, head)
            except BrowseUnavailable as exc:
                self._json(502, {"ok": False, "state": "unavailable", "detail": str(exc)}, head)
            except Exception:
                self._json(500, {"ok": False, "state": "internal-error"}, head)
            return
        if parsed.path == "/api/feed":
            query = parse_qs(parsed.query, keep_blank_values=True)

            def first(name):
                values = query.get(name)
                return values[0] if values else ""

            try:
                payload = self.server.service.feed(
                    first("kind"), cursor=first("cursor"), q=first("q"),
                    folder=first("folder"), bvid=first("bvid"),
                    mid=first("mid"), set_id=first("set"),
                    vertical=first("vertical") in {"1", "true", "yes"},
                )
                self._json(200, {"ok": True, **payload}, head)
            except BrowseError as exc:
                self._json(400, {"ok": False, "state": "bad-request", "detail": str(exc)}, head)
            except BrowseUnavailable as exc:
                self._json(502, {"ok": False, "state": "unavailable", "detail": str(exc)}, head)
            except Exception:
                self._json(500, {"ok": False, "state": "internal-error"}, head)
            return
        self._json(404, {"ok": False, "state": "not-found"}, head)

    def do_POST(self):
        if not self._host_ok():
            self._json(403, {"ok": False, "state": "forbidden"})
            return
        parsed = urlsplit(self.path)
        if parsed.path not in {"/api/play", "/api/login", "/api/login/qr", "/api/login/qr/cancel", "/api/logout", "/api/window", "/api/settings"}:
            self._json(404, {"ok": False, "state": "not-found"})
            return
        content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if content_type != "application/json":
            self._json(403, {"ok": False, "state": "forbidden"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > 65536:
            self._json(400, {"ok": False, "state": "bad-request"})
            return
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"ok": False, "state": "bad-request"})
            return
        if not isinstance(body, dict):
            self._json(400, {"ok": False, "state": "bad-request"})
            return
        try:
            if parsed.path == "/api/play":
                self._json(200, self.server.service.play_url(body.get("url")))
            elif parsed.path == "/api/login":
                self._json(200, self.server.service.login_now())
            elif parsed.path == "/api/login/qr":
                self._json(200, self.server.service.login_qr_start())
            elif parsed.path == "/api/login/qr/cancel":
                self._json(200, self.server.service.login_qr_cancel())
            elif parsed.path == "/api/window":
                self._json(200, self.server.service.set_window_auto_scale(body.get("auto_scale")))
            elif parsed.path == "/api/settings":
                self._json(200, self.server.service.set_settings(body))
            else:
                self._json(200, self.server.service.logout_now())
        except BrowseError as exc:
            self._json(400, {"ok": False, "state": "bad-request", "detail": str(exc)})
        except BrowseUnavailable as exc:
            self._json(502, {"ok": False, "state": "unavailable", "detail": str(exc)})
        except Exception:
            self._json(500, {"ok": False, "state": "internal-error"})


def make_server(port=DEFAULT_PORT, *, service, idle_timeout=DEFAULT_IDLE_TIMEOUT,
                max_lifetime=DEFAULT_MAX_LIFETIME, host=DEFAULT_HOST, clock=time.monotonic,
                watch_process=None, watch=None, keeper=None):
    return BrowseHTTPServer((host, int(port)), service, idle_timeout=idle_timeout,
                            max_lifetime=max_lifetime, clock=clock,
                            watch_process=watch_process, watch=watch, keeper=keeper)


WATCH_INTERVAL = 5.0


def watch_expired(server, state, now):
    """Return True when the watched process is gone. *state* is a one-item list."""
    if not getattr(server, "watch_process", None):
        return False
    if now - state[0] < WATCH_INTERVAL:
        return False
    state[0] = now
    return not server.watch(server.watch_process)


def serve_until_idle(server):
    """Serve requests until the idle timeout, max lifetime or watched process exit.

    While a watched process (PotPlayer) is alive, the idle timeout is ignored:
    the panel may be closed for a long time between F8 presses. A max_lifetime
    of 0 or less means unlimited, so the watch alone decides the lifetime.
    """
    server.timeout = 0.5
    watch_state = [float("-inf")]
    watched = bool(getattr(server, "watch_process", None))
    try:
        while True:
            keeper = getattr(server, "keeper", None)
            if keeper is not None:
                try:
                    keeper.tick()
                except Exception:
                    pass
            now = server.clock()
            if watch_expired(server, watch_state, now):
                break
            if not watched and now - server.last_activity >= server.idle_timeout:
                break
            if server.max_lifetime > 0 and now - server.started_at >= server.max_lifetime:
                break
            server.timeout = max(0.05, min(0.5, server.idle_timeout, server.max_lifetime))
            server.handle_request()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def health_payload(port, timeout=0.6):
    try:
        with _OPENER.open(server_url(port) + "/health", timeout=timeout) as response:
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


def _windows_process_paths():
    """Return full image paths of running processes (Windows only)."""
    if os.name != "nt":
        return []
    import ctypes
    from ctypes import wintypes
    try:
        psapi = ctypes.WinDLL("psapi")
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    except OSError:
        return []
    count_max = 4096
    array = (wintypes.DWORD * count_max)()
    needed = wintypes.DWORD()
    if not psapi.EnumProcesses(array, ctypes.sizeof(array), ctypes.byref(needed)):
        return []
    count = min(count_max, needed.value // ctypes.sizeof(wintypes.DWORD))
    paths = []
    for index in range(count):
        pid = array[index]
        if not pid:
            continue
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            continue
        try:
            buf = ctypes.create_unicode_buffer(520)
            size = wintypes.DWORD(len(buf))
            if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                paths.append(buf.value)
        finally:
            kernel32.CloseHandle(handle)
    return paths


def process_running(name):
    """True when a process whose image file name equals *name* exists.

    Used to keep the transient page service alive only while PotPlayer runs.
    Non-Windows platforms report True so the watcher never stops the server.
    """
    if os.name != "nt":
        return True
    wanted = os.path.basename(str(name)).lower()
    for path in _windows_process_paths():
        if os.path.basename(path).lower() == wanted:
            return True
    return False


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


def ensure_server(port=DEFAULT_PORT, *, base=None, idle_timeout=DEFAULT_IDLE_TIMEOUT,
                  max_lifetime=DEFAULT_MAX_LIFETIME, spawn=None, health_fn=None,
                  startup_timeout=6.0, watch_process=None):
    """Return a healthy browse server URL, starting a transient one if needed."""
    port = int(port)
    if not 1 <= port <= 65535:
        raise BrowseServerError("Invalid port")
    health_fn = health_fn or is_healthy
    spawn = spawn or subprocess.Popen
    if health_fn(port):
        return {"url": server_url(port), "port": port, "started": False}
    if not _port_available(port):
        raise BrowseServerError("Port is used by another process")
    entry = Path(__file__).resolve().parents[1] / "tools" / "browse_server.py"
    command = [
        _windowless_python(), str(entry),
        "--port", str(port),
        "--idle-timeout", str(float(idle_timeout)),
        "--max-lifetime", str(float(max_lifetime)),
    ]
    if base is not None:
        command += ["--base", str(base)]
    if watch_process:
        command += ["--watch-process", str(watch_process)]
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
        raise BrowseServerError("Could not start browse server") from None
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
    raise BrowseServerError("Browse server did not become healthy")
