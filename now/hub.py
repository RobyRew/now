"""All accounts together: who watches them, what /api/now shows, and where player commands go."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from . import observer as watching
from . import record as records
from . import webapi
from .controls import ControlError
from .crypto import Sealer, SealError
from .store import Row, Store

log = logging.getLogger("now")

LABEL_MAX = 40
SYNC_EVERY = 2.0  # seconds between looks at the file, for what the `now` command changed
HEARTBEAT = 25.0  # seconds of silence after which a live listener hears something, so proxies keep it open
LISTENERS_MAX = 200
WATCHING_MAX = 30
_SP_DC = re.compile(r"[A-Za-z0-9_\-]{20,1000}")


class SessionRefused(Exception):
    """Spotify did not accept a login."""


class SessionCheckFailed(Exception):
    """Spotify could not be asked about a login (network, rate limit, outage). The type name is in args."""


class Full(Exception):
    """All nine places are taken, or too many live listeners."""


def cookie_from(text: str) -> str | None:
    """`sp_dc=<value>` from what was pasted: the bare value, `sp_dc=<value>`, or a whole Cookie header (everything
    other than sp_dc is dropped). None when there is no plausible sp_dc in it."""
    text = (text or "").strip()
    value: str | None = text
    if "=" in text:
        value = None
        for part in text.split(";"):
            name, _, candidate = part.strip().partition("=")
            if name.strip() == "sp_dc":
                value = candidate
    value = (value or "").strip().strip('"')
    return f"sp_dc={value}" if _SP_DC.fullmatch(value) else None


def clean_label(text: str, most: int = LABEL_MAX) -> str:
    """A name for the website or a playlist: printable, single-line, at most `most` characters."""
    return " ".join("".join(c for c in (text or "") if c.isprintable()).split())[:most]


class Hub:
    """Owns the watchers; the web layer only calls the public methods below."""

    def __init__(
        self,
        store: Store,
        sealer: Sealer,
        *,
        controls: bool = False,
        env_sessions: dict[int, str] | None = None,
        env_names: dict[int, str] | None = None,
        sign_in: Callable[[str], Awaitable[Any]] = watching.sign_in,
        username_of: Callable[[Any], Awaitable[str]] = watching.username_of,
        watcher_options: dict[str, Any] | None = None,
        transport: Any = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._store, self._sealer = store, sealer
        self.controls = controls
        self._env_sessions, self._env_names = env_sessions or {}, env_names or {}
        self._sign_in, self._username_of = sign_in, username_of
        self._watcher_options = watcher_options
        self._transport = transport
        self._clock = clock
        self._watchers: dict[int, watching.Watcher | webapi.AppWatcher] = {}
        self._rows: dict[int, Row] = {}
        self._records: dict[int, records.Record] = {}
        self._locked: set[int] = set()  # accounts whose login no configured key opens
        self._lock = asyncio.Lock()
        self._listeners: set[asyncio.Event] = set()
        self._watching: set[asyncio.Event] = set()  # player pages, counted apart from the public listeners
        self._sync_task: asyncio.Task[None] | None = None

    # ── lifecycle ───────────────────────────────────────────────────────────

    async def start(self) -> None:
        for slot, pasted in self._env_sessions.items():
            self._take_from_env(slot, pasted)
        for slot, name in self._env_names.items():
            row = self._store.row(slot)
            if row is not None and not row.label:  # a name given on the admin page stays
                self._store.set_label(slot, clean_label(name))
        version = self._store.data_version()
        await self._sync()
        log.info("watching %d account(s), %s", len(self._watchers), "with player controls" if self.controls else "read-only")
        self._sync_task = asyncio.create_task(self._keep_in_sync(version), name="now-sync")

    async def close(self) -> None:
        if self._sync_task is not None:
            self._sync_task.cancel()
            await asyncio.gather(self._sync_task, return_exceptions=True)
        watchers, self._watchers = list(self._watchers.values()), {}
        await asyncio.gather(*(w.stop() for w in watchers), return_exceptions=True)

    def _take_from_env(self, slot: int, pasted: str) -> None:
        """SPOTIFY_SP_DC_<n>, for hosts where typing a command is not possible. Kept sealed like the others."""
        cookie = cookie_from(pasted)
        if cookie is None:
            log.warning("SPOTIFY_SP_DC_%d does not look like an sp_dc value; ignored", slot)
            return
        row = self._store.row(slot)
        if row is not None:
            try:
                if row.kind == "session" and self._sealer.open(row.session, slot)[0] == cookie:
                    return
            except SealError:
                pass
        self._store.put(slot, self._sealer.seal(cookie, slot), "")
        log.info("slot %d: taken from the environment", slot)

    async def _keep_in_sync(self, version: int) -> None:
        while True:
            await asyncio.sleep(SYNC_EVERY)
            try:
                current = self._store.data_version()
                if current != version:
                    version = current
                    await self._sync()
            except Exception as error:
                log.warning("could not read the accounts (%s)", watching.describe(error))

    async def _sync(self) -> None:
        """Make the watchers match the file: start, replace, rename and stop."""
        async with self._lock:
            rows = {row.slot: row for row in self._store.rows()}
            for slot in [s for s in self._rows if s not in rows]:
                await self._drop(slot)
            for slot, row in rows.items():
                known = self._rows.get(slot)
                if known is not None and known.session == row.session:
                    self._relabel(row)
                    continue
                if known is not None:
                    await self._drop(slot)
                if row.record and (kept := records.Record.from_json(row.record)) is not None:
                    kept.fields["user"] = row.label or row.username
                    self._records[slot] = kept
                try:
                    secret, stale = self._sealer.open(row.session, slot)
                except SealError:
                    self._rows[slot] = row
                    self._locked.add(slot)
                    log.info("slot %d: the stored login does not open with the current key", slot)
                    continue
                if stale:
                    self._store.reseal(slot, self._sealer.seal(secret, slot))
                    row = self._store.row(slot) or row
                self._watch(row, secret)
        self._changed()

    def _watch(self, row: Row, secret: str, client: Any = None) -> None:
        self._rows[row.slot] = row
        self._locked.discard(row.slot)
        watcher: watching.Watcher | webapi.AppWatcher
        if row.kind == "app":
            watcher = webapi.AppWatcher(row.slot, secret, self, label=row.label, username=row.username, transport=self._transport)
        else:
            options = self._watcher_options
            if options is None:
                options = {"observer_cls": watching.controller_class() if self.controls else watching.Observer}
            watcher = watching.Watcher(row.slot, secret, self, label=row.label, username=row.username, client=client,
                                       sign_in=self._sign_in, username_of=self._username_of, **options)
        self._watchers[row.slot] = watcher
        watcher.start()

    async def _drop(self, slot: int) -> None:
        self._rows.pop(slot, None)
        self._records.pop(slot, None)
        self._locked.discard(slot)
        watcher = self._watchers.pop(slot, None)
        if watcher is not None:
            await watcher.stop()

    def _relabel(self, row: Row) -> None:
        self._rows[row.slot] = row
        watcher, record = self._watchers.get(row.slot), self._records.get(row.slot)
        if watcher is not None:
            watcher.label = row.label
        if record is not None:
            record.fields["user"] = row.label or row.username

    # ── what /api/now shows ─────────────────────────────────────────────────

    def _pick(self, now: float) -> tuple[int, dict[str, Any]] | None:
        """The first account playing, else the one with the latest play."""
        views = [(slot, record, records.shown(record, now)) for slot, record in sorted(self._records.items())]
        for slot, _, view in views:
            if view["playing"]:
                return slot, view
        if not views:
            return None
        slot, _, view = max(views, key=lambda item: (records.last_seen(item[1], now), -item[0]))
        return slot, view

    def now(self) -> dict[str, Any]:
        """The first account playing (in order), else the latest play; `live` = accounts connected now."""
        now = self._clock()
        pick = self._pick(now)
        return {
            "now": pick[1] if pick else None,
            "live": sum(1 for w in self._watchers.values() if w.connected),
            "at": _iso(now),
        }

    def track_uri(self) -> str:
        pick = self._pick(self._clock())
        return self._records[pick[0]].track_uri if pick else ""

    @property
    def count(self) -> int:
        return len(self._rows)

    async def updates(self) -> AsyncIterator[dict[str, Any] | None]:
        """now() at once and then on every change; None after HEARTBEAT seconds without one."""
        if len(self._listeners) >= LISTENERS_MAX:
            raise Full("listeners")
        changed = asyncio.Event()
        self._listeners.add(changed)
        try:
            last: Any = object()
            while True:
                answer = self.now()
                # The position moves by itself; only what a viewer could not work out counts as a change.
                key = ({**answer["now"], "progress_ms": 0} if answer["now"] else None, answer["live"], self._position_key())
                yield answer if key != last else None
                last = key
                changed.clear()
                try:
                    await asyncio.wait_for(changed.wait(), HEARTBEAT)
                except TimeoutError:
                    pass
        finally:
            self._listeners.discard(changed)

    def _position_key(self, slot: int | None = None) -> float:
        """Where the shown track (or one account's) started, in wall-clock terms: a seek moves it, playing on does not.
        For a paused one, its position."""
        now = self._clock()
        if slot is None:
            pick = self._pick(now)
            if pick is None or not pick[1]["playing"]:
                return 0
            slot = pick[0]
        record = self._records.get(slot)
        if record is None:
            return 0
        if not records.shown(record, now)["playing"]:
            return -record.position_ms
        return round((record.seen - record.position_ms / 1000 / record.speed) / 3)

    def _changed(self) -> None:
        for listener in (*self._listeners, *self._watching):
            listener.set()

    # ── accounts ────────────────────────────────────────────────────────────

    def accounts(self) -> list[dict[str, Any]]:
        """Every connected account, for the admin page and the player API. Never includes a login."""
        now = self._clock()
        out = []
        for slot, row in sorted(self._rows.items()):
            watcher, record = self._watchers.get(slot), self._records.get(slot)
            view = records.shown(record, now) if record else None
            out.append({
                "account": slot,
                "name": row.label or row.username,
                "label": row.label,
                "username": row.username,
                "kind": row.kind,
                "status": "locked" if slot in self._locked else watcher.status if watcher else "stopped",
                "error": watcher.error if watcher else "",
                "since": _iso(watcher.since) if watcher else "",
                "last": None if view is None else {k: view.get(k) for k in ("title", "artist", "playing", "paused", "when", "device")},
            })
        return out

    async def add(self, pasted: str, slot: int | None = None, label: str | None = None) -> dict[str, Any]:
        """Check a pasted sp_dc with Spotify, then keep it sealed and watch it.

        Raises ValueError (nothing usable pasted), SessionRefused (Spotify said no), SessionCheckFailed or Full."""
        cookie = cookie_from(pasted)
        if cookie is None:
            raise ValueError("sp_dc")
        client, username = await check_session(cookie, self._sign_in, self._username_of)
        return await self._keep(cookie, "session", username, slot, label, client)

    async def add_app(self, login: webapi.Login, username: str, slot: int | None = None) -> dict[str, Any]:
        """Keep an account that signed in through your own Spotify app."""
        return await self._keep(login.dump(), "app", username, slot, None, None)

    async def _keep(self, secret: str, kind: str, username: str, slot: int | None, label: str | None, client: Any) -> dict[str, Any]:
        async with self._lock:
            if slot is None:  # signing the same account in again replaces its login
                same = next((r.slot for r in self._rows.values() if username and r.username == username), None)
                slot = same or self._store.free_slot()
            if slot is None:
                if client is not None:
                    await watching.close_quietly(client)
                raise Full("accounts")
            keep_record = self._records.get(slot) if (r := self._rows.get(slot)) and r.username == username else None
            await self._drop(slot)
            self._store.put(slot, self._sealer.seal(secret, slot), username, clean_label(label) if label is not None else None, kind)
            row = self._store.row(slot)
            assert row is not None
            if keep_record is not None:
                self._records[slot] = keep_record
            self._watch(row, secret, client)
        log.info("slot %d: added (%s)", slot, kind)
        self._changed()
        return next(a for a in self.accounts() if a["account"] == slot)

    async def remove(self, slot: int) -> bool:
        async with self._lock:
            await self._drop(slot)
            removed = self._store.delete(slot)
        if removed:
            log.info("slot %d: removed", slot)
        self._changed()
        return removed

    def rename(self, slot: int, label: str) -> bool:
        if not self._store.set_label(slot, clean_label(label)):
            return False
        row = self._store.row(slot)
        if row is not None:
            self._relabel(row)
        self._changed()
        return True

    # ── the player API ──────────────────────────────────────────────────────

    def _target(self, account: int | None) -> watching.Watcher | webapi.AppWatcher:
        """The account a command is for: the one named, else the one /api/now shows, else the first connected."""
        if account is not None:
            if account not in self._watchers:
                raise ControlError("no_such_account", 404)
            return self._watchers[account]
        pick = self._pick(self._clock())
        if pick is not None and pick[0] in self._watchers:
            return self._watchers[pick[0]]
        found = next((w for _, w in sorted(self._watchers.items()) if w.connected), None)
        if found is None:
            raise ControlError("no_account", 404)
        return found

    def session(self, account: int | None = None) -> Any:
        """An account's open SpotAPI client, for its library."""
        return self._target(account).session()

    async def player(self, account: int | None = None) -> dict[str, Any]:
        """The full player of one account: what plays, the devices, shuffle and repeat."""
        watcher = self._target(account)
        state = await watcher.player()
        record = self._records.get(watcher.slot)
        view = records.shown(record, self._clock()) if record else None
        return {"account": watcher.slot, "name": watcher.label or watcher.username, "now": view, **state}

    async def player_updates(self, account: int | None = None) -> AsyncIterator[tuple[str, Any] | None]:
        """What the player page shows, at once and then on every change: ("player", player()) or its ControlError as
        ("problem", code), and ("accounts", accounts()). None after HEARTBEAT seconds without a change."""
        if len(self._watching) >= WATCHING_MAX:
            raise Full("listeners")
        changed = asyncio.Event()
        self._watching.add(changed)
        try:
            shown: list[Any] = [None, None]
            while True:
                changed.clear()
                state: Any
                key: Any
                name = "player"
                try:
                    state = await self.player(account)
                    # As in updates(): the position moves by itself, a seek is a change.
                    key = {**state, "now": state["now"] and {**state["now"], "progress_ms": 0}, "sleep_seconds": state["sleep_seconds"] is not None,
                           "from": self._position_key(state["account"])}
                except ControlError as error:
                    name, state = "problem", error.code
                    key = state
                accounts = self.accounts()
                before, shown = shown, [key, accounts]
                if before[0] != key:
                    yield name, state
                if before[1] != accounts:
                    yield "accounts", accounts
                if before == shown:
                    yield None
                try:
                    await asyncio.wait_for(changed.wait(), HEARTBEAT)
                except TimeoutError:
                    pass
        finally:
            self._watching.discard(changed)

    async def control(self, action: str, args: dict[str, Any], account: int | None = None, *, wait: bool = True) -> int:
        """Send one command; the account it went to."""
        watcher = self._target(account)
        await watcher.control(action, args, wait=wait)
        log.info("slot %d: %s", watcher.slot, action)
        return watcher.slot

    # ── reports from the watchers ───────────────────────────────────────────

    def on_record(self, slot: int, record: records.Record) -> None:
        if slot not in self._watchers:
            return
        previous = self._records.get(slot)
        self._records[slot] = record
        if previous is None or previous.fields != record.fields:
            self._store.save_record(slot, record.to_json(), record.at)
        self._changed()

    def on_idle(self, slot: int) -> None:
        """Nothing is loaded on any of the account's devices: its last record stops playing or being paused."""
        record = self._records.get(slot)
        if record is None or not (record.fields.get("playing") or record.fields.get("paused")):
            return
        now = self._clock()
        ended = min(record.ends_at or now, now) if record.fields.get("playing") else record.at
        record.fields.update(playing=False, paused=False, when=records.iso_minute(ended))
        record.at, record.ends_at = ended, None
        self._store.save_record(slot, record.to_json(), record.at)
        self._changed()

    def on_username(self, slot: int, username: str) -> None:
        if slot in self._watchers and username != self._rows[slot].username:
            self._store.set_username(slot, username)
            row = self._store.row(slot)
            if row is not None:
                self._relabel(row)

    def on_secret(self, slot: int, secret: str) -> None:
        """Spotify replaced an app login's refresh token: the old one no longer works."""
        if slot in self._watchers:
            self._store.reseal(slot, self._sealer.seal(secret, slot))
            row = self._store.row(slot)
            if row is not None:
                self._rows[slot] = row

    def on_status(self, slot: int) -> None:
        self._changed()

    def on_player(self, slot: int) -> None:
        """Something only the player page shows: a device, a volume, the names in the queue, the sleep timer."""
        for listener in self._watching:
            listener.set()


async def check_session(cookie: str, sign_in: Callable[[str], Awaitable[Any]] = watching.sign_in,
                        username_of: Callable[[Any], Awaitable[str]] = watching.username_of) -> tuple[Any, str]:
    """Sign in with an sp_dc once: the open client and whose account it is."""
    client: Any = None
    try:
        client = await sign_in(cookie)
        return client, await username_of(client)
    except Exception as error:
        if client is not None:
            await watching.close_quietly(client)
        if watching.is_expired(error):
            raise SessionRefused(watching.describe(error)) from None
        raise SessionCheckFailed(watching.describe(error)) from None


def _iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
