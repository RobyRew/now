"""Spotify's nested answers as small flat objects: what a person expects to find in a track, an album, an artist.

SpotAPI returns everything Spotify sends (one track is 70 KB of JSON). `?full=1` still gives that.
"""

from __future__ import annotations

import re
from typing import Any

from .record import open_url

COVER_WIDTH = 300


_HUMP = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def snake(value: Any) -> Any:
    """Spotify's own JSON with the key names SpotAPI's models use: albumOfTrack becomes album_of_track."""
    if isinstance(value, dict):
        return {_HUMP.sub("_", str(k)).lower(): snake(v) for k, v in value.items()}
    return [snake(v) for v in value] if isinstance(value, (list, tuple)) else value


def dig(value: Any, path: str, default: Any = None) -> Any:
    """value["a"]["b"][0] for "a.b.0"; default when any step is missing."""
    for step in path.split("."):
        if isinstance(value, dict):
            value = value.get(step)
        elif isinstance(value, list) and step.isdigit() and int(step) < len(value):
            value = value[int(step)]
        else:
            return default
    return default if value is None else value


def image(*sources: Any) -> str:
    """The address of the picture closest to COVER_WIDTH, from the first list that has one."""
    for found in sources:
        usable = [s for s in found or [] if isinstance(s, dict) and s.get("url")]
        if usable:
            return str(min(usable, key=lambda s: abs((s.get("width") or COVER_WIDTH) - COVER_WIDTH))["url"])
    return ""


def number(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def people(*lists: Any) -> list[dict[str, str]]:
    out = []
    for found in lists:
        for item in found or []:
            if name := dig(item, "profile.name") or dig(item, "name"):
                out.append({"name": name, "uri": item.get("uri") or "", "url": open_url(item.get("uri"))})
    return out


def _track(d: dict[str, Any]) -> dict[str, Any]:
    album = d.get("album_of_track") or {}
    return {
        "artists": people(dig(d, "artists.items"), dig(d, "first_artist.items"), dig(d, "other_artists.items")),
        "album": {"title": album.get("name") or "", "uri": album.get("uri") or "", "url": open_url(album.get("uri"))} if album else None,
        "cover": image(dig(album, "cover_art.sources")),
        "duration_ms": number(dig(d, "duration.total_milliseconds") or dig(d, "track_duration.total_milliseconds")),
        "explicit": dig(d, "content_rating.label") == "EXPLICIT",
        "plays": number(d.get("playcount")),
    }


def _album(d: dict[str, Any]) -> dict[str, Any]:
    return {
        "artists": people(dig(d, "artists.items")),
        "type": str(d.get("type") or "").lower(),
        "released": (dig(d, "date.iso_string") or "")[:10] or str(dig(d, "date.year") or ""),
        "label": d.get("label") or "",
        "cover": image(dig(d, "cover_art.sources")),
        "tracks": number(dig(d, "tracks_v2.total_count") or dig(d, "discs.items.0.tracks.total_count") or dig(d, "tracks.total_count")),
    }


def _artist(d: dict[str, Any]) -> dict[str, Any]:
    return {
        "image": image(dig(d, "visuals.avatar_image.sources")),
        "followers": number(dig(d, "stats.followers")),
        "monthly_listeners": number(dig(d, "stats.monthly_listeners")),
        "verified": bool(dig(d, "on_platform_reputation_trait.verification.is_verified") or dig(d, "profile.verified")),
    }


def _playlist(d: dict[str, Any]) -> dict[str, Any]:
    return {
        "description": d.get("description") or "",
        "owner": dig(d, "owner_v2.data.name") or d.get("owner_name") or "",
        "cover": image(dig(d, "images.items.0.sources"), [{"url": d.get("image_url")}]),
        "followers": number(d.get("followers") if d.get("followers") is not None else d.get("followers_count")),
        "tracks": number(dig(d, "content.total_count")),
    }


def _show(d: dict[str, Any]) -> dict[str, Any]:
    authors = ", ".join(a["name"] for a in d.get("authors_v2") or [] if a.get("name"))  # an audiobook is a show too
    return {"publisher": dig(d, "publisher.name") or authors, "description": d.get("description") or "", "cover": image(dig(d, "cover_art.sources"))}


def _episode(d: dict[str, Any]) -> dict[str, Any]:
    show = dig(d, "podcast_v2.data") or d.get("podcast") or d.get("show") or {}
    return {
        "show": {"title": show.get("name") or "", "uri": show.get("uri") or "", "url": open_url(show.get("uri"))},
        "description": d.get("description") or "",
        "cover": image(dig(d, "cover_art.sources")),
        "duration_ms": number(dig(d, "duration.total_milliseconds")),
        "released": (dig(d, "release_date.iso_string") or "")[:10],
    }


def _user(d: dict[str, Any]) -> dict[str, Any]:
    return {"image": d.get("image_url") or "", "followers": number(d.get("followers_count")), "following": number(d.get("following_count")),
            "playlists": [simple(p) for p in d.get("public_playlists") or []]}


_KINDS = {"track": _track, "album": _album, "prerelease": _album, "artist": _artist, "playlist": _playlist, "show": _show,
          "episode": _episode, "user": _user}


def simple(d: dict[str, Any]) -> dict[str, Any]:
    """One entity, by the kind its URI names."""
    uri = str(d.get("uri") or "")
    kind = uri.split(":")[1] if uri.count(":") >= 2 else ""
    name = d.get("name") or dig(d, "profile.name") or ""
    head = {"kind": kind, "id": uri.rsplit(":", 1)[-1], "uri": uri, "url": open_url(uri), "name" if kind in ("artist", "user") else "title": name}
    return head | (_KINDS[kind](d) if kind in _KINDS else {})
