"""Install/uninstall tests for the Bilibili Browser PotPlayer extension (disposable HKCU key)."""
import json
import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from relay import potplayer_browser as pb


@unittest.skipUnless(os.name == "nt", "Windows registry test")
class BrowserInstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.base = self.root / "base"
        self.ext = self.root / "PlayParse"
        self.ext.mkdir()
        (self.ext / "MediaPlayParse - Bilibili.as").write_text("// upstream", encoding="utf-8")
        self.config = self.ext / "Bilibili_Config.json"
        self.config.write_text('{"cookie": "x"}', encoding="utf-8")
        self.reg_root = "Software\\BiliSessionRelayTest-" + uuid.uuid4().hex
        self.reg_key = self.reg_root + "\\ExtensionSection"
        self.pos_key = self.reg_root + "\\Positions"
        self.python = Path(sys.executable).resolve()
        self.ensure = Path(__file__).resolve().parents[1] / "tools" / "browse_ensure.py"

    def tearDown(self):
        import winreg
        for key in (self.reg_key, self.pos_key, self.reg_root):
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
            except OSError:
                pass
        self.tmp.cleanup()

    def _set_value(self, value):
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.reg_key) as key:
            winreg.SetValueEx(key, "MediaPlayParse", 0, winreg.REG_SZ, value)

    def _get_value(self):
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.reg_key) as key:
                value, _kind = winreg.QueryValueEx(key, "MediaPlayParse")
                return value
        except FileNotFoundError:
            return None

    def _get_pos(self):
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.pos_key) as key:
                return winreg.QueryValueEx(key, "CastListNavUrl")[0]
        except FileNotFoundError:
            return None

    def _set_pos(self, value):
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.pos_key) as key:
            winreg.SetValueEx(key, "CastListNavUrl", 0, winreg.REG_SZ, value)

    def _install(self, **kwargs):
        params = dict(python_exe=self.python, ensure_script=self.ensure, port=47292,
                      ext_dir=self.ext, reg_key=self.reg_key, positions_key=self.pos_key)
        params.update(kwargs)
        return pb.install_browser(self.base, self.config, **params)

    def test_install_copies_extension_writes_settings_and_restores_registry(self):
        self._set_value("MediaPlayParse - Bilibili.as/MediaPlayParse - YouTube.as")
        self._set_pos("https://www.bilibili.com/")
        result = self._install()
        self.assertEqual(result["state"], "browser-installed")
        self.assertEqual(result["url"], "http://127.0.0.1:47292/")
        self.assertEqual(result["registry"], "updated")

        source = pb.bundle_dir()
        for name in (pb.BROWSER_AS, pb.BROWSER_JS):
            self.assertEqual((self.ext / name).read_bytes(), (source / name).read_bytes())
        settings = json.loads((self.ext / pb.BROWSER_CONFIG).read_text(encoding="utf-8"))
        self.assertEqual(settings["url"], "http://127.0.0.1:47292/")
        self.assertTrue(settings["ensure_exe"].endswith("python.exe") or settings["ensure_exe"].endswith("pythonw.exe"))
        self.assertIn("browse_ensure.py", settings["ensure_args"])
        self.assertIn("--port 47292", settings["ensure_args"])
        self.assertIn("--watch-process PotPlayerMini64.exe", settings["ensure_args"])
        self.assertEqual(
            self._get_value(),
            "MediaPlayParse - Bilibili.as/MediaPlayParse - YouTube.as/" + pb.BROWSER_AS,
        )
        self.assertEqual(self._get_pos(), "http://127.0.0.1:47292/")
        metadata = json.loads((self.base / pb.METADATA_NAME).read_text(encoding="utf-8"))
        self.assertEqual(metadata["registry_value_before"], "MediaPlayParse - Bilibili.as/MediaPlayParse - YouTube.as")
        self.assertEqual(metadata["castlist_before"], "https://www.bilibili.com/")
        self.assertTrue((self.ext / "MediaPlayParse - Bilibili.as").is_file())

        again = self._install()
        self.assertEqual(again["registry"], "unchanged")
        self.assertEqual(self._get_value().count(pb.BROWSER_AS), 1)
        again_meta = json.loads((self.base / pb.METADATA_NAME).read_text(encoding="utf-8"))
        self.assertEqual(again_meta["castlist_before"], "https://www.bilibili.com/")

        removed = pb.uninstall_browser(self.base)
        self.assertEqual(removed["state"], "browser-uninstalled")
        self.assertEqual(removed["registry"], "restored")
        self.assertEqual(self._get_value(), "MediaPlayParse - Bilibili.as/MediaPlayParse - YouTube.as")
        self.assertEqual(self._get_pos(), "https://www.bilibili.com/")
        for name in (pb.BROWSER_AS, pb.BROWSER_JS, pb.BROWSER_CONFIG):
            self.assertFalse((self.ext / name).exists(), name)
        self.assertFalse((self.base / pb.METADATA_NAME).exists())
        self.assertTrue((self.ext / "MediaPlayParse - Bilibili.as").is_file())

    def test_uninstall_removes_value_when_none_existed_before(self):
        result = self._install()
        self.assertEqual(result["registry"], "updated")
        self.assertEqual(self._get_value(), pb.BROWSER_AS)
        self.assertEqual(self._get_pos(), "http://127.0.0.1:47292/")
        removed = pb.uninstall_browser(self.base)
        self.assertEqual(removed["registry"], "removed")
        self.assertIsNone(self._get_value())
        self.assertIsNone(self._get_pos())

    def test_uninstall_without_metadata_is_a_no_op(self):
        self.assertEqual(pb.uninstall_browser(self.base), {"state": "browser-not-installed"})

    def test_build_settings_rejects_quotes_and_install_requires_sources(self):
        with self.assertRaises(ValueError):
            pb.build_settings(port=1, python_exe='C:\\a"b\\python.exe', ensure_script="x.py")
        with self.assertRaises(ValueError):
            pb.extension_dir(None)
        empty = self.root / "empty-src"
        empty.mkdir()
        with self.assertRaises(FileNotFoundError):
            self._install(source_dir=empty)
        with self.assertRaises(FileNotFoundError):
            self._install(ext_dir=self.root / "missing")


if __name__ == "__main__":
    unittest.main()
