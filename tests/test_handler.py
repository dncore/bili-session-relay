"""Registry backup/restore tests using a disposable HKCU test key."""
import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from relay import handler


@unittest.skipUnless(os.name == "nt", "Windows registry test")
class HandlerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = "Software\\BiliSessionRelayTest-" + uuid.uuid4().hex
        self.key = self.root + "\\potplayer"
        self.python = Path(sys.executable).resolve()
        self.entry = Path(__file__).resolve()

    def tearDown(self):
        try:
            handler.delete_key_tree(self.root)
        finally:
            self.tmp.cleanup()

    def test_installs_and_restores_existing_user_override_exactly(self):
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.key + r"\shell\open\command") as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, '"old-player.exe" "%1"')
            winreg.SetValueEx(key, "Extra", 0, winreg.REG_SZ, "keep-me")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.key + r"\Custom") as key:
            winreg.SetValueEx(key, "Flag", 0, winreg.REG_SZ, "yes")
        before = handler.dump_key_tree(self.key)

        result = handler.install_handler(self.base, self.python, self.entry, key_path=self.key)
        self.assertEqual(result["state"], "installed")
        self.assertEqual(result["previous"], "backed-up")
        command = handler._read_command(self.key)
        self.assertIn('"%1"', command)
        self.assertIn(str(self.python), command)
        self.assertIn(str(self.entry), command)
        self.assertTrue((self.base / "protocol-handler.json").is_file())
        self.assertIsNotNone(result["backup"])
        self.assertTrue((self.base / "backups" / result["backup"]).is_file())

        removed = handler.uninstall_handler(self.base, key_path=self.key)
        self.assertEqual(removed["state"], "uninstalled")
        self.assertEqual(removed["previous"], "restored")
        self.assertEqual(handler.dump_key_tree(self.key), before)
        self.assertFalse((self.base / "protocol-handler.json").exists())

    def test_installs_and_removes_when_no_previous_user_override(self):
        result = handler.install_handler(self.base, self.python, self.entry, key_path=self.key)
        self.assertEqual(result["previous"], "none")
        self.assertEqual(handler._read_command(self.key), result["command"])
        removed = handler.uninstall_handler(self.base, key_path=self.key)
        self.assertEqual(removed["previous"], "removed")
        self.assertFalse(handler._key_exists(self.key))
        self.assertEqual(handler.uninstall_handler(self.base, key_path=self.key), {"state": "not-installed"})

    def test_reinstall_preserves_original_backup_metadata(self):
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.key + r"\shell\open\command") as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, '"original.exe" "%1"')
        first = handler.install_handler(self.base, self.python, self.entry, key_path=self.key)
        second = handler.install_handler(self.base, self.python, self.entry, key_path=self.key)
        self.assertEqual(first["backup"], second["backup"])
        self.assertEqual(second["previous"], "backed-up")
        handler.uninstall_handler(self.base, key_path=self.key)
        self.assertEqual(handler._read_command(self.key), '"original.exe" "%1"')


if __name__ == "__main__":
    unittest.main()
