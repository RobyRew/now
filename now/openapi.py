"""GET /openapi.json: the API described for tools, as this install has it: the player and library parts need a login."""

from __future__ import annotations

from typing import Any

from . import __version__
from .catalogue import KINDS, LISTS, SEARCH_KINDS
from .controls import ACTIONS
from .library import ORDERS, RANGES

_STR, _BOOL, _INT = {"type": "string"}, {"type": "boolean"}, {"type": "integer"}
_NOW = {
    "playing": _BOOL, "paused": _BOOL, "title": _STR, "artist": _STR, "cover": _STR, "context": _STR,
    "context_kind": _STR, "device": _STR, "device_type": _STR, "user": _STR, "platform": _STR, "when": _STR,
    "account": _INT, "song_url": _STR, "artist_url": _STR, "context_url": _STR, "user_url": _STR, "play_url": _STR,
    "progress_ms": _INT, "duration_ms": _INT,
}
_ARGS: dict[str, dict[str, Any]] = {
    "play": {"uri": _STR, "track": _STR, "position_ms": {"type": "integer", "minimum": 0}, "device": _STR},
    "queue": {"uri": _STR}, "transfer": {"device": _STR}, "unqueue": {"uid": _STR}, "arrange-queue": {"uids": {"type": "array", "items": _STR}},
    "sleep": {"seconds": {"type": "integer", "minimum": 0, "maximum": 86400}},
    "seek": {"position_ms": {"type": "integer", "minimum": 0}},
    "volume": {"percent": {"type": "integer", "minimum": 0, "maximum": 100}},
    "shuffle": {"on": _BOOL}, "repeat": {"mode": {"type": "string", "enum": ["off", "context", "track"]}},
}


def _ok(description: str, schema: dict[str, Any], kind: str = "application/json") -> dict[str, Any]:
    return {"200": {"description": description, "content": {kind: {"schema": schema}}}}


