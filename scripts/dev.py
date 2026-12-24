"""Try it locally without a Spotify account:  .venv.nosync/bin/python scripts/dev.py

Not part of the image. The service runs unchanged, twice, with scripted accounts that obey the player buttons:
- http://127.0.0.1:4350  with a login. Password: demo-password. Or the fake OpenID provider on :4351.
- http://127.0.0.1:4353  read-only.
Searching asks the real Spotify catalogue, anonymously, and the demo library holds real public playlists read the same
way. Songs are played nowhere: the demo player only says so, as late as Spotify would (TAKEN, SHOWN). Lyrics are made up.
Any plausible sp_dc value signs in as a new demo account.
Build the website first (cd site && npm run build). Data goes to a fresh temporary folder on every run.
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("AUTHLIB_INSECURE_TRANSPORT", "1")  # the fake provider is plain http on this machine
os.environ.setdefault("XDG_CACHE_HOME", tempfile.gettempdir())

import uvicorn  # noqa: E402
from spotapi import Catalogue  # noqa: E402
from spotapi.models.playback import PlayerState  # noqa: E402
from spotapi.operations import Operations  # noqa: E402
from starlette.applications import Starlette  # noqa: E402
from starlette.requests import Request  # noqa: E402
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response  # noqa: E402
from starlette.routing import Route  # noqa: E402

from now import library, logs  # noqa: E402
from now import observer as watching  # noqa: E402
from now.auth import Auth  # noqa: E402
from now.config import Oidc, Settings  # noqa: E402
from now.controls import ControlError  # noqa: E402
from now.crypto import Sealer  # noqa: E402
from now.hub import Hub  # noqa: E402
from now.simple import dig, snake  # noqa: E402
from now.store import Store  # noqa: E402
from now.web import create_app  # noqa: E402
from tests.fakes import FakeClient, FakeLogto, FakeObserver  # noqa: E402

LOGIN, PROVIDER, READ_ONLY = 4350, 4351, 4353
TAKEN, SHOWN = 0.15, 0.6  # seconds until Spotify accepts a command, and until the player's new state arrives
START = ("spotify:playlist:37i9dQZF1DWZeKCadgRdKQ", ["spotify:track:6GyFP1nfCDB8lbD2bG0Hq9", "spotify:track:4PTG3Z6ehGkBFwjybzWkR8", "spotify:track:0VjIjW4GlUZAMYd2vXMi3b", "spotify:track:3n3Ppam7vgaVa1iaRUc9Lp"])
PLAYLISTS = ["37i9dQZF1DWZeKCadgRdKQ", "37i9dQZF1DXcBWIGoYBM5M", "37i9dQZF1DX0XUsuxWHRQd", "37i9dQZF1DX4sWSpwq3LiO", "37i9dQZF1DWXRqgorJj26U", "37i9dQZF1DX4WYpdgoIcn6", "37i9dQZEVXbMDoHDwVN2tF"]
DEVICES = {"phone0123456789": ("iPhone", "SMARTPHONE"), "kitchen01234567": ("Kitchen", "SPEAKER")}
WORDS = "This text is made up|so that you can see|how lyrics move|with the song||One line every four seconds|and the current one stands out|until the song is over".split("|")
anonymous = Catalogue()


class DemoNames:
    """Catalogue(session) for a demo account: the anonymous one."""

    def __init__(self, _: Any) -> None:
        pass

    async def __aenter__(self) -> Catalogue:
        return anonymous

    async def __aexit__(self, *_: object) -> None:
        pass


class DemoObserver(FakeObserver):
    """An account whose player does what it's told. Its states carry no names, as real ones don't."""

    async def start(self) -> None:
        self.context, self.songs = START[0], [(uri, f"u{n}", "context") for n, uri in enumerate(START[1])]
        self.at, self.playing, self.device = 0, sum(map(ord, self.client.cookie)) % 2 == 0, "phone0123456789"
        self.position, self.since, self.asleep, self.made = 41_000, time.time(), 0.0, 100
        self.shuffling, self.repeat_mode, self.volumes = False, "off", dict.fromkeys(DEVICES, 60)
        self.lengths: dict[str, int] = {}
        self.started.set()
        self.is_ready = True
        await self.emit("ready")
        await self.report()
        await self.stopped.wait()

    def where(self) -> int:
        return int(self.position + (time.time() - self.since) * 1000 * self.playing)

    async def report(self) -> None:
        uri = self.songs[self.at][0]
        if uri not in self.lengths:
            found = snake(await anonymous.queries.query(Operations.DECORATE_CONTEXT_TRACKS, {"uris": [uri]}))["tracks"]
            self.lengths[uri] = dig(found, "0.duration.total_milliseconds") or 200_000
        now = int(time.time() * 1000)
        listed = [{"uri": u, "uid": uid, "provider": by, "metadata": {}} for u, uid, by in self.songs]
        raw = {
            "timestamp": now, "active_device_id": self.device,
            "devices": {id: {"name": name, "device_type": kind, "can_play": True, "volume": round(self.volumes[id] * 655.35)} for id, (name, kind) in DEVICES.items()},
            "player_state": {
                "timestamp": now, "is_playing": True, "is_paused": not self.playing, "position_as_of_timestamp": self.where(), "duration": self.lengths[uri],
                "context_uri": self.context, "track": listed[self.at], "next_tracks": listed[self.at + 1:],
                "options": {"shuffling_context": self.shuffling, "repeating_context": self.repeat_mode == "context", "repeating_track": self.repeat_mode == "track"},
            },
        }
        self.state, self.devices, self.extras = PlayerState.from_cluster(raw), watching.devices_of(raw), watching.extras_of(raw["player_state"])
        await self.emit("state_update", None, self.state)

    async def _do(self, position: int | None = None, **change: Any) -> None:
        await asyncio.sleep(TAKEN)

        async def later() -> None:
            await asyncio.sleep(SHOWN - TAKEN)
            await self.report()

        self.position, self.since = self.where() if position is None else position, time.time()
        self.__dict__.update(change)
        shown = asyncio.create_task(later())
        if not self.quick:
            await shown

    quick = False

    async def straight(self, name: str, *args: Any, **options: Any) -> None:
        self.quick = True
        try:
            await getattr(self, name)(*args, **options)
        finally:
            self.quick = False

    async def play(self, uri: str, *, position_ms: int = 0, track: str | None = None) -> None:
        kind = uri.split(":")[1]
        listed = [uri] if kind in ("track", "episode") else await _songs_of(uri)
        first = listed.index(track) if track in listed else 0
        await self._do(position_ms, playing=True, context=uri, at=first, songs=[(u, f"c{n}", "context") for n, u in enumerate(listed)])

    async def play_liked(self, _username: str, track: str | None, position_ms: int) -> None:
        await self.play(START[0], position_ms=position_ms, track=track)

    async def resume(self) -> None:
        await self._do(playing=True)

    async def pause(self) -> None:
        await self._do(playing=False)

    async def next(self) -> None:
        await self._do(0, at=min(self.at + 1, len(self.songs) - 1))

    async def previous(self) -> None:
        await self._do(0, at=max(self.at - 1, 0))

    async def restart(self) -> None:
        await self._do(0)

    async def seek(self, ms: int) -> None:
        await self._do(ms)

    async def volume(self, percent: int) -> None:
        await self._do(volumes={**self.volumes, self.device: percent})

    async def shuffle(self, on: bool) -> None:
        await self._do(shuffling=on)

    async def repeat(self, mode: str) -> None:
        await self._do(repeat_mode=mode)

    async def transfer(self, device: str, *, play: bool | None = None) -> None:
        await self._do(device=device, **({} if play is None else {"playing": play}))

    async def add_to_queue(self, uri: str) -> None:
        self.made += 1
        after = self.at + 1 + sum(1 for s in self.songs[self.at + 1:] if s[2] == "queue")
        await self._do(songs=[*self.songs[:after], (uri, f"q{self.made}", "queue"), *self.songs[after:]])

    async def set_queue(self, tracks: list[Any]) -> None:
        await self._do(songs=[*self.songs[:self.at + 1], *((t.uri, t.uid, t.provider) for t in tracks)])

    async def clear_queue(self) -> None:
        await self._do(songs=[*self.songs[:self.at + 1], *(s for s in self.songs[self.at + 1:] if s[2] != "queue")])

    async def sleep_timer(self, seconds: float | None) -> None:
        self.asleep = time.time() + seconds if seconds else 0.0
        self.sleep_timer_remaining = seconds


async def _songs_of(uri: str) -> list[str]:
    kind = uri.split(":")[1]
    if kind == "artist":
        return [t.uri for t in await anonymous.get_artist_top_tracks(uri)]
    pages = anonymous.get_album_tracks(uri) if kind == "album" else anonymous.get_playlist_tracks(uri)
    async for page in pages:
        return [t.uri for t in page]
    return []


# ── the demo library ────────────────────────────────────────────────────────

mine: dict[str, dict[str, Any]] = {}  # playlists made on the page
kept: set[str] = {START[1][0]}


async def demo_query(_client: Any, operation: Operations, variables: dict[str, Any]) -> dict[str, Any]:
    """library._query for a demo account: Spotify's own answers for public playlists, arranged as a library."""

    async def public(id: str, offset: int = 0, limit: int = 1) -> dict[str, Any]:
        return await anonymous.queries.query(Operations.FETCH_PLAYLIST, {
            "uri": f"spotify:playlist:{id}", "offset": offset, "limit": limit, "enableWatchFeedEntrypoint": False, "includeEpisodeContentRatingsV2": True})

    if operation == Operations.FETCH_PLAYLIST:
        id = variables["uri"].rsplit(":", 1)[-1]
        found = await public(mine[id]["from"] if id in mine else id, variables["offset"], variables["limit"])
        return snake({"playlistV2": {**found["playlistV2"], **(mine[id]["entry"] if id in mine else {})}})
    songs = (await public(PLAYLISTS[0], limit=50))["playlistV2"]["content"]
    if operation == Operations.FETCH_LIBRARY_TRACKS:
        rows = [{"addedAt": row["addedAt"], "track": {"_uri": row["itemV2"]["data"]["uri"], "data": row["itemV2"]["data"]}} for row in songs["items"]]
        return snake({"me": {"library": {"tracks": {"totalCount": len(rows), "items": rows[variables["offset"]:][:variables["limit"]]}}}})
    lists = await asyncio.gather(*(public(id) for id in PLAYLISTS), return_exceptions=True)
    rows = [{"item": {"_uri": "spotify:collection:tracks", "data": {"name": "Liked Songs", "count": 50, "image": {"sources": [{"url": "https://misc.scdn.co/liked-songs/liked-songs-300.png"}]}}}, "pinned": True}]
    rows += [{"item": {"_uri": f"spotify:playlist:{id}", "data": m["entry"]}} for id, m in mine.items()]
    rows += [{"item": {"_uri": found["playlistV2"]["uri"], "data": found["playlistV2"]}} for found in lists if isinstance(found, dict)]
    rows = [r for r in rows if variables["textFilter"].lower() in r["item"]["data"]["name"].lower()]
    if variables["filters"]:
        rows = [r for r in rows if "playlist" in r["item"]["_uri"]]
    return snake({"me": {"libraryV3": {"totalCount": len(rows), "items": rows[variables["offset"]:][:variables["limit"]], "availableFilters": [{"id": "Playlists"}]}}})


