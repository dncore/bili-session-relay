# -*- coding: utf-8 -*-
"""Offline tests for the official Bilibili resume point (last_play_time / last_play_cid)."""
import json
import threading
import unittest
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen

from relay.browse_server import (
    BrowseError, BrowseService, BrowseUnavailable, make_server, resume_seconds,
)

COOKIE = "SESSDATA=fake; bili_jct=fake"
BVID = "BV1Fake00001"
NAV = {"code": 0, "data": {
    "isLogin": True, "uname": "tester", "mid": 42,
    "wbi_img": {
        "img_url": "https://i0.hdslb.com/bfs/wbi/7cd084941338484aae1ad9425b840770.png",
        "sub_url": "https://i0.hdslb.com/bfs/wbi/4932caff0ff746eab6f01bf08b70ac40.png",
    },
}}


class ResumeRuleTests(unittest.TestCase):
    """The pure rule: what Bilibili's web player does with the wbi/v2 fields."""

    def test_partial_progress_resumes(self):
        self.assertEqual(resume_seconds(142000, 729434078, "729434078", 1012), 142)

    def test_milliseconds_are_truncated_to_seconds(self):
        self.assertEqual(resume_seconds(142999, "c1", "c1", 600), 142)

    def test_less_than_one_second_starts_over(self):
        self.assertEqual(resume_seconds(400, "c1", "c1", 600), 0)
        self.assertEqual(resume_seconds(999, "c1", "c1", 600), 0)

    def test_no_record_starts_over(self):
        self.assertEqual(resume_seconds(0, 0, "c1", 600), 0)
        self.assertEqual(resume_seconds(None, None, "c1", 600), 0)

    def test_watched_to_the_end_starts_over(self):
        # Bilibili marks a finished video with a negative last_play_time (e.g. -1000)
        self.assertEqual(resume_seconds(-1000, "c1", "c1", 133), 0)
        self.assertEqual(resume_seconds(-1, "c1", "c1", 133), 0)

    def test_position_recorded_for_another_part_is_not_applied(self):
        # multi-part: last_play_time still belongs to the part that was last watched
        self.assertEqual(resume_seconds(106000, 44973034055, "44973034055", 202), 106)
        self.assertEqual(resume_seconds(106000, 44973034055, "44978539660", 28), 0)

    def test_missing_or_odd_values_are_ignored(self):
        self.assertEqual(resume_seconds(60000, None, "c1", 600), 0)
        self.assertEqual(resume_seconds(60000, "c1", "", 600), 0)
        self.assertEqual(resume_seconds(True, "c1", "c1", 600), 0)
        self.assertEqual(resume_seconds("oops", "c1", "c1", 600), 0)

    def test_a_position_at_or_past_the_end_starts_over(self):
        self.assertEqual(resume_seconds(133000, "c1", "c1", 133), 0)
        self.assertEqual(resume_seconds(140000, "c1", "c1", 133), 0)
        self.assertEqual(resume_seconds(132000, "c1", "c1", 133), 132)

    def test_accepts_numeric_strings_and_unknown_duration(self):
        self.assertEqual(resume_seconds("142000", "c1", "c1", None), 142)
        self.assertEqual(resume_seconds(142000, 9001, "9001", None), 142)


class FakeApi:
    def __init__(self, last_play_time=142000, last_play_cid="9001"):
        self.calls = []
        self.last_play_time = last_play_time
        self.last_play_cid = last_play_cid

    def __call__(self, url, cookie):
        self.calls.append(url)
        if url.endswith("/x/web-interface/nav"):
            return NAV
        if "/x/web-interface/view/detail" in url:
            return {"code": 0, "data": {"View": {
                "aid": 500, "bvid": BVID, "cid": "9001", "title": "t", "desc": "", "duration": 65,
                "owner": {"name": "u", "mid": 1}, "stat": {"view": 1},
                "pages": [{"cid": "9001", "page": 1, "part": "第一段", "duration": 300},
                          {"cid": "9002", "page": 2, "part": "第二段", "duration": 300}]}, "Tags": []}}
        if "/x/player/wbi/v2" in url:
            return {"code": 0, "data": {"last_play_time": self.last_play_time,
                                        "last_play_cid": self.last_play_cid}}
        raise AssertionError("unexpected url " + url)


