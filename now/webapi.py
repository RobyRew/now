"""An account connected with "Log in with Spotify": the official Web API, through your own Spotify app.

The alternative to observer.py, for people who want Spotify's own sign-in page. It reads and controls the player;
the account's library (library.py) needs the web session. Spotify's rules for a personal app (developer.spotify.com, December 2026): its owner needs Premium, up to five more
people can be added to it, and requests count against an unpublished quota. The API has no push, so the player is
polled: every PLAYING seconds while something plays (sooner when the track is about to end), every IDLE seconds
otherwise, and RESTING once nothing has played for a while. A 429 is obeyed for as long as its Retry-After says.

Sign-in is the authorization code flow with PKCE, so there is no client secret. What is kept is the refresh token,
sealed like every other login; Spotify may replace it at any refresh, and the new one is stored then.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import secrets
import time
import urllib.parse
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import httpx2

from . import record as records
from .controls import LIKED, ControlError
from .observer import Hub, describe

log = logging.getLogger("now")

ACCOUNTS = "https://accounts.spotify.com"
API = "https://api.spotify.com/v1"
READ_SCOPE = "user-read-playback-state user-read-currently-playing"
CONTROL_SCOPE = f"{READ_SCOPE} user-modify-playback-state"

PLAYING, IDLE, RESTING = 10, 30, 60
RESTING_AFTER = 15 * 60
ERROR_PAUSE = 60
DEVICES_KEPT = 30  # seconds the device list is kept: it costs a request of the app's quota


class AppError(Exception):
    """Spotify did not complete a sign-in or a refresh. `args[0]` is an error code, never a token."""


@dataclass(frozen=True, slots=True)
class Login:
    """What is sealed for an account of this kind."""

    client_id: str
    refresh_token: str

    def dump(self) -> str:
        return json.dumps({"client_id": self.client_id, "refresh_token": self.refresh_token})

    @classmethod
    def load(cls, text: str) -> Login:
        value = json.loads(text)
        return cls(str(value["client_id"]), str(value["refresh_token"]))


def pkce() -> tuple[str, str]:
    """A code verifier and its S256 challenge."""
    verifier = secrets.token_urlsafe(64)
    return verifier, base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def authorize_url(client_id: str, redirect_uri: str, state: str, challenge: str, *, control: bool) -> str:
    """Spotify's consent page. A read-only service asks for read-only permission."""
    return f"{ACCOUNTS}/authorize?" + urllib.parse.urlencode({
        "client_id": client_id, "response_type": "code", "redirect_uri": redirect_uri, "state": state,
        "scope": CONTROL_SCOPE if control else READ_SCOPE, "code_challenge_method": "S256", "code_challenge": challenge,
        "show_dialog": "true",  # so a second account can be picked instead of reusing the browser's current one
    })


def client(transport: Any = None) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(timeout=15, transport=transport, headers={"user-agent": "now (github.com/RobyRew/now)"})


async def _token(http: httpx2.AsyncClient, form: dict[str, str]) -> dict[str, Any]:
    response = await http.post(f"{ACCOUNTS}/api/token", data=form)
    try:
        body = response.json()
    except ValueError:
        body = {}
    if response.status_code != 200 or not isinstance(body.get("access_token"), str):
        code = body.get("error")
        raise AppError(code if isinstance(code, str) and code.isidentifier() else f"http_{response.status_code}")
    return body


async def exchange(http: httpx2.AsyncClient, client_id: str, code: str, redirect_uri: str, verifier: str) -> tuple[Login, str]:
    """Finish a sign-in: the login to keep, and whose it is."""
    body = await _token(http, {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri,
                               "client_id": client_id, "code_verifier": verifier})
    if not isinstance(body.get("refresh_token"), str):
        raise AppError("no_refresh_token")
    me = await http.get(f"{API}/me", headers={"authorization": f"Bearer {body['access_token']}"})
    if me.status_code == 403:
        raise AppError("not_added_to_the_app")  # the account is not in the app's User Management list
    if me.status_code != 200:
        raise AppError(f"http_{me.status_code}")
    return Login(client_id, body["refresh_token"]), str(me.json().get("id") or "")


