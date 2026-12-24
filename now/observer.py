"""An account connected with its Spotify web session (sp_dc), through SpotAPI: changes arrive by push.

`Observer` is SpotAPI's read-only Connect observer, `PlayerStatus`. `Player`, which adds playback commands, is only
imported when the service has a login (controller_class()), so a read-only install holds no code path that sends one.
Both get the same changes for an always-on service (`_AlwaysOn`):

- SpotAPI's `connect()` waits up to 15 s for a first player state and fails without one, and `start()` then
  reconnects, every 30 s at most. An account with nothing loaded on any device sends no player state, so it would
  reconnect around the clock. Here a missing first state does not fail the connection: the socket stays open and
  Spotify pushes the next state when a device starts.
- A Connect cluster with no active device and no track is passed on as an `idle` event (SpotAPI ignores clusters
  without a player state and keeps the last one), so a player that went away stops showing as playing.

It also keeps two values SpotAPI's parsed state drops, `artist_uri` and `context_description`, when a state carries
them.

A state names the current song on some devices only, and the upcoming ones never: they come as bare URIs. `Watcher`
asks for all missing names in one question and keeps them, so the next song is already known when it starts.

`Watcher` runs one account: signs in with the account's cookie, runs `Observer.start()` (which reconnects with backoff
on network errors and HTTP 408/429/5xx), and handles what `start()` does not: an expired session (HTTP 401) waits
for a new cookie, retried every EXPIRED_RETRY seconds, and other failures are retried with a growing pause.

Logging: only the slot, the event, the error type and the HTTP status. Error messages and URLs can carry a cookie
or a token (the dealer URL has the access token in its query string), so they are never logged.
"""

from __future__ import annotations

import asyncio
import logging
import time
from functools import cache
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterable, Mapping
from contextvars import ContextVar
from typing import Any, Protocol

from spotapi import Account, AsyncClient, Catalogue, LoginExpired
from spotapi.models.playback import Device
from spotapi.operations import Operations
from spotapi.status import PlayerStatus
from spotapi.types import HTTPError

from . import record as records
from .controls import LIKED, ControlError
from .simple import simple, snake

log = logging.getLogger("now")

OBSERVER_NAME = "now"
EXPIRED_RETRY = 6 * 3600  # seconds between sign-in attempts once a session has expired
ERROR_RETRY_MIN = 30  # first pause after another failure; doubles up to ERROR_RETRY_MAX
ERROR_RETRY_MAX = 30 * 60
STABLE_AFTER = 600  # a connection that lasted this long resets the failure count
QUEUE_SHOWN = 20
NAMES_KEPT = 300  # songs whose title, artist and cover are kept per account
NAMES_ASKED = 50  # at most this many in one question
AIM_KEPT = 10  # seconds a transfer's target gets the commands while Spotify's state still names another device


class Hub(Protocol):
    """What a Watcher reports to (hub.Hub)."""

    def on_record(self, slot: int, record: records.Record) -> None: ...
    def on_idle(self, slot: int) -> None: ...
    def on_username(self, slot: int, username: str) -> None: ...
    def on_status(self, slot: int) -> None: ...
    def on_player(self, slot: int) -> None: ...
    def on_secret(self, slot: int, secret: str) -> None: ...


SignIn = Callable[[str], Awaitable[Any]]


async def sign_in(cookie: str) -> AsyncClient:
    """An open, signed-in SpotAPI client for a `sp_dc=...` cookie. Its token renewal runs inside it."""
    return await AsyncClient.from_cookies(cookie)


async def username_of(client: Any) -> str:
    """The account's username. The profile also carries the e-mail address, which is not kept."""
    return (await Account(client).get_profile()).username


def is_expired(error: BaseException) -> bool:
    """Whether a failure, or anything it groups or was caused by, is Spotify refusing the session."""
    stack, seen = [error], set()
    while stack:
        current = stack.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, LoginExpired) or (isinstance(current, HTTPError) and current.status_code == 401):
            return True
        if isinstance(current, BaseExceptionGroup):
            stack.extend(current.exceptions)
        if current.__cause__ is not None:
            stack.append(current.__cause__)
    return False


def describe(error: BaseException) -> str:
    """An error as its type name and HTTP status: nothing from its message."""
    while isinstance(error, BaseExceptionGroup) and error.exceptions:
        error = error.exceptions[0]
    status = getattr(error, "status_code", None)
    return f"{type(error).__name__} {status}" if isinstance(status, int) else type(error).__name__


