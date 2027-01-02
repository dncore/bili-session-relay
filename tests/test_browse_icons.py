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

    def test_dynamic_glyph_is_the_outlined_four_blade_pinwheel(self):
        # Traced from the reference drawing: four "D" shapes (a diameter from
        # the centre plus a semicircular arc) turned a quarter each, drawn as
        # strokes only (no fills), so it renders through the CSS mask.
        import re
        import xml.etree.ElementTree as ET
        svg = icons.glyph("dynamic")
        root = ET.fromstring(svg)
        ns = "{http://www.w3.org/2000/svg}"
        self.assertEqual(root.tag, ns + "svg")
        self.assertEqual(root.get("viewBox"), "0 0 24 24")
        self.assertEqual(root.get("fill"), "none")
        self.assertEqual(root.get("stroke"), "#000")
        self.assertEqual(root.get("stroke-linecap"), "round")
        self.assertEqual(root.get("stroke-linejoin"), "round")
        stroke = float(root.get("stroke-width"))
        self.assertTrue(1.3 <= stroke <= 1.7, stroke)
        self.assertNotIn("fill-rule", svg)                 # no filled even-odd blades any more
        paths = root.findall(ns + "path")
        self.assertEqual(len(paths), 1)
        d = paths[0].get("d")
        blades = re.findall(r"M[^M]+", d)
        self.assertEqual(len(blades), 4, d)                # four blades, one sub-path each
        for blade in blades:
            self.assertTrue(blade.startswith("M12 12"), blade)   # every blade starts at the centre
            arcs = re.findall(r"A([0-9.]+) ([0-9.]+) 0 0 1 12 12", blade)
            self.assertEqual(len(arcs), 1, blade)                 # one semicircle back to the centre
            self.assertEqual(arcs[0][0], arcs[0][1], blade)
            self.assertAlmostEqual(float(arcs[0][0]), 4.99, places=2)   # radius = half the blade length
            self.assertTrue(blade.endswith("12 12"), blade)
        # quarter turns: the four blades point up, right, down and left
        self.assertTrue(any("V2.02" in b for b in blades))
        self.assertTrue(any("H21.98" in b for b in blades))
        self.assertTrue(any("V21.98" in b for b in blades))
        self.assertTrue(any("H2.02" in b for b in blades))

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
