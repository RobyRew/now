"""The Observer overrides (on SpotAPI's real PlayerStatus), the Watcher loop and the Hub, with a fake Spotify."""

from __future__ import annotations

import asyncio
import io
import logging
import os
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from now import logs
from now import observer as watching
from now import record as records
from now.crypto import Sealer
from now.controls import ControlError
from now.hub import Hub, SessionCheckFailed, SessionRefused, cookie_from
from now.store import Row, Store
from tests.fakes import (EXPIRED, FLAKY, GOOD, LEAKY, FakeClient, FakeNames, FakeObserver, cluster, fake_sign_in, fake_username,
                         idle_cluster, until)


class ObserverOverridesTest(unittest.IsolatedAsyncioTestCase):
    """The two changes in observer.Observer, exercised on SpotAPI 2.1.3's own PlayerStatus code."""

    def make(self) -> watching.Observer:
        return watching.Observer(FakeClient("sp_dc=" + GOOD))

    async def test_a_state_is_parsed_and_extras_kept(self) -> None:
        observer = self.make()
        seen: list[Any] = []

        async def on_state(previous: Any, state: Any) -> None:
            seen.append(state)

        observer.add_listener(on_state, "state_update")
        observer._update_cluster(cluster())
        await until(lambda: seen)
        self.assertEqual(seen[0].track.name, "Midnight City")
        self.assertEqual(observer.extras["context_description"], "Deep Focus")
        self.assertEqual(observer.devices[0].name, "Cosmin's iPhone")

    async def test_reading_only_never_loads_the_commands(self) -> None:
        self.assertFalse(hasattr(self.make(), "pause"))
        self.assertTrue(hasattr(watching.controller_class(), "pause"))

    async def test_an_idle_account_still_lists_its_devices(self) -> None:
        observer = self.make()
        observer._update_cluster({"timestamp": "1", "devices": cluster()["devices"]})
        self.assertEqual([d.name for d in observer.devices], ["Cosmin's iPhone"])

    async def test_a_cluster_without_a_player_is_idle(self) -> None:
        observer = self.make()
        idle: list[bool] = []

        async def on_idle() -> None:
            idle.append(True)

        observer.add_listener(on_idle, "idle")
        stamp = int(time.time() * 1000)
        observer._update_cluster(cluster(stamp_ms=stamp))
        observer._update_cluster(idle_cluster(stamp - 5000))  # older than the state held: ignored
        self.assertIsNotNone(observer.state)
        observer._update_cluster(idle_cluster(stamp + 5000))
        await until(lambda: idle)
        self.assertIsNone(observer.state)
        self.assertTrue(observer._snapshot.is_set())

    async def test_a_quick_command_does_not_trust_the_held_state(self) -> None:
        """On SpotAPI's own Player, with only its request to Spotify replaced."""
        import spotapi

        sent: list[tuple[str, bool, dict[str, Any]]] = []

        async def command(_: Any, endpoint: str, *, wait: bool, timeout: float, **arguments: Any) -> None:
            sent.append((endpoint, wait, arguments))

        player: Any = watching.controller_class()(FakeClient("sp_dc=" + GOOD))
        player._update_cluster(cluster(playing=True, paused=True))
        with mock.patch.object(spotapi.Player, "command", command), mock.patch.object(spotapi.Player, "_route", lambda *_: "https://spotify.test"):
            await player.pause()  # the state says paused, so SpotAPI sends nothing
            self.assertEqual(sent, [])
            await player.straight("pause")
            await player.straight("repeat", "track")
            await player.straight("next")
            await player.next()
            await player.play_liked("cosmin", "spotify:track:x", 0)
        self.assertEqual([s[:2] for s in sent], [("pause", False), ("set_options", False), ("skip_next", False), ("skip_next", True), ("play", True)])
        self.assertEqual((sent[1][2], sent[-1][2]["context"]["uri"], sent[-1][2]["options"]["skip_to"]),
                         ({"repeating_context": False, "repeating_track": True}, "spotify:user:cosmin:collection", {"track_uri": "spotify:track:x"}))

    async def test_commands_follow_the_music_after_a_transfer(self) -> None:
        player: Any = watching.controller_class()(FakeClient("sp_dc=" + GOOD))
        stamp = int(time.time() * 1000)
        player._update_cluster(cluster(stamp_ms=stamp))
        player.target_device_id, player._aimed = "kitchen", time.monotonic()
        player._update_cluster(cluster(stamp_ms=stamp + 1, title="b"))
        self.assertEqual(player.target_device_id, "kitchen")  # Spotify still names the old device
        player._update_cluster(cluster(stamp_ms=stamp + 2, device="kitchen"))
        self.assertIsNone(player.target_device_id)
        player.target_device_id, player._aimed = "kitchen", time.monotonic() - 60  # moved on from another app long since
        player._update_cluster(cluster(stamp_ms=stamp + 3))
        self.assertIsNone(player.target_device_id)

    async def test_no_first_state_keeps_the_connection(self) -> None:
        observer = self.make()
        started = time.monotonic()
        await observer._wait_for_initial_snapshot(0.05)  # SpotAPI raises TimeoutError here
        self.assertLess(time.monotonic() - started, 1)
        observer._disconnected.set()
        with self.assertRaises(ConnectionError):
            await observer._wait_for_initial_snapshot(0.05)


