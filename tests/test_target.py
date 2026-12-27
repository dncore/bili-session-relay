"""Offline URL classification tests for browser-triggered playback."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from relay.target import TargetError, bilibili_target, playback_argument, unwrap_target


class TargetTests(unittest.TestCase):
    def test_greasyfork_button_url_is_recognized(self):
        raw = "potplayer://https://www.bilibili.com/video/BV1GJ411x7h7?p=1&t=3"
        self.assertEqual(
            bilibili_target(raw),
            "https://www.bilibili.com/video/BV1GJ411x7h7?p=1&t=3",
        )
        self.assertEqual(playback_argument(raw), "https://www.bilibili.com/video/BV1GJ411x7h7?p=1&t=3")

    def test_browser_canonicalized_wrapper_is_repaired(self):
        raw = "potplayer://https//www.bilibili.com/video/BV1GJ411x7h7?p=1"
        self.assertEqual(bilibili_target(raw), "https://www.bilibili.com/video/BV1GJ411x7h7?p=1")
        self.assertEqual(playback_argument(raw), "https://www.bilibili.com/video/BV1GJ411x7h7?p=1")

    def test_percent_encoded_wrapper_is_decoded_once(self):
        raw = "potplayer://https%3A%2F%2Fwww.bilibili.com%2Fvideo%2FBV1%3Fp%3D1%26x%3Da%2526b"
        self.assertEqual(bilibili_target(raw), "https://www.bilibili.com/video/BV1?p=1&x=a%26b")
        self.assertEqual(playback_argument(raw), "https://www.bilibili.com/video/BV1?p=1&x=a%26b")

    def test_plain_query_escaping_is_not_decoded(self):
        raw = "potplayer://https://www.bilibili.com/video/BV1?p=1&next=https%3A%2F%2Fexample.com%2Fa%26b"
        self.assertEqual(bilibili_target(raw), "https://www.bilibili.com/video/BV1?p=1&next=https%3A%2F%2Fexample.com%2Fa%26b")

    def test_direct_url_and_bili_short_hosts(self):
        for raw in (
            "https://www.bilibili.com/video/BV1?p=1",
            "https://m.bilibili.com/video/BV1",
            "https://b23.tv/abc",
            "https://bili2233.cn/abc",
            "https://WWW.BILIBILI.COM./video/BV1",
        ):
            self.assertIsNotNone(bilibili_target(raw), raw)
        self.assertEqual(playback_argument("https://www.bilibili.com/video/BV1?p=1"), "https://www.bilibili.com/video/BV1?p=1")

    def test_spoofed_hosts_are_not_treated_as_bilibili(self):
        for raw in (
            "https://www.bilibili.com.evil.example/video/BV1",
            "https://evil.example/?next=https://www.bilibili.com/video/BV1",
            "https://www.bilibili.com@evil.example/video/BV1",
            "https://evil@www.bilibili.com/video/BV1",
            "https://evilbilibili.com/video/BV1",
        ):
            self.assertIsNone(bilibili_target(raw), raw)
            self.assertEqual(playback_argument(raw), raw.split("potplayer://", 1)[-1])

    def test_non_bilibili_url_is_unwrapped_for_direct_launch(self):
        raw = "potplayer://https://example.com/watch?v=1&x=a%26b"
        self.assertIsNone(bilibili_target(raw))
        self.assertEqual(playback_argument(raw), "https://example.com/watch?v=1&x=a%26b")

    def test_unsupported_or_unsafe_values_are_rejected(self):
        for raw in (
            "",
            "   ",
            "file:///C:/Windows/win.ini",
            "javascript:alert(1)",
            "https://www.bilibili.com:444.evil.example/video/BV1",
            "potplayer://file:///C:/Windows/win.ini",
            "potplayer://javascript:alert(1)",
            "potplayer://https://www.bilibili.com/video/\nBV1",
            "potplayer://https://www.bilibili.com/video/\\@evil.example",
            "https://www.bilibili.com\\@evil.example/video/BV1",
        ):
            with self.assertRaises(TargetError, msg=raw):
                playback_argument(raw)

    def test_wrapper_variants(self):
        self.assertEqual(
            unwrap_target("potplayer:////www.bilibili.com/video/BV1"),
            ("https://www.bilibili.com/video/BV1", True),
        )
        self.assertEqual(
            unwrap_target("potplayer://https:/www.bilibili.com/video/BV1"),
            ("https://www.bilibili.com/video/BV1", True),
        )


if __name__ == "__main__":
    unittest.main()