def _state_of(body: dict[str, Any], received: float) -> tuple[SimpleNamespace, list[SimpleNamespace], dict[str, str]] | None:
    """A Web API playback state in the shape record.build() reads (SpotAPI's PlayerState)."""
    item = body.get("item")
    if not isinstance(item, dict) or not item.get("name"):
        return None
    album = item.get("album") or item.get("show") or {}
    images = sorted(album.get("images") or item.get("images") or [], key=lambda i: abs((i.get("width") or 0) - 300))
    artists = item.get("artists") or []
    device = body.get("device") or {}
    playing = body.get("is_playing") is True
    progress, duration = int(body.get("progress_ms") or 0), int(item.get("duration_ms") or 0)
    state = SimpleNamespace(
        track=SimpleNamespace(
            uri=item.get("uri") or "", name=item["name"], album=album.get("name") or "",
            artist=", ".join(a["name"] for a in artists if a.get("name")) or album.get("publisher") or "",
            image_url=images[0].get("url") if images else "",
        ),
        timestamp=int(received * 1000) if playing else body.get("timestamp"), position_timestamp=None,
        is_playing=playing, is_paused=not playing, playback_speed=1.0,
        active_device_id=device.get("id") or ("active" if device else None),
        context_uri=(body.get("context") or {}).get("uri"),
        position_ms=progress, duration_ms=duration, remaining_ms=max(0, duration - progress),
    )
    devices = [SimpleNamespace(id=state.active_device_id, name=device.get("name") or "", type=device.get("type") or "")]
    extras = {"artist_uri": artists[0].get("uri") or ""} if artists else {}
    return state, devices, extras


class AppWatcher:
    """Keeps one account's player up to date by polling, until stop(). The same surface as observer.Watcher."""

    kind = "app"

    def __init__(self, slot: int, secret: str, hub: Hub, *, label: str = "", username: str = "", transport: Any = None) -> None:
        self.slot, self.label, self.username = slot, label, username
        self.status, self.error, self.since = "connecting", "", time.time()
        self._login = Login.load(secret)
        self._hub = hub
        self._http = client(transport)
        self._access, self._access_until = "", 0.0
        self._refreshing = asyncio.Lock()
        self._wake = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._last: dict[str, Any] = {}
        self._devices: tuple[float, list[dict[str, Any]]] = (0.0, [])

    @property
    def connected(self) -> bool:
        return self.status in ("live", "idle")

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name=f"now-app-{self.slot}")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        await self._http.aclose()
        self._set("stopped")

    def _set(self, status: str, error: str = "") -> None:
        if (status, error) != (self.status, self.error):
            self.status, self.error, self.since = status, error, time.time()
            log.info("slot %d: %s%s", self.slot, status, f" ({error})" if error else "")
            self._hub.on_status(self.slot)

    # ── polling ─────────────────────────────────────────────────────────────

    async def _run(self) -> None:
        quiet_since = time.monotonic()
        while True:
            try:
                pause = await self._poll()
                if self.status == "live":
                    quiet_since = time.monotonic()
                elif self.status == "idle" and time.monotonic() - quiet_since > RESTING_AFTER:
                    pause = RESTING
            except asyncio.CancelledError:
                raise
            except AppError as error:
                if error.args[0] == "invalid_grant":  # revoked, or expired: only a new login helps
                    self._set("expired", "invalid_grant")
                    return
                self._set("error", str(error.args[0]))
                pause = ERROR_PAUSE
            except Exception as error:
                self._set("error", describe(error))
                pause = ERROR_PAUSE
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), pause)
            except TimeoutError:
                pass

    async def _poll(self) -> float:
        """One look at the player; the seconds to wait before the next."""
        response = await self._request("GET", "/me/player", params={"additional_types": "track,episode"})
        if response.status_code == 429:
            self._set("waiting", "quota" if "QUOTA_EXCEEDED" in response.text else "rate_limit")
            return _retry_after(response)
        body = response.json() if response.status_code == 200 and response.content else {}
        if response.status_code not in (200, 204):
            raise AppError("not_added_to_the_app" if response.status_code == 403 else f"http_{response.status_code}")
        self._last = body
        read = _state_of(body, time.time())
        if read is None:
            self._set("idle")
            self._hub.on_idle(self.slot)
            return IDLE
        state, devices, extras = read
        made = records.build(state, devices, extras, slot=self.slot, label=self.label, username=self.username)
        self._set("live")
        if made is not None:
            self._hub.on_record(self.slot, made)
        return min(PLAYING, state.remaining_ms / 1000 + 1) if state.is_playing else IDLE

    async def _request(self, method: str, path: str, **options: Any) -> httpx2.Response:
        """An authorized request. A 401 refreshes the access token and tries once more."""
        for attempt in (1, 2):
            await self._authorize(force=attempt == 2)
            response = await self._http.request(method, API + path, headers={"authorization": f"Bearer {self._access}"}, **options)
            if response.status_code != 401:
                return response
        raise AppError("invalid_grant")

    async def _authorize(self, *, force: bool) -> None:
        async with self._refreshing:
            if self._access and not force and time.monotonic() < self._access_until:
                return
            body = await _token(self._http, {"grant_type": "refresh_token", "refresh_token": self._login.refresh_token,
                                             "client_id": self._login.client_id})
            self._access = body["access_token"]
            self._access_until = time.monotonic() + max(60, int(body.get("expires_in") or 3600) - 120)
            renewed = body.get("refresh_token")
            if isinstance(renewed, str) and renewed and renewed != self._login.refresh_token:
                self._login = Login(self._login.client_id, renewed)
                self._hub.on_secret(self.slot, self._login.dump())

    # ── the player API ──────────────────────────────────────────────────────

    def session(self) -> Any:
        raise ControlError("needs_web_session")

    async def player(self) -> dict[str, Any]:
        if not self.connected:
            raise ControlError("account_not_connected", 503)
        asked, found = self._devices
        if time.monotonic() - asked > DEVICES_KEPT:
            response = await self._request("GET", "/me/player/devices")
            found = response.json().get("devices", []) if response.status_code == 200 else []
            self._devices = (time.monotonic(), found)
        return {
            "uri": (self._last.get("item") or {}).get("uri") or "",
            "context_uri": (self._last.get("context") or {}).get("uri") or "",
            "shuffle": self._last.get("shuffle_state") is True,
            "repeat": self._last.get("repeat_state") or "off",
            "devices": [{"id": d.get("id") or "", "name": d.get("name") or "", "type": (d.get("type") or "").lower(),
                         "active": d.get("is_active") is True, "volume": d.get("volume_percent")} for d in found if d.get("id")],
            "queue": [],
            "sleep_seconds": None,
        }

    async def control(self, action: str, args: dict[str, Any], *, wait: bool = True) -> None:
        """Send one command. Spotify's API answers when it has taken it, so `wait` changes nothing here."""
        if not self.connected:
            raise ControlError("account_not_connected", 503)
        if action in ("unqueue", "arrange-queue", "clear-queue", "sleep"):
            raise ControlError("needs_web_session")
        if action == "toggle":
            action = "pause" if self._last.get("is_playing") else "play"
        method, path, options = _command(action, args)
        try:
            response = await self._request(method, path, **options)
        except AppError:
            raise ControlError("account_not_connected", 503) from None
        except Exception as error:
            log.info("slot %d: %s failed (%s)", self.slot, action, describe(error))
            raise ControlError("spotify_unreachable", 502) from None
        if response.status_code == 429:
            raise ControlError("spotify_quota_reached", 429)
        if response.status_code == 404:
            raise ControlError("no_active_device")
        if response.status_code == 403:
            premium = "PREMIUM_REQUIRED" in response.text
            raise ControlError("premium_required" if premium else "not_allowed_right_now", 403 if premium else 409)
        if response.status_code >= 300:
            raise ControlError("spotify_refused", 502)
        self._devices = (0.0, [])
        asyncio.get_running_loop().call_later(0.7, self._wake.set)  # look again once Spotify has applied it