class ResumePointTests(unittest.TestCase):
    def service(self, api):
        return BrowseService(cookie=lambda: COOKIE, fetch=api)

    def test_resume_point_uses_the_signed_player_api_for_the_requested_part(self):
        api = FakeApi(142000, "9001")
        point = self.service(api).resume_point(BVID, 1)
        self.assertEqual(point, {"seconds": 142, "page": 1, "duration": 300})
        call = [u for u in api.calls if "/x/player/wbi/v2" in u][-1]
        query = parse_qs(urlsplit(call).query)
        self.assertIn("w_rid", query)
        self.assertIn("wts", query)
        self.assertEqual(query.get("aid"), ["500"])
        self.assertEqual(query.get("cid"), ["9001"])

    def test_page_two_asks_for_page_twos_cid(self):
        api = FakeApi(106000, "9002")
        point = self.service(api).resume_point(BVID, "2")
        self.assertEqual(point, {"seconds": 106, "page": 2, "duration": 300})
        call = [u for u in api.calls if "/x/player/wbi/v2" in u][-1]
        self.assertEqual(parse_qs(urlsplit(call).query).get("cid"), ["9002"])

    def test_position_of_another_part_does_not_resume_page_two(self):
        api = FakeApi(142000, "9001")
        point = self.service(api).resume_point(BVID, 2)
        self.assertEqual(point["seconds"], 0)

    def test_finished_video_starts_over(self):
        api = FakeApi(-1000, "9001")
        self.assertEqual(self.service(api).resume_point(BVID, 1)["seconds"], 0)

    def test_missing_page_reports_zero_without_asking_bilibili(self):
        api = FakeApi(142000, "9001")
        point = self.service(api).resume_point(BVID, 9)
        self.assertEqual(point, {"seconds": 0, "page": 9, "duration": None})
        self.assertFalse(any("/x/player/wbi/v2" in u for u in api.calls))

    def test_bad_arguments_are_rejected(self):
        service = self.service(FakeApi())
        for bad in ("", "BV123", None, "../x"):
            with self.assertRaises(BrowseError):
                service.resume_point(bad, 1)
        for bad_page in ("x", 0, -1, True):
            with self.assertRaises(BrowseError):
                service.resume_point(BVID, bad_page)

    def test_bilibili_failure_is_reported_as_unavailable(self):
        def api(url, cookie):
            raise BrowseUnavailable("bilibili request failed")
        with self.assertRaises(BrowseUnavailable):
            self.service(api).resume_point(BVID, 1)


def get_json(url):
    try:
        with urlopen(url, timeout=5) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        return error.code, json.loads(error.read().decode("utf-8"))


class ResumeHttpTests(unittest.TestCase):
    def setUp(self):
        self.api = FakeApi(142000, "9001")
        self.service = BrowseService(cookie=lambda: COOKIE, fetch=self.api)
        self.server = make_server(0, service=self.service, idle_timeout=10, max_lifetime=60)
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)

    def test_resume_endpoint(self):
        status, payload = get_json(self.base + "/api/resume?bvid=" + BVID + "&page=1")
        self.assertEqual(status, 200)
        self.assertEqual(payload, {"ok": True, "seconds": 142, "page": 1, "duration": 300})
        status, payload = get_json(self.base + "/api/resume?bvid=" + BVID)
        self.assertEqual(status, 200)
        self.assertEqual(payload["seconds"], 142)
        status, payload = get_json(self.base + "/api/resume?bvid=" + BVID + "&page=2")
        self.assertEqual(payload["seconds"], 0)
        status, payload = get_json(self.base + "/api/resume?bvid=oops")
        self.assertEqual(status, 400)
        status, payload = get_json(self.base + "/api/resume?bvid=" + BVID + "&page=abc")
        self.assertEqual(status, 400)

    def test_resume_endpoint_maps_bilibili_failures_to_502(self):
        def api(url, cookie):
            raise BrowseUnavailable("bilibili request failed")
        self.service.fetch = api
        status, payload = get_json(self.base + "/api/resume?bvid=" + BVID)
        self.assertEqual(status, 502)
        self.assertEqual(payload["state"], "unavailable")


class HistoryLinkTests(unittest.TestCase):
    def test_history_items_link_to_the_part_that_was_watched(self):
        def api(url, cookie):
            if "/x/web-interface/history/cursor" in url:
                return {"code": 0, "data": {"cursor": {"max": 1, "view_at": 2}, "list": [
                    {"title": "multi", "cover": "http://i0.hdslb.com/e.jpg", "duration": 200, "progress": 50,
                     "author_name": "up", "author_mid": 3, "view_at": 1700000500,
                     "history": {"bvid": "BV1Fake00002", "page": 3}},
                    {"title": "first page", "cover": "http://i0.hdslb.com/e.jpg", "duration": 200, "progress": 50,
                     "author_name": "up", "author_mid": 3, "view_at": 1700000400,
                     "history": {"bvid": "BV1Fake00001", "page": 1}},
                    {"title": "no page", "cover": "http://i0.hdslb.com/e.jpg", "duration": 200, "progress": 50,
                     "author_name": "up", "author_mid": 3, "view_at": 1700000300,
                     "history": {"bvid": "BV1Fake00003"}},
                ]}}
            raise AssertionError("unexpected url " + url)
        items = BrowseService(cookie=lambda: COOKIE, fetch=api).feed("history")["items"]
        self.assertEqual(items[0]["url"], "https://www.bilibili.com/video/BV1Fake00002?p=3")
        self.assertEqual(items[1]["url"], "https://www.bilibili.com/video/BV1Fake00001")
        self.assertEqual(items[2]["url"], "https://www.bilibili.com/video/BV1Fake00003")


if __name__ == "__main__":
    unittest.main()
