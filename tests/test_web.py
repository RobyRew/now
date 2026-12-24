"""The HTTP side in both modes: read-only, and with a login (password, or OpenID Connect through a fake provider)."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time
import unittest
import urllib.parse
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

from spotapi.models.playback import PlayerState
from starlette.testclient import TestClient

from now import __version__
from now import observer as watching
from now.auth import PASSWORD_SETTING, Auth, hash_password
from now.catalogue import Catalogue
from now.config import Oidc, Settings
from now.crypto import Sealer
from now.hub import Hub
from now.store import Store
from now.web import create_app
from tests.fakes import (EXPIRED, GOOD, FakeCatalogue, FakeClient, FakeLogto, FakeObserver, FakeSpotify, cluster, fake_sign_in, fake_username,
                         web_player)

ORIGIN = "https://now.test"
SAME = {"origin": ORIGIN}
PASSWORD = "correct horse battery"
CLIENT_ID = "c" * 32


class WebCase(unittest.TestCase):
    def setUp(self) -> None:
        FakeObserver.instances.clear()
        FakeClient.instances.clear()
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        root = Path(self.dir.name)
        for page in ("", "admin", "setup"):
            (root / "site" / page).mkdir(parents=True, exist_ok=True)
            (root / "site" / page / "index.html").write_text(f"<!doctype html><title>{page or 'home'}</title>")
        (root / "site" / "404.html").write_text("<!doctype html><title>missing</title>")
        self.settings = Settings(data_dir=root, key=os.urandom(32), session_secret="s" * 48, static_dir=root / "site")
        self.provider = FakeLogto("app-id", "app-secret")
        self.spotify = FakeSpotify()
        self.store = Store(root / "now.db")
        self.addCleanup(self.store.close)
        self.hub: Hub

    def client(self, base: str = ORIGIN, **settings: Any) -> TestClient:
        chosen = replace(self.settings, **settings)
        auth = Auth(chosen, self.store, client_kwargs={"transport": self.provider.transport})
        self.hub = Hub(self.store, Sealer(chosen.key), controls=auth.enabled, sign_in=fake_sign_in, username_of=fake_username,
                       watcher_options={"observer_cls": FakeObserver}, transport=self.spotify.transport)

        async def embed(_: str) -> Any:
            return SimpleNamespace(name="Midnight City", preview_url="https://p.scdn.co/mp3-preview/x")

        app = create_app(chosen, self.store, self.hub, auth, transport=self.spotify.transport, catalogue=Catalogue(FakeCatalogue, embed=embed))
        return TestClient(app, base_url=base, follow_redirects=False)

    def with_password(self, **settings: Any) -> TestClient:
        return self.client(admin_password=PASSWORD, **settings)

    def sign_in(self, client: TestClient, origin: str = ORIGIN) -> None:
        self.assertEqual(client.post("/admin/login", json={"password": PASSWORD}, headers={"origin": origin}).status_code, 204)

    def play(self, client: TestClient, **raw: Any) -> FakeObserver:
        """Let the newest fake account report a player state."""
        for _ in range(500):
            if FakeObserver.instances and FakeObserver.instances[-1].is_ready:
                break
            time.sleep(0.01)
        observer = FakeObserver.instances[-1]
        found = cluster(**raw)
        observer.devices, observer.extras = watching.devices_of(found), watching.extras_of(found["player_state"])
        observer.state = PlayerState.from_cluster(found)
        client.portal.call(observer.emit, "state_update", None, observer.state)  # type: ignore[union-attr]
        return observer


class ReadOnlyTest(WebCase):
    def test_everything_public_needs_no_login(self) -> None:
        with self.client() as client:
            about = client.get("/api").json()
            self.assertEqual((about["mode"], about["version"], about["accounts"]), ("read-only", __version__, 0))
            self.assertNotIn("player", about["endpoints"])
            now = client.get("/api/now")
            self.assertEqual((now.json()["now"], now.json()["live"]), (None, 0))
            self.assertEqual((now.headers["cache-control"], now.headers["access-control-allow-origin"]), ("no-store", "*"))
            self.assertEqual(client.get("/healthz").text, "ok")
            self.assertIn("home", client.get("/").text)
            self.assertIn("setup", client.get("/setup/").text)
            self.assertIn("frame-ancestors 'none'", client.get("/").headers["content-security-policy"])
            self.assertEqual(client.get("/play").headers["location"], "/")

    def test_there_is_no_admin_and_no_player(self) -> None:
        with self.client() as client:
            for path in ("/admin", "/admin/", "/admin/index.html", "/admin/oidc", "/nothing"):
                answer = client.get(path)
                self.assertEqual(answer.status_code, 404, path)
                self.assertIn("missing", answer.text)
            self.assertEqual(client.post("/admin/login", json={"password": "x"}, headers=SAME).status_code, 405)
            for method, path in (("GET", "/api/player"), ("POST", "/api/player/pause"), ("GET", "/api/me/liked"), ("PUT", "/api/me/liked")):
                answer = client.request(method, path)
                self.assertEqual((answer.status_code, answer.json()["error"]), (404, "read_only"), path)
            self.assertFalse(any(p.startswith(("/api/player", "/api/me")) for p in client.get("/openapi.json").json()["paths"]))

    def test_the_song_the_card_and_the_link(self) -> None:
        with self.client() as client:
            self.assertIn("Nothing played yet", client.get("/card.svg").text)
            client.portal.call(self.hub.add, GOOD)  # type: ignore[union-attr]
            self.play(client, title="A <b>&</b> B")
            now = client.get("/api/now").json()
            self.assertEqual((now["now"]["title"], now["now"]["playing"], now["now"]["duration_ms"], now["live"]), ("A <b>&</b> B", True, 240_000, 1))
            card = client.get("/card.svg?theme=light")
            self.assertEqual(card.headers["content-type"], "image/svg+xml")
            self.assertIn("A &lt;b&gt;&amp;&lt;/b&gt; B", card.text)
            self.assertIn("data:image/jpeg;base64,", card.text)
            self.assertIn("no-store", card.headers["cache-control"])
            self.assertEqual(client.get("/play").headers["location"], "https://open.spotify.com/track/abc123")

    def test_catalogue(self) -> None:
        with self.client() as client:
            found = client.get("/api/search?q=midnight&type=track").json()
            track = found["track"][0]
            self.assertEqual((track["title"], track["artists"][0]["name"], track["album"]["title"]), ("Midnight City", "M83", "Hurry Up, We're Dreaming"))
            self.assertEqual((track["cover"], track["duration_ms"], track["plays"]), ("https://i.scdn.co/image/300", 243960, 1627572644))
            link = urllib.parse.quote("https://open.spotify.com/intl-es/track/6GyFP1nfCDB8lbD2bG0Hq9?si=1")
            self.assertEqual(client.get(f"/api/lookup?url={link}").json()["title"], "Midnight City")
            self.assertIn("playcount", client.get("/api/tracks/6GyFP1nfCDB8lbD2bG0Hq9?full=1").json())
            self.assertEqual(client.get("/api/tracks/0000000000000000000000").json()["error"], "not_found")
            self.assertEqual(len(client.get("/api/albums/6EB14IXV5oyOiItGBv7mtG/tracks?limit=3").json()["items"]), 3)
            for bad in ("/api/search", "/api/search?q=x&type=nope", "/api/lookup?url=https://evil.test", "/api/search?q=x&limit=999"):
                self.assertEqual(client.get(bad).status_code, 400, bad)
            for _ in range(80):
                last = client.get("/api/search?q=midnight&type=track")
            self.assertEqual((last.status_code, last.headers["retry-after"]), (429, "30"))
        with self.client(public_catalogue=False) as client:
            self.assertEqual(client.get("/api/search?q=x").json()["error"], "catalogue_off")

    def test_more_of_the_catalogue(self) -> None:
        with self.client() as client:
            credits = client.get("/api/tracks/6GyFP1nfCDB8lbD2bG0Hq9/credits").json()["items"]
            self.assertEqual((credits[0]["name"], credits[0]["role"]), ("Anthony Gonzalez", "Writer"))
            self.assertEqual(client.get("/api/tracks/6GyFP1nfCDB8lbD2bG0Hq9/preview").json()["preview_url"], "https://p.scdn.co/mp3-preview/x")
            chart = client.get("/api/charts").json()["items"][0]
            self.assertTrue(chart["uri"].startswith("spotify:playlist:") and chart["title"])
            self.assertEqual(client.get("/api/search?q=x&type=audiobook,user").json(), {"audiobook": [], "user": []})
            self.assertEqual(client.get("/api/albums/6EB14IXV5oyOiItGBv7mtG/lyrics").status_code, 404)
            top = client.get("/api/artists/63MQldklfxkjYDoUE4Tppz/top-tracks").json()["items"][0]
            self.assertEqual((top["cover"], top["artists"][0]["name"], top["plays"]), ("https://i.scdn.co/image/c", "Band", 1627572644))

    def test_the_catalogue_opens_before_the_first_question(self) -> None:
        async def ask() -> None:
            FakeCatalogue.opened = 0
            shelf = Catalogue(FakeCatalogue)
            await shelf.warm()
            await shelf.warm()
            self.assertEqual(FakeCatalogue.opened, 1)
            await shelf.search("midnight", ["track"], 5)
            self.assertEqual(FakeCatalogue.opened, 1)
            await shelf.close()

        asyncio.run(ask())

    def test_events_start_with_the_answer(self) -> None:
        import asyncio

        async def first_event() -> bytes:
            chunks: list[bytes] = []
            got = asyncio.Event()

            async def send(message: Any) -> None:
                if message["type"] == "http.response.body" and message.get("body"):
                    chunks.append(message["body"])
                    got.set()

            async def receive() -> Any:
                await got.wait()
                return {"type": "http.disconnect"}

            scope = {"type": "http", "method": "GET", "path": "/api/events", "raw_path": b"/api/events", "query_string": b"", "headers": [],
                     "scheme": "https", "server": ("now.test", 443), "client": ("x", 1), "http_version": "1.1", "root_path": ""}
            await asyncio.wait_for(client.app(scope, receive, send), 5)
            return b"".join(chunks)

        client = self.client()
        text = asyncio.run(first_event()).decode()
        self.assertTrue(text.startswith("retry: 5000\nevent: now\ndata: "))
        self.assertEqual(json.loads(text.split("data: ")[1])["live"], 0)
        self.assertEqual(self.hub._listeners, set())


class PasswordTest(WebCase):
    def test_sign_in_and_out(self) -> None:
        with self.with_password() as client:
            self.assertEqual(client.get("/admin/api/state").json()["signin"], {"password": True, "oidc": False})
            self.assertEqual(client.post("/admin/login", json={"password": PASSWORD}).status_code, 403)  # no Origin
            self.assertEqual(client.post("/admin/login", json={"password": PASSWORD}, headers={"origin": "https://evil.test"}).status_code, 403)
            self.assertEqual(client.post("/admin/login", json={"password": "nope"}, headers=SAME).json()["error"], "wrong_password")
            done = client.post("/admin/login", json={"password": PASSWORD}, headers=SAME)
            for part in ("__host-now=", "secure", "httponly", "samesite=lax", "path=/"):
                self.assertIn(part, done.headers["set-cookie"].lower())
            self.assertEqual(client.get("/admin/api/state").status_code, 200)
            self.assertEqual(client.post("/admin/logout", headers=SAME).status_code, 303)
            self.assertEqual(client.get("/admin/api/state").status_code, 401)

    def test_too_many_wrong_passwords(self) -> None:
        with self.with_password() as client:
            codes = [client.post("/admin/login", json={"password": "wrong"}, headers=SAME).status_code for _ in range(22)]
            self.assertEqual((codes[0], codes[19], codes[21]), (401, 401, 429))
            self.assertEqual(client.post("/admin/login", json={"password": PASSWORD}, headers=SAME).status_code, 429)

    def test_a_new_password_ends_old_sessions(self) -> None:
        self.store.set_setting(PASSWORD_SETTING, hash_password(PASSWORD))
        with self.client() as client:
            self.sign_in(client)
            self.assertEqual(client.get("/admin/api/state").status_code, 200)
            self.store.set_setting(PASSWORD_SETTING, hash_password("another password"))
            self.assertEqual(client.get("/admin/api/state").status_code, 401)

    def test_over_plain_http_on_a_home_network(self) -> None:
        home = "http://192.168.1.20:8080"
        with self.client(home, admin_password=PASSWORD) as client:
            done = client.post("/admin/login", json={"password": PASSWORD}, headers={"origin": home})
            self.assertTrue(done.headers["set-cookie"].startswith("now="))
            self.assertNotIn("secure", done.headers["set-cookie"].lower())
            app = client.get("/admin/api/state").json()["spotify_app"]
            self.assertFalse(app["usable"])  # Spotify only sends people back to https or a loopback address

    def test_accounts(self) -> None:
        seen = []
        with self.with_password() as client:
            self.sign_in(client)
            self.assertEqual(client.post("/admin/api/accounts", json={"sp_dc": GOOD}).status_code, 403)
            for body, code in (({"sp_dc": EXPIRED}, "session_refused"), ({"sp_dc": "nope"}, "invalid_sp_dc"), ({}, "sp_dc_required")):
                answer = client.post("/admin/api/accounts", json=body, headers=SAME)
                seen.append(answer.text)
                self.assertEqual(answer.json()["error"], code)
            added = client.post("/admin/api/accounts", json={"sp_dc": GOOD, "label": "Me"}, headers=SAME)
            self.assertEqual((added.json()["account"], added.json()["name"]), (1, "Me"))
            self.assertEqual(client.patch("/admin/api/accounts/1", json={"label": "Mine"}, headers=SAME).json()["name"], "Mine")
            self.assertEqual(client.put("/admin/api/accounts/1", json={"sp_dc": GOOD}, headers=SAME).json()["name"], "Mine")
            seen += [added.text, client.get("/admin/api/state").text]
            self.assertEqual(client.delete("/admin/api/accounts/1", headers=SAME).status_code, 204)
            self.assertEqual(client.delete("/admin/api/accounts/1", headers=SAME).status_code, 404)
        self.assertFalse(any(GOOD in text or EXPIRED in text for text in seen))


class PlayerTest(WebCase):
    def test_tokens_and_commands(self) -> None:
        with self.with_password() as client:
            self.sign_in(client)
            client.post("/admin/api/accounts", json={"sp_dc": GOOD}, headers=SAME)
            observer = self.play(client)
            made = {s: client.post("/admin/api/tokens", json={"name": s, "scope": s}, headers=SAME).json()["token"] for s in ("read", "control")}
            self.assertNotIn(made["control"], client.get("/admin/api/state").text)
            # From here on only with tokens.
            client.cookies.clear()
            read, control = ({"authorization": f"Bearer {made[s]}"} for s in ("read", "control"))
            self.assertEqual(client.get("/api/player").json()["error"], "token_required")
            self.assertEqual(client.get("/api/player", headers={"authorization": "Bearer now_wrong"}).json()["error"], "invalid_token")
            player = client.get("/api/player", headers=read).json()
            self.assertEqual((player["account"], player["now"]["title"], player["devices"][0]["active"]), (1, "Midnight City", True))
            self.assertEqual(client.post("/api/player/pause", headers=read).json()["error"], "token_is_read_only")
            self.assertEqual(client.post("/api/player/pause", headers=control).json(), {"ok": True, "action": "pause", "account": 1})
            for action, body, sent in (
                ("volume", {"percent": 25}, ("volume", 25)), ("seek", {"position_ms": 1000}, ("seek", 1000)), ("shuffle", {"on": True}, ("shuffle", True)),
                ("repeat", {"mode": "track"}, ("repeat", "track")), ("transfer", {"device": "d" * 40}, ("transfer", "d" * 40)),
                ("queue", {"uri": "https://open.spotify.com/track/6GyFP1nfCDB8lbD2bG0Hq9?si=x"}, ("add_to_queue", "spotify:track:6GyFP1nfCDB8lbD2bG0Hq9")),
                ("play", {"uri": "spotify:album:6EB14IXV5oyOiItGBv7mtG"}, ("play", "spotify:album:6EB14IXV5oyOiItGBv7mtG")), ("next", None, ("next",)),
            ):
                answer = client.post(f"/api/player/{action}", headers=control, **({"json": body} if body else {}))
                self.assertEqual((answer.status_code, observer.sent[-1]), (200, sent), action)
            for action, body, code in (("volume", {"percent": 101}, 400), ("volume", {"percent": True}, 400), ("queue", {"uri": "spotify:album:6EB14IXV5oyOiItGBv7mtG"}, 400),
                                       ("play", {"uri": "https://evil.test/track/x"}, 400), ("dance", {}, 404)):
                self.assertEqual(client.post(f"/api/player/{action}", json=body, headers=control).status_code, code, action)
            self.assertEqual(client.post("/api/player/pause?account=7", headers=control).json()["error"], "no_such_account")
            asked = client.options("/api/player/pause")
            self.assertEqual((asked.status_code, asked.headers["access-control-allow-headers"]), (204, "authorization, content-type"))
            self.assertIn("/api/player/{action}".replace("{action}", "volume"), client.get("/openapi.json").json()["paths"])

    def test_the_admin_session_needs_the_same_origin(self) -> None:
        with self.with_password() as client:
            self.sign_in(client)
            client.post("/admin/api/accounts", json={"sp_dc": GOOD}, headers=SAME)
            self.play(client)
            self.assertEqual(client.post("/api/player/pause").status_code, 403)
            self.assertEqual(client.post("/api/player/pause", headers={"origin": "https://evil.test"}).status_code, 403)
            self.assertEqual(client.post("/api/player/pause", headers=SAME).status_code, 200)

    def test_commands_for_the_page(self) -> None:
        with self.with_password() as client:
            self.sign_in(client)
            client.post("/admin/api/accounts", json={"sp_dc": GOOD}, headers=SAME)
            observer = self.play(client)
            for action, body, sent in (
                ("pause", None, ("pause",)), ("restart", None, ("restart",)), ("clear-queue", None, ("clear_queue",)), ("sleep", {"seconds": 600}, ("sleep_timer", 600)),
                ("sleep", {"seconds": 0}, ("sleep_timer", None)),
                ("play", {"uri": "spotify:playlist:37i9dQZF1DXcBWIGoYBM5M", "track": "spotify:track:6GyFP1nfCDB8lbD2bG0Hq9"},
                 ("play", "spotify:playlist:37i9dQZF1DXcBWIGoYBM5M", {"track": "spotify:track:6GyFP1nfCDB8lbD2bG0Hq9"})),
                ("play", {"uri": "https://open.spotify.com/collection/tracks"}, ("play_liked", "cosmin", None, 0)),
            ):
                answer = client.post(f"/api/player/{action}?wait=0", headers=SAME, **({"json": body} if body else {}))
                self.assertEqual((answer.status_code, observer.sent[-1]), (200, sent), action)
            self.assertEqual(observer.unconfirmed, ["pause", "restart", "play", "play_liked"])
            client.post("/api/player/play", json={"uri": "spotify:album:6EB14IXV5oyOiItGBv7mtG", "device": "d" * 40}, headers=SAME)
            self.assertEqual(observer.sent[-2:], [("transfer", "d" * 40), ("play", "spotify:album:6EB14IXV5oyOiItGBv7mtG")])
            for action, body in (("play", {"uri": "spotify:track:6GyFP1nfCDB8lbD2bG0Hq9", "track": "spotify:track:6GyFP1nfCDB8lbD2bG0Hq9"}), ("sleep", {"seconds": -1}),
                                 ("unqueue", {}), ("arrange-queue", {"uids": "abc"}), ("arrange-queue", {"uids": ["a b"]})):
                self.assertEqual(client.post(f"/api/player/{action}", json=body, headers=SAME).status_code, 400, (action, body))

    def test_the_player_stream_ends_with_its_token(self) -> None:
        import asyncio

        client = self.with_password()
        token = self.store.add_token("page", "read")
        chunks: list[str] = []

        async def listen() -> None:
            async def send(message: Any) -> None:
                if message["type"] == "http.response.body" and message.get("body"):
                    chunks.append(message["body"].decode())

            async def receive() -> Any:
                await asyncio.sleep(30)

            scope = {"type": "http", "method": "GET", "path": "/api/player/events", "raw_path": b"/api/player/events", "query_string": b"",
                     "headers": [(b"authorization", f"Bearer {token}".encode())], "scheme": "https", "server": ("now.test", 443), "client": ("x", 1),
                     "http_version": "1.1", "root_path": ""}
            running = asyncio.create_task(client.app(scope, receive, send))
            while len(chunks) < 2:
                await asyncio.sleep(0.01)
            for row in self.store.tokens():
                self.store.delete_token(row["id"])
            self.hub.on_player(1)
            await asyncio.wait_for(running, 5)

        with mock.patch("now.hub.HEARTBEAT", 0.05):
            asyncio.run(listen())
        self.assertEqual(chunks[:2], ['retry: 3000\n\nevent: problem\ndata: "no_account"\n\n', "event: accounts\ndata: []\n\n"])
        self.assertEqual(self.hub._watching, set())

    def test_playlists_and_library(self) -> None:
        """Spotify's answers in their own shape, as read from a real account."""
        cover = {"items": [{"sources": [{"url": "https://i.scdn.co/image/p"}]}]}
        entry = {"__typename": "Playlist", "uri": "spotify:playlist:p1", "name": "Mine", "images": cover, "ownerV2": {"data": {"name": "Cosmin", "username": "cosmin"}},
                 "currentUserCapabilities": {"canEditItems": True, "canEditMetadata": False}}
        song = {"__typename": "Track", "uri": "spotify:track:t1", "name": "Teardrop", "artists": {"items": [{"uri": "spotify:artist:a", "profile": {"name": "Massive Attack"}}]},
                "trackDuration": {"totalMilliseconds": 330_000}, "albumOfTrack": {"name": "Mezzanine", "uri": "spotify:album:m", "coverArt": {"sources": [{"url": "https://i.scdn.co/image/m", "width": 300}]}}}
        answers: dict[str, Any] = {
            "libraryV3": {"me": {"libraryV3": {"totalCount": 3, "availableFilters": [{"id": "Playlists"}], "items": [
                {"item": {"_uri": "spotify:collection:tracks", "data": {"__typename": "PseudoPlaylist", "name": "Liked Songs", "count": 7, "image": {"sources": [{"url": "https://i.scdn.co/image/l"}]}}}},
                {"item": {"_uri": "spotify:user:cosmin:folder:f1", "data": {"__typename": "Folder", "name": "Car", "playlistCount": 2}}},
                {"addedAt": {"isoString": "2026-01-01T00:00:00Z"}, "pinned": True, "item": {"_uri": "spotify:playlist:p1", "data": entry}}]}}},
            "fetchPlaylist": {"playlistV2": {**entry, "content": {"totalCount": 9, "items": [
                {"uid": "u1", "addedAt": {"isoString": "2026-01-02T00:00:00Z"}, "itemV2": {"data": song}}, {"uid": "u2", "itemV2": {"data": {"__typename": "NotFound"}}}]}}},
            "fetchLibraryTracks": {"me": {"library": {"tracks": {"totalCount": 1, "items": [{"addedAt": {"isoString": "2026-01-03T00:00:00Z"},
                                                                                             "track": {"_uri": "spotify:track:t1", "data": {k: v for k, v in song.items() if k != "uri"}}}]}}}},
        }
        asked: list[dict[str, Any]] = []

        class Shelf:
            def __init__(self, _: Any) -> None:
                self.queries = self

            async def pathfinder_query(self, variables: dict[str, Any], operation: Any) -> dict[str, Any]:
                asked.append(variables)
                return answers[str(operation.value)]

            async def add(self, uris: list[str]) -> None:
                asked.append({"add": uris})

            async def contains(self, uris: list[str]) -> tuple[bool, ...]:
                return tuple(uri.startswith("spotify:track") for uri in uris)

        with mock.patch("spotapi.Library", Shelf), self.with_password() as client:
            self.sign_in(client)
            client.post("/admin/api/accounts", json={"sp_dc": GOOD}, headers=SAME)
            found = client.get("/api/me/library?q=a&filter=Playlists&order=name").json()
            self.assertEqual([(i["kind"], i["title"], i.get("tracks"), i["can_edit"], i["pinned"]) for i in found["items"]],
                             [("liked", "Liked Songs", 7, False, False), ("folder", "Car", None, False, False), ("playlist", "Mine", None, True, True)])
            self.assertEqual((found["items"][2]["cover"], found["items"][2]["owner"], found["total"], found["filters"]), ("https://i.scdn.co/image/p", "Cosmin", 3, ["Playlists"]))
            self.assertEqual((asked[-1]["textFilter"], asked[-1]["filters"], asked[-1]["order"], asked[-1]["flatten"]), ("a", ["Playlists"], "Alphabetical", False))
            client.get("/api/me/playlists")
            self.assertEqual((asked[-1]["filters"], asked[-1]["flatten"]), (["Playlists"], True))
            playlist = client.get("/api/me/playlists/37i9dQZF1DXcBWIGoYBM5M?offset=50").json()
            self.assertEqual((playlist["title"], playlist["can_edit"], playlist["can_rename"], playlist["total"], asked[-1]["offset"]), ("Mine", True, False, 9, 50))
            self.assertEqual([(i["uid"], i["title"], i["artists"][0]["name"], i["duration_ms"], i["cover"]) for i in playlist["items"]],
                             [("u1", "Teardrop", "Massive Attack", 330_000, "https://i.scdn.co/image/m")])
            likes = client.get("/api/me/liked").json()
            self.assertEqual((likes["total"], likes["items"][0]["uri"], likes["items"][0]["added_at"]), (1, "spotify:track:t1", "2026-01-03T00:00:00Z"))
            album, track = "spotify:album:6EB14IXV5oyOiItGBv7mtG", "spotify:track:6GyFP1nfCDB8lbD2bG0Hq9"
            self.assertEqual(client.get(f"/api/me/saved?uris={album},{track}").json()["saved"], {album: False, track: True})
            self.assertEqual(client.put("/api/me/library", json={"uris": [album]}, headers=SAME).json(), {"ok": True})
            self.assertEqual(asked[-1], {"add": [album]})
            for method, path, body, code in (("GET", "/api/me/library?order=x", None, "invalid_order"), ("GET", "/api/me/playlists/no%20id", None, "invalid_uri"),
                                             ("GET", "/api/me/saved", None, "invalid_uris"), ("POST", "/api/me/playlists", {"name": " "}, "name_required"),
                                             ("PATCH", "/api/me/playlists/37i9dQZF1DXcBWIGoYBM5M", {}, "nothing_to_change"),
                                             ("DELETE", "/api/me/playlists/37i9dQZF1DXcBWIGoYBM5M/tracks", {"uids": ["a b"]}, "invalid_uids"),
                                             ("PUT", "/api/me/lyrics/abc", {}, "not_found")):
                answer = client.request(method, path, json=body, headers=SAME) if body is not None else client.get(path)
                self.assertEqual(answer.json().get("error"), code, (method, path))
            self.assertEqual(client.delete("/api/me/playlists/37i9dQZF1DXcBWIGoYBM5M").json()["error"], "cross_origin")

    def test_library_checks(self) -> None:
        with self.with_password() as client:
            self.sign_in(client)
            client.post("/admin/api/accounts", json={"sp_dc": GOOD}, headers=SAME)
            self.assertEqual(client.get("/api/me").json()["accounts"][0]["username"], "cosmin")
            for body in ({}, {"uris": []}, {"uris": ["spotify:album:6EB14IXV5oyOiItGBv7mtG"]}, {"uris": ["x"]}):
                self.assertEqual(client.put("/api/me/liked", json=body, headers=SAME).status_code, 400, body)
            self.assertEqual(client.get("/api/me/nothing").status_code, 404)
            self.assertEqual(client.put("/api/me/liked", json={"uris": ["x"]}).status_code, 403)


