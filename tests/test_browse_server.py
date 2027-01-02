"""Offline tests for the transient loopback browse page service."""
import json
import os
import threading
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from relay.browse_server import BrowseService, make_server, serve_until_idle

OPENER = build_opener(ProxyHandler({}))
COOKIE = "SESSDATA=fake; bili_jct=fake"


def get(url, headers=None):
    request = Request(url, headers=headers or {})
    try:
        with OPENER.open(request, timeout=5) as response:
            return response.status, response.headers, response.read()
    except HTTPError as error:
        return error.code, error.headers, error.read()


def get_json(url, headers=None):
    status, headers, body = get(url, headers)
    return status, json.loads(body)


def post_json(url, payload, headers=None):
    request = Request(
        url, data=json.dumps(payload).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    try:
        with OPENER.open(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except HTTPError as error:
        return error.code, json.loads(error.read())


class FakeApi:
    def __init__(self):
        self.calls = []

    def __call__(self, url, cookie):
        self.calls.append((url, cookie))
        if url.endswith("/x/web-interface/nav"):
            return {"code": 0, "data": {
                "isLogin": True, "uname": "tester", "mid": 42,
                "face": "https://i0.hdslb.com/bfs/face/x.jpg",
                "level_info": {"current_level": 5},
                "vipStatus": 1, "vip_label": {"text": "年度大会员"}, "money": 123.5,
                "wbi_img": {
                    "img_url": "https://i0.hdslb.com/bfs/wbi/7cd084941338484aae1ad9425b840770.png",
                    "sub_url": "https://i0.hdslb.com/bfs/wbi/4932caff0ff746eab6f01bf08b70ac40.png",
                },
            }}
        if "/x/web-interface/index/top/feed/rcmd" in url:
            return {"code": 0, "data": {"item": [
                {"bvid": "BV1Fake00001", "title": "alpha", "pic": "http://i0.hdslb.com/bfs/archive/a.jpg",
                 "duration": 61, "owner": {"name": "up1", "mid": 7}, "stat": {"view": 100, "danmaku": 5, "like": 2000},
                 "pubdate": 1700000000, "is_followed": 0, "rcmd_reason": {"reason_type": 0}},
                {"bvid": "", "title": "ad", "goto": "ad"},
                {"bvid": "BV1Fake00002", "title": "beta", "pic": "//i0.hdslb.com/bfs/archive/b.jpg",
                 "duration": 122, "owner": {"name": "up2", "mid": 8}, "stat": {},
                 "pubdate": 1700000100, "is_followed": 1, "rcmd_reason": {"reason_type": 1}},
                {"bvid": "BV1Fake00003", "title": "gamma", "pic": "http://i0.hdslb.com/bfs/archive/c.jpg",
                 "duration": 30, "owner": {"name": "up3", "mid": 9},
                 "stat": {"view": 123456, "danmaku": 42, "like": 26000},
                 "pubdate": 1700000200, "is_followed": 0, "rcmd_reason": {"reason_type": 3, "content": "2.6万点赞"}},
            ]}}
        if "/x/polymer/web-dynamic/v1/feed/all" in url:
            return {"code": 0, "data": {"has_more": True, "offset": 1234567890, "items": [
                {"modules": {
                    "module_author": {"name": "up9", "mid": 9, "pub_ts": "1700000300"},
                    "module_dynamic": {"major": {"archive": {
                        "bvid": "BV1Fake00002", "title": "dyn", "cover": "http://i0.hdslb.com/c.jpg",
                        "duration_text": "04:05", "stat": {"play": "1234", "danmaku": "12"}}}},
                }},
            ]}}
        if "/x/v3/fav/folder/created/list-all" in url:
            return {"code": 0, "data": {"list": [{"id": 555, "title": "默认收藏夹", "media_count": 2}]}}
        if "/x/v3/fav/resource/list" in url:
            if "keyword=kw" in url:
                return {"code": 0, "data": {"has_more": False, "medias": [
                    {"bvid": "BV1Fake00002", "title": "fav match", "cover": "http://i0.hdslb.com/d2.jpg",
                     "duration": 30, "pubtime": 1700000400, "upper": {"name": "up7", "mid": 7},
                     "cnt_info": {"play": 10, "danmaku": 1}},
                ]}}
            return {"code": 0, "data": {"has_more": False, "medias": [
                {"bvid": "BV1Fake00001", "title": "fav one", "cover": "http://i0.hdslb.com/d.jpg",
                 "duration": 90, "pubtime": 1700000400, "ctime": 1700000401,
                 "upper": {"name": "up7", "mid": 7},
                 "cnt_info": {"play": 50000, "danmaku": 20}},
            ]}}
        if "/x/web-interface/history/cursor" in url:
            return {"code": 0, "data": {"cursor": {"max": 111, "view_at": 222}, "list": [
                {"title": "h1", "cover": "http://i0.hdslb.com/e.jpg", "duration": 200, "progress": 50,
                 "author_name": "uph", "author_mid": 3, "view_at": 1700000500,
                 "history": {"bvid": "BV1Fake00002"}},
                {"title": "no bvid", "history": {}},
            ]}}
        if "/x/web-interface/archive/related" in url:
            return {"code": 0, "data": [
                {"bvid": "BV1Fake00001", "title": "r1", "pic": "http://i0.hdslb.com/f.jpg",
                 "duration": 33, "owner": {"name": "upr", "mid": 1},
                 "stat": {"view": 9, "danmaku": 1, "like": 3}, "pubdate": 1700000900},
            ]}
        if "/x/player/pagelist" in url:
            if "BV1Fake00001" in url:
                return {"code": 0, "data": [{"dimension": {"width": 1920, "height": 1080, "rotate": 0}}]}
            if "BV1Fake00002" in url:
                return {"code": 0, "data": [{"dimension": {"width": 1080, "height": 1920, "rotate": 0}}]}
            if "BV1Fake00003" in url:
                return {"code": 0, "data": [{"dimension": {"width": 1920, "height": 1080, "rotate": 0}}]}
            return {"code": 0, "data": [{}]}
        if "/x/web-interface/search/type" in url:
            return {"code": 0, "data": {"numPages": 3, "result": [
                {"bvid": "BV1Fake00001", "title": '<em class="keyword">test</em> video',
                 "pic": "//i0.hdslb.com/g.jpg", "author": "ups", "mid": 5, "duration": "12:34",
                 "play": 123, "video_review": 7, "like": 45, "pubdate": 1700001000},
            ]}}
        if "/x/space/wbi/arc/search" in url:
            if "keyword=kw" in url:
                return {"code": 0, "data": {"list": {"vlist": [
                    {"bvid": "BV1Fake00002", "title": "arc kw", "pic": "http://i0.hdslb.com/a2.jpg",
                     "length": "01:00", "created": 1700000650, "play": 1, "review": 0,
                     "author": "up1", "mid": 7},
                ]}, "page": {"pn": 1, "ps": 30, "count": 1}}}
            return {"code": 0, "data": {"list": {"vlist": [
                {"bvid": "BV1Fake00001", "title": "arc one", "pic": "http://i0.hdslb.com/a1.jpg",
                 "length": "12:34", "created": 1700000600, "play": 4321, "review": 12,
                 "author": "up1", "mid": 7},
            ]}, "page": {"pn": 1, "ps": 30, "count": 31}}}
        if "/x/polymer/web-space/seasons_series_list" in url:
            return {"code": 0, "data": {"items_lists": {
                "seasons_list": [{"meta": {"season_id": 777, "name": "合集·测试", "total": 2,
                                           "cover": "https://archive.biliimg.com/bfs/archive/s.jpg"}}],
                "series_list": [{"meta": {"series_id": 888, "name": "测试系列", "total": 1,
                                          "cover": "http://i0.hdslb.com/series.jpg"}}],
            }}}
        if "/x/polymer/web-space/seasons_archives_list" in url:
            return {"code": 0, "data": {"page": {"page_num": 1, "page_size": 30, "total": 1}, "archives": [
                {"bvid": "BV1Fake00001", "title": "season one", "pic": "http://i0.hdslb.com/s1.jpg",
                 "duration": 100, "pubdate": 1700000700, "stat": {"view": 9, "danmaku": 3}},
            ]}}
        if "/x/series/archives" in url:
            return {"code": 0, "data": {"page": {"num": 1, "size": 30, "total": 1}, "archives": [
                {"bvid": "BV1Fake00002", "title": "series one", "pic": "http://i0.hdslb.com/s2.jpg",
                 "duration": 200, "pubdate": 1700000800, "stat": {"view": 7}},
            ]}}
        raise AssertionError("unexpected url " + url)


class BrowseServerTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.api = FakeApi()
        self.played = []
        self.logins = []

        def play(url):
            self.played.append(url)
            return 0, {"state": "ready", "sync": "updated"}

        def login():
            self.logins.append(True)
            return 0, {"state": "ready"}

        self.service = BrowseService(
            cookie=lambda: COOKIE, play=play, login=login, fetch=self.api,
        )
        self.server = make_server(0, service=self.service, idle_timeout=10, max_lifetime=60)
        self.port = self.server.server_address[1]
        self.base = "http://127.0.0.1:%d" % self.port
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)
        self.tmp.cleanup()

    def test_health_page_and_ping(self):
        status, headers, body = get(self.base + "/health")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["service"], "bili-session-relay-browse")
        status, headers, body = get(self.base + "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        text = body.decode("utf-8")
        self.assertIn("Bilibili", text)
        self.assertIn("potPlayer.video-click", text)
        status, payload = get_json(self.base + "/api/ping")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])

    def test_session_ready_and_login_required(self):
        status, payload = get_json(self.base + "/api/session")
        self.assertEqual(status, 200)
        self.assertEqual(payload["state"], "ready")
        self.assertEqual(payload["uname"], "tester")
        self.assertEqual(payload["mid"], 42)
        self.assertEqual(payload["level"], 5)
        self.assertEqual(payload["vip"], "年度大会员")
        self.assertEqual(payload["coins"], 123.5)
        self.assertEqual(payload["face"], "https://i0.hdslb.com/bfs/face/x.jpg")
        offline = BrowseService(cookie=lambda: "", fetch=lambda url, cookie: {"code": -101, "message": "账号未登录"})
        self.assertEqual(offline.session(), {"state": "login-required"})

    def test_session_without_vip_or_coins_returns_empty_values(self):
        def api(url, cookie):
            return {"code": 0, "data": {
                "isLogin": True, "uname": "tester", "mid": 42, "face": "",
                "level_info": {"current_level": 2}, "vipStatus": 0, "vip_label": {"text": "年度大会员"},
            }}
        payload = BrowseService(cookie=lambda: "x", fetch=api).session()
        self.assertEqual(payload["vip"], "")
        self.assertIsNone(payload["coins"])
        self.assertEqual(payload["face"], "")
        self.assertEqual(payload["level"], 2)

    def test_home_feed_normalises_and_paginates(self):
        status, payload = get_json(self.base + "/api/feed?kind=home")
        self.assertEqual(status, 200)
        self.assertEqual(payload["next"], "2")
        items = payload["items"]
        self.assertEqual(len(items), 3)
        first = items[0]
        self.assertEqual(first["bvid"], "BV1Fake00001")
        self.assertEqual(first["url"], "https://www.bilibili.com/video/BV1Fake00001")
        self.assertEqual(first["title"], "alpha")
        self.assertEqual(first["cover"], "https://i0.hdslb.com/bfs/archive/a.jpg")
        self.assertEqual(first["author"], "up1")
        self.assertEqual(first["mid"], 7)
        self.assertEqual(first["duration"], 61)
        self.assertEqual(first["views"], 100)
        self.assertEqual(first["danmaku"], 5)
        self.assertEqual(first["likes"], 2000)
        self.assertEqual(first["pubdate"], 1700000000)
        self.assertEqual(first["tag"], "")
        self.assertEqual(items[1]["cover"], "https://i0.hdslb.com/bfs/archive/b.jpg")
        self.assertEqual(items[1]["tag"], "已关注")
        self.assertIsNone(items[1]["views"])
        self.assertEqual(items[2]["tag"], "2.6万点赞")
        self.assertEqual(items[2]["views"], 123456)
        self.assertEqual(items[2]["danmaku"], 42)
        self.assertTrue(all(cookie == COOKIE for _url, cookie in self.api.calls))
        self.assertTrue(any("fresh_idx=1" in url for url, _ in self.api.calls))

    def test_dynamic_feed_uses_offset_cursor(self):
        status, payload = get_json(self.base + "/api/feed?kind=dynamic")
        self.assertEqual(status, 200)
        self.assertEqual(payload["next"], "1234567890")
        item = payload["items"][0]
        self.assertEqual(item["bvid"], "BV1Fake00002")
        self.assertEqual(item["duration"], 245)
        self.assertEqual(item["author"], "up9")
        self.assertEqual(item["views"], 1234)
        self.assertEqual(item["danmaku"], 12)
        self.assertEqual(item["pubdate"], 1700000300)
        self.assertEqual(item["tag"], "")
        status, payload = get_json(self.base + "/api/feed?kind=dynamic&cursor=1234567890")
        self.assertEqual(status, 200)
        self.assertTrue(any("offset=1234567890" in url for url, _ in self.api.calls))

    def test_favorites_folders_and_listing(self):
        status, payload = get_json(self.base + "/api/feed?kind=favfolders")
        self.assertEqual(status, 200)
        self.assertEqual(payload["folders"], [{"id": "555", "title": "默认收藏夹", "count": 2}])
        status, payload = get_json(self.base + "/api/feed?kind=favorites&folder=555")
        self.assertEqual(status, 200)
        self.assertIsNone(payload["next"])
        self.assertEqual(payload["items"][0]["title"], "fav one")
        self.assertEqual(payload["items"][0]["views"], 50000)
        self.assertEqual(payload["items"][0]["danmaku"], 20)
        self.assertEqual(payload["items"][0]["pubdate"], 1700000400)
        self.assertEqual(payload["items"][0]["mid"], 7)
        self.assertTrue(any("media_id=555" in url for url, _ in self.api.calls))
        status, _payload = get_json(self.base + "/api/feed?kind=favorites")
        self.assertEqual(status, 400)
        # Searching inside a folder is the official favourites search.
        status, payload = get_json(self.base + "/api/feed?kind=favorites&folder=555&q=kw")
        self.assertEqual(status, 200)
        self.assertEqual(payload["items"][0]["title"], "fav match")
        self.assertTrue(any("keyword=kw" in url for url, _ in self.api.calls))

    def test_history_cursor_round_trip(self):
        status, payload = get_json(self.base + "/api/feed?kind=history")
        self.assertEqual(status, 200)
        self.assertEqual(payload["next"], "111,222")
        self.assertEqual(payload["items"][0]["progress"], 50)
        self.assertEqual(payload["items"][0]["bvid"], "BV1Fake00002")
        self.assertEqual(payload["items"][0]["viewed_at"], 1700000500)
        self.assertIsNone(payload["items"][0]["pubdate"])
        status, payload = get_json(self.base + "/api/feed?kind=history&cursor=111,222")
        self.assertEqual(status, 200)
        self.assertTrue(any("max=111&view_at=222" in url for url, _ in self.api.calls))
        status, _payload = get_json(self.base + "/api/feed?kind=history&cursor=bad")
        self.assertEqual(status, 400)

    def test_related_and_search(self):
        status, payload = get_json(self.base + "/api/feed?kind=related&bvid=BV1Fake00001")
        self.assertEqual(status, 200)
        self.assertEqual(payload["items"][0]["title"], "r1")
        self.assertEqual(payload["items"][0]["views"], 9)
        self.assertEqual(payload["items"][0]["danmaku"], 1)
        self.assertEqual(payload["items"][0]["pubdate"], 1700000900)
        self.assertIsNone(payload["next"])
        status, payload = get_json(self.base + "/api/feed?kind=search&q=test")
        self.assertEqual(status, 200)
        self.assertEqual(payload["next"], "2")
        item = payload["items"][0]
        self.assertEqual(item["title"], "test video")
        self.assertEqual(item["duration"], 754)
        self.assertEqual(item["cover"], "https://i0.hdslb.com/g.jpg")
        self.assertEqual(item["mid"], 5)
        self.assertEqual(item["views"], 123)
        self.assertEqual(item["danmaku"], 7)
        self.assertEqual(item["likes"], 45)
        self.assertEqual(item["pubdate"], 1700001000)
        status, _payload = get_json(self.base + "/api/feed?kind=search")
        self.assertEqual(status, 400)
        status, _payload = get_json(self.base + "/api/feed?kind=related&bvid=oops")
        self.assertEqual(status, 400)
        status, _payload = get_json(self.base + "/api/feed?kind=unknown")
        self.assertEqual(status, 400)
        status, _payload = get_json(self.base + "/api/feed?kind=favfolders&x=1")
        self.assertEqual(status, 200)

    def test_play_relays_only_after_a_successful_renewal(self):
        status, payload = post_json(self.base + "/api/play", {"url": "https://www.bilibili.com/video/BV1Fake00001"})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["state"], "ready")
        self.assertEqual(self.played, ["https://www.bilibili.com/video/BV1Fake00001"])
        status, payload = post_json(self.base + "/api/play", {"url": "https://evil.example/video/BV1Fake00001"})
        self.assertEqual(status, 400)
        self.assertEqual(len(self.played), 1)

    def test_login_endpoint_and_content_type_guard(self):
        status, payload = post_json(self.base + "/api/login", {})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(self.logins, [True])
        request = Request(
            self.base + "/api/play", data=b'{"url":"https://www.bilibili.com/video/BV1Fake00001"}',
            method="POST", headers={"Content-Type": "text/plain"},
        )
        with self.assertRaises(HTTPError) as caught:
            OPENER.open(request, timeout=5)
        self.assertEqual(caught.exception.code, 403)

    def test_host_header_guard(self):
        status, _headers, _body = get(self.base + "/api/ping", headers={"Host": "evil.example"})
        self.assertEqual(status, 403)

    def test_icons_endpoint_serves_glyphs_and_brand(self):
        status, headers, body = get(self.base + "/icons/home.svg")
        self.assertEqual(status, 200)
        self.assertIn("image/svg+xml", headers.get("Content-Type", ""))
        self.assertTrue(body.startswith(b"<svg"))
        # glyphs are never cached: a running service always answers with its own bytes
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        status, _headers, _body = get(self.base + "/icons/home")
        self.assertEqual(status, 200)
        status, _headers, _body = get(self.base + "/icons/nope")
        self.assertEqual(status, 404)
        # Brand icon: an image comes back (Bilibili favicon when the network
        # is reachable, built-in fallback glyph otherwise).
        status, headers, body = get(self.base + "/icons/bili")
        self.assertEqual(status, 200)
        self.assertTrue(headers.get("Content-Type", "").startswith("image/"))
        self.assertGreater(len(body), 16)

    def test_icons_endpoint_uses_cached_bilibili_favicon(self):
        import relay.browse_icons as icons
        icon_dir = Path(self.tmp.name) / "icons"
        icon_dir.mkdir()
        (icon_dir / "bili.ico").write_bytes(b"\x00\x00\x01\x00" + b"\x00" * 32)
        self.service.icon_dir = icon_dir
        status, headers, body = get(self.base + "/icons/bili")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "image/x-icon")
        self.assertTrue(body.startswith(b"\x00\x00\x01\x00"))

    def test_play_status_reports_when_potplayer_asks_for_subtitles(self):
        import relay.browse_server as bs
        state_dir = Path(self.tmp.name) / "state"
        self.service.state_dir = state_dir
        status, payload = get_json(self.base + "/api/play-status")
        self.assertEqual(status, 200)
        self.assertFalse(payload["playing"])
        status, payload = post_json(self.base + "/api/play", {"url": "https://www.bilibili.com/video/BV1Fake00001"})
        self.assertTrue(payload["ok"])
        status, payload = get_json(self.base + "/api/play-status")
        self.assertFalse(payload["playing"])
        self.assertTrue(payload["pending"])
        # PotPlayer's Bilibili parser requests the subtitle file from the
        # local danmaku helper as soon as playback starts.
        state_dir.mkdir()
        (state_dir / bs.PLAYBACK_STATE_NAME).write_text(json.dumps({"cid": "1", "at": time.time()}), encoding="utf-8")
        status, payload = get_json(self.base + "/api/play-status")
        self.assertTrue(payload["playing"])
        self.assertFalse(payload["pending"])

    def test_play_response_carries_danmaku_state(self):
        self.service.play = lambda url: (0, {"state": "ready", "sync": "updated", "danmaku": "started"})
        status, payload = post_json(self.base + "/api/play", {"url": "https://www.bilibili.com/video/BV1Fake00001"})
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["danmaku"], "started")

    def test_vertical_flag_is_resolved_on_demand(self):
        # Without the vertical parameter the feed never asks for dimensions.
        status, payload = get_json(self.base + "/api/feed?kind=home")
        self.assertTrue(all(item["vertical"] is None for item in payload["items"]))
        self.assertFalse(any("pagelist" in url for url, _cookie in self.api.calls))
        # With vertical=1 every item gets a True/False answer.
        status, payload = get_json(self.base + "/api/feed?kind=home&vertical=1")
        self.assertEqual(status, 200)
        flags = {item["bvid"]: item["vertical"] for item in payload["items"]}
        self.assertIs(flags["BV1Fake00001"], False)
        self.assertIs(flags["BV1Fake00002"], True)
        self.assertIs(flags["BV1Fake00003"], False)
        calls = [url for url, _cookie in self.api.calls if "pagelist" in url]
        self.assertEqual(len(calls), 3)
        # Second time the on-disk cache answers without another lookup.
        status, payload = get_json(self.base + "/api/feed?kind=home&vertical=1")
        self.assertEqual(len([u for u, _ in self.api.calls if "pagelist" in u]), 3)
        self.assertIs({i["bvid"]: i["vertical"] for i in payload["items"]}["BV1Fake00002"], True)

    def test_vertical_helper_reads_dimension_objects(self):
        from relay.browse_server import _is_vertical
        self.assertIs(_is_vertical({"width": 1080, "height": 1920}), True)
        self.assertIs(_is_vertical({"width": 1920, "height": 1080}), False)
        self.assertIsNone(_is_vertical(None))
        self.assertIsNone(_is_vertical({"width": 0, "height": 0}))
        self.assertIsNone(_is_vertical({"width": "x", "height": 2}))

    def test_watched_process_gone_stops_server_immediately(self):
        server = make_server(0, service=self.service, idle_timeout=600, max_lifetime=600,
                             watch_process="PotPlayerMini64.exe", watch=lambda name: False)
        port = server.server_address[1]
        thread = threading.Thread(target=serve_until_idle, args=(server,), daemon=True)
        thread.start()
        thread.join(3)
        self.assertFalse(thread.is_alive())
        with self.assertRaises((URLError, OSError)):
            OPENER.open("http://127.0.0.1:%d/health" % port, timeout=0.5)

    def test_watched_process_alive_ignores_idle_timeout_until_it_exits(self):
        import relay.browse_server as bs
        state = {"alive": True}
        server = make_server(0, service=self.service, idle_timeout=0.2, max_lifetime=30,
                             watch_process="PotPlayerMini64.exe", watch=lambda name: state["alive"])
        thread = threading.Thread(target=serve_until_idle, args=(server,), daemon=True)
        old = bs.WATCH_INTERVAL
        bs.WATCH_INTERVAL = 0.15
        try:
            thread.start()
            self.addCleanup(setattr, bs, "WATCH_INTERVAL", old)
            time.sleep(0.6)
            self.assertTrue(thread.is_alive())  # idle timeout is ignored while watched
            state["alive"] = False
            thread.join(3)
            self.assertFalse(thread.is_alive())
        finally:
            bs.WATCH_INTERVAL = old

    def test_zero_max_lifetime_means_unlimited_while_watched(self):
        import relay.browse_server as bs
        server = make_server(0, service=self.service, idle_timeout=0.1, max_lifetime=0,
                             watch_process="PotPlayerMini64.exe", watch=lambda name: True)
        thread = threading.Thread(target=serve_until_idle, args=(server,), daemon=True)
        old = bs.WATCH_INTERVAL
        bs.WATCH_INTERVAL = 0.05
        try:
            thread.start()
            time.sleep(0.5)
            self.assertTrue(thread.is_alive())
            server.watch = lambda name: False
            thread.join(3)
            self.assertFalse(thread.is_alive())
        finally:
            bs.WATCH_INTERVAL = old

    def test_watch_flag_reaches_server_for_other_process(self):
        import relay.browse_server as bs
        # A process that is certainly not running: the watcher must say False.
        if os.name == "nt":
            self.assertFalse(bs.process_running("definitely-not-a-real-process-xyz.exe"))
            self.assertTrue(bs.process_running("python.exe") or bs.process_running("pythonw.exe"))
        else:
            self.assertTrue(bs.process_running("anything"))

    def test_idle_timeout_stops_transient_server(self):
        server = make_server(0, service=self.service, idle_timeout=0.25, max_lifetime=5)
        port = server.server_address[1]
        thread = threading.Thread(target=serve_until_idle, args=(server,), daemon=True)
        thread.start()
        thread.join(3)
        self.assertFalse(thread.is_alive())
        with self.assertRaises((URLError, OSError)):
            OPENER.open("http://127.0.0.1:%d/health" % port, timeout=0.5)

    def test_author_feeds_are_signed_and_paginated(self):
        status, payload = get_json(self.base + "/api/feed?kind=author&mid=7")
        self.assertEqual(status, 200)
        item = payload["items"][0]
        self.assertEqual(item["title"], "arc one")
        self.assertEqual(item["duration"], 754)
        self.assertEqual(item["views"], 4321)
        self.assertEqual(item["danmaku"], 12)
        self.assertEqual(item["pubdate"], 1700000600)
        self.assertEqual(item["mid"], 7)
        self.assertEqual(item["author"], "up1")
        self.assertEqual(payload["next"], "2")
        signed = [url for url, _ in self.api.calls if "/x/space/wbi/arc/search" in url][-1]
        self.assertIn("w_rid=", signed)
        self.assertIn("wts=", signed)
        self.assertIn("mid=7", signed)
        self.assertIn("pn=1", signed)
        status, payload = get_json(self.base + "/api/feed?kind=author&mid=7&cursor=2")
        self.assertEqual(status, 200)
        self.assertIn("pn=2", [url for url, _ in self.api.calls if "/x/space/wbi/arc/search" in url][-1])
        status, payload = get_json(self.base + "/api/feed?kind=author&mid=7&q=kw")
        self.assertEqual(payload["items"][0]["title"], "arc kw")
        self.assertIsNone(payload["next"])
        self.assertTrue(any("keyword=kw" in url for url, _ in self.api.calls))
        status, _payload = get_json(self.base + "/api/feed?kind=author&mid=abc")
        self.assertEqual(status, 400)

    def test_author_signature_matches_the_documented_algorithm(self):
        import hashlib
        from urllib.parse import parse_qsl, urlsplit
        from relay.browse_server import BrowseService
        calls = []

        def fetch(url, cookie):
            calls.append(url)
            if "/x/web-interface/nav" in url:
                return {"code": 0, "data": {"wbi_img": {
                    "img_url": "https://i0.hdslb.com/bfs/wbi/7cd084941338484aae1ad9425b840770.png",
                    "sub_url": "https://i0.hdslb.com/bfs/wbi/4932caff0ff746eab6f01bf08b70ac40.png",
                }}}
            if "/x/space/wbi/arc/search" in url:
                return {"code": 0, "data": {"list": {"vlist": []}, "page": {"count": 0}}}
            raise AssertionError(url)

        service = BrowseService(cookie=lambda: "x", fetch=fetch, clock=lambda: 1700000000.0)
        service.feed("author", mid="7")
        signed = calls[-1]
        query = urlsplit(signed).query
        params = dict(parse_qsl(query))
        self.assertEqual(params["wts"], "1700000000")
        raw = query.rsplit("&w_rid=", 1)[0]
        tab = [46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
               33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40,
               61, 26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11,
               36, 20, 34, 44, 52]
        keys = "7cd084941338484aae1ad9425b840770" + "4932caff0ff746eab6f01bf08b70ac40"
        mixin = "".join(keys[i] for i in tab)[:32]
        self.assertEqual(params["w_rid"], hashlib.md5((raw + mixin).encode("utf-8")).hexdigest())
        # The nav lookup is cached for later signed calls.
        service.feed("author", mid="7")
        self.assertEqual(sum(1 for url in calls if url.endswith("/x/web-interface/nav")), 1)

    def test_author_sets_and_archives(self):
        status, payload = get_json(self.base + "/api/feed?kind=author_sets&mid=7")
        self.assertEqual(status, 200)
        sets = payload["sets"]
        self.assertEqual(len(sets), 2)
        self.assertEqual(sets[0], {"type": "season", "id": "777", "title": "合集·测试", "count": 2,
                                   "cover": "https://archive.biliimg.com/bfs/archive/s.jpg"})
        self.assertEqual(sets[1]["type"], "series")
        self.assertEqual(sets[1]["id"], "888")
        self.assertEqual(sets[1]["title"], "测试系列")
        status, payload = get_json(self.base + "/api/feed?kind=author_set&mid=7&set=season:777")
        self.assertEqual(status, 200)
        item = payload["items"][0]
        self.assertEqual(item["title"], "season one")
        self.assertEqual(item["views"], 9)
        self.assertEqual(item["danmaku"], 3)
        self.assertEqual(item["pubdate"], 1700000700)
        self.assertIsNone(item["mid"])
        self.assertIsNone(payload["next"])
        status, payload = get_json(self.base + "/api/feed?kind=author_set&mid=7&set=series:888")
        self.assertEqual(status, 200)
        self.assertEqual(payload["items"][0]["title"], "series one")
        status, _payload = get_json(self.base + "/api/feed?kind=author_set&mid=7&set=movie:1")
        self.assertEqual(status, 400)
        status, _payload = get_json(self.base + "/api/feed?kind=author_set&mid=7&set=season:abc")
        self.assertEqual(status, 400)
        status, _payload = get_json(self.base + "/api/feed?kind=author_set&mid=7")
        self.assertEqual(status, 400)

    def test_logout_endpoint(self):
        called = []
        self.service.logout = lambda: (called.append(1) or 0, {"state": "logged-out"})
        status, payload = post_json(self.base + "/api/logout", {})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["state"], "logged-out")
        self.assertEqual(called, [1])
        self.service.logout = None
        status, payload = post_json(self.base + "/api/logout", {})
        self.assertEqual(status, 502)
        self.assertFalse(payload["ok"])

    def test_login_qr_endpoints(self):
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16

        class FakeQr:
            def __init__(self):
                self.state = "idle"
                self.starts = 0
                self.cancels = 0

            def start(self):
                self.starts += 1
                self.state = "waiting"
                return {"state": "waiting", "message": "scan", "png": png}

            def poll(self):
                return {"state": self.state, "message": "m"}

            def cancel(self):
                self.cancels += 1
                self.state = "cancelled"

        qr = FakeQr()
        self.service.login_qr = qr
        status, payload = get_json(self.base + "/api/login/qr")
        self.assertEqual(status, 200)
        self.assertEqual(payload["state"], "idle")
        self.assertNotIn("png", payload)
        status, payload = post_json(self.base + "/api/login/qr", {})
        self.assertEqual(status, 200)
        self.assertEqual(payload["state"], "waiting")
        self.assertTrue(payload["png"].startswith("data:image/png;base64,"))
        qr.state = "scanned"
        status, payload = get_json(self.base + "/api/login/qr")
        self.assertEqual(payload["state"], "scanned")
        qr.state = "success"
        status, payload = get_json(self.base + "/api/login/qr")
        self.assertEqual(payload["state"], "success")
        status, payload = post_json(self.base + "/api/login/qr/cancel", {})
        self.assertEqual(payload["state"], "cancelled")
        self.assertEqual(qr.cancels, 1)
        self.assertEqual(qr.starts, 1)
        self.service.login_qr = None
        status, payload = get_json(self.base + "/api/login/qr")
        self.assertEqual(status, 502)

    def test_qr_view_marks_error_not_ok(self):
        from relay.browse_server import BrowseService
        view = BrowseService._qr_view({"state": "error", "message": "boom"})
        self.assertFalse(view["ok"])
        self.assertEqual(view["state"], "error")
        self.assertEqual(view["message"], "boom")

    def test_page_ships_the_new_panel_features(self):
        status, _headers, body = get(self.base + "/")
        text = body.decode("utf-8")
        for needle in ("avatarBtn", "meCard", "logoutConfirm", "qrImg", "login",
                       "authorBar", "authorSetsBtn", "scrollbar-gutter", "fmtCount",
                       "searchHint", "wheel", "font-size: clamp",
                       "pullText", "pullFeed", "PULL", "skel-line", "showSkeleton",
                       "clearSkeleton", "autoScale", "/api/window",
                       "npHandle", "np-grip", "npPane", "npSort", "nextPlaybackTarget",
                       "segOnEnded", "dmFontSize", "dmDensity", "/api/settings",
                       "ICON_REV", "refreshSkeleton", "linear-gradient(to top",
                       "np-pages-toggle", "np.pagesOpen", "pane.scrollTop", "height: 33.333vh;",
                       "NP_HEIGHT_DEFAULT", "npDragStart", "boxScrollBy", "boxSmoothStep", "boxCancelScroll", "scrollableAncestor", "wheelDelta",
                       "ns-resize", "biliBrowseNpHeight", "npGrip", "np-grip-bar", "aria-expanded", "suppressClick",
                       "playbtn", ".card.hot .playbtn", "card .thumb, .card .title",
                       "npTabRelated", "npEnsureRelated", "npRelatedRow", "npSearchFor", "np-rel", "np-rel-thumb",
                       "userExpanded", "biliBrowseNpExpanded", "data-topic", "data-tag", 'data-nptab="related"',
                       # settings popover: bigger type scale, wider panel that follows the window, options never wrap
                       "width: min(27rem, calc(100% - 1rem))", "font-size: 1.08rem", "max-height: calc(100vh - 6.2rem)",
                       ".plabel { color: #a6abb2; font-size: 1rem; font-weight: 600; white-space: nowrap; }",
                       ".pcheck { display: flex; align-items: center; gap: .5rem; cursor: pointer; color: #cfd1d4; white-space: nowrap; }",
                       ".phint { color: #949aa2; font-size: .9rem; line-height: 1.5; }",
                       "时长范围（分钟，留空不限）", "窗口自动缩放（跟随主窗口）",
                       "按画幅（高 &gt; 宽）判定；首次开启需逐条查询，稍慢。",
                       "主窗口移动或缩放时，列表窗口按比例跟随，不超出屏幕。",
                       "仅通过 PotPlayer（F8）打开列表页时可用。",
                       "播完接下一P，末P接列表下一个；进度按弹幕请求估算（需启用弹幕，暂停 / 拖动会失准）。",
                       "前四项写入 Bilibili_Config.json，下次播放生效；同屏密度实时生效（越小越少）。",
                       # resume: the page asks the relay for the account's Bilibili progress and reports it
                       "noteResume", "/api/resume", "将从上次进度 ", "resumeNote()", '\"PotPlayer 已开始播放\" + resumeNote()',
                       "play.resume = 0;",
                       # settings: the progress sync switch
                       'id="reportProgress"', "同步观看进度到 B 站账号", "videoFrom(", 'video: { onEnded: "pause", reportProgress: true, autoRelated: false }',
                       "queueSettings({ video: { reportProgress:",
                       # settings: the auto-play related videos switch (default off)
                       'id="autoRelated"', "自动播放关联视频", "autoRelated: v.autoRelated === true",
                       "playRelatedAfterEnd", "自动播放相关视频：", "没有可播的相关视频，播放结束",
                       "queueSettings({ video: { autoRelated:"):
            self.assertIn(needle, text)
        # the old small-print copy (long sentences, labels that wrapped) is gone
        for gone in ("留空为不限", "跟随 PotPlayer 主窗口", "竖屏按视频画幅判断",
                     "开启后，移动 PotPlayer 主窗口或改变其大小时", "列表窗口按比例跟随并保持在显示器工作区内",
                     "仅在 PotPlayer 中通过 F8 打开列表页时可用（当前由手动启动的本地服务提供",
                     "「自动播放下一P」：播完当前 P 后接下一 P", "进度按「弹幕请求时刻 + 视频时长」估算",
                     "同屏密度由本地弹幕服务按行数比例"):
            self.assertNotIn(gone, text)
        # the related-videos entry lives in the playing panel, not in the header tab bar
        self.assertNotIn('data-kind="related"', text)
        self.assertEqual(text.count('data-nptab="related"'), 1)
        for needle in ("trigger: 140", "events: 2", "dwell: 80",
                       "正在确认会话…", "会话已续期并同步 Cookie", 'data.sync === "updated"'):
            self.assertIn(needle, text)
        self.assertNotIn("正在检查会话并同步 Cookie", text)
        # the playing-now drawer exists exactly once in the markup (singleton)
        self.assertEqual(text.count('id="np"'), 1)
        self.assertEqual(text.count("id=\"npHandle\""), 1)
        self.assertEqual(text.count('id="npGrip"'), 1)

    def test_window_endpoint_and_auto_scale_toggle(self):
        # No keeper attached (manual browse-serve): reported as unavailable.
        status, payload = get_json(self.base + "/api/window")
        self.assertEqual(status, 200)
        self.assertEqual(payload, {"ok": True, "available": False, "auto_scale": False})
        status, payload = post_json(self.base + "/api/window", {"auto_scale": True})
        self.assertEqual(status, 200)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["state"], "unavailable")

        class FakeWindow:
            def __init__(self):
                self.value = False
                self.calls = []

            def get_auto_scale(self):
                return self.value

            def set_auto_scale(self, value):
                self.calls.append(value)
                self.value = bool(value)

        fake = FakeWindow()
        self.service.window = fake
        status, payload = get_json(self.base + "/api/window")
        self.assertEqual(payload, {"ok": True, "available": True, "auto_scale": False})
        status, payload = post_json(self.base + "/api/window", {"auto_scale": True})
        self.assertEqual(status, 200)
        self.assertEqual(payload, {"ok": True, "available": True, "auto_scale": True})
        self.assertEqual(fake.calls, [True])
        status, payload = post_json(self.base + "/api/window", {"auto_scale": False})
        self.assertEqual(payload, {"ok": True, "available": True, "auto_scale": False})
        self.assertEqual(fake.calls, [True, False])
        # Only a JSON boolean is accepted.
        status, _payload = post_json(self.base + "/api/window", {"auto_scale": "yes"})
        self.assertEqual(status, 400)
        status, _payload = post_json(self.base + "/api/window", {})
        self.assertEqual(status, 400)
        self.assertEqual(fake.calls, [True, False])
        # GET is read-only; the toggle needs the JSON POST.
        status, payload = get_json(self.base + "/api/window")
        self.assertEqual(payload["auto_scale"], False)

    def test_window_state_with_a_broken_keeper_is_unavailable(self):
        class Broken:
            def get_auto_scale(self):
                raise OSError("gone")

        self.service.window = Broken()
        status, payload = get_json(self.base + "/api/window")
        self.assertEqual(status, 200)
        self.assertFalse(payload["available"])
        status, payload = post_json(self.base + "/api/window", {"auto_scale": True})
        self.assertFalse(payload["ok"])


if __name__ == "__main__":
    unittest.main()
