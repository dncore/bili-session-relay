"""Offline tests for clean-room danmaku conversion and layout."""
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from relay.danmaku import DanmakuError, json_subtitle_to_srt, normalize_style, parse_xml, xml_to_ass


XML = '''<?xml version="1.0" encoding="UTF-8"?><i>
<d p="1.5,1,25,16777215,0,0,0,1">普通 {弹幕}</d>
<d p="2.0,5,25,16711680,0,0,0,2">顶部</d>
<d p="3.0,4,25,255,0,0,0,3">底部</d>
<d p="4.0,7,25,16777215,0,0,0,4">{"should":"skip"}</d>
<d p="5.0,1,25,0,0,0,0,5">黑色</d>
<d p="bad,1,25,0,0,0,0,6">忽略</d>
<d p="6.0,1,25,16777215,0,0,0,7">第一行/n第二行</d>
<d p="7.0,2,18,16777215,0,0,0,8">小字</d>
</i>'''


def dialogue_lines(ass):
    return [line for line in ass.splitlines() if line.startswith("Dialogue:")]


class DanmakuConversionTests(unittest.TestCase):
    def test_header_style_and_opacity(self):
        ass = xml_to_ass('<i></i>', width=1280, height=720, font="TestFont", font_size=40, opacity=0.8, display_area=0.75)
        self.assertIn("[Script Info]", ass)
        self.assertIn("PlayResX: 1280", ass)
        self.assertIn("PlayResY: 720", ass)
        style = next(line for line in ass.splitlines() if line.startswith("Style:"))
        self.assertIn("Danmaku,TestFont,40.0,&H33FFFFFF,&H33FFFFFF,&H33000000", style)
        self.assertEqual(dialogue_lines(ass), [])

    def test_modes_colors_escaping_and_duration(self):
        ass = xml_to_ass(XML, width=1280, height=720, font="TestFont", font_size=40, opacity=0.8, display_area=0.8, duration_marquee=10, duration_still=4)
        lines = dialogue_lines(ass)
        self.assertEqual(len(lines), 6)
        joined = "\n".join(lines)
        self.assertNotIn("should", joined)
        self.assertIn("\\{弹幕\\}", joined)
        self.assertIn("\\c&H0000FF&", joined)       # red: RGB FF0000 -> ASS 0000FF
        self.assertIn("\\c&HFF0000&", joined)       # blue: RGB 0000FF -> ASS FF0000
        self.assertIn("\\c&H000000&", joined)
        self.assertIn("\\3c&HFFFFFF&", joined)
        self.assertIn("\\an8\\pos(640,4)", joined)
        self.assertIn("\\an2\\pos(640,572)", joined)
        self.assertIn("第一行\\N第二行", joined)
        # base 40: standard raw size 25 -> 40; raw size 18 -> 28.8 -> \fs29
        self.assertIn("\\fs29", joined)
        scroll = next(line for line in lines if "普通" in line)
        self.assertIn("0:00:01.50,0:00:11.50", scroll)
        self.assertIn("\\an7\\move(1282,4,", scroll)
        top = next(line for line in lines if "顶部" in line)
        self.assertIn("0:00:02.00,0:00:06.00", top)

    def test_scroll_lanes_are_distinct_at_same_time(self):
        xml = "<i>" + "".join('<d p="1.0,1,25,16777215,0,0,0,%d">弹幕%d</d>' % (i, i) for i in range(3)) + "</i>"
        ass = xml_to_ass(xml, width=1280, height=720, font_size=30, duration_marquee=10)
        lines = dialogue_lines(ass)
        self.assertEqual(len(lines), 3)
        ys = [int(re.search(r"\\move\(\d+,(\d+),", line).group(1)) for line in lines]
        self.assertEqual(len(set(ys)), 3)

    def test_static_lanes_reuse_only_after_duration(self):
        xml = '<i><d p="1.0,5,25,16777215,0,0,0,1">A</d><d p="2.0,5,25,16777215,0,0,0,2">B</d><d p="6.0,5,25,16777215,0,0,0,3">C</d></i>'
        lines = dialogue_lines(xml_to_ass(xml, duration_still=4, width=1280, height=720, font_size=30))
        ys = [re.search(r"\\an8\\pos\(\d+,(\d+)\)", line).group(1) for line in lines]
        self.assertEqual(len(lines), 3)
        self.assertNotEqual(ys[0], ys[1])
        self.assertEqual(ys[0], ys[2])  # first ended at t=5, C at t=6 reuses row

    def test_malformed_or_unexpected_xml_is_rejected(self):
        for bad in ("", "not xml", "<html><body>error</body></html>", "<i><d>"):
            with self.assertRaises(DanmakuError, msg=bad):
                xml_to_ass(bad)
        self.assertEqual(parse_xml("<i></i>"), [])

    def test_style_values_are_bounded_and_sanitized(self):
        style = normalize_style(width="bad", height=99999, font="Bad,Font\nX", font_size=float("nan"), opacity=2, display_area=-1, duration_marquee="x", duration_still=0)
        self.assertEqual(style["width"], 1920)
        self.assertEqual(style["height"], 4320)
        self.assertEqual(style["font"], "BadFontX")
        self.assertEqual(style["font_size"], 30.0)
        self.assertEqual(style["opacity"], 1.0)
        self.assertEqual(style["display_area"], 0.1)
        self.assertEqual(style["duration_marquee"], 15.0)
        self.assertEqual(style["duration_still"], 1.0)

    def test_subtitle_json_to_srt(self):
        payload = {"body": [
            {"from": 2.5, "to": 4.0, "content": "第二句"},
            {"from": 0.5, "to": 1.25, "content": "第一句\r\n换行"},
            {"from": "bad", "to": 1, "content": "跳过"},
            {"from": 1, "to": 1, "content": "零时长跳过"},
            {"from": 0, "to": 1, "content": "   "},
        ]}
        srt = json_subtitle_to_srt(payload)
        self.assertTrue(srt.startswith("1\n00:00:00,500 --> 00:00:01,250\n第一句\n换行\n"))
        self.assertIn("2\n00:00:02,500 --> 00:00:04,000\n第二句\n", srt)
        self.assertNotIn("跳过", srt)
        with self.assertRaises(DanmakuError):
            json_subtitle_to_srt("not json")
        with self.assertRaises(DanmakuError):
            json_subtitle_to_srt({"unexpected": []})


    def test_density_scales_simultaneous_lanes(self):
        xml = "<i>" + "".join('<d p="1.0,1,25,16777215,0,0,0,%d">弹幕%d</d>' % (i, i) for i in range(30)) + "</i>"
        full = dialogue_lines(xml_to_ass(xml, width=1280, height=720, font_size=30, display_area=0.8, duration_marquee=10, density=1.0))
        low = dialogue_lines(xml_to_ass(xml, width=1280, height=720, font_size=30, display_area=0.8, duration_marquee=10, density=0.3))
        self.assertEqual(len(full), 13)          # int((568 // 41.2) * 1.0) lanes
        self.assertEqual(len(low), 3)            # int((568 // 41.2) * 0.3) lanes
        self.assertEqual(normalize_style(density="bad")["density"], 1.0)
        self.assertEqual(normalize_style(density=0.01)["density"], 0.2)
        self.assertEqual(normalize_style(density=5)["density"], 1.0)

if __name__ == "__main__":
    unittest.main()
