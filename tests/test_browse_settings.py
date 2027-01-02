"""Offline tests for danmaku style editing and the page-settings glue."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from relay.potplayer import apply_danmaku_settings, read_danmaku_settings, rendered_danmaku_settings
from relay import cli

DANMAKU_BASE = """{
 // existing setting comment
 "cookie": "old; cookie",
 "danmaku": {
   // keep this comment
   "enable": true,
   "server": "https://subtitle.example",
   "font": "微软雅黑",
   "fontSize": 30.0,
   "opacity": 0.8,
   "displayArea": 0.8,
   "stayTime": 15.0
 },
 "showRecommendedVideos": true
}"""


class DanmakuStyleTests(unittest.TestCase):
    def test_read_settings_returns_style_fields(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "Bilibili_Config.json"
            p.write_text(DANMAKU_BASE, encoding="utf-8")
            self.assertEqual(read_danmaku_settings(p), {
                "server": "https://subtitle.example", "enable": True, "font": "微软雅黑",
                "fontSize": 30.0, "opacity": 0.8, "displayArea": 0.8, "stayTime": 15.0,
            })

    def test_missing_fields_fall_back_to_defaults(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "Bilibili_Config.json"
            p.write_text('{"danmaku": {"enable": false, "server": "http://127.0.0.1:47291"}}', encoding="utf-8")
            out = read_danmaku_settings(p)
            self.assertEqual(out["enable"], False)
            self.assertEqual(out["font"], "微软雅黑")
            self.assertEqual(out["fontSize"], 30.0)
            self.assertEqual(out["opacity"], 0.8)
            self.assertEqual(out["displayArea"], 0.8)
            self.assertEqual(out["stayTime"], 15.0)
            self.assertIsNone(read_danmaku_settings(Path(d) / "missing.json"))
            (Path(d) / "bad.json").write_text("not json", encoding="utf-8")
            self.assertIsNone(read_danmaku_settings(Path(d) / "bad.json"))

    def test_renders_only_requested_fields_and_keeps_comments(self):
        out = rendered_danmaku_settings(DANMAKU_BASE, {"fontSize": 36, "opacity": 0.5, "stayTime": 8.0})
        self.assertIn('"fontSize": 36.0,', out)
        self.assertIn('"opacity": 0.5,', out)
        self.assertIn('"stayTime": 8.0', out)
        self.assertIn('"displayArea": 0.8,', out)
        self.assertIn('"font": "微软雅黑"', out)
        self.assertIn('"cookie": "old; cookie"', out)
        self.assertIn("// keep this comment", out)
        self.assertIn("// existing setting comment", out)
        self.assertIn('"showRecommendedVideos": true', out)
        out = rendered_danmaku_settings(DANMAKU_BASE, {"font": "SimHei", "enable": False, "displayArea": 0.5})
        self.assertIn('"font": "SimHei"', out)
        self.assertIn('"enable": false', out)
        self.assertIn('"displayArea": 0.5,', out)

    def test_rejects_invalid_values(self):
        for bad in ({"fontSize": 5}, {"fontSize": 99}, {"fontSize": "big"}, {"fontSize": True},
                    {"opacity": 1.5}, {"opacity": -0.1}, {"displayArea": 0.05}, {"stayTime": 0},
                    {"stayTime": 120}, {"enable": "yes"}, {"font": ""}, {"font": 'a"b'}, {"unknown": 1},
                    {}, None, {"density": 0.5}):
            with self.assertRaises(ValueError, msg=str(bad)):
                rendered_danmaku_settings(DANMAKU_BASE, bad)

    def test_apply_writes_backup_and_reports_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "Bilibili_Config.json"
            p.write_text(DANMAKU_BASE, encoding="utf-8")
            backup = Path(d) / "backup"
            self.assertEqual(apply_danmaku_settings(p, {"fontSize": 24.0, "opacity": 0.6}, backup_dir=backup), "updated")
            self.assertEqual((backup / "Bilibili_Config.before-style.json").read_text(encoding="utf-8"), DANMAKU_BASE)
            self.assertEqual(read_danmaku_settings(p)["fontSize"], 24.0)
            self.assertEqual(read_danmaku_settings(p)["opacity"], 0.6)
            self.assertIn('"cookie": "old; cookie"', p.read_text(encoding="utf-8"))
            self.assertEqual(apply_danmaku_settings(p, {"fontSize": 24.0, "opacity": 0.6}, backup_dir=backup), "unchanged")
            with self.assertRaises(ValueError):
                apply_danmaku_settings(p, {"fontSize": 400}, backup_dir=backup)
            self.assertEqual(read_danmaku_settings(p)["fontSize"], 24.0)


class PageSettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.config = self.base / "Bilibili_Config.json"
        self.config.write_text(DANMAKU_BASE, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_defaults_without_any_prefs(self):
        self.assertEqual(cli.browse_settings(self.base, self.config), {
            "video": {"onEnded": "pause", "reportProgress": True, "autoRelated": False},
            "danmaku": {"enable": True, "font": "微软雅黑", "fontSize": 30.0, "opacity": 0.8,
                        "displayArea": 0.8, "stayTime": 15.0, "density": 1.0},
        })
        # without a config file the danmaku block falls back to defaults
        other = cli.browse_settings(self.base, None)
        self.assertEqual(other["danmaku"]["enable"], False)
        self.assertEqual(other["danmaku"]["fontSize"], 30.0)

    def test_update_video_and_danmaku_persist(self):
        out = cli.update_browse_settings(self.base, self.config, {"video": {"onEnded": "next"}})
        self.assertEqual(out["video"], {"onEnded": "next", "reportProgress": True, "autoRelated": False})
        prefs = json.loads((self.base / "state" / "browse-prefs.json").read_text(encoding="utf-8"))
        self.assertEqual(prefs, {"onEnded": "next", "density": 1.0, "reportProgress": True, "autoRelated": False})

        # progress reporting is a video preference too: switching it off is remembered
        out = cli.update_browse_settings(self.base, self.config, {"video": {"reportProgress": False}})
        self.assertEqual(out["video"], {"onEnded": "next", "reportProgress": False, "autoRelated": False})
        self.assertFalse(cli.read_browse_prefs(self.base)["reportProgress"])
        self.assertEqual(json.loads((self.base / "state" / "browse-prefs.json").read_text(encoding="utf-8"))["reportProgress"], False)
        cli.update_browse_settings(self.base, self.config, {"video": {"reportProgress": True}})

        # auto-play related videos: off by default, switching it on is remembered on its own
        self.assertFalse(out["video"]["autoRelated"])
        out = cli.update_browse_settings(self.base, self.config, {"video": {"autoRelated": True}})
        self.assertEqual(out["video"], {"onEnded": "next", "reportProgress": True, "autoRelated": True})
        self.assertTrue(cli.read_browse_prefs(self.base)["autoRelated"])
        saved = json.loads((self.base / "state" / "browse-prefs.json").read_text(encoding="utf-8"))
        self.assertEqual((saved["autoRelated"], saved["reportProgress"], saved["onEnded"]), (True, True, "next"))
        # ... and off again
        out = cli.update_browse_settings(self.base, self.config, {"video": {"autoRelated": False}})
        self.assertFalse(out["video"]["autoRelated"])
        self.assertFalse(cli.read_browse_prefs(self.base)["autoRelated"])

        out = cli.update_browse_settings(self.base, self.config, {"danmaku": {"fontSize": 36, "displayArea": 0.5, "density": 0.4}})
        self.assertEqual(out["danmaku"]["fontSize"], 36.0)
        self.assertEqual(out["danmaku"]["displayArea"], 0.5)
        self.assertEqual(out["danmaku"]["density"], 0.4)
        self.assertEqual(read_danmaku_settings(self.config)["fontSize"], 36.0)
        self.assertEqual(read_danmaku_settings(self.config)["displayArea"], 0.5)
        self.assertEqual(json.loads((self.base / "state" / "browse-prefs.json").read_text(encoding="utf-8"))["density"], 0.4)
        self.assertTrue((self.base / "backups" / "Bilibili_Config.before-style.json").is_file())

        out = cli.update_browse_settings(self.base, self.config, {"danmaku": {"enable": False}})
        self.assertFalse(out["danmaku"]["enable"])
        self.assertFalse(read_danmaku_settings(self.config)["enable"])
        # reads back identically
        self.assertEqual(cli.browse_settings(self.base, self.config), out)

    def test_update_rejects_bad_payloads_without_writing(self):
        before = self.config.read_text(encoding="utf-8")
        bad_payloads = [
            {"video": {"onEnded": "loop"}},
            {"video": {"reportProgress": "yes"}},
            {"video": {"reportProgress": 1}},
            {"video": {"autoRelated": "yes"}},
            {"video": {"autoRelated": 1}},
            {"video": {"autoRelated": None}},
            {"danmaku": {"fontSize": 999}},
            {"danmaku": {"density": 5}},
            {"danmaku": {"density": "high"}},
            {"danmaku": {"nope": 1}},
            {"danmaku": "loud"},
            {"video": {"onEnded": "next"}, "danmaku": {"opacity": 9}},   # prefs change must not stick when style fails
            "not a dict",
        ]
        for payload in bad_payloads:
            with self.assertRaises(ValueError, msg=str(payload)):
                cli.update_browse_settings(self.base, self.config, payload)
        self.assertEqual(self.config.read_text(encoding="utf-8"), before)
        self.assertFalse((self.base / "state" / "browse-prefs.json").exists())

    def test_danmaku_style_needs_a_config_file(self):
        with self.assertRaises(ValueError):
            cli.update_browse_settings(self.base, None, {"danmaku": {"fontSize": 20}})
        # video preference alone does not need the config
        out = cli.update_browse_settings(self.base, None, {"video": {"onEnded": "next"}})
        self.assertEqual(out["video"], {"onEnded": "next", "reportProgress": True, "autoRelated": False})

    def test_corrupt_or_out_of_range_prefs_fall_back(self):
        state = self.base / "state"
        state.mkdir(parents=True)
        (state / "browse-prefs.json").write_text(json.dumps({"onEnded": "weird", "density": 99}), encoding="utf-8")
        self.assertEqual(cli.read_browse_prefs(self.base), {"onEnded": "pause", "density": 1.0, "reportProgress": True, "autoRelated": False})
        (state / "browse-prefs.json").write_text("not json", encoding="utf-8")
        self.assertEqual(cli.read_browse_prefs(self.base), {"onEnded": "pause", "density": 1.0, "reportProgress": True, "autoRelated": False})
        # a non-boolean autoRelated stays off; a real true is kept
        (state / "browse-prefs.json").write_text(json.dumps({"autoRelated": "on"}), encoding="utf-8")
        self.assertFalse(cli.read_browse_prefs(self.base)["autoRelated"])
        (state / "browse-prefs.json").write_text(json.dumps({"autoRelated": 1}), encoding="utf-8")
        self.assertFalse(cli.read_browse_prefs(self.base)["autoRelated"])
        (state / "browse-prefs.json").write_text(json.dumps({"autoRelated": True}), encoding="utf-8")
        self.assertTrue(cli.read_browse_prefs(self.base)["autoRelated"])
        # a non-boolean reportProgress falls back to on
        (state / "browse-prefs.json").write_text(json.dumps({"reportProgress": "off"}), encoding="utf-8")
        self.assertTrue(cli.read_browse_prefs(self.base)["reportProgress"])
        (state / "browse-prefs.json").write_text(json.dumps({"reportProgress": False}), encoding="utf-8")
        self.assertFalse(cli.read_browse_prefs(self.base)["reportProgress"])


if __name__ == "__main__":
    unittest.main()
