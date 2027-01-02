"""Offline tests for the playing-now panel: video info, comments, replies, settings, play status."""
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from relay.browse_server import BrowseError, BrowseService, make_server

OPENER = build_opener(ProxyHandler({}))
COOKIE = "SESSDATA=fake; bili_jct=fake"
NOW = 1_700_000_000
BVID = "BV1Fake00001"


def get(url):
    try:
        with OPENER.open(Request(url, headers={}), timeout=5) as response:
            return response.status, json.loads(response.read())
    except HTTPError as error:
        return error.code, json.loads(error.read())


def post_json(url, payload):
    request = Request(url, data=json.dumps(payload).encode("utf-8"), method="POST",
                      headers={"Content-Type": "application/json"})
    try:
        with OPENER.open(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except HTTPError as error:
        return error.code, json.loads(error.read())


def reply(rpid, uname, message, like=0, ctime=NOW, rcount=0, replies=None, loc="IP属地：上海"):
    return {"rpid": rpid, "like": like, "ctime": ctime, "rcount": rcount, "replies": replies or [],
            "member": {"uname": uname, "mid": 7, "avatar": "https://i0.hdslb.com/bfs/face/a.jpg"},
            "content": {"message": message}, "reply_control": {"location": loc}, "up_action": {"reply": False}}


class FakeApi:
    def __init__(self):
        self.calls = []

    def __call__(self, url, cookie):
        self.calls.append(url)
        if "/x/web-interface/view/detail" in url:
            return {"code": 0, "data": {
                "View": {
                    "aid": 500, "bvid": BVID, "cid": "9001", "title": "  <b>标题</b> &amp; 测试 ",
                    "desc": "第一行\n第二行", "pic": "http://i0.hdslb.com/a.jpg", "duration": 65,
                    "pubdate": NOW, "tname": "测试分区", "dynamic": "#话题甲# 文字 #话题乙# #话题甲#",
                    "owner": {"name": "UP主", "mid": 7, "face": "//i0.hdslb.com/face.jpg"},
                    "stat": {"view": 100, "danmaku": 20, "reply": 30, "like": 4, "favorite": 5, "coin": 6, "share": 7},
                    "pages": [{"cid": "9001", "page": 1, "part": "第一段", "duration": 30},
                              {"cid": "9002", "page": 2, "part": "第二段", "duration": 35}],
                },
                "Tags": [{"tag_id": 1, "tag_name": "标签一"}, {"tag_id": 2, "tag_name": "  标签二 "}, {"tag_id": 3, "tag_name": ""}],
            }}
        if "/x/v2/reply/main" in url:
            if "mode=3" in url:
                if "pagination_str" in url:
                    return {"code": 0, "data": {"cursor": {"all_count": 3, "is_end": True, "pagination_reply": {"next_offset": ""}},
                                                "replies": [reply(3, "丙", "第三条")]}}
                return {"code": 0, "data": {"cursor": {"all_count": 3, "is_end": False, "pagination_reply": {"next_offset": "OFF/1+="}},
                    "replies": [reply(1, "甲", "第一条", like=5, rcount=2, replies=[reply(11, "甲一", "@甲 回复1"), reply(12, "甲二", "回复2")]),
                                reply(2, "乙", "第二条", like=1)]}}
            return {"code": 0, "data": {"cursor": {"all_count": 3, "is_end": True, "pagination_reply": {}},
                                        "replies": [reply(4, "丁", "最新一条")]}}
        if "/x/v2/reply/reply" in url:
            if "pn=2" in url:
                return {"code": 0, "data": {"page": {"num": 2, "size": 10, "count": 12}, "replies": [reply(12, "甲二", "@甲 更多2")]}}
            return {"code": 0, "data": {"page": {"num": 1, "size": 10, "count": 12}, "replies": [reply(11, "甲一", "@甲 更多1")]}}
        raise AssertionError("unexpected url " + url)


def make_service(**kwargs):
    params = dict(cookie=lambda: COOKIE, fetch=FakeApi())
    params.update(kwargs)
    return BrowseService(**params)


class VideoInfoTests(unittest.TestCase):
    def test_video_normalisation_and_cache(self):
        api = FakeApi()
        service = BrowseService(cookie=lambda: COOKIE, fetch=api)
        meta = service.video(BVID)
        self.assertEqual(meta["bvid"], BVID)
        self.assertEqual(meta["aid"], 500)
        self.assertEqual(meta["title"], "标题 & 测试")
        self.assertEqual(meta["desc"], "第一行\n第二行")
        self.assertEqual(meta["tname"], "测试分区")
        self.assertEqual(meta["duration"], 65)
        self.assertEqual(meta["pubdate"], NOW)
        self.assertEqual(meta["owner"], {"name": "UP主", "mid": 7, "face": "https://i0.hdslb.com/face.jpg"})
        self.assertEqual(meta["stat"], {"view": 100, "danmaku": 20, "reply": 30, "like": 4, "favorite": 5, "coin": 6, "share": 7})
        self.assertEqual(meta["pages"], [{"cid": "9001", "page": 1, "part": "第一段", "duration": 30},
                                         {"cid": "9002", "page": 2, "part": "第二段", "duration": 35}])
        self.assertEqual(meta["tags"], [{"id": 1, "name": "标签一"}, {"id": 2, "name": "标签二"}])
        self.assertEqual(meta["topics"], ["话题甲", "话题乙"])   # hashtags from dynamic, de-duplicated
        self.assertEqual(len(api.calls), 1)
        self.assertIs(service.video(BVID), meta)                  # served from the in-memory cache
        self.assertEqual(len(api.calls), 1)

    def test_video_rejects_bad_bvid(self):
        service = make_service()
        for bad in ("", None, "BV123", "av123", "../x"):
            with self.assertRaises(BrowseError):
                service.video(bad)

    def test_video_falls_back_to_plain_view_when_detail_is_empty(self):
        def api(url, cookie):
            if "view/detail" in url:
                return {"code": 0, "data": {}}
            return {"code": 0, "data": {"aid": 1, "bvid": BVID, "title": "t", "desc": "", "duration": 5,
                                        "owner": {"name": "n", "mid": 1}, "stat": {}, "pages": []}}
        meta = BrowseService(cookie=lambda: COOKIE, fetch=api).video(BVID)
        self.assertEqual(meta["title"], "t")
        self.assertEqual(meta["tags"], [])
        self.assertEqual(meta["pages"], [])


class CommentTests(unittest.TestCase):
    def test_hot_comments_paginate(self):
        api = FakeApi()
        service = BrowseService(cookie=lambda: COOKIE, fetch=api)
        page = service.comments(BVID, sort="hot")
        self.assertEqual(page["sort"], "hot")
        self.assertEqual(page["total"], 3)
        self.assertEqual(page["next"], "OFF/1+=")
        self.assertEqual([item["rpid"] for item in page["items"]], ["1", "2"])
        first = page["items"][0]
        self.assertEqual(first["uname"], "甲")
        self.assertEqual(first["message"], "第一条")
        self.assertEqual(first["like"], 5)
        self.assertEqual(first["ctime"], NOW)
        self.assertEqual(first["rcount"], 2)
        self.assertEqual(first["location"], "IP属地：上海")
        self.assertEqual(first["face"], "https://i0.hdslb.com/bfs/face/a.jpg")
        self.assertEqual([sub["uname"] for sub in first["replies"]], ["甲一", "甲二"])
        self.assertIn("mode=3", api.calls[-1])
        self.assertIn("oid=500", api.calls[-1])
        page2 = service.comments(BVID, sort="hot", cursor="OFF/1+=")
        self.assertEqual([item["rpid"] for item in page2["items"]], ["3"])
        self.assertIsNone(page2["next"])
        self.assertIn("pagination_str=", api.calls[-1])

    def test_newest_comments_use_mode_two(self):
        api = FakeApi()
        service = BrowseService(cookie=lambda: COOKIE, fetch=api)
        page = service.comments(BVID, sort="new")
        self.assertEqual(page["sort"], "new")
        self.assertEqual([item["uname"] for item in page["items"]], ["丁"])
        self.assertIsNone(page["next"])
        self.assertIn("mode=2", api.calls[-1])

    def test_comment_validation(self):
        service = make_service()
        with self.assertRaises(BrowseError):
            service.comments(BVID, sort="top")
        with self.assertRaises(BrowseError):
            service.comments(BVID, sort="hot", cursor="bad cursor!")
        with self.assertRaises(BrowseError):
            service.comments(BVID, sort="hot", cursor="x" * 601)

    def test_nested_replies_paginate(self):
        api = FakeApi()
        service = BrowseService(cookie=lambda: COOKIE, fetch=api)
        page = service.replies(BVID, "1")
        self.assertEqual(page["root"], "1")
        self.assertEqual(page["total"], 12)
        self.assertEqual(page["next"], "2")
        self.assertEqual([item["uname"] for item in page["items"]], ["甲一"])
        self.assertEqual(page["items"][0]["replies"], [])
        self.assertIn("root=1", api.calls[-1])
        self.assertIn("pn=1", api.calls[-1])
        page2 = service.replies(BVID, "1", cursor="2")
        self.assertIsNone(page2["next"])
        self.assertEqual([item["uname"] for item in page2["items"]], ["甲二"])
        with self.assertRaises(BrowseError):
            service.replies(BVID, "abc")
        with self.assertRaises(BrowseError):
            service.replies(BVID, "1", cursor="x")


class PanelHttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.settings = {"video": {"onEnded": "pause"},
                         "danmaku": {"enable": True, "fontSize": 30.0, "opacity": 0.8, "displayArea": 0.8, "stayTime": 15.0, "density": 1.0}}
        self.posts = []
        self.service = BrowseService(
            cookie=lambda: COOKIE, fetch=FakeApi(),
            settings_get=lambda: json.loads(json.dumps(self.settings)),
            settings_set=self._set,
        )
        self.server = make_server(0, service=self.service, idle_timeout=30, max_lifetime=60)
        self.port = self.server.server_address[1]
        self.base = "http://127.0.0.1:%d" % self.port
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def _set(self, payload):
        self.posts.append(payload)
        if "video" in payload:
            self.settings["video"].update(payload["video"])
        if "danmaku" in payload:
            self.settings["danmaku"].update(payload["danmaku"])
        return json.loads(json.dumps(self.settings))

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)
        self.tmp.cleanup()

    def test_video_comments_and_replies_routes(self):
        status, payload = get(self.base + "/api/video?bvid=" + BVID)
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["video"]["title"], "标题 & 测试")
        status, payload = get(self.base + "/api/comments?bvid=%s&sort=hot" % BVID)
        self.assertEqual(status, 200)
        self.assertEqual([item["rpid"] for item in payload["items"]], ["1", "2"])
        self.assertEqual(payload["next"], "OFF/1+=")
        status, payload = get(self.base + "/api/comments?bvid=%s&sort=hot&cursor=OFF%%2F1%%2B%%3D" % BVID)
        self.assertEqual(status, 200)
        self.assertEqual([item["rpid"] for item in payload["items"]], ["3"])
        status, payload = get(self.base + "/api/replies?bvid=%s&root=1" % BVID)
        self.assertEqual(status, 200)
        self.assertEqual(payload["total"], 12)
        self.assertEqual(payload["items"][0]["uname"], "甲一")

    def test_panel_routes_reject_bad_requests(self):
        status, payload = get(self.base + "/api/video?bvid=nope")
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])
        status, _payload = get(self.base + "/api/comments?bvid=%s&sort=top" % BVID)
        self.assertEqual(status, 400)
        status, _payload = get(self.base + "/api/replies?bvid=%s&root=abc" % BVID)
        self.assertEqual(status, 400)

    def test_settings_get_post_and_validation(self):
        status, payload = get(self.base + "/api/settings")
        self.assertEqual(status, 200)
        self.assertTrue(payload["available"])
        self.assertEqual(payload["video"], {"onEnded": "pause"})
        self.assertEqual(payload["danmaku"]["fontSize"], 30.0)
        status, payload = post_json(self.base + "/api/settings", {"video": {"onEnded": "next"}, "danmaku": {"fontSize": 36, "density": 0.5}})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["video"], {"onEnded": "next"})
        self.assertEqual(payload["danmaku"]["fontSize"], 36)
        self.assertEqual(payload["danmaku"]["density"], 0.5)
        self.assertEqual(self.posts[-1], {"video": {"onEnded": "next"}, "danmaku": {"fontSize": 36, "density": 0.5}})

    def test_settings_write_errors_map_to_bad_request(self):
        def reject(payload):
            raise ValueError("fontSize is out of range")
        self.service.settings_set = reject
        status, payload = post_json(self.base + "/api/settings", {"danmaku": {"fontSize": 999}})
        self.assertEqual(status, 400)
        self.assertEqual(payload["detail"], "fontSize is out of range")

    def test_settings_unavailable_without_callbacks(self):
        self.service.settings_get = None
        self.service.settings_set = None
        status, payload = get(self.base + "/api/settings")
        self.assertEqual(status, 200)
        self.assertEqual(payload, {"ok": True, "available": False})
        status, payload = post_json(self.base + "/api/settings", {"video": {"onEnded": "next"}})
        self.assertEqual(status, 200)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["state"], "unavailable")


class PlayStatusTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name) / "state"
        self.state.mkdir()
        self.now = [1_000_000.0]
        self.played = []

        def play(url):
            self.played.append(url)
            return 0, {"state": "ready", "sync": "updated"}

        self.service = BrowseService(cookie=lambda: COOKIE, fetch=FakeApi(), play=play,
                                     state_dir=self.state, clock=lambda: self.now[0])

    def tearDown(self):
        self.tmp.cleanup()

    def signal(self, at):
        (self.state / "danmaku-playback.json").write_text(json.dumps({"cid": "9001", "at": at}), encoding="utf-8")

    def test_idle_status_shape(self):
        status = self.service.play_status()
        self.assertFalse(status["playing"])
        self.assertFalse(status["pending"])
        self.assertFalse(status["ended"])
        self.assertIsNone(status["bvid"])
        self.assertIsNone(status["duration"])

    def test_playing_and_ended_estimate(self):
        result = self.service.play_url("https://www.bilibili.com/video/" + BVID)
        self.assertTrue(result["ok"])
        status = self.service.play_status()
        self.assertFalse(status["playing"])
        self.assertTrue(status["pending"])
        self.assertEqual(status["bvid"], BVID)
        self.assertEqual(status["page"], 1)
        self.assertIsNone(status["duration"])       # nothing is playing until the subtitle request

        self.signal(self.now[0] + 0.5)
        self.now[0] += 2.0
        status = self.service.play_status()
        self.assertTrue(status["playing"])
        self.assertFalse(status["pending"])
        self.assertFalse(status["ended"])
        self.assertEqual(status["duration"], 30)    # page 1 duration from the video info
        self.assertEqual(status["page_count"], 2)

        self.now[0] += 31.0                          # past 30 + 1.5 slack (signal was +0.5)
        status = self.service.play_status()
        self.assertTrue(status["ended"])
        self.assertFalse(status["playing"])
        self.assertTrue(status["pending"])

    def test_second_page_uses_its_own_duration(self):
        self.service.play_url("https://www.bilibili.com/video/" + BVID + "?p=2")
        self.assertEqual(self.service.play_status()["page"], 2)
        self.signal(self.now[0] + 0.2)
        self.now[0] += 1.0
        status = self.service.play_status()
        self.assertTrue(status["playing"])
        self.assertEqual(status["duration"], 35)
        self.now[0] += 36.0                          # past 35 + 1.5 slack (signal was +0.2)
        self.assertTrue(self.service.play_status()["ended"])

    def test_a_new_play_waits_for_its_own_signal(self):
        self.service.play_url("https://www.bilibili.com/video/" + BVID)
        self.signal(self.now[0] + 0.2)
        self.now[0] += 2.0
        self.assertTrue(self.service.play_status()["playing"])
        # a second request: the previous subtitle request no longer counts
        self.service.play_url("https://www.bilibili.com/video/" + BVID + "?p=2")
        status = self.service.play_status()
        self.assertFalse(status["playing"])
        self.assertTrue(status["pending"])
        self.assertEqual(status["page"], 2)


if __name__ == "__main__":
    unittest.main()