def document(base_url: str, *, login: bool, catalogue: bool) -> dict[str, Any]:
    answer = {"$ref": "#/components/schemas/Answer"}
    paths: dict[str, Any] = {
        "/api/now": {"get": {"summary": "What is playing, or was played last", "responses": _ok("The song", answer)}},
        "/api/events": {"get": {
            "summary": "The same answer, pushed on every change (server-sent events, event name `now`)",
            "responses": _ok("A stream that stays open", _STR, "text/event-stream")}},
        "/card.svg": {"get": {
            "summary": "An image for a README",
            "parameters": [{"name": "theme", "in": "query", "schema": {"type": "string", "enum": ["dark", "light"]}}],
            "responses": _ok("The card", _STR, "image/svg+xml")}},
        "/play": {"get": {"summary": "Goes to the song on Spotify", "responses": {"302": {"description": "The song's page"}}}},
    }
    components: dict[str, Any] = {"schemas": {"Answer": {"type": "object", "properties": {
        "now": {"type": ["object", "null"], "properties": _NOW},
        "live": {**_INT, "description": "Accounts connected right now"},
        "at": {**_STR, "format": "date-time"},
    }}}}
    full = {"name": "full", "in": "query", "schema": {"type": "string", "enum": ["1"]}, "description": "Everything Spotify sends"}
    limit = {"name": "limit", "in": "query", "schema": {"type": "integer", "minimum": 1}}
    browse: dict[str, Any] = {} if catalogue else {"security": [{"token": []}]}
    if catalogue or login:
        paths["/api/search"] = {"get": {**browse, "summary": "Search Spotify", "responses": _ok("Results per kind", {"type": "object"}), "parameters": [
            {"name": "q", "in": "query", "required": True, "schema": _STR}, limit,
            {"name": "type", "in": "query", "schema": _STR, "description": "Comma-separated: " + ", ".join(SEARCH_KINDS)}]}}
        paths["/api/lookup"] = {"get": {**browse, "summary": "Any Spotify link", "responses": _ok("What it points to", {"type": "object"}),
                                        "parameters": [{"name": "url", "in": "query", "required": True, "schema": _STR}]}}
        id = {"name": "id", "in": "path", "required": True, "schema": _STR}
        for group in KINDS:
            one = group.removesuffix("s")
            paths[f"/api/{group}/{{id}}"] = {"get": {**browse, "summary": f"One {one}", "parameters": [id, full], "responses": _ok(f"The {one}", {"type": "object"})}}
        for (group, name), text in LISTS.items():
            paths[f"/api/{group}/{{id}}/{name}"] = {"get": {**browse, "summary": text, "parameters": [id, limit], "responses": _ok("`items`", {"type": "object"})}}
        paths["/api/tracks/{id}/preview"] = {"get": {**browse, "summary": "The clip Spotify publishes for a song, up to 30 seconds", "parameters": [id],
                                                     "responses": _ok("`preview_url`, null when there is none", {"type": "object"})}}
        paths["/api/charts"] = {"get": {**browse, "summary": "Spotify's chart playlists", "responses": _ok("`items`", {"type": "object"})}}
    if login:
        components["securitySchemes"] = {"token": {"type": "http", "scheme": "bearer", "description": "Made on /admin or with `now token`"}}
        security = [{"token": []}]
        account = {"name": "account", "in": "query", "required": False, "schema": {"type": "integer", "minimum": 1, "maximum": 9},
                   "description": "Default: the account /api/now shows"}
        paths["/api/player"] = {"get": {
            "summary": "The full player: the song, devices, queue, shuffle, repeat, sleep timer", "security": security, "parameters": [account],
            "responses": _ok("The player", {"type": "object"})}}
        paths["/api/player/events"] = {"get": {
            "summary": "The same, pushed on every change (server-sent events: `player`, `problem`, `accounts`)", "security": security,
            "parameters": [account], "responses": _ok("A stream that stays open", _STR, "text/event-stream")}}
        wait = {"name": "wait", "in": "query", "schema": {"type": "string", "enum": ["0"]},
                "description": "Answer when Spotify has taken the command, without waiting for the player to show it"}
        for action, text in ACTIONS.items():
            post: dict[str, Any] = {"summary": text, "security": security, "parameters": [account, wait],
                                    "responses": _ok("Done", {"type": "object"})}
            if action in _ARGS:
                properties = _ARGS[action]
                post["requestBody"] = {"required": action != "play", "content": {"application/json": {"schema": {
                    "type": "object", "properties": properties, **({} if action == "play" else {"required": list(properties)})}}}}
            paths[f"/api/player/{action}"] = {"post": post}
        def body(*required: str, **properties: Any) -> dict[str, Any]:
            return {"required": True, "content": {"application/json": {"schema": {"type": "object", "properties": properties, "required": list(required)}}}}

        def mine(summary: str, sent: dict[str, Any] | None = None, *more: dict[str, Any], answer: str = "Done") -> dict[str, Any]:
            return {"summary": summary, "security": security, "parameters": [account, *more], "responses": _ok(answer, {"type": "object"}),
                    **({"requestBody": sent} if sent else {})}

        def ask(name: str, text: str, **schema: Any) -> dict[str, Any]:
            return {"name": name, "in": "query", "schema": {"type": "string", **schema}, "description": text}

        many = {"type": "array", "items": _STR, "description": "Links or URIs"}
        places = {"type": "array", "items": _STR, "description": "The `uid` each song of the playlist is listed with"}
        offset = {"name": "offset", "in": "query", "schema": {"type": "integer", "minimum": 0}}
        order = ask("order", "How to sort", enum=list(ORDERS))
        one = {"name": "id", "in": "path", "required": True, "schema": _STR}
        paths |= {
            "/api/me": {"get": mine("The connected accounts", answer="`accounts`")},
            "/api/me/library": {
                "get": mine("Everything in the library: playlists, folders, albums, artists, podcasts", None, limit, offset, order, ask("q", "Words in the title"),
                            ask("filter", "One of the answer's `filters`"), ask("folder", "A folder's URI"), answer="`items`, `total`, `filters`"),
                "put": mine("Save albums, playlists, podcasts or songs, or follow artists", body("uris", uris=many)),
                "delete": mine("Take them out", body("uris", uris=many))},
            "/api/me/saved": {"get": mine("Whether things are in the library", None, ask("uris", "Comma-separated URIs"), answer="`saved`: true or false per URI")},
            "/api/me/pins": {"put": mine("Pin something in the library", body("uri", uri=_STR)), "delete": mine("Unpin it", body("uri", uri=_STR))},
            "/api/me/liked": {"get": mine("Liked songs", None, limit, offset, answer="`items` and `total`"),
                              "put": mine("Like songs", body("uris", uris=many)), "delete": mine("Unlike songs", body("uris", uris=many))},
            "/api/me/playlists": {"get": mine("Your playlists, also those inside folders", None, limit, offset, order, ask("q", "Words in the title"), answer="`items` and `total`"),
                                  "post": mine("Create a playlist", body("name", name=_STR, description=_STR), answer="The playlist")},
            "/api/me/playlists/{id}": {
                "get": mine("A playlist and its songs, private ones included", None, one, limit, offset, answer="The playlist, `items` and `total`"),
                "patch": mine("Rename or describe it, or show it on your profile", body(name=_STR, description=_STR, on_profile=_BOOL), one),
                "delete": mine("Take it out of your library, which deletes your own", None, one)},
            "/api/me/playlists/{id}/tracks": {
                "post": mine("Add songs", body("uris", uris=many), one),
                "delete": mine("Remove places, or the first place of each song", body(uids=places, uris=many), one),
                "put": mine("Move places in front of `before`, or to the end", body("uids", uids=places, before=_STR), one)},
            "/api/me/playlists/{id}/recommended": {"get": mine("Songs that would fit it", None, one, limit, answer="`items`")},
            "/api/me/lyrics/{id}": {"get": mine("The words of a song, with times when Spotify has them", None, one, answer="`synced` and `lines`")},
            "/api/me/transcript/{id}": {"get": mine("The words of a podcast episode", None, one, answer="`lines`")},
            "/api/me/top": {"get": mine("Top tracks and artists", None, ask("period", "Over how long", enum=list(RANGES)), limit, answer="`tracks` and `artists`")},
            "/api/me/recent": {"get": mine("Recently played and saved", None, limit, answer="`items`")},
        }
    return {
        "openapi": "3.1.0",
        "info": {"title": "now", "version": __version__, "description": "What is playing on Spotify, from your own server."},
        "servers": [{"url": base_url}], "paths": paths, "components": components,
    }
