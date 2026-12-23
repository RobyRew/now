"""A connected account's own things: liked songs, library, top lists, recents, playlists.

They need the account's web session, which a free account has too. Every function gets the account's open SpotAPI
client. Changes are sent once and never repeated: after a failure, look at the list before trying again.
"""

from __future__ import annotations

from typing import Any

from spotapi.serialization import to_dict

from .catalogue import ask
from .controls import ControlError, uri_of
from .record import open_url
from .simple import simple

URIS_MAX = 100
RANGES = {"month": "short_term", "half-year": "medium_term", "all": "long_term"}


def track_uris(body: dict[str, Any]) -> list[str]:
    """The `uris` of a request: Spotify links or URIs of tracks."""
    given = body.get("uris")
    if not isinstance(given, list) or not 1 <= len(given) <= URIS_MAX:
        raise ControlError("invalid_uris", 400)
    uris = [uri_of(value) for value in given]
    if any(not uri.startswith("spotify:track:") for uri in uris):
        raise ControlError("invalid_uris", 400)
    return uris


async def liked(client: Any, limit: int, offset: int) -> list[dict[str, Any]]:
    from spotapi import LikedTracks

    rows = to_dict(await ask(LikedTracks(client).get(limit=limit, offset=offset)))
    return [{**simple({"uri": r["uri"], **(r.get("track") or {})}), "added_at": r.get("added_at")} for r in rows]


async def set_liked(client: Any, uris: list[str], on: bool) -> None:
    from spotapi import LikedTracks

    tracks = LikedTracks(client)
    await ask(tracks.add(uris) if on else tracks.remove(uris))


async def library(client: Any, limit: int, offset: int) -> dict[str, Any]:
    from spotapi import Library

    page = to_dict(await ask(Library(client).get(limit=limit, offset=offset)))
    items = [{"kind": i["kind"].lower(), "uri": i["uri"], "url": open_url(i["uri"]), "title": i["name"], "added_at": i.get("added_at"),
              "played_at": i.get("played_at"), "pinned": i.get("pinned")} for i in page["items"]]
    return {"items": items, "total": page["total"]}


async def top(client: Any, period: str, limit: int) -> dict[str, Any]:
    from spotapi import ListeningStats

    if period not in RANGES:
        raise ControlError("invalid_period", 400)
    found = to_dict(await ask(ListeningStats(client).get(time_range=RANGES[period], limit=min(limit, 50))))  # type: ignore[arg-type]
    return {"tracks": [simple(t) for t in found["tracks"]], "artists": [simple(a) for a in found["artists"]]}


async def recent(client: Any, limit: int) -> list[dict[str, Any]]:
    """What was played or saved lately: albums, playlists and artists with a date, as Spotify's Recents page has them."""
    from spotapi import ListeningHistory

    rows = to_dict(await ask(ListeningHistory(client).get(limit=min(limit, 100))))
    return [{"kind": r["kind"].lower(), "uri": r["uri"], "url": open_url(r["uri"]), "title": r["name"], "by": r.get("contributors") or [],
             "cover": r.get("image_url") or "", "on": r.get("occurred_on"), "activity": r["activity"]} for r in rows]


async def create_playlist(client: Any, name: str) -> dict[str, Any]:
    from spotapi import PlaylistHandler

    made = await ask(PlaylistHandler(client).create_playlist(name))
    return {"uri": made.playlist_id, "url": open_url(made.playlist_id), "title": name}


async def change_playlist(client: Any, id: str, uris: list[str], add: bool) -> None:
    from spotapi import Playlist

    playlist = Playlist(client, uri_of(f"spotify:playlist:{id}"))
    await ask(playlist.add_tracks(*uris) if add else playlist.remove_tracks(*uris))


__all__ = ["change_playlist", "create_playlist", "liked", "library", "recent", "set_liked", "top", "track_uris"]