async def demo_create(_client: Any, name: str, description: str = "") -> dict[str, Any]:
    id = f"demo{len(mine):018d}"
    mine[id] = {"from": PLAYLISTS[1], "entry": {"uri": f"spotify:playlist:{id}", "name": name, "description": description, "ownerV2": {"data": {"name": "Cosmin"}},
                                                "currentUserCapabilities": {"canEditItems": True, "canEditMetadata": True}}}
    return {"id": id, "uri": f"spotify:playlist:{id}", "url": "", "title": name}


async def demo_edit(_client: Any, id: str, name: str | None, description: str | None, _on_profile: bool | None) -> None:
    mine[id]["entry"] |= {k: v for k, v in (("name", name), ("description", description)) if v is not None}


async def demo_drop(_client: Any, id: str) -> None:
    mine.pop(id, None)


async def demo_save(_client: Any, uris: list[str], on: bool) -> None:
    kept.update(uris) if on else kept.difference_update(uris)


async def demo_saved(_client: Any, uris: list[str]) -> dict[str, bool]:
    return {uri: uri in kept for uri in uris}


async def demo_lyrics(_client: Any, id: str) -> dict[str, Any]:
    if id == START[1][1].rsplit(":", 1)[-1]:
        raise ControlError("not_found", 404)
    return {"synced": True, "language": "en", "provider": "the demo", "lines": [{"at_ms": n * 4000, "words": WORDS[n % len(WORDS)]} for n in range(60)]}


