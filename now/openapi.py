"""GET /openapi.json: the API described for tools, as this install has it: the player and library parts need a login."""

from __future__ import annotations

from typing import Any

from . import __version__
from .catalogue import KINDS, LISTS, SEARCH_KINDS
from .controls import ACTIONS

_STR, _BOOL, _INT = {"type": "string"}, {"type": "boolean"}, {"type": "integer"}
_NOW = {
    "playing": _BOOL, "paused": _BOOL, "title": _STR, "artist": _STR, "cover": _STR, "context": _STR,
    "context_kind": _STR, "device": _STR, "device_type": _STR, "user": _STR, "platform": _STR, "when": _STR,
    "account": _INT, "song_url": _STR, "artist_url": _STR, "context_url": _STR, "user_url": _STR, "play_url": _STR,
    "progress_ms": _INT, "duration_ms": _INT,
}
_ARGS: dict[str, dict[str, Any]] = {
    "play": {"uri": _STR}, "queue": {"uri": _STR}, "transfer": {"device": _STR},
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
        for group, kind in KINDS.items():
            paths[f"/api/{group}/{{id}}"] = {"get": {**browse, "summary": f"One {kind}", "parameters": [id, full], "responses": _ok("The " + kind, {"type": "object"})}}
        for group, name in sorted(LISTS):
            paths[f"/api/{group}/{{id}}/{name}"] = {"get": {**browse, "summary": f"{name.replace('-', ' ').capitalize()} of one {KINDS[group]}",
                                                           "parameters": [id, limit], "responses": _ok("`items`", {"type": "object"})}}
    if login:
        components["securitySchemes"] = {"token": {"type": "http", "scheme": "bearer", "description": "Made on /admin or with `now token`"}}
        security = [{"token": []}]
        account = {"name": "account", "in": "query", "required": False, "schema": {"type": "integer", "minimum": 1, "maximum": 9},
                   "description": "Default: the account /api/now shows"}
        paths["/api/player"] = {"get": {
            "summary": "The full player: devices, shuffle, repeat", "security": security, "parameters": [account],
            "responses": _ok("The player", {"type": "object"})}}
        for action, text in ACTIONS.items():
            post: dict[str, Any] = {"summary": text, "security": security, "parameters": [account],
                                    "responses": _ok("Done", {"type": "object"})}
            if action in _ARGS:
                properties = _ARGS[action]
                post["requestBody"] = {"required": action != "play", "content": {"application/json": {"schema": {
                    "type": "object", "properties": properties, **({} if action == "play" else {"required": list(properties)})}}}}
            paths[f"/api/player/{action}"] = {"post": post}
        uris = {"required": True, "content": {"application/json": {"schema": {"type": "object", "required": ["uris"], "properties": {
            "uris": {"type": "array", "items": _STR, "description": "Track links or URIs"}}}}}}

        def mine(summary: str, body: dict[str, Any] | None = None, *more: dict[str, Any]) -> dict[str, Any]:
            return {"summary": summary, "security": security, "parameters": [account, *more], "responses": _ok("Done", {"type": "object"}),
                    **({"requestBody": body} if body else {})}

        period = {"name": "period", "in": "query", "schema": {"type": "string", "enum": ["month", "half-year", "all"]}}
        playlist = {"name": "id", "in": "path", "required": True, "schema": _STR}
        name = {"required": True, "content": {"application/json": {"schema": {"type": "object", "required": ["name"], "properties": {"name": _STR}}}}}
        paths |= {
            "/api/me": {"get": mine("The connected accounts")},
            "/api/me/liked": {"get": mine("Liked songs", None, limit), "put": mine("Like songs", uris), "delete": mine("Unlike songs", uris)},
            "/api/me/library": {"get": mine("Everything in the library", None, limit)},
            "/api/me/top": {"get": mine("Top tracks and artists", None, period, limit)},
            "/api/me/recent": {"get": mine("Recently played and saved", None, limit)},
            "/api/me/playlists": {"post": mine("Create a playlist", name)},
            "/api/me/playlists/{id}/tracks": {"post": mine("Add tracks", uris, playlist), "delete": mine("Remove tracks", uris, playlist)},
        }
    return {
        "openapi": "3.1.0",
        "info": {"title": "now", "version": __version__, "description": "What is playing on Spotify, from your own server."},
        "servers": [{"url": base_url}], "paths": paths, "components": components,
    }