def _integer(value: object) -> int:
    """A protocol integer, as SpotAPI reads them: Connect JSON sends timestamps as numbers or numeric strings."""
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return 0
    try:
        return int(value)
    except ValueError:
        return 0


def extras_of(player: Mapping[str, Any]) -> dict[str, str]:
    """`artist_uri` and `context_description` from a raw player state, when present."""
    found: dict[str, str] = {}
    track = player.get("track")
    metadata = track.get("metadata") if isinstance(track, Mapping) else None
    if isinstance(metadata, Mapping) and isinstance(metadata.get("artist_uri"), str):
        found["artist_uri"] = metadata["artist_uri"]
    context = player.get("context_metadata")
    if isinstance(context, Mapping) and isinstance(context.get("context_description"), str):
        description = context["context_description"].strip()
        if description:
            found["context_description"] = description[:200]
    return found


def devices_of(cluster: Mapping[str, Any]) -> tuple[Device, ...]:
    """The devices of a raw cluster. SpotAPI reads them only when a player state comes with them."""
    found = []
    raw = cluster.get("devices")
    for id, value in (raw.items() if isinstance(raw, Mapping) else ()):
        if isinstance(value, Mapping):
            volume = _integer(value["volume"]) if "volume" in value else None
            found.append(Device(id, str(value.get("name", "")), str(value.get("device_type", "")), volume,
                                value.get("can_play") is True, False))
    return tuple(found)


class _AlwaysOn:
    """The changes for an always-on service (module docstring), on PlayerStatus or Player."""

    extras: dict[str, str]

    async def _wait_for_initial_snapshot(self, timeout: float) -> None:
        try:
            await super()._wait_for_initial_snapshot(timeout)
        except TimeoutError:
            if self._disconnected.is_set():
                raise
            # Nothing loaded on any device: stay connected, the next state arrives by push.

    def _update_cluster(self, cluster: Mapping[str, Any]) -> None:
        player = cluster.get("player_state")
        track = player.get("track") if isinstance(player, Mapping) else None
        if not track and not cluster.get("active_device_id"):
            if self.state is not None and _integer(cluster.get("timestamp")) < self.state.timestamp:
                return  # older than the state already held
            self.state = None
            self.devices = devices_of(cluster)
            self.extras = {}
            self._snapshot.set()
            self._events.dispatch("idle")
            return
        if isinstance(player, Mapping):
            self.extras = extras_of(player)
        super()._update_cluster(cluster)


class Observer(_AlwaysOn, PlayerStatus):
    """Reads one account's player."""

    def __init__(self, session: Any, *, name: str = OBSERVER_NAME) -> None:
        super().__init__(session, name=name)
        self.extras = {}


@cache
def controller_class() -> type[Observer]:
    """Observer with SpotAPI's playback commands, for a service with a login."""
    from spotapi import Player

    confirm: ContextVar[bool] = ContextVar("now_confirm", default=True)

    class Controller(_AlwaysOn, Player):
        """Reads and controls one account's player."""

        def __init__(self, session: Any, *, name: str = OBSERVER_NAME) -> None:
            super().__init__(session, name=name)
            self.extras = {}
            self._aimed = 0.0

        async def command(self, endpoint: str, *, wait: bool = True, timeout: float = 10, **arguments: Any) -> None:
            self._settle()
            await super().command(endpoint, wait=wait and confirm.get(), timeout=timeout, **arguments)

        async def straight(self, name: str, *args: Any, **options: Any) -> None:
            """One command, returning when Spotify has taken it and not when the device reports back.

            Pause, resume, shuffle and repeat go without a look at the held state: SpotAPI skips a command the state
            says is not needed, and right after another command that state is the old one."""
            token = confirm.set(False)
            try:
                match name:
                    case "pause" | "resume":
                        await self.command(name)
                    case "shuffle":
                        await self.command("set_shuffling_context", value=args[0])
                    case "repeat":
                        await self.command("set_options", repeating_context=args[0] == "context", repeating_track=args[0] == "track")
                    case _:
                        await getattr(self, name)(*args, **options)
            finally:
                confirm.reset(token)

        async def play_liked(self, username: str, track: str | None, position_ms: int) -> None:
            """Liked Songs, a context SpotAPI's play() has no name for."""
            uri = f"spotify:user:{username}:collection"
            await self.command("play", context={"uri": uri, "url": "context://" + uri, "metadata": {}},
                               play_origin={"feature_identifier": "spotapi", "referrer_identifier": "spotapi"},
                               options={"initially_paused": False, "seek_to": position_ms, **({"skip_to": {"track_uri": track}} if track else {})})

        async def transfer(self, device: Any, *, play: bool | None = None) -> None:
            await super().transfer(device, play=play)
            self._aimed = time.monotonic()

        def _settle(self) -> None:
            """Follow the active device again. SpotAPI keeps sending to a transfer's target for good, also after the
            music was moved elsewhere from another app."""
            active = self.state.active_device_id if self.state is not None else None
            if self.target_device_id and (active == self.target_device_id or time.monotonic() - self._aimed > AIM_KEPT):
                self.target_device_id = None

        def _update_cluster(self, cluster: Mapping[str, Any]) -> None:
            super()._update_cluster(cluster)
            self._settle()

    return Controller  # type: ignore[return-value]


