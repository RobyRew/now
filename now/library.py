"""A connected account's own things: its library and playlists, liked songs, top lists, recents, lyrics.

They need the account's web session, which a free account has too. Every function gets the account's open SpotAPI
client. Changes are sent once and never repeated: after a failure, look at the list before trying again.

Reads that the player page draws (library, playlists, liked songs) ask SpotAPI's query client for Spotify's own
answer: its typed models leave out covers, owners, totals and who may edit.
"""

from __future__ import annotations

from typing import Any

from spotapi.operations import Operations
from spotapi.serialization import to_dict

from .catalogue import ask, plain_id
from .controls import LIKED, ControlError, uri_of
from .record import open_url
from .simple import dig, image, number, simple, snake

URIS_MAX = 100
RANGES = {"month": "short_term", "half-year": "medium_term", "all": "long_term"}
ORDERS = {"recent": "Recents", "added": "Recently Added", "name": "Alphabetical", "creator": "Creator"}


def uris_in(body: dict[str, Any], *kinds: str) -> list[str]:
    """The `uris` of a request: Spotify links or URIs, of these kinds only when some are given."""
    given = body.get("uris")
    if not isinstance(given, list) or not 1 <= len(given) <= URIS_MAX:
        raise ControlError("invalid_uris", 400)
    try:
        uris = [uri_of(value) for value in given]
    except ControlError:
        raise ControlError("invalid_uris", 400) from None
    if kinds and any(uri.split(":")[1] not in kinds for uri in uris):
        raise ControlError("invalid_uris", 400)
    return uris


def uids_in(body: dict[str, Any], name: str = "uids") -> list[str]:
    """Places in a playlist: the `uid` each of its songs is listed with. One song can be in it twice."""
    given = body.get(name)
    if not isinstance(given, list) or not 1 <= len(given) <= URIS_MAX or not all(isinstance(u, str) and u.isalnum() and len(u) <= 80 for u in given):
        raise ControlError(f"invalid_{name}", 400)
    return given


def _playlist_uri(id: str) -> str:
    return uri_of(f"spotify:playlist:{id}")


async def _query(client: Any, operation: Operations, variables: dict[str, Any]) -> dict[str, Any]:
    from spotapi import Library

    return snake(await ask(Library(client).queries.pathfinder_query(variables, operation)))


# ── the library ─────────────────────────────────────────────────────────────


def _shelved(row: dict[str, Any]) -> dict[str, Any]:
    """One entry of the library: a saved album, a playlist, a followed artist, a folder, Liked Songs."""
    data = dig(row, "item.data", {})
    uri = dig(row, "item._uri") or data.get("uri") or data.get("folder_uri") or ""
    entry = simple({**data, "uri": uri})
    if uri == LIKED:
        entry |= {"kind": "liked", "cover": image(dig(data, "image.sources")), "tracks": number(data.get("count")), "url": "https://open.spotify.com/collection/tracks"}
    elif ":folder:" in uri:
        entry = {"kind": "folder", "id": uri.rsplit(":", 1)[-1], "uri": uri, "url": "", "playlists": number(data.get("playlist_count"))}
    return entry | {
        "title": data.get("name") or dig(data, "profile.name") or "", "can_edit": dig(data, "current_user_capabilities.can_edit_items") is True,
        "added_at": dig(row, "added_at.iso_string"), "played_at": dig(row, "played_at.iso_string"), "pinned": row.get("pinned") is True,
    }


async def library(client: Any, limit: int, offset: int, *, words: str = "", filters: list[str] | None = None, order: str = "recent",
                  folder: str | None = None, flat: bool = False) -> dict[str, Any]:
    """A page of the library. `filters` are the ones this account has, listed in the answer."""
    if order not in ORDERS:
        raise ControlError("invalid_order", 400)
    found = await _query(client, Operations.LIBRARY_V3, {
        "limit": limit, "offset": offset, "filters": filters or [], "order": ORDERS[order], "textFilter": words, "features": ["LIKED_SONGS"],
        "folderUri": folder, "flatten": flat, "expandedFolders": [], "includeFoldersWhenFlattening": not flat})
    page = dig(found, "me.library_v3", {})
    return {"items": [_shelved(row) for row in page.get("items") or []], "total": number(page.get("total_count")) or 0,
            "filters": [str(f.get("id")) for f in page.get("available_filters") or []]}


async def save(client: Any, uris: list[str], on: bool) -> None:
    """Save or drop songs, albums, playlists and podcasts; for artists, follow and unfollow."""
    from spotapi import Library

    shelf = Library(client)
    await ask(shelf.add(uris) if on else shelf.remove(uris))


async def saved(client: Any, uris: list[str]) -> dict[str, bool]:
    from spotapi import Library

    return dict(zip(uris, await ask(Library(client).contains(uris)), strict=True))


