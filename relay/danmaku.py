"""Clean-room Bilibili danmaku XML to ASS and subtitle JSON to SRT converters.

Only the public Bilibili XML ``<d p="...">`` format and the official subtitle
JSON shape are consumed here. No code is copied from upstream players or
third-party converters; layout, collision avoidance and escaping are implemented
in this module.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import re
import unicodedata
import xml.etree.ElementTree as ET

ASS_VERSION = 1
MAX_EVENTS = 30000
DEFAULT_FONT = "微软雅黑"
DEFAULT_FONT_SIZE = 30.0
DEFAULT_OPACITY = 0.8
DEFAULT_DISPLAY_AREA = 0.8
DEFAULT_STAY = 15.0
DEFAULT_DENSITY = 1.0
_XML_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_TEXT_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SCROLL_MODES = {1, 2, 3, 6}
_SUPPORTED_MODES = {1, 2, 3, 4, 5, 6}


class DanmakuError(ValueError):
    """Input or upstream response cannot be converted."""


@dataclass(frozen=True)
class Comment:
    start: float
    mode: int
    raw_size: int
    color: int
    text: str
    order: int


def _bounded(value, default, low, high):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number):
        return default
    return max(low, min(high, number))


def normalize_style(
    *,
    width=1920,
    height=1080,
    font=DEFAULT_FONT,
    font_size=DEFAULT_FONT_SIZE,
    opacity=DEFAULT_OPACITY,
    display_area=DEFAULT_DISPLAY_AREA,
    duration_marquee=DEFAULT_STAY,
    duration_still=DEFAULT_STAY,
    density=DEFAULT_DENSITY,
):
    width = int(_bounded(width, 1920, 640, 7680))
    height = int(_bounded(height, 1080, 360, 4320))
    font_text = str(font if font is not None else DEFAULT_FONT)
    font_text = re.sub(r"[\r\n,{}]", "", font_text).strip()[:80] or DEFAULT_FONT
    return {
        "width": width,
        "height": height,
        "font": font_text,
        "font_size": _bounded(font_size, DEFAULT_FONT_SIZE, 12.0, 200.0),
        "opacity": _bounded(opacity, DEFAULT_OPACITY, 0.0, 1.0),
        "display_area": _bounded(display_area, DEFAULT_DISPLAY_AREA, 0.1, 1.0),
        "duration_marquee": _bounded(duration_marquee, DEFAULT_STAY, 1.0, 60.0),
        "duration_still": _bounded(duration_still, DEFAULT_STAY, 1.0, 60.0),
        # "same-screen density": scales how many lanes (rows) may be in use at once
        "density": _bounded(density, DEFAULT_DENSITY, 0.2, 1.0),
    }


def parse_xml(xml_text):
    """Parse Bilibili XML into Comments; malformed entries are ignored."""
    if isinstance(xml_text, (bytes, bytearray)):
        try:
            xml_text = bytes(xml_text).decode("utf-8-sig")
        except UnicodeDecodeError:
            raise DanmakuError("Danmaku XML is not UTF-8") from None
    if not isinstance(xml_text, str) or "<" not in xml_text:
        raise DanmakuError("Danmaku XML is empty or invalid")
    xml_text = _XML_CONTROL.sub("", xml_text.lstrip("\ufeff"))
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        raise DanmakuError("Danmaku XML could not be parsed") from None
    if root.tag != "i":
        raise DanmakuError("Unexpected danmaku XML root")
    comments = []
    for order, node in enumerate(root.iter("d")):
        parts = str(node.attrib.get("p", "")).split(",")
        if len(parts) < 4:
            continue
        try:
            start = float(parts[0])
            mode = int(parts[1])
            raw_size = int(parts[2])
            color = int(parts[3])
        except (TypeError, ValueError):
            continue
        if not math.isfinite(start) or start < 0 or start > 10_000_000 or mode not in _SUPPORTED_MODES:
            continue
        text = (node.text or "").replace("/n", "\n")
        text = _TEXT_CONTROL.sub("", text).strip("\r\n")
        if not text.strip():
            continue
        color = max(0, min(0xFFFFFF, color))
        raw_size = max(1, min(128, raw_size or 25))
        comments.append(Comment(start, mode, raw_size, color, text, order))
        if len(comments) >= 200000:
            break
    comments.sort(key=lambda item: (item.start, item.order))
    return comments[:MAX_EVENTS]


def _ass_time(seconds):
    centis = max(0, int(round(seconds * 100.0)))
    hours, rem = divmod(centis, 360000)
    minutes, rem = divmod(rem, 6000)
    secs, cs = divmod(rem, 100)
    return "%d:%02d:%02d.%02d" % (hours, minutes, secs, cs)


def _srt_time(seconds):
    millis = max(0, int(round(seconds * 1000.0)))
    hours, rem = divmod(millis, 3600000)
    minutes, rem = divmod(rem, 60000)
    secs, ms = divmod(rem, 1000)
    return "%02d:%02d:%02d,%03d" % (hours, minutes, secs, ms)


def _ass_escape(text):
    lines = str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    escaped = []
    for line in lines:
        line = _TEXT_CONTROL.sub("", line)
        line = line.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")
        if line[:1] in (" ", "\t"):
            line = "\u200b" + line
        if line[-1:] in (" ", "\t"):
            line = line + "\u200b"
        escaped.append(line or " ")
    return "\\N".join(escaped)


def _ass_color(rgb):
    red = (rgb >> 16) & 0xFF
    green = (rgb >> 8) & 0xFF
    blue = rgb & 0xFF
    return "%02X%02X%02X" % (blue, green, red)


def _text_width(text, font_size):
    widest = 0.0
    for line in text.split("\n"):
        units = 0.0
        for ch in line:
            if ch == "\t":
                units += 2.0
            elif unicodedata.east_asian_width(ch) in ("W", "F"):
                units += 1.0
            elif ch == " ":
                units += 0.35
            else:
                units += 0.58
        widest = max(widest, units * font_size)
    return max(font_size * 0.6, widest)


def _header(style, style_name):
    transparency = int(round((1.0 - style["opacity"]) * 255.0))
    alpha = max(0, min(255, transparency))
    primary = "&H%02XFFFFFF" % alpha
    outline = "&H%02X000000" % alpha
    back = "&H%02X000000" % alpha
    outline_width = max(style["font_size"] / 25.0, 1.0)
    return "\n".join(
        [
            "[Script Info]",
            "Title: Bilibili Danmaku",
            "ScriptType: v4.00+",
            "PlayResX: %d" % style["width"],
            "PlayResY: %d" % style["height"],
            "WrapStyle: 2",
            "ScaledBorderAndShadow: yes",
            "Collisions: Normal",
            "",
            "[V4+ Styles]",
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
            "Style: %s,%s,%.1f,%s,%s,%s,%s,0,0,0,0,100,100,0,0,1,%.1f,0,7,0,0,0,1"
            % (
                style_name,
                style["font"],
                style["font_size"],
                primary,
                primary,
                outline,
                back,
                outline_width,
            ),
            "",
            "[Events]",
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
            "",
        ]
    )


def xml_to_ass(xml_text, **style_options):
    """Convert Bilibili danmaku XML to a self-contained ASS document.

    Modes 1/2/3 are right-to-left scrolling, mode 6 is rendered as normal
    scrolling, mode 5 is top-fixed and mode 4 is bottom-fixed. Modes 7/8/9
    (positioned/scripted/subtitle-like payloads) are skipped.
    """
    style = normalize_style(**style_options)
    comments = parse_xml(xml_text)
    width, height = style["width"], style["height"]
    base_size = style["font_size"]
    style_name = "Danmaku"
    margin = 4.0
    usable_height = max(base_size, height * style["display_area"] - margin * 2.0)
    base_line = max(12.0, base_size * 1.24 + 4.0)
    lane_count = max(1, int((usable_height // base_line) * style["density"]))
    usable_bottom = height * style["display_area"] - margin
    scroll_lanes = [[] for _ in range(lane_count)]
    top_free = [0.0] * lane_count
    bottom_free = [0.0] * lane_count
    output = [_header(style, style_name)]

    for comment in comments:
        event_size = _bounded(base_size * comment.raw_size / 25.0, base_size, 12.0, 200.0)
        width_px = _text_width(comment.text, event_size)
        line_count = comment.text.count("\n") + 1
        event_height = line_count * event_size * 1.24 + 4.0
        span = max(1, min(lane_count, int(math.ceil(event_height / base_line))))
        start = comment.start
        tags = []
        if comment.mode in _SCROLL_MODES:
            duration = style["duration_marquee"]
            end = start + duration
            speed = (width + width_px) / duration
            chosen = None
            for row in range(0, lane_count - span + 1):
                clear = True
                for check_row in range(row, row + span):
                    previous = scroll_lanes[check_row]
                    if previous:
                        prev_start, prev_width, prev_speed, prev_end = previous[-1]
                        if start < prev_end:
                            prev_right = width - prev_speed * (start - prev_start) + prev_width
                            if prev_right > width - 6.0:
                                clear = False
                                break
                if clear:
                    chosen = row
                    break
            if chosen is None:
                continue
            for used_row in range(chosen, chosen + span):
                scroll_lanes[used_row].append((start, width_px, speed, end))
            y = margin + chosen * base_line
            tags.append("\\an7\\move(%d,%d,%d,%d)" % (width + 2, int(round(y)), -int(math.ceil(width_px)) - 2, int(round(y))))
        elif comment.mode == 5:
            duration = style["duration_still"]
            end = start + duration
            chosen = None
            for row in range(0, lane_count - span + 1):
                if all(start >= top_free[check_row] for check_row in range(row, row + span)):
                    chosen = row
                    break
            if chosen is None:
                continue
            for used_row in range(chosen, chosen + span):
                top_free[used_row] = end
            y = margin + chosen * base_line
            tags.append("\\an8\\pos(%d,%d)" % (width // 2, int(round(y))))
        else:  # mode 4: bottom-fixed
            duration = style["duration_still"]
            end = start + duration
            chosen = None
            for row in range(0, lane_count - span + 1):
                if all(start >= bottom_free[check_row] for check_row in range(row, row + span)):
                    chosen = row
                    break
            if chosen is None:
                continue
            for used_row in range(chosen, chosen + span):
                bottom_free[used_row] = end
            y = usable_bottom - chosen * base_line
            tags.append("\\an2\\pos(%d,%d)" % (width // 2, int(round(y))))
        if abs(event_size - base_size) > 0.5:
            tags.append("\\fs%.0f" % event_size)
        if comment.color != 0xFFFFFF:
            tags.append("\\c&H%s&" % _ass_color(comment.color))
            if comment.color == 0x000000:
                tags.append("\\3c&HFFFFFF&")
        text = "{" + "".join(tags) + "}" + _ass_escape(comment.text)
        output.append("Dialogue: 0,%s,%s,%s,,0,0,0,,%s" % (_ass_time(start), _ass_time(end), style_name, text))
    output.append("")
    return "\n".join(output)

def json_subtitle_to_srt(payload, *, max_events=10000):
    """Convert Bilibili official subtitle JSON to SRT text."""
    if isinstance(payload, (bytes, bytearray)):
        try:
            payload = bytes(payload).decode("utf-8-sig")
        except UnicodeDecodeError:
            raise DanmakuError("Subtitle JSON is not UTF-8") from None
    if isinstance(payload, str):
        import json
        try:
            payload = json.loads(payload)
        except ValueError:
            raise DanmakuError("Subtitle JSON could not be parsed") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("body"), list):
        raise DanmakuError("Unexpected subtitle JSON shape")
    rows = []
    for index, item in enumerate(payload["body"]):
        if not isinstance(item, dict):
            continue
        try:
            begin = float(item.get("from"))
            finish = float(item.get("to"))
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(begin) and math.isfinite(finish)) or begin < 0 or finish <= begin:
            continue
        content = item.get("content")
        if not isinstance(content, str):
            continue
        content = _TEXT_CONTROL.sub("", content.replace("\r\n", "\n").replace("\r", "\n")).strip("\n")
        if not content.strip():
            continue
        rows.append((begin, finish, index, content))
        if len(rows) >= max_events:
            break
    rows.sort(key=lambda row: (row[0], row[2]))
    blocks = []
    for number, (begin, finish, _order, content) in enumerate(rows, 1):
        blocks.append("%d\n%s --> %s\n%s\n" % (number, _srt_time(begin), _srt_time(finish), content))
    return "\n".join(blocks)
