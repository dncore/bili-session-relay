"""Offline tests for the transient loopback danmaku HTTP service."""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import ProxyHandler, build_opener
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from relay.danmaku_server import DanmakuService, make_server, serve_until_idle

XML = '<i><d p="1.0,1,25,16777215,0,0,0,1">hello</d></i>'
OPENER = build_opener(ProxyHandler({}))


def get(url):
    try:
        with OPENER.open(url, timeout=5) as response:
            return response.status, response.headers, response.read()
    except HTTPError as error:
        return error.code, error.headers, error.read()


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.calls = []

        def fake_fetch(url):
            self.calls.append(url)
            if "subtitle" in url:
                return json.dumps({"body": [{"from": 0.5, "to": 1.25, "content": "字幕"}]}).encode("utf-8")
            return XML.encode("utf-8")

        self.service = DanmakuService(cache_dir=Path(self.tmp.name) / "cache", fetch=fake_fetch)
        self.server = make_server(0, service=self.service, idle_timeout=5, max_lifetime=30)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)
        self.tmp.cleanup()

    def test_health_and_ass_endpoint(self):
        status, headers, body = get("http://127.0.0.1:%d/health" % self.port)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["service"], "bili-session-relay-danmaku")
        query = "font=%s&font_size=30&alpha=0.8&display_area=0.8&duration_marquee=15&duration_still=15&cid=12345" % quote("微软雅黑")
        status, headers, body = get("http://127.0.0.1:%d/subtitle?%s" % (self.port, query))
        self.assertEqual(status, 200)
        self.assertIn("text/plain", headers.get("Content-Type", ""))
        text = body.decode("utf-8")
        self.assertIn("[Script Info]", text)
        self.assertIn("Dialogue: 0,0:00:01.00,0:00:16.00,Danmaku,,0,0,0,,", text)
        self.assertIn("微软雅黑", text)
        self.assertEqual(self.calls, ["https://api.bilibili.com/x/v1/dm/list.so?oid=12345"])

    def test_subtitle_proxy_returns_srt_and_rejects_other_hosts(self):
        status, _headers, body = get("http://127.0.0.1:%d/subtitle?url=%s" % (self.port, quote("http://aisubtitle.hdslb.com/bfs/ai_subtitle/x.json", safe="")))
        self.assertEqual(status, 200)
        self.assertIn("00:00:00,500 --> 00:00:01,250", body.decode("utf-8"))
        self.assertEqual(self.calls[-1], "https://aisubtitle.hdslb.com/bfs/ai_subtitle/x.json")
        for bad in ("https://evil.example/x.json", "file:///C:/x", "https://aisubtitle.hdslb.com@evil.example/x.json", "https://aisubtitle.hdslb.com:444/x.json"):
            status, _headers, _body = get("http://127.0.0.1:%d/subtitle?url=%s" % (self.port, quote(bad, safe="")))
            self.assertEqual(status, 400, bad)

    def test_bad_requests_and_head(self):
        for path in ("/subtitle", "/subtitle?cid=abc", "/subtitle?cid=../1", "/nope"):
            status, _headers, _body = get("http://127.0.0.1:%d%s" % (self.port, path))
            self.assertEqual(status, 404 if path == "/nope" else 400, path)
        import urllib.request
        request = urllib.request.Request("http://127.0.0.1:%d/health" % self.port, method="HEAD")
        with OPENER.open(request, timeout=5) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.read(), b"")

    def test_fetch_fallback_and_cache_avoid_refetch(self):
        calls = []
        def fetch(url):
            calls.append(url)
            if "api.bilibili.com" in url:
                raise OSError("primary down")
            return XML.encode("utf-8")
        service = DanmakuService(cache_dir=Path(self.tmp.name) / "cache2", fetch=fetch)
        self.assertIn("<i>", service.get_xml("999"))
        self.assertIn("<i>", service.get_xml("999"))
        self.assertEqual(calls, ["https://api.bilibili.com/x/v1/dm/list.so?oid=999", "https://comment.bilibili.com/999.xml"])

    def test_subtitle_request_records_playback_signal(self):
        state_path = Path(self.tmp.name) / "state" / "danmaku-playback.json"
        server = make_server(0, service=self.service, idle_timeout=5, max_lifetime=30, state_path=state_path)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            self.assertFalse(state_path.exists())
            status, _headers, _body = get("http://127.0.0.1:%d/subtitle?cid=424242" % port)
            self.assertEqual(status, 200)
            payload = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(payload["cid"], "424242")
            self.assertGreater(payload["at"], 0)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(3)

    def test_idle_timeout_stops_transient_server(self):
        server = make_server(0, service=self.service, idle_timeout=0.25, max_lifetime=5)
        port = server.server_address[1]
        thread = threading.Thread(target=serve_until_idle, args=(server,), daemon=True)
        thread.start()
        thread.join(3)
        self.assertFalse(thread.is_alive())
        with self.assertRaises((URLError, OSError)):
            OPENER.open("http://127.0.0.1:%d/health" % port, timeout=0.5)


    def test_density_preference_scales_danmaku_rows(self):
        prefs = Path(self.tmp.name) / "state" / "browse-prefs.json"
        prefs.parent.mkdir(parents=True)
        xml = "<i>" + "".join('<d p="1.0,1,25,16777215,0,0,0,%d">弹幕%d</d>' % (i, i) for i in range(40)) + "</i>"
        service = DanmakuService(fetch=lambda url: xml.encode("utf-8"))
        server = make_server(0, service=service, idle_timeout=5, max_lifetime=30, prefs_path=prefs)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            query = "font_size=30&alpha=0.8&display_area=0.8&duration_marquee=15&duration_still=15&cid=12345"
            url = "http://127.0.0.1:%d/subtitle?%s" % (port, query)
            status, _headers, body = get(url)
            self.assertEqual(status, 200)
            full = [line for line in body.decode("utf-8").splitlines() if line.startswith("Dialogue:")]
            prefs.write_text(json.dumps({"density": 0.3}), encoding="utf-8")
            status, _headers, body = get(url)
            self.assertEqual(status, 200)
            low = [line for line in body.decode("utf-8").splitlines() if line.startswith("Dialogue:")]
            self.assertGreater(len(full), len(low))
            self.assertGreater(len(low), 0)
            # broken preference falls back to the default density
            prefs.write_text("not json", encoding="utf-8")
            status, _headers, body = get(url)
            again = [line for line in body.decode("utf-8").splitlines() if line.startswith("Dialogue:")]
            self.assertEqual(len(again), len(full))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(3)

if __name__ == "__main__":
    unittest.main()