async def pin(client: Any, uri: str, on: bool) -> None:
    from spotapi import Library

    shelf = Library(client)
    await ask(shelf.pin(uri) if on else shelf.unpin(uri))


async def liked(client: Any, limit: int, offset: int) -> dict[str, Any]:
    page = dig(await _query(client, Operations.FETCH_LIBRARY_TRACKS, {"offset": offset, "limit": limit}), "me.library.tracks", {})
    return {"items": [{**simple({**dig(row, "track.data", {}), "uri": dig(row, "track._uri") or dig(row, "track.data.uri", "")}),
                       "added_at": dig(row, "added_at.iso_string")} for row in page.get("items") or []],
            "total": number(page.get("total_count")) or 0}


# ── playlists ───────────────────────────────────────────────────────────────


async def playlist(client: Any, id: str, limit: int, offset: int) -> dict[str, Any]:
    """A playlist with a page of its songs, private ones included."""
    uri = _playlist_uri(id)
    found = dig(await _query(client, Operations.FETCH_PLAYLIST, {
        "uri": uri, "offset": offset, "limit": limit, "enableWatchFeedEntrypoint": False, "includeEpisodeContentRatingsV2": True}), "playlist_v2", {})
    if not found.get("name"):
        raise ControlError("not_found", 404)
    rows = [{**simple(data), "uid": row.get("uid") or "", "added_at": dig(row, "added_at.iso_string")}
            for row in dig(found, "content.items", []) if (data := dig(row, "item_v2.data", {})).get("uri")]
    return {**simple({**found, "uri": uri}), "can_edit": dig(found, "current_user_capabilities.can_edit_items") is True,
            "can_rename": dig(found, "current_user_capabilities.can_edit_metadata") is True, "items": rows, "total": number(dig(found, "content.total_count")) or 0}


async def create_playlist(client: Any, name: str, description: str = "") -> dict[str, Any]:
    from spotapi import PlaylistHandler

    made = await ask(PlaylistHandler(client).create_playlist(name))
    if description:
        await ask(made.edit(description=description))
    return {"id": made.playlist_id.rsplit(":", 1)[-1], "uri": made.playlist_id, "url": open_url(made.playlist_id), "title": name}


async def edit_playlist(client: Any, id: str, name: str | None, description: str | None, on_profile: bool | None) -> None:
    from spotapi import Playlist

    found = Playlist(client, _playlist_uri(id))
    if name is not None or description is not None:
        await ask(found.edit(name=name, description=description))
    if on_profile is not None:
        await ask(found.set_published(on_profile))


async def drop_playlist(client: Any, id: str) -> None:
    """Take a playlist out of the library, which is how Spotify deletes your own. It can be recovered on spotify.com."""
    from spotapi import Playlist

    await ask(Playlist(client, _playlist_uri(id)).delete())


async def add_to_playlist(client: Any, id: str, uris: list[str]) -> None:
    from spotapi import Playlist

    await ask(Playlist(client, _playlist_uri(id)).add_tracks(*uris))


async def take_from_playlist(client: Any, id: str, body: dict[str, Any]) -> None:
    """The places in `uids`, or else the first place of each song in `uris`."""
    from spotapi import Playlist

    found = Playlist(client, _playlist_uri(id))
    await ask(found.remove_occurrences(*uids_in(body)) if "uids" in body else found.remove_tracks(*uris_in(body, "track")))


async def move_in_playlist(client: Any, id: str, body: dict[str, Any]) -> None:
    """Move the places in `uids` in front of the place `before`, or to the end."""
    from spotapi import Playlist

    before = body.get("before")
    if before is not None and (not isinstance(before, str) or not before.isalnum()):
        raise ControlError("invalid_before", 400)
    await ask(Playlist(client, _playlist_uri(id)).move_occurrences(*uids_in(body), before=before))


async def recommended(client: Any, id: str, limit: int) -> list[dict[str, Any]]:
    """Songs Spotify suggests for a playlist."""
    from spotapi import Playlist

    return [simple(t) for t in to_dict(list(await ask(Playlist(client, _playlist_uri(id)).recommendations(limit=min(limit, 100)))))]


# ── words and lists ─────────────────────────────────────────────────────────


async def lyrics(client: Any, id: str) -> dict[str, Any]:
    """The words of a song. `synced` ones have the time each line starts."""
    from spotapi import LyricsClient

    found = await ask(LyricsClient(client).get(plain_id(id)))
    synced = found.sync_type == "LINE_SYNCED"
    return {"synced": synced, "language": found.language, "provider": found.provider,
            "lines": [{"at_ms": line.start_time_ms if synced else None, "words": line.words} for line in found.lines]}


async def transcript(client: Any, id: str) -> dict[str, Any]:
    """The words of a podcast episode, as SpotAPI returns them."""
    from spotapi import Catalogue

    async with Catalogue(client) as source:
        return to_dict(await ask(source.get_transcript(plain_id(id))))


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
