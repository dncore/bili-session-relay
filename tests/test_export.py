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
