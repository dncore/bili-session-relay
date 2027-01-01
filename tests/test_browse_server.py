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
            }}
        if "/x/web-interface/index/top/feed/rcmd" in url:
            return {"code": 0, "data": {"item": [
                {"bvid": "BV1Fake00001", "title": "alpha", "pic": "http://i0.hdslb.com/bfs/archive/a.jpg",
                 "duration": 61, "owner": {"name": "up1", "mid": 7}, "stat": {"view": 100}},
                {"bvid": "", "title": "ad", "goto": "ad"},
                {"bvid": "BV1Fake00002", "title": "beta", "pic": "//i0.hdslb.com/bfs/archive/b.jpg",
                 "duration": 122, "owner": {"name": "up2"}, "stat": {}},
            ]}}
        if "/x/polymer/web-dynamic/v1/feed/all" in url:
            return {"code": 0, "data": {"has_more": True, "offset": 1234567890, "items": [
                {"modules": {
                    "module_author": {"name": "up9", "mid": 9},
                    "module_dynamic": {"major": {"archive": {
                        "bvid": "BV1Fake00002", "title": "dyn", "cover": "http://i0.hdslb.com/c.jpg",
                        "duration_text": "04:05"}}},
                }},
            ]}}
        if "/x/v3/fav/folder/created/list-all" in url:
            return {"code": 0, "data": {"list": [{"id": 555, "title": "默认收藏夹", "media_count": 2}]}}
        if "/x/v3/fav/resource/list" in url:
            return {"code": 0, "data": {"has_more": False, "medias": [
                {"bvid": "BV1Fake00001", "title": "fav one", "cover": "http://i0.hdslb.com/d.jpg",
                 "duration": 90, "upper": {"name": "up7", "mid": 7}},
            ]}}
        if "/x/web-interface/history/cursor" in url:
            return {"code": 0, "data": {"cursor": {"max": 111, "view_at": 222}, "list": [
                {"title": "h1", "cover": "http://i0.hdslb.com/e.jpg", "duration": 200, "progress": 50,
                 "author_name": "uph", "author_mid": 3, "history": {"bvid": "BV1Fake00002"}},
                {"title": "no bvid", "history": {}},
            ]}}
        if "/x/web-interface/archive/related" in url:
            return {"code": 0, "data": [
                {"bvid": "BV1Fake00001", "title": "r1", "pic": "http://i0.hdslb.com/f.jpg",
                 "duration": 33, "owner": {"name": "upr", "mid": 1}, "stat": {"view": 9}},
            ]}
        if "/x/player/pagelist" in url:
            if "BV1Fake00001" in url:
                return {"code": 0, "data": [{"dimension": {"width": 1920, "height": 1080, "rotate": 0}}]}
            if "BV1Fake00002" in url:
                return {"code": 0, "data": [{"dimension": {"width": 1080, "height": 1920, "rotate": 0}}]}
            return {"code": 0, "data": [{}]}
        if "/x/web-interface/search/type" in url:
            return {"code": 0, "data": {"numPages": 3, "result": [
                {"bvid": "BV1Fake00001", "title": '<em class="keyword">test</em> video',
                 "pic": "//i0.hdslb.com/g.jpg", "author": "ups", "duration": "12:34", "play": 123},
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
        offline = BrowseService(cookie=lambda: "", fetch=lambda url, cookie: {"code": -101, "message": "账号未登录"})
        self.assertEqual(offline.session(), {"state": "login-required"})

    def test_home_feed_normalises_and_paginates(self):
        status, payload = get_json(self.base + "/api/feed?kind=home")
        self.assertEqual(status, 200)
        self.assertEqual(payload["next"], "2")
        items = payload["items"]
        self.assertEqual(len(items), 2)
        first = items[0]
        self.assertEqual(first["bvid"], "BV1Fake00001")
        self.assertEqual(first["url"], "https://www.bilibili.com/video/BV1Fake00001")
        self.assertEqual(first["title"], "alpha")
        self.assertEqual(first["cover"], "https://i0.hdslb.com/bfs/archive/a.jpg")
        self.assertEqual(first["author"], "up1")
        self.assertEqual(first["duration"], 61)
        self.assertEqual(first["meta"], "100 播放")
        self.assertEqual(items[1]["cover"], "https://i0.hdslb.com/bfs/archive/b.jpg")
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
        self.assertTrue(any("media_id=555" in url for url, _ in self.api.calls))
        status, _payload = get_json(self.base + "/api/feed?kind=favorites")
        self.assertEqual(status, 400)

    def test_history_cursor_round_trip(self):
        status, payload = get_json(self.base + "/api/feed?kind=history")
        self.assertEqual(status, 200)
        self.assertEqual(payload["next"], "111,222")
        self.assertEqual(payload["items"][0]["progress"], 50)
        self.assertEqual(payload["items"][0]["bvid"], "BV1Fake00002")
        status, payload = get_json(self.base + "/api/feed?kind=history&cursor=111,222")
        self.assertEqual(status, 200)
        self.assertTrue(any("max=111&view_at=222" in url for url, _ in self.api.calls))
        status, _payload = get_json(self.base + "/api/feed?kind=history&cursor=bad")
        self.assertEqual(status, 400)

    def test_related_and_search(self):
        status, payload = get_json(self.base + "/api/feed?kind=related&bvid=BV1Fake00001")
        self.assertEqual(status, 200)
        self.assertEqual(payload["items"][0]["title"], "r1")
        self.assertIsNone(payload["next"])
        status, payload = get_json(self.base + "/api/feed?kind=search&q=test")
        self.assertEqual(status, 200)
        self.assertEqual(payload["next"], "2")
        item = payload["items"][0]
        self.assertEqual(item["title"], "test video")
        self.assertEqual(item["duration"], 754)
        self.assertEqual(item["cover"], "https://i0.hdslb.com/g.jpg")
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
        calls = [url for url, _cookie in self.api.calls if "pagelist" in url]
        self.assertEqual(len(calls), 2)
        # Second time the on-disk cache answers without another lookup.
        status, payload = get_json(self.base + "/api/feed?kind=home&vertical=1")
        self.assertEqual(len([u for u, _ in self.api.calls if "pagelist" in u]), 2)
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


if __name__ == "__main__":
    unittest.main()