class FakeHub:
    def __init__(self) -> None:
        self.records: list[tuple[int, records.Record]] = []
        self.idle: list[int] = []
        self.usernames: list[tuple[int, str]] = []

    def on_record(self, slot: int, record: records.Record) -> None:
        self.records.append((slot, record))

    def on_idle(self, slot: int) -> None:
        self.idle.append(slot)

    def on_username(self, slot: int, username: str) -> None:
        self.usernames.append((slot, username))

    def on_status(self, slot: int) -> None:
        pass

    def on_secret(self, slot: int, secret: str) -> None:
        pass

    def on_player(self, slot: int) -> None:
        self.player_changes = getattr(self, "player_changes", 0) + 1


def nameless(current: str, *upcoming: str) -> dict[str, Any]:
    """A cluster as Spotify sends it for most devices: URIs, and no names."""
    raw = cluster(track=current)
    raw["player_state"]["track"]["metadata"] = {}
    raw["player_state"]["next_tracks"] = [{"uri": uri, "uid": f"uid{i}", "provider": "queue" if i == 0 else "context", "metadata": {}}
                                          for i, uri in enumerate(upcoming)]
    return raw


def capture_logs() -> io.StringIO:
    """The service's real logging setup, writing into a buffer."""
    logs.setup()
    buffer = io.StringIO()
    handler = logging.getLogger().handlers[0]
    assert isinstance(handler, logging.StreamHandler)
    handler.setStream(buffer)
    return buffer


class WatcherTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        FakeObserver.instances.clear()
        FakeClient.instances.clear()
        self.saved = watching.ERROR_RETRY_MIN, watching.EXPIRED_RETRY
        watching.ERROR_RETRY_MIN, watching.EXPIRED_RETRY = 0.01, 0.05

    def tearDown(self) -> None:
        watching.ERROR_RETRY_MIN, watching.EXPIRED_RETRY = self.saved

    def watcher(self, cookie: str, hub: FakeHub) -> watching.Watcher:
        return watching.Watcher(2, "sp_dc=" + cookie, hub, sign_in=fake_sign_in, username_of=fake_username,
                                observer_cls=FakeObserver)

    async def test_states_become_records(self) -> None:
        hub = FakeHub()
        watcher = self.watcher(GOOD, hub)
        watcher.start()
        await until(lambda: FakeObserver.instances and watcher.status == "idle")
        self.assertEqual(hub.usernames, [(2, "cosmin")])
        from spotapi.models.playback import PlayerState

        observer = FakeObserver.instances[0]
        observer.state = PlayerState.from_cluster(cluster())
        await observer.emit("state_update", None, observer.state)
        self.assertEqual(watcher.status, "live")
        self.assertEqual(hub.records[-1][1].fields["title"], "Midnight City")
        await observer.emit("idle")
        self.assertEqual((watcher.status, hub.idle), ("idle", [2]))
        await watcher.stop()
        self.assertEqual(watcher.status, "stopped")
        self.assertTrue(FakeClient.instances[0].closed)

    async def test_songs_without_names_are_asked_for_once_and_together(self) -> None:
        from spotapi.models.playback import PlayerState

        hub, FakeNames.asked = FakeHub(), []
        watcher = watching.Watcher(2, "sp_dc=" + GOOD, hub, sign_in=fake_sign_in, username_of=fake_username, observer_cls=FakeObserver, catalogue_cls=FakeNames)
        watcher.start()
        await until(lambda: FakeObserver.instances and watcher.status == "idle")
        observer = FakeObserver.instances[0]
        one, two, three = (f"spotify:track:{n}" for n in (1, 2, 3))
        observer.state = PlayerState.from_cluster(nameless(one, two, three))
        await observer.emit("state_update", None, observer.state)
        self.assertEqual((hub.records[-1][1].fields["title"], FakeNames.asked), ("Song 1", [[one, two, three]]))
        queue = (await watcher.player())["queue"]
        self.assertEqual([(q["uid"], q["title"], q["artist"], q["cover"], q["queued"]) for q in queue],
                         [("uid0", "Song 2", "Band", "https://i.scdn.co/image/c", True), ("uid1", "Song 3", "Band", "https://i.scdn.co/image/c", False)])
        # The next song is known already: its record is there without another question.
        observer.state = PlayerState.from_cluster(nameless(two, three))
        await observer.emit("state_update", None, observer.state)
        self.assertEqual((hub.records[-1][1].fields["title"], len(FakeNames.asked)), ("Song 2", 1))
        await observer.emit("devices_change", ())
        self.assertEqual(hub.player_changes, 1)
        await watcher.stop()

    async def test_the_queue_is_rearranged_by_place(self) -> None:
        from spotapi.models.playback import PlayerState

        watcher = self.watcher(GOOD, FakeHub())
        watcher.start()
        await until(lambda: FakeObserver.instances and watcher.status == "idle")
        observer = FakeObserver.instances[0]
        observer.state = PlayerState.from_cluster(nameless("spotify:track:1", "spotify:track:2", "spotify:track:2", "spotify:track:3"))
        for action, uids, left in (("unqueue", ["uid1"], ["uid0", "uid2"]), ("arrange-queue", ["uid2", "uid0"], ["uid2", "uid0", "uid1"])):
            await watcher.control(action, {"uids": uids}, wait=False)
            name, tracks = observer.sent[-1]
            self.assertEqual((name, [t.uid for t in tracks]), ("set_queue", left))
        self.assertEqual(observer.unconfirmed, [])  # each change starts from the queue the last one left
        with self.assertRaises(ControlError) as caught:
            await watcher.control("unqueue", {"uids": ["gone"]})
        self.assertEqual(caught.exception.code, "not_in_the_queue")
        await watcher.stop()

    async def test_expired_session_waits_and_retries(self) -> None:
        hub = FakeHub()
        watcher = self.watcher(EXPIRED, hub)
        watcher.start()
        await until(lambda: watcher.status == "expired")
        self.assertEqual(watcher.error, "LoginExpired 401")
        await watcher.stop()

    async def test_other_failures_back_off_and_recover(self) -> None:
        hub = FakeHub()
        watcher = self.watcher(FLAKY, hub)
        watcher.start()
        await until(lambda: watcher.status == "error")
        self.assertEqual(watcher.error, "HTTPError 503")
        watcher._cookie = "sp_dc=" + GOOD  # Spotify answers again
        await until(lambda: watcher.status == "idle")
        await watcher.stop()

    async def test_a_dealer_401_inside_start_counts_as_expired(self) -> None:
        from spotapi import LoginExpired

        hub = FakeHub()
        watcher = self.watcher(GOOD, hub)

        class Refused(FakeObserver):
            def __init__(self, client: Any, *, name: str) -> None:
                super().__init__(client, name=name)
                self.fail_with = ExceptionGroup("Connection and cleanup failed", [LoginExpired("no", status_code=401)])

        watcher._observer_cls = Refused
        watcher.start()
        await until(lambda: watcher.status == "expired")
        await watcher.stop()

    async def test_logs_never_carry_the_cookie(self) -> None:
        buffer = capture_logs()
        hub = FakeHub()
        watcher = self.watcher(LEAKY, hub)
        watcher.start()
        await until(lambda: watcher.status == "error")
        await watcher.stop()
        logging.getLogger("spotapi.session").error("Token refresh stopped %s", "sp_dc=" + LEAKY, exc_info=RuntimeError(LEAKY))
        try:
            raise RuntimeError("sp_dc=" + LEAKY)
        except RuntimeError:
            logging.getLogger("uvicorn.error").exception("Exception in ASGI application")
        text = buffer.getvalue()
        self.assertIn("slot 2: stopped (RuntimeError)", text)
        self.assertNotIn(LEAKY, text)


class HubTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        FakeObserver.instances.clear()
        FakeClient.instances.clear()
        self.dir = tempfile.TemporaryDirectory()
        self.db = Path(self.dir.name) / "now.db"
        self.store = Store(self.db)
        self.key = os.urandom(32)
        self.clock = 2_000_000_000.0

    async def asyncTearDown(self) -> None:
        self.store.close()
        self.dir.cleanup()

    def hub(self, key: bytes | None = None, previous: bytes | None = None) -> Hub:
        return Hub(self.store, Sealer(key or self.key, previous), sign_in=fake_sign_in, username_of=fake_username,
                   watcher_options={"observer_cls": FakeObserver}, clock=lambda: self.clock)

    def put(self, hub: Hub, slot: int, *, playing: bool, at: float, title: str, ends: float | None = None) -> None:
        hub._watchers[slot] = watching.Watcher(slot, "x", hub)  # never started; makes the slot count as watched
        hub._rows[slot] = Row(slot, b"", "session", "", "", "", None, None)
        fields = {k: "" for k in records.FIELDS} | {"playing": playing, "paused": False, "title": title, "account": slot}
        hub._records[slot] = records.Record(fields=fields, at=at, ends_at=ends)

    async def test_first_playing_wins_else_latest_else_lower_slot(self) -> None:
        hub = self.hub()
        self.put(hub, 1, playing=False, at=self.clock - 60, title="older")
        self.put(hub, 3, playing=True, at=self.clock - 30, title="live", ends=self.clock + 100)
        self.put(hub, 2, playing=True, at=self.clock - 30, title="also live", ends=self.clock + 100)
        self.assertEqual(hub.now()["now"]["title"], "also live")
        hub._records.pop(2)
        hub._records.pop(3)
        self.put(hub, 4, playing=False, at=self.clock - 10, title="newest")
        self.assertEqual(hub.now()["now"]["title"], "newest")
        self.put(hub, 5, playing=False, at=self.clock - 10, title="same time")
        self.assertEqual(hub.now()["now"]["title"], "newest")
        self.put(hub, 6, playing=True, at=self.clock - 900, title="stale", ends=self.clock - 600)
        body = hub.now()
        self.assertEqual(body["now"]["title"], "newest")  # its play ended 10 minutes ago
        self.assertEqual(body["at"], "2033-05-18T03:33:20Z")
        self.assertEqual(body["live"], 0)

    async def test_add_checks_seals_and_watches(self) -> None:
        hub = self.hub()
        with self.assertRaises(ValueError):
            await hub.add("not a cookie")
        with self.assertRaises(SessionRefused):
            await hub.add(EXPIRED)
        with self.assertRaises(SessionCheckFailed):
            await hub.add(f"sp_t=abc; sp_dc={FLAKY}")
        added = await hub.add(f"sp_t=abc; sp_dc={GOOD}; sp_key=zzz")
        self.assertEqual((added["account"], added["username"], added["kind"]), (1, "cosmin", "session"))
        self.assertNotIn(GOOD, repr(hub.accounts()))
        self.assertNotIn(GOOD.encode(), self.db.read_bytes())
        await until(lambda: FakeObserver.instances and hub._watchers[1].status == "idle")
        self.assertEqual(len(FakeClient.instances), 1)  # the checked client is reused, not a second sign-in
        self.assertEqual(FakeClient.instances[0].cookie, f"sp_dc={GOOD}")
        self.assertTrue(hub.rename(1, "  Cosmin\n "))
        again = await hub.add(GOOD)  # the same Spotify account keeps its place and its name
        self.assertEqual((again["account"], again["label"]), (1, "Cosmin"))
        self.assertTrue(await hub.remove(1))
        self.assertEqual(hub.accounts(), [])
        await hub.close()

    async def test_start_reseals_old_key_and_flags_unopenable_rows(self) -> None:
        old = os.urandom(32)
        self.store.put(1, Sealer(old).seal("sp_dc=" + GOOD, 1), "cosmin", label="Cosmin")
        self.store.put(2, Sealer(os.urandom(32)).seal("sp_dc=" + GOOD, 2), "lost")
        hub = self.hub(previous=old)
        await hub.start()
        self.assertEqual(Sealer(self.key).open(self.store.row(1).session, 1), ("sp_dc=" + GOOD, False))  # type: ignore[union-attr]
        self.assertEqual({a["account"]: a["status"] for a in hub.accounts()}[2], "locked")
        await until(lambda: hub._watchers[1].status == "idle")
        await hub.close()

    async def test_what_the_command_line_writes_is_noticed(self) -> None:
        hub = self.hub()
        with mock.patch("now.hub.SYNC_EVERY", 0.02):
            await hub.start()
            other = Store(self.db)  # the `now` command: its own connection to the same file
            other.put(3, Sealer(self.key).seal("sp_dc=" + GOOD, 3), "cosmin", "Kitchen")
            await until(lambda: 3 in hub._watchers and hub._watchers[3].connected)
            other.set_label(3, "Living room")
            await until(lambda: hub.accounts()[0]["name"] == "Living room")
            self.assertEqual(len(FakeObserver.instances), 1)  # a new name does not reconnect
            other.delete(3)
            await until(lambda: not hub.accounts())
            # The account leaves the list first; its connection is closed right after.
            await until(lambda: FakeClient.instances[0].closed)
            other.close()
            await hub.close()

    async def test_accounts_from_the_environment(self) -> None:
        hub = Hub(self.store, Sealer(self.key), env_sessions={1: GOOD, 2: "nonsense"}, env_names={1: "Mine"}, sign_in=fake_sign_in,
                  username_of=fake_username, watcher_options={"observer_cls": FakeObserver})
        await hub.start()
        self.assertEqual([(a["account"], a["name"]) for a in hub.accounts()], [(1, "Mine")])
        await until(lambda: hub.accounts()[0]["username"] == "cosmin")
        await hub.close()
        sealed = self.store.row(1).session  # type: ignore[union-attr]
        again = Hub(self.store, Sealer(self.key), env_sessions={1: GOOD}, watcher_options={"observer_cls": FakeObserver}, sign_in=fake_sign_in, username_of=fake_username)
        await again.start()
        self.assertEqual(self.store.row(1).session, sealed)  # type: ignore[union-attr]
        await again.close()

    async def test_updates_tell_listeners_about_changes_only(self) -> None:
        hub = self.hub()
        self.put(hub, 1, playing=False, at=self.clock - 60, title="first")
        updates = hub.updates()
        self.assertEqual((await anext(updates))["now"]["title"], "first")  # type: ignore[index]
        waiting = asyncio.ensure_future(anext(updates))
        await asyncio.sleep(0.01)
        self.assertFalse(waiting.done())
        self.put(hub, 1, playing=True, at=self.clock, title="second", ends=self.clock + 100)
        hub._changed()
        self.assertEqual((await waiting)["now"]["title"], "second")
        with mock.patch("now.hub.HEARTBEAT", 0.01):
            self.assertIsNone(await anext(updates))
        await updates.aclose()  # type: ignore[attr-defined]
        self.assertEqual(hub._listeners, set())

    async def test_player_updates_tell_what_the_page_shows(self) -> None:
        from spotapi.models.playback import PlayerState

        hub = self.hub()
        updates = hub.player_updates()
        self.assertEqual([await anext(updates), await anext(updates)], [("problem", "no_account"), ("accounts", [])])
        await hub.add(GOOD)
        await until(lambda: hub._watchers[1].connected)
        observer, raw = FakeObserver.instances[0], cluster()
        observer.state, observer.devices = PlayerState.from_cluster(raw), watching.devices_of(raw)
        await observer.emit("state_update", None, observer.state)
        seen: dict[str, Any] = {}
        while not (seen.get("player") and seen.get("accounts") and seen["accounts"][0]["last"]):
            if (update := await asyncio.wait_for(anext(updates), 2)) is not None:
                seen[update[0]] = update[1]
        self.assertEqual((seen["player"]["now"]["title"], seen["player"]["devices"][0]["volume"], seen["accounts"][0]["name"]), ("Midnight City", 100, "cosmin"))
        # A volume changed on the phone: nothing /api/events would tell, but the player page shows it.
        raw["devices"]["dev1"]["volume"] = 0
        observer.devices = watching.devices_of(raw)
        await observer.emit("devices_change", observer.devices)
        name, answer = await asyncio.wait_for(anext(updates), 2)  # type: ignore[misc]
        self.assertEqual((name, answer["devices"][0]["volume"]), ("player", 0))
        with mock.patch("now.hub.HEARTBEAT", 0.01):
            self.assertIsNone(await anext(updates))
        await updates.aclose()  # type: ignore[attr-defined]
        self.assertEqual(hub._watching, set())
        await hub.close()

    async def test_commands_go_to_the_shown_account(self) -> None:
        from spotapi.models.playback import PlayerState

        hub = self.hub()
        await hub.add(GOOD)
        await until(lambda: hub._watchers[1].connected)
        observer = FakeObserver.instances[0]
        with self.assertRaises(ControlError) as caught:
            await hub.control("pause", {})
        self.assertEqual(caught.exception.code, "no_active_device")
        raw = cluster()
        observer.state = PlayerState.from_cluster(raw)
        observer.devices = watching.devices_of(raw)
        await observer.emit("state_update", None, observer.state)
        self.assertEqual(await hub.control("volume", {"percent": 30}), 1)
        await hub.control("play", {})
        await hub.control("play", {"uri": "spotify:track:x"})
        self.assertEqual(observer.sent, [("volume", 30), ("resume",), ("play", "spotify:track:x")])
        player = await hub.player()
        self.assertEqual((player["account"], player["devices"][0]["name"], player["devices"][0]["active"]), (1, "Cosmin's iPhone", True))
        for error, code in ((ValueError(), "not_allowed_right_now"), (TimeoutError(), "no_confirmation_from_spotify"), (RuntimeError(LEAKY), "spotify_refused")):
            observer.refuse = error
            with self.assertRaises(ControlError) as caught:
                await hub.control("next", {})
            self.assertEqual(caught.exception.code, code)
        await hub.close()

    async def test_idle_ends_a_play(self) -> None:
        hub = self.hub()
        self.put(hub, 1, playing=True, at=self.clock - 30, title="t", ends=self.clock + 100)
        self.store.put(1, b"x", "u")
        hub.on_idle(1)
        view = hub.now()["now"]
        self.assertEqual((view["playing"], view["when"]), (False, records.iso_minute(self.clock)))

    def test_cookie_from(self) -> None:
        self.assertEqual(cookie_from(GOOD), f"sp_dc={GOOD}")
        self.assertEqual(cookie_from(f" sp_dc={GOOD} "), f"sp_dc={GOOD}")
        self.assertEqual(cookie_from(f"a=b; sp_dc={GOOD}; c=d"), f"sp_dc={GOOD}")
        self.assertIsNone(cookie_from("a=b; c=d"))
        self.assertIsNone(cookie_from("short"))
        self.assertIsNone(cookie_from("sp_dc=has spaces and ; semicolons"))


if __name__ == "__main__":
    unittest.main()