class Watcher:
    """Keeps one account's Observer running until stop()."""

    kind = "session"

    def __init__(
        self,
        slot: int,
        cookie: str,
        hub: Hub,
        *,
        label: str = "",
        username: str = "",
        client: Any = None,
        sign_in: SignIn = sign_in,
        username_of: Callable[[Any], Awaitable[str]] = username_of,
        observer_cls: type[Any] = Observer,
        catalogue_cls: type[Any] = Catalogue,
    ) -> None:
        self.slot = slot
        self.label = label
        self.username = username
        self.status = "connecting"
        self.error = ""
        self.since = time.time()
        self._cookie = cookie
        self._hub = hub
        self._handover = client  # an already signed-in client (from the admin page's check), used once
        self._sign_in = sign_in
        self._username_of = username_of
        self._observer_cls = observer_cls
        self._catalogue_cls = catalogue_cls
        self._observer: Any = None
        self._client: Any = None
        self._stopping = False
        self._wake = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._names: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._logged: tuple[str, float] = ("", 0.0)

    @property
    def connected(self) -> bool:
        return self.status in ("live", "idle")

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name=f"now-watch-{self.slot}")

    async def stop(self) -> None:
        self._stopping = True
        self._wake.set()
        observer, task = self._observer, self._task
        if observer is not None:
            try:
                await asyncio.wait_for(observer.close(), 10)
            except Exception as error:  # closing is best effort; the task below is cancelled if it hangs
                log.info("slot %d: close failed (%s)", self.slot, describe(error))
        if task is not None and not task.done():
            try:
                await asyncio.wait_for(asyncio.shield(task), 10)
            except (TimeoutError, Exception):
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        if self._handover is not None:
            await close_quietly(self._handover)
            self._handover = None
        self._set("stopped")

    # ── the loop ────────────────────────────────────────────────────────────

    async def _run(self) -> None:
        failures = 0
        while not self._stopping:
            started = time.monotonic()
            try:
                self._set("connecting")
                client = self._handover or await self._sign_in(self._cookie)
                self._handover = None
                async with client:
                    self._client = client
                    if not self.username:
                        await self._find_username(client)
                    observer = self._observer_cls(client, name=OBSERVER_NAME)
                    for name, listener in (("ready", self._ready), ("state_update", self._state), ("idle", self._idle),
                                           ("disconnect", self._disconnected), ("reconnect", self._reconnected),
                                           ("devices_change", self._devices), ("error", self._error)):
                        observer.add_listener(listener, name)
                    self._observer = observer
                    if self._stopping:
                        break
                    await observer.start()
            except asyncio.CancelledError:
                raise
            except Exception as error:
                self._observer = None
                if self._stopping:
                    break
                if is_expired(error):
                    self._set("expired", describe(error))
                    log.info("slot %d: session refused (%s); waiting for a new sp_dc", self.slot, describe(error))
                    await self._pause(EXPIRED_RETRY)
                    continue
                if time.monotonic() - started > STABLE_AFTER:
                    failures = 0
                failures += 1
                pause = min(ERROR_RETRY_MIN * 2 ** (failures - 1), ERROR_RETRY_MAX)
                self._set("error", describe(error))
                log.info("slot %d: stopped (%s); trying again in %d s", self.slot, describe(error), pause)
                await self._pause(pause)
            finally:
                self._observer = self._client = None

    async def _pause(self, seconds: float) -> None:
        self._wake.clear()
        try:
            await asyncio.wait_for(self._wake.wait(), seconds)
        except TimeoutError:
            pass

    async def _find_username(self, client: Any) -> None:
        try:
            username = await self._username_of(client)
        except Exception as error:
            log.info("slot %d: no profile name (%s)", self.slot, describe(error))
            return
        if username:
            self.username = username
            self._hub.on_username(self.slot, username)

    def _set(self, status: str, error: str = "") -> None:
        if status != self.status or error != self.error:
            self.status, self.error, self.since = status, error, time.time()
            self._hub.on_status(self.slot)

    # ── observer events (each runs in its own task) ─────────────────────────

    async def _ready(self) -> None:
        observer = self._observer
        has_track = observer is not None and observer.state is not None and observer.state.track is not None
        self._set("live" if has_track else "idle")
        log.info("slot %d: connected (%s)", self.slot, self.status)

    async def _state(self, previous: Any, state: Any) -> None:
        observer = self._observer
        if observer is None or state is None:
            return
        track, details = state.track, None
        upcoming = [t.uri for t in state.next_tracks[:QUEUE_SHOWN] if not t.name]
        if track is not None and not (track.name and track.artist):
            if track.uri not in self._names:
                await self._ask_names(observer, [track.uri, *upcoming])
                if observer is not self._observer or (observer.state is not state and observer.state is not None):
                    return  # a newer state came while asking; its own event reports it
            details = _as_details(self._names.get(track.uri))
        made = records.build(state, observer.devices, observer.extras, slot=self.slot, label=self.label,
                             username=self.username, details=details)
        if made is not None and observer is self._observer:
            self._set("live")
            self._hub.on_record(self.slot, made)
        if await self._ask_names(observer, upcoming):
            self._hub.on_player(self.slot)

    async def _devices(self, _devices: Any) -> None:
        self._hub.on_player(self.slot)

    async def _idle(self) -> None:
        self._set("idle")
        self._hub.on_idle(self.slot)

    async def _disconnected(self) -> None:
        if not self._stopping:
            self._set("reconnecting")

    async def _reconnected(self) -> None:
        log.info("slot %d: reconnected", self.slot)

    async def _error(self, error: BaseException) -> None:
        # start() retries these itself; log each kind at most once a minute.
        kind = describe(error)
        last, at = self._logged
        if kind != last or time.monotonic() - at > 60:
            self._logged = (kind, time.monotonic())
            log.info("slot %d: connection problem (%s)", self.slot, kind)

    # ── the player API ──────────────────────────────────────────────────────

    def _ready_observer(self) -> Any:
        observer = self._observer
        if observer is None or not observer.is_ready:
            raise ControlError("account_not_connected", 503)
        return observer

    def session(self) -> Any:
        """The account's open SpotAPI client, for its library (library.py)."""
        if self._client is None or not self.connected:
            raise ControlError("account_not_connected", 503)
        return self._client

    async def player(self) -> dict[str, Any]:
        observer = self._ready_observer()
        state = observer.state
        active = state.active_device_id if state is not None else None
        devices = [
            {"id": d.id, "name": d.name, "type": (d.type or "").lower(), "active": d.id == active, "volume": d.volume_percent}
            for d in observer.devices
            if d.id != observer.controller_id and not d.id.startswith("hobs_") and d.can_play
        ]
        remaining = observer.sleep_timer_remaining
        return {
            "uri": state.track.uri if state is not None and state.track is not None else "",
            "context_uri": (state.context_uri or "") if state is not None else "",
            "shuffle": bool(state and state.shuffle),
            "repeat": state.repeat_mode if state is not None else "off",
            "devices": devices,
            "queue": [entry for t in (state.next_tracks if state is not None else ())[:QUEUE_SHOWN] if (entry := self._upcoming(t))["title"]],
            "sleep_seconds": None if remaining is None else round(remaining),
        }

    def _upcoming(self, track: Any) -> dict[str, Any]:
        """One song of the queue. `queued` ones were added by hand; the others come from the album or playlist."""
        known = self._names.get(track.uri) or {}
        return {"uid": track.uid or "", "uri": track.uri, "url": records.open_url(track.uri), "title": track.name or known.get("title", ""),
                "artist": track.artist or known.get("artist", ""), "cover": known.get("cover") or records.picture(track.image_url),
                "duration_ms": track.duration_ms or known.get("duration_ms") or 0, "queued": track.provider == "queue"}

    async def control(self, action: str, args: dict[str, Any], *, wait: bool = True) -> None:
        """Send one command. It is sent once: after a timeout Spotify may still carry it out.

        With `wait` it returns when the player shows the change, without when Spotify has taken the command. Changes
        to the queue always wait: each one starts from the queue the last one left."""
        observer = self._ready_observer()
        active = observer.state is not None and observer.state.active_device_id
        if not active and action not in ("transfer", "sleep") and not args.get("device"):
            raise ControlError("no_active_device")

        def send(name: str, *values: Any, **options: Any) -> Awaitable[None]:
            return getattr(observer, name)(*values, **options) if wait else observer.straight(name, *values, **options)

        try:
            match action:
                case "play":
                    await self._play(observer, args, send, active)
                case "pause" | "toggle" | "next" | "previous" | "restart":
                    await send(action)
                case "seek":
                    await send("seek", args["position_ms"])
                case "volume":
                    await send("volume", args["percent"])
                case "shuffle":
                    await send("shuffle", args["on"])
                case "repeat":
                    await send("repeat", args["mode"])
                case "transfer":
                    await send("transfer", args["device"])
                case "queue":
                    await send("add_to_queue", args["uri"])
                case "clear-queue":
                    await observer.clear_queue()
                case "unqueue" | "arrange-queue":
                    await observer.set_queue(_rearranged(observer.state.next_tracks, action, args["uids"]))
                case "sleep":
                    await observer.sleep_timer(args["seconds"] or None)
                    self._hub.on_player(self.slot)
        except ControlError:
            raise
        except ValueError:
            raise ControlError("not_allowed_right_now") from None
        except TimeoutError:
            raise ControlError("no_confirmation_from_spotify", 504) from None
        except Exception as error:
            log.info("slot %d: %s failed (%s)", self.slot, action, describe(error))
            raise ControlError("spotify_refused", 502) from None

    async def _play(self, observer: Any, args: dict[str, Any], send: Callable[..., Awaitable[None]], active: Any) -> None:
        device, uri = args.get("device"), args.get("uri")
        if device and device != active:
            await observer.transfer(device, play=uri is None)
            if uri is None:
                return
        if uri is None:
            await send("resume")
        elif uri == LIKED:
            if not self.username:
                raise ControlError("not_allowed_right_now")
            await send("play_liked", self.username, args.get("track"), args.get("position_ms", 0))
        else:
            await send("play", uri, position_ms=args.get("position_ms", 0), track=args.get("track"))

    async def _ask_names(self, observer: Any, uris: Iterable[str]) -> bool:
        """Fetch the title, artist and cover of songs and episodes not known yet, in one question per kind."""
        wanted = [u for u in dict.fromkeys(uris) if u not in self._names]
        found = False
        for kind, operation, field in (("track", Operations.DECORATE_CONTEXT_TRACKS, "tracks"),
                                       ("episode", Operations.DECORATE_CONTEXT_EPISODES_OR_CHAPTERS, "episodes")):
            asked = [u for u in wanted if u.startswith(f"spotify:{kind}:")][:NAMES_ASKED]
            if not asked:
                continue
            try:
                async with self._catalogue_cls(observer.session) as catalogue:
                    answer = snake(await catalogue.queries.query(operation, {"uris": asked}))
            except Exception as error:
                log.info("slot %d: no song names (%s)", self.slot, describe(error))
                continue
            for entry in answer.get(field) or []:
                if isinstance(entry, dict) and entry.get("uri") and entry.get("name"):
                    shown = simple(entry)
                    by = ", ".join(a["name"] for a in shown.get("artists") or []) or (shown.get("show") or {}).get("title", "")
                    self._names[entry["uri"]] = {"title": shown["title"], "artist": by, "cover": shown.get("cover") or "",
                                                 "album": (shown.get("album") or {}).get("title", ""), "duration_ms": shown.get("duration_ms") or 0}
                    found = True
            while len(self._names) > NAMES_KEPT:
                self._names.popitem(last=False)
        return found


def _as_details(known: dict[str, Any] | None) -> tuple[str, str, str, str] | None:
    return None if known is None else (known["title"], known["artist"], known["album"], known["cover"])


def _rearranged(upcoming: Iterable[Any], action: str, uids: list[str]) -> list[Any]:
    """The upcoming songs without one of them, or with some of them first in a given order."""
    tracks = list(upcoming)
    by_uid = {t.uid: t for t in tracks if t.uid}
    if any(uid not in by_uid for uid in uids):
        raise ControlError("not_in_the_queue", 409)
    rest = [t for t in tracks if t.uid not in uids]
    return rest if action == "unqueue" else [by_uid[uid] for uid in uids] + rest


async def close_quietly(client: Any) -> None:
    try:
        await client.close()
    except Exception as error:
        log.info("client close failed (%s)", describe(error))
