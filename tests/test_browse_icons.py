"""Offline tests for the local icon catalogue and the Bilibili favicon cache."""
import unittest
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from relay import browse_icons as icons

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
ICO = b"\x00\x00\x01\x00" + b"\x00" * 32


class IconTests(unittest.TestCase):
    def test_every_tab_glyph_is_a_svg(self):
        for name in ("home", "dynamic", "favorites", "history", "related", "refresh", "grid", "single", "search"):
            svg = icons.glyph(name)
            self.assertIsNotNone(svg, name)
            self.assertTrue(svg.startswith("<svg"), name)
            self.assertIn("</svg>", svg, name)
        self.assertIsNone(icons.glyph("nope"))

    def test_brand_icon_downloads_once_and_is_cached(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls = []

            def fetch(url):
                calls.append(url)
                return ICO if url == icons.BRAND_URLS[0] else PNG

            raw, ctype = icons.brand_icon(Path(tmp), fetch=fetch)
            self.assertEqual(raw, ICO)
            self.assertEqual(ctype, "image/x-icon")
            self.assertEqual(calls, [icons.BRAND_URLS[0]])
            self.assertTrue((Path(tmp) / "bili.ico").is_file())

            # Later calls serve the cached copy without touching the network.
            def boom(url):
                raise AssertionError("must not fetch again")

            raw2, ctype2 = icons.brand_icon(Path(tmp), fetch=boom)
            self.assertEqual(raw2, ICO)
            self.assertEqual(ctype2, "image/x-icon")

    def test_brand_icon_falls_back_when_offline(self):
        with tempfile.TemporaryDirectory() as tmp:
            def offline(url):
                raise OSError("offline")

            raw, ctype = icons.brand_icon(Path(tmp), fetch=offline)
            self.assertEqual(ctype, "image/svg+xml")
            self.assertTrue(raw.startswith(b"<svg"))
            self.assertFalse((Path(tmp) / "bili.ico").exists())

    def test_brand_icon_rejects_non_image_payloads(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw, ctype = icons.brand_icon(Path(tmp), fetch=lambda url: b"<html>not an image</html>")
            self.assertEqual(ctype, "image/svg+xml")
            self.assertTrue(raw.startswith(b"<svg"))
            self.assertFalse((Path(tmp) / "bili.ico").exists())


if __name__ == "__main__":
    unittest.main()