class SpotifyLoginTest(WebCase):
    """The official "Log in with Spotify", through your own app."""

    def begin(self, client: TestClient) -> dict[str, str]:
        self.sign_in(client)
        self.assertEqual(client.get("/admin/spotify").headers["location"], "/admin/")  # no app yet
        self.assertEqual(client.put("/admin/api/spotify-app", json={"client_id": "short"}, headers=SAME).status_code, 400)
        app = client.put("/admin/api/spotify-app", json={"client_id": CLIENT_ID}, headers=SAME).json()
        self.assertEqual((app["usable"], app["redirect_uri"]), (True, f"{ORIGIN}/admin/spotify/callback"))
        location = client.get("/admin/spotify").headers["location"]
        self.assertTrue(location.startswith("https://accounts.spotify.com/authorize?"))
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(location).query))
        self.assertEqual((query["client_id"], query["redirect_uri"], query["code_challenge_method"]), (CLIENT_ID, app["redirect_uri"], "S256"))
        self.spotify.challenge = query["code_challenge"]
        return query

    def test_an_account_joins_and_is_controlled(self) -> None:
        self.spotify.player = web_player()
        with self.with_password() as client:
            query = self.begin(client)
            done = client.get(f"/admin/spotify/callback?code=good-code&state={query['state']}")
            self.assertEqual(done.headers["location"], "/admin/?spotify=added")
            for _ in range(200):
                now = client.get("/api/now").json()["now"]
                if now:
                    break
                time.sleep(0.01)
            self.assertEqual((now["title"], now["artist"], now["context_kind"], now["device"], now["cover"]),
                             ("Teardrop", "Massive Attack", "Album", "Kitchen", "https://i.scdn.co/image/mid"))
            self.assertAlmostEqual(now["progress_ms"], 60_000, delta=3000)
            state = client.get("/admin/api/state")
            self.assertEqual((state.json()["accounts"][0]["kind"], state.json()["accounts"][0]["username"]), ("app", "official-user"))
            self.assertNotIn("refresh-", state.text)
            row = self.store.row(1)
            assert row is not None
            kept = json.loads(Sealer(self.settings.key).open(row.session, 1)[0])
            self.assertEqual(kept, {"client_id": CLIENT_ID, "refresh_token": self.spotify.refresh})  # the rotated one
            player = client.get("/api/player").json()
            self.assertEqual((player["shuffle"], player["repeat"], player["devices"][0]["name"]), (True, "context", "Kitchen"))
            for action, body in (("pause", {}), ("volume", {"percent": 30}), ("play", {"uri": "spotify:album:6EB14IXV5oyOiItGBv7mtG"}),
                                 ("play", {"uri": "spotify:track:6GyFP1nfCDB8lbD2bG0Hq9"}), ("next", {}), ("transfer", {"device": "d" * 40})):
                self.assertEqual(client.post(f"/api/player/{action}", json=body, headers=SAME).status_code, 200, action)
            self.assertEqual(self.spotify.commands(), [
                ("PUT", "/me/player/pause", {}, None), ("PUT", "/me/player/volume", {"volume_percent": "30"}, None),
                ("PUT", "/me/player/play", {}, {"context_uri": "spotify:album:6EB14IXV5oyOiItGBv7mtG"}),
                ("PUT", "/me/player/play", {}, {"uris": ["spotify:track:6GyFP1nfCDB8lbD2bG0Hq9"]}),
                ("POST", "/me/player/next", {}, None), ("PUT", "/me/player", {}, {"device_ids": ["d" * 40]})])
            import httpx2

            for answer, code in ((httpx2.Response(404), "no_active_device"), (httpx2.Response(403, json={"error": {"reason": "PREMIUM_REQUIRED"}}), "premium_required"),
                                 (httpx2.Response(429), "spotify_quota_reached")):
                self.spotify.answers["/me/player/pause"] = answer
                self.assertEqual(client.post("/api/player/pause", headers=SAME).json()["error"], code)
            self.assertEqual(client.get("/api/me/liked").json()["error"], "needs_web_session")

    def test_a_forged_or_cancelled_return_adds_nothing(self) -> None:
        with self.with_password() as client:
            query = self.begin(client)
            self.assertEqual(client.get("/admin/spotify/callback?code=good-code&state=forged").headers["location"], "/admin/?spotify=expired")
            self.assertEqual(client.get(f"/admin/spotify/callback?code=good-code&state={query['state']}").headers["location"], "/admin/?spotify=expired")
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(client.get("/admin/spotify").headers["location"]).query))
            self.assertEqual(client.get(f"/admin/spotify/callback?error=access_denied&state={query['state']}").headers["location"], "/admin/?spotify=cancelled")
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(client.get("/admin/spotify").headers["location"]).query))
            self.assertEqual(client.get(f"/admin/spotify/callback?code=bad&state={query['state']}").headers["location"], "/admin/?spotify=failed")
            self.assertEqual(client.get("/admin/api/state").json()["accounts"], [])

    def test_localhost_is_pointed_to_the_loopback_address(self) -> None:
        with self.client("http://localhost:8080", admin_password=PASSWORD) as client:
            self.sign_in(client, "http://localhost:8080")
            app = client.get("/admin/api/state").json()["spotify_app"]
            self.assertEqual((app["usable"], app["open_at"]), (False, "http://127.0.0.1:8080/admin/"))