async def demo_accept(*_: Any) -> None:
    """A change to a playlist the demo only agrees to."""


def use_demo_library() -> None:
    for name, stand_in in (("_query", demo_query), ("create_playlist", demo_create), ("edit_playlist", demo_edit), ("drop_playlist", demo_drop), ("save", demo_save),
                           ("saved", demo_saved), ("lyrics", demo_lyrics), ("add_to_playlist", demo_accept), ("take_from_playlist", demo_accept)):
        setattr(library, name, stand_in)


async def demo_sign_in(cookie: str) -> FakeClient:
    await asyncio.sleep(0.8)
    return FakeClient(cookie)


async def demo_username(client: FakeClient) -> str:
    return "demo-" + client.cookie[-4:].lower()


def provider_app(fake: FakeLogto) -> Starlette:
    async def sign_in_page(request: Request) -> Response:
        return HTMLResponse("<!doctype html><meta name=viewport content='width=device-width'><title>Fake provider</title><p>Fake OpenID provider, for local tests only.</p>"
                            f"<p><a href='/oidc/approve?{request.url.query}'>Continue as @{fake.username}</a></p>")

    async def approve(request: Request) -> Response:
        code, state = fake.authorize(str(request.url))
        return RedirectResponse(f"{request.query_params['redirect_uri']}?code={code}&state={state}", status_code=302)

    async def token(request: Request) -> Response:
        form = dict(urllib.parse.parse_qsl((await request.body()).decode()))
        status, body = fake.token(form, request.headers.get("authorization", ""))
        return JSONResponse(body, status_code=status)

    return Starlette(routes=[
        Route("/oidc/.well-known/openid-configuration", lambda _: JSONResponse(fake.discovery())),
        Route("/oidc/jwks", lambda _: JSONResponse(fake.jwks())),
        Route("/oidc/auth", sign_in_page), Route("/oidc/approve", approve), Route("/oidc/token", token, methods=["POST"]),
    ])


