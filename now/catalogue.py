"""Spotify's public catalogue: search, tracks, albums, artists, playlists, podcasts. No account is involved.

SpotAPI reads it as an anonymous visitor of the web player, so a visitor's search never touches a connected account.
The connection opens at the first question (a few seconds) and closes after IDLE_CLOSE without one. Answers are kept
for KEEP seconds, and callers without a token share PER_MINUTE questions a minute, so an open install cannot be used
to hammer Spotify from its address.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import OrderedDict, deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import aclosing
from typing import Any

from spotapi import Catalogue as Source
from spotapi.serialization import to_dict
from spotapi.types import HTTPError, SpotAPIError

from .controls import ControlError
from .observer import describe
from .simple import simple

log = logging.getLogger("now")

IDLE_CLOSE = 15 * 60
KEEP, KEPT = 10 * 60, 256
PER_MINUTE = 60
TIMEOUT = 25
LIMIT_MAX = 200
KINDS = {"tracks": "track", "albums": "album", "artists": "artist", "playlists": "playlist", "shows": "show", "episodes": "episode", "users": "user"}
SEARCH_KINDS = {"track": "tracks", "album": "albums", "artist": "artists", "playlist": "playlists", "show": "podcasts", "episode": "episodes"}
LISTS = {("albums", "tracks"), ("playlists", "tracks"), ("artists", "top-tracks"), ("artists", "albums"), ("artists", "related"), ("shows", "episodes")}
_ID = re.compile(r"[A-Za-z0-9._%-]{1,80}")


async def ask(call: Awaitable[Any]) -> Any:
    """Await one SpotAPI call; its failures as answers the API gives."""
    try:
        async with asyncio.timeout(TIMEOUT):
            return await call
    except TimeoutError:
        raise ControlError("spotify_too_slow", 504) from None
    except HTTPError as error:
        if error.status_code == 404:
            raise ControlError("not_found", 404) from None
        if error.status_code == 429:
            raise ControlError("spotify_rate_limit", 429) from None
        log.info("Spotify refused a question (%s)", describe(error))
        raise ControlError("spotify_refused", 502) from None
    except (ValueError, TypeError):
        raise ControlError("invalid_request", 400) from None
    except SpotAPIError as error:  # Spotify answered without the thing that was asked for
        log.info("no answer from Spotify (%s)", describe(error))
        raise ControlError("not_found", 404) from None


async def take(pages: AsyncIterator[Any], limit: int) -> list[Any]:
    """The first `limit` entries of one of SpotAPI's page streams."""
    out: list[Any] = []
    async with aclosing(pages):  # type: ignore[type-var]
        async for page in pages:
            out += page
            if len(out) >= limit:
                break
    return out[:limit]


class Catalogue:
    def __init__(self, source: Callable[[], Any] = Source, clock: Callable[[], float] = time.monotonic) -> None:
        self._make, self._clock = source, clock
        self._source: Any = None
        self._opening = asyncio.Lock()
        self._used = 0.0
        self._closer: asyncio.Task[None] | None = None
        self._kept: OrderedDict[tuple[Any, ...], tuple[float, Any]] = OrderedDict()
        self._asked: deque[float] = deque()

    def admit(self) -> bool:
        """Whether a caller without a token may ask now."""
        now = self._clock()
        while self._asked and now - self._asked[0] > 60:
            self._asked.popleft()
        if len(self._asked) >= PER_MINUTE:
            return False
        self._asked.append(now)
        return True

    async def close(self) -> None:
        if self._closer is not None:
            self._closer.cancel()
        source, self._source = self._source, None
        if source is not None:
            try:
                await source.__aexit__(None, None, None)
            except Exception as error:
                log.info("closing the catalogue failed (%s)", describe(error))

    async def _open(self) -> Any:
        async with self._opening:
            self._used = self._clock()
            if self._source is None:
                source = self._make()
                await source.__aenter__()
                self._source = source
                self._closer = asyncio.create_task(self._close_when_idle(), name="now-catalogue-idle")
            return self._source

    async def _close_when_idle(self) -> None:
        while self._clock() - self._used < IDLE_CLOSE:
            await asyncio.sleep(60)
        async with self._opening:
            source, self._source = self._source, None
        await source.__aexit__(None, None, None)

    async def _keep(self, key: tuple[Any, ...], make: Callable[[], Awaitable[Any]]) -> Any:
        found = self._kept.get(key)
        if found is not None and self._clock() - found[0] < KEEP:
            self._kept.move_to_end(key)
            return found[1]
        value = await make()
        self._kept[key] = (self._clock(), value)
        while len(self._kept) > KEPT:
            self._kept.popitem(last=False)
        return value

    # ── questions ───────────────────────────────────────────────────────────

    async def search(self, query: str, kinds: list[str], limit: int) -> dict[str, Any]:
        """Results per kind, as {"track": [...], "album": [...]}."""

        async def make() -> dict[str, Any]:
            source = await self._open()
            wanted = tuple("podcast" if k == "show" else k for k in kinds)
            found = to_dict(await ask(source.search(query, types=wanted, limit=limit)))
            return {kind: [simple(entry) for entry in found.get(SEARCH_KINDS[kind]) or []] for kind in kinds}

        return await self._keep(("search", query, tuple(kinds), limit), make)

    async def entity(self, group: str, id: str, *, full: bool = False) -> dict[str, Any]:
        uri = _uri(group, id)

        async def make() -> dict[str, Any]:
            source = await self._open()
            call = {"tracks": source.get_track, "albums": source.get_album, "artists": source.get_artist, "playlists": source.get_playlist,
                    "shows": source.get_podcast, "episodes": source.get_podcast_episode, "users": source.get_profile}[group]
            found = to_dict(await ask(call(uri)))
            return found if full else simple({"uri": uri, **found})

        return await (make() if full else self._keep((uri,), make))

    async def listing(self, group: str, id: str, name: str, limit: int) -> list[dict[str, Any]]:
        """What belongs to an entity: an album's tracks, an artist's albums, ..."""
        uri = _uri(group, id)

        async def make() -> list[dict[str, Any]]:
            source = await self._open()
            match (group, name):
                case ("albums", "tracks"):
                    entries = await ask(take(source.get_album_tracks(uri), limit))
                case ("playlists", "tracks"):
                    entries = await ask(take(source.get_playlist_tracks(uri), limit))
                case ("artists", "albums"):
                    entries = await ask(take(source.get_artist_releases(uri), limit))
                case ("shows", "episodes"):
                    entries = await ask(_first(source.iter_podcast_episodes(uri), limit))
                case ("artists", "top-tracks"):
                    entries = (await ask(source.get_artist_top_tracks(uri)))[:limit]
                case ("artists", "related"):
                    entries = (await ask(source.get_related_artists(uri)))[:limit]
                case _:
                    raise ControlError("not_found", 404)
            return [simple(entry) for entry in to_dict(list(entries)) if entry]

        return await self._keep((uri, name, limit), make)


async def _first(entries: AsyncIterator[Any], limit: int) -> list[Any]:
    out = []
    async with aclosing(entries):  # type: ignore[type-var]
        async for entry in entries:
            out.append(entry)
            if len(out) >= limit:
                break
    return out


def _uri(group: str, id: str) -> str:
    if group not in KINDS or not _ID.fullmatch(id):
        raise ControlError("not_found", 404)
    return f"spotify:{KINDS[group]}:{id}"
