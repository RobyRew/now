"""Try it locally without a Spotify account:  .venv.nosync/bin/python scripts/dev.py

Not part of the image. The service runs unchanged, twice, with scripted accounts that obey the player buttons:
- http://127.0.0.1:4350  with a login. Password: demo-password. Or the fake OpenID provider on :4351.
- http://127.0.0.1:4353  read-only.
Searching asks the real Spotify catalogue, anonymously. Any plausible sp_dc value signs in as a new demo account.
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
from spotapi.models.playback import PlayerState  # noqa: E402
from starlette.applications import Starlette  # noqa: E402
from starlette.requests import Request  # noqa: E402
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response  # noqa: E402
from starlette.routing import Route  # noqa: E402

from now import logs  # noqa: E402
from now import observer as watching  # noqa: E402
from now.auth import Auth  # noqa: E402
from now.config import Oidc, Settings  # noqa: E402
from now.crypto import Sealer  # noqa: E402
from now.hub import Hub  # noqa: E402
from now.store import Store  # noqa: E402
from now.web import create_app  # noqa: E402
from tests.fakes import FakeClient, FakeLogto, FakeObserver  # noqa: E402

LOGIN, PROVIDER, READ_ONLY = 4350, 4351, 4353
COVER = "https://i.scdn.co/image/ab67616d00001e02"
SONGS = [
    ("Midnight City", "M83", "Hurry Up, We're Dreaming", "62100064780b1d919a95fcf4", "6GyFP1nfCDB8lbD2bG0Hq9", 243_960),
    ("Vestige", "MIRAJ, Øtherside.", "Vestige", "33d869670d6fe553f7842602", "6Uft9gQuJa7MBlQB3CoVG3", 168_000),
    ("Intro", "M83, Nika Roza Danilova", "Hurry Up, We're Dreaming", "62100064780b1d919a95fcf4", "7w0FV6ViNDZzXYv6gT0ZZZ", 322_000),
]
DEVICES = {"phone0123456789": ("iPhone", "SMARTPHONE"), "kitchen01234567": ("Kitchen", "SPEAKER")}


class DemoObserver(FakeObserver):
    """An account whose player does what it's told."""

    async def start(self) -> None:
        first = sum(map(ord, self.client.cookie)) % 2
        self.at, self.playing, self.device = first, first == 0, "phone0123456789"
        self.position, self.since = 41_000, time.time()
        self.shuffling, self.repeat_mode, self.volumes = False, "off", dict.fromkeys(DEVICES, 60)
        self.started.set()
        self.is_ready = True
        await self.emit("ready")
        await self.report()
        await self.stopped.wait()

    def where(self) -> int:
        return int(self.position + (time.time() - self.since) * 1000 * self.playing)

    async def report(self) -> None:
        def track(n: int) -> dict[str, Any]:
            title, artist, album, cover, id, length = SONGS[n % len(SONGS)]
            return {"uri": f"spotify:track:{id}", "metadata": {"title": title, "artist_name": artist, "album_title": album, "image_url": COVER + cover, "duration": length}}

        now = int(time.time() * 1000)
        raw = {
            "timestamp": now, "active_device_id": self.device,
            "devices": {id: {"name": name, "device_type": kind, "can_play": True, "volume": round(self.volumes[id] * 655.35)} for id, (name, kind) in DEVICES.items()},
            "player_state": {
                "timestamp": now, "is_playing": True, "is_paused": not self.playing, "position_as_of_timestamp": self.where(), "duration": SONGS[self.at % len(SONGS)][5],
                "context_uri": "spotify:playlist:37i9dQZF1DWZeKCadgRdKQ", "context_metadata": {"context_description": "Deep Focus"}, "track": track(self.at),
                "next_tracks": [track(self.at + i) for i in range(1, 6)],
                "options": {"shuffling_context": self.shuffling, "repeating_context": self.repeat_mode == "context", "repeating_track": self.repeat_mode == "track"},
            },
        }
        self.state, self.devices, self.extras = PlayerState.from_cluster(raw), watching.devices_of(raw), watching.extras_of(raw["player_state"])
        await self.emit("state_update", None, self.state)

    async def _do(self, position: int | None = None, **change: Any) -> None:
        self.position, self.since = self.where() if position is None else position, time.time()
        self.__dict__.update(change)
        await self.report()

    async def play(self, uri: str) -> None:
        await self._do(0, playing=True, at=self.at + 1)

    async def resume(self) -> None:
        await self._do(playing=True)

    async def pause(self) -> None:
        await self._do(playing=False)

    async def next(self) -> None:
        await self._do(0, at=self.at + 1)

    async def previous(self) -> None:
        await self._do(0, at=self.at - 1)

    async def seek(self, ms: int) -> None:
        await self._do(ms)

    async def volume(self, percent: int) -> None:
        self.volumes[self.device] = percent
        await self.report()

    async def shuffle(self, on: bool) -> None:
        await self._do(shuffling=on)

    async def repeat(self, mode: str) -> None:
        await self._do(repeat_mode=mode)

    async def transfer(self, device: str) -> None:
        await self._do(device=device)

    async def add_to_queue(self, uri: str) -> None:
        pass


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
    hub = Hub(store, Sealer(settings.key), controls=auth.enabled, sign_in=demo_sign_in, username_of=demo_username, watcher_options={"observer_cls": DemoObserver})
    return serve(create_app(settings, store, hub, auth), port), hub


def serve(app: Any, port: int) -> uvicorn.Server:
    return uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None, access_log=False, timeout_graceful_shutdown=1))


async def main() -> None:
    logs.setup()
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