def service(name: str, port: int, **login: Any) -> tuple[uvicorn.Server, Hub]:
    data = Path(tempfile.mkdtemp(prefix=f"now-{name}-"))
    settings = Settings(data_dir=data, key=os.urandom(32), session_secret=os.urandom(32).hex(), static_dir=ROOT / "site" / "dist", **login)
    store = Store(data / "now.db")
    auth = Auth(settings, store)
    hub = Hub(store, Sealer(settings.key), controls=auth.enabled, sign_in=demo_sign_in, username_of=demo_username, watcher_options={"observer_cls": DemoObserver, "catalogue_cls": DemoNames})
    return serve(create_app(settings, store, hub, auth), port), hub


def serve(app: Any, port: int) -> uvicorn.Server:
    return uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None, access_log=False, timeout_graceful_shutdown=1))


async def main() -> None:
    logs.setup()
    use_demo_library()
    await anonymous.__aenter__()
    fake = FakeLogto("dev-app", "dev-secret", base=f"http://127.0.0.1:{PROVIDER}")
    with_login, hub = service("login", LOGIN, admin_password="demo-password", oidc=Oidc(fake.issuer, "dev-app", "dev-secret", frozenset({fake.sub})))
    read_only, other = service("read", READ_ONLY)

    async def seed() -> None:
        while not (with_login.started and read_only.started):
            await asyncio.sleep(0.05)
        await hub.add("AQdemo-account-one-aaaaaaaaaaaaaaaaab", label="Cosmin")
        if "--empty" not in sys.argv:
            await other.add("AQdemo-account-two-aaaaaaaaaaaaaaaaab", label="Cosmin")
        print(f"\nwith a login: http://127.0.0.1:{LOGIN}  (demo-password)\nread-only:    http://127.0.0.1:{READ_ONLY}\n", flush=True)

    await asyncio.gather(with_login.serve(), read_only.serve(), serve(provider_app(fake), PROVIDER).serve(), seed())


if __name__ == "__main__":
    asyncio.run(main())