class OidcTest(WebCase):
    OIDC = Oidc("https://auth.test/oidc", "app-id", "app-secret", frozenset({"w2nbkvwmzzyp"}))

    def round_trip(self, client: TestClient, state: str | None = None) -> str:
        start = client.get("/admin/oidc")
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(start.headers["location"]).query))
        self.assertEqual(query["redirect_uri"], f"{ORIGIN}/admin/callback")
        code, given = self.provider.authorize(start.headers["location"])
        return str(client.get(f"/admin/callback?code={code}&state={state or given}").headers["location"])

    def test_the_round_trip(self) -> None:
        with self.client(oidc=self.OIDC) as client:
            self.assertEqual(client.get("/admin/api/state").json()["signin"], {"password": False, "oidc": True})
            self.assertEqual(self.round_trip(client), "/admin/")
            self.assertEqual(client.get("/admin/api/state").json()["name"], "robyrew")
            self.assertEqual(client.post("/admin/login", json={"password": "x"}, headers=SAME).status_code, 400)

    def test_strangers_and_forgeries(self) -> None:
        with self.client(oidc=self.OIDC) as client:
            self.assertEqual(self.round_trip(client, "forged"), "/admin/?signin=failed")
            self.provider.nonce_override = "not-the-nonce"
            self.assertEqual(self.round_trip(client), "/admin/?signin=failed")
            self.provider.nonce_override = None
            self.provider.sub = "someone-else"
            self.assertEqual(self.round_trip(client), "/admin/?signin=refused")
            self.assertEqual(client.get("/admin/api/state").status_code, 401)


if __name__ == "__main__":
    unittest.main()
