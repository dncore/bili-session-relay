"""Local icon set for the PotPlayer Bilibili browse page.

Tab glyphs are monochrome SVGs shipped with the relay and served by the local
page service (never loaded from the network at page render time). The Bilibili
brand icon is the site's own favicon: it is downloaded once from bilibili.com
and cached under the relay base directory; without a network or cache the
built-in glyph is used instead.
"""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
from urllib.request import Request, urlopen

MAX_ICON_BYTES = 512 * 1024
BRAND_NAME = "bili"
BRAND_URLS = (
    "https://www.bilibili.com/favicon.ico",
    "https://i0.hdslb.com/bfs/static/jinkela/long/images/favicon.ico",
)
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_SVG_HEAD = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="#000">'

# 24x24 monochrome glyphs used as CSS masks, so their colour follows the
# button state (grey -> white / pink).
GLYPHS = {
    "home": _SVG_HEAD + '<path d="M12 3 3 10.2V21h6.2v-5.8h5.6V21H21V10.2z"/></svg>',
    # Outlined four-blade pinwheel traced from the reference drawing: four
    # "D" shapes (a diameter from the centre plus a semicircular arc) turned a
    # quarter each, drawn as strokes with round caps. 24-unit viewBox: centre
    # (12, 12), blade length 9.98 (arc radius 4.99), stroke 1.5.
    "dynamic": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        'stroke="#000" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M12 12V2.02A4.99 4.99 0 0 1 12 12M12 12H21.98A4.99 4.99 0 0 1 12 12'
        'M12 12V21.98A4.99 4.99 0 0 1 12 12M12 12H2.02A4.99 4.99 0 0 1 12 12"/></svg>'
    ),
    "favorites": _SVG_HEAD + '<path d="M12 2.6l2.9 5.9 6.5.9-4.7 4.6 1.1 6.5L12 17.4l-5.8 3.1 1.1-6.5L2.6 9.4l6.5-.9z"/></svg>',
    "history": _SVG_HEAD + '<path d="M12 3a9 9 0 1 0 8.5 6H18.3A7 7 0 1 1 12 5c1.9 0 3.6.8 4.9 2H13v2h7V2h-2v2.4A8.9 8.9 0 0 0 12 3z"/><path d="M11 7h2v5.4l3.8 2.2-1 1.7-4.8-2.8z"/></svg>',
    "related": _SVG_HEAD + '<path d="M3 5h18v2H3zM3 10h12v2H3zM3 15h12v2H3z"/><path d="M18 13.5v7l5-3.5z"/></svg>',
    "refresh": _SVG_HEAD + '<path d="M12 5V1.5L7 6l5 4.5V7a5 5 0 1 1-5 5H5a7 7 0 1 0 7-7z"/></svg>',
    "grid": _SVG_HEAD + '<path d="M3 3h8v8H3zM13 3h8v8h-8zM3 13h8v8H3zM13 13h8v8h-8z"/></svg>',
    "single": _SVG_HEAD + '<path d="M3 4h18v3H3zM3 10.5h18v3H3zM17 17h4v3h-4zM3 17h12v3H3z"/></svg>',
    "search": _SVG_HEAD + '<path d="M10.5 3a7.5 7.5 0 0 1 6 12l4.7 4.7-1.4 1.4-4.7-4.7A7.5 7.5 0 1 1 10.5 3zm0 2a5.5 5.5 0 1 0 0 11 5.5 5.5 0 0 0 0-11z"/></svg>',
    "settings": _SVG_HEAD + '<rect x="3" y="5" width="18" height="2" rx="1"/><rect x="3" y="11" width="18" height="2" rx="1"/><rect x="3" y="17" width="18" height="2" rx="1"/><circle cx="15" cy="6" r="2.6"/><circle cx="9" cy="12" r="2.6"/><circle cx="16" cy="18" r="2.6"/></svg>',
    "play": _SVG_HEAD + '<path d="M8 5v14l11-7z"/></svg>',
    "pause": _SVG_HEAD + '<path d="M7 5h4v14H7zM13 5h4v14h-4z"/></svg>',
    "danmaku": _SVG_HEAD + '<path d="M4 4h16a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-8.6L6 21v-4H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2zm0 2a.5.5 0 0 0-.5.5v9a.5.5 0 0 0 .5.5h3.3l2.2 1.7V16h10.5a.5.5 0 0 0 .5-.5v-9a.5.5 0 0 0-.5-.5z"/><path d="M7 8h10v2H7zM7 11.4h6v2H7z"/></svg>',
    "user": _SVG_HEAD + '<circle cx="12" cy="8" r="4"/><path d="M12 13.2c-4.4 0-8 2.5-8 6.3V21h16v-1.5c0-3.8-3.6-6.3-8-6.3z"/></svg>',
    "back": _SVG_HEAD + '<path d="M11.3 5.3 4.6 12l6.7 6.7 1.4-1.4L8.4 13H20v-2H8.4l4.3-4.3z"/></svg>',
}
# Fallback brand mark (a tiny TV) used until the Bilibili favicon is cached.
BRAND_FALLBACK = _SVG_HEAD + '<path d="M4 7h16a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1zm0 2v8h16V9zM7 4l3 3h1L8.5 4zM17 4l-2.5 3h-1L16 4zM9 12.5v3l4-1.5z"/></svg>'


def glyph(name):
    """Return the SVG text for a tab glyph, or None for an unknown name."""
    return GLYPHS.get(name)


def _valid_image(raw):
    return (
        raw.startswith(b"\x89PNG\r\n\x1a\n")
        or raw.startswith(b"\x00\x00\x01\x00")
        or raw.startswith(b"\x00\x00\x02\x00")
        or raw.lstrip().startswith(b"<svg")
    )


def _download(url, timeout=6.0):
    request = Request(url, headers={"User-Agent": _UA, "Accept": "image/*,*/*;q=0.8"})
    with urlopen(request, timeout=timeout) as response:
        raw = response.read(MAX_ICON_BYTES + 1)
    if not raw or len(raw) > MAX_ICON_BYTES or not _valid_image(raw):
        raise ValueError("not an image")
    return raw


def brand_icon(cache_dir, *, fetch=None):
    """Return (bytes, content_type) for the Bilibili brand icon.

    The favicon is downloaded from bilibili.com once and cached on disk; the
    cached copy is served from then on. Without cache and network the built-in
    glyph is returned so the header always renders something.
    """
    fetch = fetch or _download
    directory = Path(cache_dir) if cache_dir is not None else None
    cached = directory / "bili.ico" if directory is not None else None
    if cached is not None and cached.is_file():
        try:
            raw = cached.read_bytes()
            if raw:
                return raw, _content_type(raw)
        except OSError:
            pass
    if fetch is not None:
        for url in BRAND_URLS:
            try:
                raw = fetch(url)
            except Exception:
                continue
            if not raw or not _valid_image(raw):
                continue
            if directory is not None:
                try:
                    directory.mkdir(parents=True, exist_ok=True)
                    fd, staged = tempfile.mkstemp(prefix="bili.", suffix=".tmp", dir=str(directory))
                    with os.fdopen(fd, "wb") as out:
                        out.write(raw)
                    os.replace(staged, cached)
                except OSError:
                    pass
            return raw, _content_type(raw)
    return BRAND_FALLBACK.encode("utf-8"), "image/svg+xml"


def _content_type(raw):
    if raw.startswith(b"\x89PNG"):
        return "image/png"
    if raw.startswith(b"\x00\x00\x01\x00"):
        return "image/x-icon"
    if raw.startswith(b"\x00\x00\x02\x00"):
        return "image/x-icon"
    return "image/svg+xml"
