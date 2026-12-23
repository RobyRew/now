"""GET /card.svg: what is playing, as an image for a README or any page that takes one.

An SVG shown through <img> can load nothing, so the cover is fetched here and embedded, and the text uses the fonts of
whoever looks at it. Covers are only fetched from Spotify's image hosts.
"""

from __future__ import annotations

import base64
import logging
import urllib.parse
from collections import OrderedDict
from typing import Any
from xml.sax.saxutils import escape

import httpx2

log = logging.getLogger("now")

WIDTH, HEIGHT = 460, 128
COVER_MAX = 400_000  # bytes
COVERS_KEPT = 24
THEMES = {
    "dark": {"ground": "#131313", "edge": "#2a2a2a", "ink": "#ededed", "dim": "#a3a3a3", "track": "#2f2f2f", "accent": "#30d158"},
    "light": {"ground": "#ffffff", "edge": "#dedee0", "ink": "#1d1d1f", "dim": "#545458", "track": "#e4e4e7", "accent": "#1a7f37"},
}
_NARROW, _WIDE = set("fijlrtI.,:;'|!()[] "), set("mwMW@%")


def cover_host(url: str) -> bool:
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or ""
    return parts.scheme == "https" and (host.endswith(".scdn.co") or host.endswith(".spotifycdn.com"))


class Covers:
    """Recent covers as data URIs."""

    def __init__(self, transport: Any = None) -> None:
        self._transport = transport
        self._kept: OrderedDict[str, str] = OrderedDict()

    async def get(self, url: str) -> str:
        if not url or not cover_host(url):
            return ""
        if url in self._kept:
            self._kept.move_to_end(url)
            return self._kept[url]
        try:
            async with httpx2.AsyncClient(timeout=5, transport=self._transport, follow_redirects=False) as http:
                response = await http.get(url)
            kind = response.headers.get("content-type", "").split(";")[0]
            if response.status_code != 200 or kind not in ("image/jpeg", "image/png", "image/webp") or len(response.content) > COVER_MAX:
                return ""
        except httpx2.HTTPError as error:
            log.info("no cover for the card (%s)", type(error).__name__)
            return ""
        found = f"data:{kind};base64,{base64.b64encode(response.content).decode()}"
        self._kept[url] = found
        if len(self._kept) > COVERS_KEPT:
            self._kept.popitem(last=False)
        return found


def fit(text: str, size: float, width: float) -> str:
    """Cut to a width. The viewer's font is unknown, so the letters are estimated on the wide side."""
    used, out = 0.0, ""
    for char in text:
        used += size * (0.34 if char in _NARROW else 0.92 if char in _WIDE else 1.0 if ord(char) > 0x2E7F else 0.6)
        if used > width:
            return out.rstrip() + "…"
        out += char
    return out


def status_of(now: dict[str, Any] | None) -> str:
    if not now:
        return "Nothing played yet"
    return "Now playing" if now["playing"] else "Paused" if now["paused"] else "Last played"


def draw(now: dict[str, Any] | None, cover: str, theme: str) -> str:
    c = THEMES[theme]
    title, artist = (now["title"], now["artist"]) if now else ("The turntable is off", "")
    x, room = (124, WIDTH - 124 - 20) if now else (24, WIDTH - 48)
    font = "-apple-system,BlinkMacSystemFont,'Segoe UI',Inter,Roboto,Helvetica,Arial,sans-serif"
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" viewBox="0 0 {WIDTH} {HEIGHT}" role="img" '
        f'aria-label="{escape(status_of(now) + (f": {title} by {artist}" if now else ""), {chr(34): "&quot;"})}" font-family="{font}">',
        "<style>@media (prefers-reduced-motion:no-preference){.b{animation:b .9s ease-in-out infinite alternate;"
        "transform-box:fill-box;transform-origin:50% 100%}@keyframes b{from{transform:scaleY(.3)}}}</style>",
        f'<rect x=".5" y=".5" width="{WIDTH - 1}" height="{HEIGHT - 1}" rx="16" fill="{c["ground"]}" stroke="{c["edge"]}"/>',
    ]
    if now:
        out.append(f'<clipPath id="c"><rect x="16" y="16" width="92" height="92" rx="8"/></clipPath><rect x="16" y="16" width="92" height="92" rx="8" fill="{c["track"]}"/>')
        if cover:
            out.append(f'<image href="{cover}" x="16" y="16" width="92" height="92" clip-path="url(#c)" preserveAspectRatio="xMidYMid slice"/>')
    label_x = x
    if now and now["playing"]:
        out += [f'<rect class="b" x="{x + i * 4}" y="27" width="2.6" height="11" rx="1" fill="{c["accent"]}" style="animation-delay:-{i * 0.28:.2f}s"/>' for i in range(4)]
        label_x += 22
    out.append(f'<text x="{label_x}" y="37" font-size="12" fill="{c["dim"]}">{status_of(now)}</text>')
    out.append(f'<text x="{x}" y="64" font-size="18" font-weight="600" fill="{c["ink"]}">{escape(fit(title, 18, room))}</text>')
    if artist:
        out.append(f'<text x="{x}" y="86" font-size="14" fill="{c["dim"]}">{escape(fit(artist, 14, room))}</text>')
    if now and now["duration_ms"] and (now["playing"] or now["paused"]):
        done = room * now["progress_ms"] / now["duration_ms"]
        out.append(f'<rect x="{x}" y="101" width="{room}" height="4" rx="2" fill="{c["track"]}"/><rect x="{x}" y="101" width="{done:.1f}" height="4" rx="2" fill="{c["accent"]}"/>')
    return "".join(out) + "</svg>"
