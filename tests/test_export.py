"""Offline tests for the explicit settings export; uses a disposable file."""
import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from relay.potplayer import rendered_cookie, sync_config
BASE='''{
 // existing setting comment
 "cookie": "old; cookie",
 "danmaku": {"enable":false, "font":"my font"},
 "showRecommendedVideos": true
}'''
class ExportTests(unittest.TestCase):
    def test_preserves_comments_settings_and_quotes_cookie(self):
        value='DedeUserID=98765; SESSDATA=a"b\\c; foo=bar'
        out=rendered_cookie(BASE,value)
        self.assertIn('// existing setting comment',out)
        self.assertIn('"danmaku": {"enable":false, "font":"my font"}',out)
        self.assertIn('"cookie": '+__import__('json').dumps(value,ensure_ascii=False),out)
    def test_reject_missing_or_duplicate_cookie_field(self):
        with self.assertRaises(ValueError): rendered_cookie('{"cookie":"one","cookie":"two"}','after')
        with self.assertRaises(ValueError): rendered_cookie('{"other":1}','after')
    def test_backup_and_no_rewrite_when_same(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'Bilibili_Config.json';p.write_text(BASE,encoding='utf-8')
            backup=Path(d)/'backup'
            self.assertEqual(sync_config(p,'same-value',backup_dir=backup),'updated')
            self.assertEqual((backup/'Bilibili_Config.initial.json').read_text(encoding='utf-8'),BASE)
            self.assertEqual(sync_config(p,'same-value',backup_dir=backup),'unchanged')
            self.assertEqual((backup/'Bilibili_Config.initial.json').read_text(encoding='utf-8'),BASE)
    def test_invalid_cookie_no_write(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'Bilibili_Config.json';p.write_text(BASE,encoding='utf-8')
            with self.assertRaises(ValueError): sync_config(p,'bad\ncookie',backup_dir=None)
            self.assertEqual(p.read_text(encoding='utf-8'),BASE)
if __name__=='__main__': unittest.main()

DANMAKU_BASE = """{
 // existing setting comment
 "cookie": "old; cookie",
 "danmaku": {
   // keep this comment
   "enable": true,
   "server": "https://subtitle.chen310.repl.co",
   "font": "微软雅黑",
   "fontSize": 30.0,
   "opacity": 0.8,
   "displayArea": 0.8,
   "stayTime": 15.0
 },
 "showRecommendedVideos": true
}"""


class DanmakuConfigTests(unittest.TestCase):
    def test_updates_only_danmaku_fields_and_preserves_cookie_and_layout(self):
        from relay.potplayer import rendered_danmaku_config
        server = "http://127.0.0.1:47291"
        out = rendered_danmaku_config(DANMAKU_BASE, server, enable=False)
        self.assertIn('"server": "http://127.0.0.1:47291"', out)
        self.assertIn('"enable": false', out)
        self.assertIn('"cookie": "old; cookie"', out)
        self.assertIn('// keep this comment', out)
        self.assertIn('"font": "微软雅黑"', out)
        self.assertIn('"showRecommendedVideos": true', out)

    def test_rejects_invalid_server_and_missing_fields(self):
        from relay.potplayer import rendered_danmaku_config
        for bad in ("", "javascript:alert(1)", "http://127.0.0.1:47291?x=1", "https://evil.example\nX", "http://[::1]:80"):
            with self.assertRaises(ValueError, msg=bad):
                rendered_danmaku_config(DANMAKU_BASE, bad)
        with self.assertRaises(ValueError):
            rendered_danmaku_config('{"cookie":"x"}', "http://127.0.0.1:47291")
        with self.assertRaises(ValueError):
            rendered_danmaku_config('{"danmaku":{"server":"a","server":"b","enable":true}}', "http://127.0.0.1:47291")

    def test_sync_backup_unchanged_and_restore_keeps_new_cookie(self):
        from relay.potplayer import read_danmaku_config, restore_danmaku_config, sync_danmaku_config, sync_config
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'Bilibili_Config.json'
            p.write_text(DANMAKU_BASE, encoding='utf-8')
            backup = Path(d) / 'backup'
            self.assertEqual(sync_danmaku_config(p, 'http://127.0.0.1:47291', enable=True, backup_dir=backup), 'updated')
            self.assertEqual((backup / 'Bilibili_Config.before-danmaku.json').read_text(encoding='utf-8'), DANMAKU_BASE)
            self.assertEqual(sync_danmaku_config(p, 'http://127.0.0.1:47291', enable=True, backup_dir=backup), 'unchanged')
            self.assertEqual(read_danmaku_config(p), {'server': 'http://127.0.0.1:47291', 'enable': True})
            self.assertEqual(sync_config(p, 'new-cookie-value', backup_dir=backup), 'updated')
            self.assertEqual(restore_danmaku_config(p, backup_dir=backup), 'restored')
            restored = p.read_text(encoding='utf-8')
            self.assertIn('"cookie": "new-cookie-value"', restored)
            self.assertIn('"server": "https://subtitle.chen310.repl.co"', restored)
            self.assertIn('"enable": true', restored)
            self.assertEqual(restore_danmaku_config(p, backup_dir=backup), 'unchanged')
            with self.assertRaises(FileNotFoundError):
                restore_danmaku_config(p, backup_dir=Path(d) / 'missing')

    def test_invalid_config_does_not_write(self):
        from relay.potplayer import sync_danmaku_config
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'Bilibili_Config.json'
            p.write_text(DANMAKU_BASE, encoding='utf-8')
            with self.assertRaises(ValueError):
                sync_danmaku_config(p, 'http://127.0.0.1:99999', enable=True, backup_dir=Path(d) / 'backup')
            self.assertEqual(p.read_text(encoding='utf-8'), DANMAKU_BASE)

    def test_locked_target_falls_back_to_inplace_write(self):
        from unittest import mock
        from relay.potplayer import sync_danmaku_config
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / 'Bilibili_Config.json'
            target.write_text(DANMAKU_BASE, encoding='utf-8')
            backup = Path(d) / 'backup'
            with mock.patch('relay.potplayer.os.replace', side_effect=PermissionError(13, 'target locked')):
                result = sync_danmaku_config(target, 'http://127.0.0.1:47291', enable=True, backup_dir=backup)
            self.assertEqual(result, 'updated')
            self.assertIn('"server": "http://127.0.0.1:47291"', target.read_text(encoding='utf-8'))
            self.assertEqual((backup / 'Bilibili_Config.before-danmaku.json').read_text(encoding='utf-8'), DANMAKU_BASE)


class CookieEquivalenceTests(unittest.TestCase):
    def test_volatile_blsid_alone_is_not_a_change(self):
        from relay.potplayer import cookie_equivalent, cookie_pairs, sync_config
        old = "SESSDATA=a%2Cb; bili_jct=csrf; DedeUserID=42; b_lsid=10A6C894E_1A2D55E2036"
        new = "SESSDATA=a%2Cb; bili_jct=csrf; DedeUserID=42; b_lsid=57C10910410_1A2D55E3D91"
        self.assertTrue(cookie_equivalent(old, new))
        self.assertTrue(cookie_equivalent(new, old))
        # order does not matter
        self.assertTrue(cookie_equivalent("a=1; b=2", "b=2; a=1"))
        # a real auth change or any other cookie change is a change
        self.assertFalse(cookie_equivalent(old, new.replace("csrf", "csrf2")))
        self.assertFalse(cookie_equivalent(old, new.replace("bili_jct=csrf; ", "")))
        self.assertFalse(cookie_equivalent(old, new + "; buvid3=zzz"))
        self.assertFalse(cookie_equivalent("", new))
        self.assertFalse(cookie_equivalent(None, "a=1"))
        self.assertEqual(cookie_pairs("a=1; b=x=y"), {"a": "1", "b": "x=y"})

    def test_sync_config_skips_write_when_only_blsid_differs(self):
        from relay.potplayer import sync_config
        import tempfile
        base = '{\n // keep\n "cookie": "SESSDATA=s; bili_jct=j; DedeUserID=1; b_lsid=OLD",\n "danmaku": {"enable": false}\n}'
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "Bilibili_Config.json"
            p.write_text(base, encoding="utf-8")
            backup = Path(d) / "backup"
            # a fresh b_lsid only -> reported unchanged, file untouched, no backup churn
            self.assertEqual(sync_config(p, "SESSDATA=s; bili_jct=j; DedeUserID=1; b_lsid=NEW", backup_dir=backup), "unchanged")
            self.assertEqual(p.read_text(encoding="utf-8"), base)
            self.assertFalse(backup.exists())
            # a real change is still written
            self.assertEqual(sync_config(p, "SESSDATA=s2; bili_jct=j; DedeUserID=1; b_lsid=NEW", backup_dir=backup), "updated")
            self.assertIn('"cookie": "SESSDATA=s2; bili_jct=j; DedeUserID=1; b_lsid=NEW"', p.read_text(encoding="utf-8"))