def _command(action: str, args: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
    if action == "play":
        uri, on = args.get("uri"), {"params": {"device_id": args["device"]}} if args.get("device") else {}
        if not uri:
            return "PUT", "/me/player/play", on
        if uri == LIKED:
            raise ControlError("needs_web_session")
        single = uri.split(":")[1] in ("track", "episode")
        body: dict[str, Any] = {"uris": [uri]} if single else {"context_uri": uri}
        if args.get("track"):
            body["offset"] = {"uri": args["track"]}
        if args.get("position_ms"):
            body["position_ms"] = args["position_ms"]
        return "PUT", "/me/player/play", {"json": body, **on}
    if action == "restart":
        return "PUT", "/me/player/seek", {"params": {"position_ms": 0}}
    if action == "transfer":
        return "PUT", "/me/player", {"json": {"device_ids": [args["device"]]}}
    if action in ("next", "previous"):
        return "POST", f"/me/player/{action}", {}
    if action == "queue":
        return "POST", "/me/player/queue", {"params": {"uri": args["uri"]}}
    params = {
        "seek": {"position_ms": args.get("position_ms")},
        "volume": {"volume_percent": args.get("percent")},
        "shuffle": {"state": "true" if args.get("on") else "false"},
        "repeat": {"state": args.get("mode")},
    }.get(action, {})
    return "PUT", f"/me/player/{action}", {"params": params} if params else {}


def _retry_after(response: httpx2.Response) -> float:
    try:
        return max(5.0, float(response.headers.get("retry-after", "60")))
    except ValueError:
        return 60.0
