"""The HTTP side.

Always there, for anyone: the website, /api, /api/now, /api/events, /card.svg, /play, /openapi.json, /healthz, and
Spotify's public catalogue (/api/search, /api/tracks/{id}, ...).
Only with a login: /admin, /api/player and /api/me. Without one those routes are not created and answer 404.

What changes something needs either an API token, or the admin session plus a request from the site's own origin. A
Spotify login travels only in a request body, is checked with Spotify, sealed and stored; no answer carries it back.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import secrets
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlsplit

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import __version__, card, catalogue as shelf, controls, library, logs, openapi, webapi
from .auth import Auth
from .catalogue import KINDS, LIMIT_MAX, LISTS, SEARCH_KINDS, Catalogue
from .config import Settings
from .hub import LABEL_MAX, Full, Hub, SessionCheckFailed, SessionRefused, clean_label
from .observer import describe
from .store import SCOPES, Store

log = logging.getLogger("now")

SESSION_SECONDS = 7 * 24 * 3600
SPOTIFY_SIGNIN_SECONDS = 600
BODY_MAX = 8192
NAME_MAX, DESCRIPTION_MAX = 100, 300  # of a playlist
SOURCE_URL = "https://github.com/RobyRew/now"
CLIENT_ID_SETTING = "spotify_client_id"
NO_STORE = {"cache-control": "no-store"}
PUBLIC = {**NO_STORE, "access-control-allow-origin": "*"}


def _https(scope: Scope, public_url: str) -> bool:
    headers = dict(scope["headers"])
    if headers.get(b"x-forwarded-proto", b"").split(b",")[0].strip() == b"https" or scope["scheme"] == "https":
        return True
    return public_url.startswith("https://") and headers.get(b"host", b"").decode("latin-1") == urlsplit(public_url).netloc


class Sessions:
    """The admin session cookie: `__Host-now` with Secure over https; a plain one over http (a home network, or
    localhost in Safari, where a Secure cookie would be dropped)."""

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.public_url = settings.public_url
        common: dict[str, Any] = {"secret_key": settings.session_secret, "max_age": SESSION_SECONDS, "same_site": "lax"}
        self.secure = SessionMiddleware(app, session_cookie="__Host-now", https_only=True, **common)
        self.plain = SessionMiddleware(app, session_cookie="now", https_only=False, **common)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        secure = scope["type"] != "http" or _https(scope, self.public_url)
        await (self.secure if secure else self.plain)(scope, receive, send)


class SecurityHeaders:
    """Headers on every response. A page's script and style rules come from its own CSP meta tag, built by Astro."""

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.app, self.public_url = app, settings.public_url

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path, https = scope["path"], _https(scope, self.public_url)
        if path == "/card.svg":
            policy = "default-src 'none'; style-src 'unsafe-inline'; img-src data:"
        elif path.startswith(("/api", "/admin/api", "/openapi.json", "/healthz")):
            policy = "default-src 'none'; frame-ancestors 'none'"
        else:
            policy = "frame-ancestors 'none'; base-uri 'self'; object-src 'none'"

        async def with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = message.setdefault("headers", [])
                extra = {b"x-content-type-options": b"nosniff", b"referrer-policy": b"strict-origin-when-cross-origin",
                         b"content-security-policy": policy.encode()}
                if path.startswith("/_astro/"):
                    extra[b"cache-control"] = b"public, max-age=31536000, immutable"
                if https:
                    extra[b"strict-transport-security"] = b"max-age=31536000"
                present = {name.lower() for name, _ in headers}
                headers.extend((name, value) for name, value in extra.items() if name not in present)
            await send(message)

        await self.app(scope, receive, with_headers)


def problem(status: int, code: str, **extra: Any) -> JSONResponse:
    return JSONResponse({"error": code, **extra}, status_code=status, headers=PUBLIC)


async def json_body(request: Request) -> dict[str, Any] | None:
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
        return None
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > BODY_MAX:
            return None
    try:
        value = json.loads(body)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def create_app(settings: Settings, store: Store, hub: Hub, auth: Auth, *, transport: Any = None, catalogue: Catalogue | None = None,
               on_close: Callable[[], Awaitable[None]] | None = None) -> Starlette:
    """The ASGI app. `hub` is started and closed with it; `transport` replaces the network in tests."""
    login = auth.enabled
    covers = card.Covers(transport)
    shelves = catalogue or Catalogue()

    def base_url(request: Request) -> str:
        """The address the visitor used, unless PUBLIC_URL fixes it."""
        if settings.public_url:
            return settings.public_url
        return f"{'https' if _https(request.scope, '') else 'http'}://{request.headers.get('host', 'localhost')}"

    def same_origin(request: Request) -> bool:
        origin = request.headers.get("origin", "")
        return bool(origin) and (urlsplit(origin).netloc == request.headers.get("host") or origin == _origin(settings.public_url))

    # ── for anyone ──────────────────────────────────────────────────────────

    async def about(request: Request) -> Response:
        base = base_url(request)
        endpoints = {"now": f"{base}/api/now", "events": f"{base}/api/events", "card": f"{base}/card.svg", "play": f"{base}/play",
                     "openapi": f"{base}/openapi.json"}
        if settings.public_catalogue or login:
            endpoints["search"] = f"{base}/api/search?q={{words}}"
        if login:
            endpoints |= {"player": f"{base}/api/player", "me": f"{base}/api/me"}
        return JSONResponse({"name": "now", "version": __version__, "mode": "login" if login else "read-only",
                             "accounts": hub.count, "endpoints": endpoints, "source": SOURCE_URL}, headers=PUBLIC)

    async def api_now(_: Request) -> Response:
        return JSONResponse(hub.now(), headers=PUBLIC)

    async def events(_: Request) -> Response:
        updates = hub.updates()
        try:
            first = await anext(updates)
        except Full:
            return problem(503, "too_many_listeners")

        async def stream() -> AsyncIterator[str]:
            try:
                yield f"retry: 5000\nevent: now\ndata: {json.dumps(first)}\n\n"
                async for answer in updates:
                    yield f"event: now\ndata: {json.dumps(answer)}\n\n" if answer is not None else ": still here\n\n"
            finally:
                await updates.aclose()  # type: ignore[attr-defined]

        return StreamingResponse(stream(), media_type="text/event-stream", headers={**PUBLIC, "x-accel-buffering": "no"})

    async def card_svg(request: Request) -> Response:
        theme = "light" if request.query_params.get("theme") == "light" else "dark"
        now = hub.now()["now"]
        svg = card.draw(now, await covers.get(now["cover"]) if now else "", theme)
        # GitHub's image proxy asks again on every view when the answer says not to keep it.
        return Response(svg, media_type="image/svg+xml", headers={**PUBLIC, "cache-control": "no-cache, no-store, must-revalidate, max-age=0"})

    async def play(_: Request) -> Response:
        now = hub.now()["now"]
        target = now["play_url"] if now else ""
        return RedirectResponse(target if target.startswith("https://open.spotify.com/") else "/", status_code=302, headers=NO_STORE)

    async def openapi_json(request: Request) -> Response:
        return JSONResponse(openapi.document(base_url(request), login=login, catalogue=settings.public_catalogue), headers=PUBLIC)

    async def healthz(_: Request) -> Response:
        return PlainTextResponse("ok", headers=NO_STORE)

    async def no_such_api(request: Request) -> Response:
        if not login and request.url.path.startswith(("/api/player", "/api/me")):
            return problem(404, "read_only", hint="This install has no login, so it has no player controls and no library.")
        return problem(404, "not_found")

    async def no_such_page(_: Request) -> Response:
        page = settings.static_dir / "404.html"
        return FileResponse(page, status_code=404) if page.is_file() else PlainTextResponse("not found", status_code=404)

    # ── signing in ──────────────────────────────────────────────────────────

    def admin_of(request: Request) -> dict[str, Any] | None:
        data = request.session.get("admin")
        if not isinstance(data, dict) or not isinstance(data.get("exp"), int) or data["exp"] < time.time():
            return None
        if data.get("by") == "password":
            return data if hmac.compare_digest(str(data.get("fp")), auth.fingerprint()) else None
        return data if auth.allowed(str(data.get("sub"))) else None

    def signed_in(request: Request, **admin: Any) -> None:
        request.session.clear()
        request.session["admin"] = {**admin, "exp": int(time.time()) + SESSION_SECONDS}

    def admin_only(handler: Callable[[Request], Awaitable[Response]]) -> Callable[[Request], Awaitable[Response]]:
        """An admin session, and for changes also the site's own origin."""

        async def guarded(request: Request) -> Response:
            if admin_of(request) is None:
                return problem(401, "signin_required", signin={"password": auth.password, "oidc": auth.oidc})
            if request.method not in ("GET", "HEAD") and not same_origin(request):
                return problem(403, "cross_origin")
            return await handler(request)

        return guarded

    async def password_login(request: Request) -> Response:
        if not same_origin(request):
            return problem(403, "cross_origin")
        body = await json_body(request)
        password = body.get("password") if body else None
        if not isinstance(password, str) or not auth.password:
            return problem(400, "password_required")
        right = await asyncio.to_thread(auth.check_password, password)
        if right is None:
            return problem(429, "too_many_attempts")
        if not right:
            log.info("admin sign-in: wrong password")
            return problem(401, "wrong_password")
        signed_in(request, by="password", fp=auth.fingerprint())
        return Response(status_code=204, headers=NO_STORE)

    async def oidc_login(request: Request) -> Response:
        if not auth.oidc:
            return await no_such_page(request)
        try:
            return await auth.begin(request, f"{base_url(request)}/admin/callback")
        except Exception as error:
            log.info("admin sign-in could not start (%s)", describe(error))
            return RedirectResponse("/admin/?signin=unavailable", status_code=303)

    async def oidc_callback(request: Request) -> Response:
        if not auth.oidc:
            return await no_such_page(request)
        try:
            sub, name = await auth.finish(request)
        except Exception as error:
            log.info("admin sign-in failed (%s)", describe(error))
            request.session.clear()
            return RedirectResponse("/admin/?signin=failed", status_code=303)
        if not auth.allowed(sub):
            log.info("admin sign-in refused: the user is not in OIDC_ALLOWED")
            request.session.clear()
            return RedirectResponse("/admin/?signin=refused", status_code=303)
        signed_in(request, by="oidc", sub=sub, name=name)
        return RedirectResponse("/admin/", status_code=303)

    async def logout(request: Request) -> Response:
        if not same_origin(request):
            return problem(403, "cross_origin")
        request.session.clear()
        return RedirectResponse("/admin/", status_code=303)

    # ── the admin page ──────────────────────────────────────────────────────

    def client_id() -> str:
        return settings.spotify_client_id or store.setting(CLIENT_ID_SETTING)

    def spotify_app(request: Request) -> dict[str, Any]:
        """What "Log in with Spotify" needs: Spotify only sends people back to https or to a loopback IP address."""
        base = urlsplit(base_url(request))
        fits = base.scheme == "https" or base.hostname in ("127.0.0.1", "::1")
        open_at = f"http://127.0.0.1:{base.port or 80}/admin/" if base.hostname == "localhost" else ""
        return {"client_id": client_id(), "from_env": bool(settings.spotify_client_id), "usable": fits, "open_at": open_at,
                "redirect_uri": f"{base.geturl()}/admin/spotify/callback"}

    async def state(request: Request) -> Response:
        admin = admin_of(request) or {}
        return JSONResponse({"name": admin.get("name") or "", "accounts": hub.accounts(), "tokens": store.tokens(),
                             "spotify_app": spotify_app(request)}, headers=NO_STORE)

    async def add_session(request: Request) -> Response:
        """POST /admin/api/accounts adds; PUT /admin/api/accounts/{n} replaces one account's login."""
        body = await json_body(request)
        pasted = body.get("sp_dc") if body else None
        if not isinstance(pasted, str):
            return problem(400, "sp_dc_required")
        label = body.get("label") if body else None
        try:
            added = await hub.add(pasted, request.path_params.get("slot"), label if isinstance(label, str) and label.strip() else None)
        except ValueError:
            return problem(400, "invalid_sp_dc")
        except SessionRefused:
            return problem(422, "session_refused")
        except Full:
            return problem(409, "no_room")
        except SessionCheckFailed as error:
            return problem(502, "spotify_unreachable", detail=str(error.args[0]) if error.args else "")
        return JSONResponse(added, headers=NO_STORE)

    async def account(request: Request) -> Response:
        slot = request.path_params["slot"]
        if not 1 <= slot <= 9:
            return problem(404, "no_such_account")
        if request.method == "PUT":
            return await add_session(request)
        if request.method == "DELETE":
            return Response(status_code=204, headers=NO_STORE) if await hub.remove(slot) else problem(404, "no_such_account")
        body = await json_body(request)
        label = body.get("label") if body else None
        if not isinstance(label, str):
            return problem(400, "label_required")
        if not hub.rename(slot, label):
            return problem(404, "no_such_account")
        return JSONResponse(next(a for a in hub.accounts() if a["account"] == slot), headers=NO_STORE)

    async def set_app(request: Request) -> Response:
        body = await json_body(request)
        value = body.get("client_id") if body else None
        if settings.spotify_client_id:
            return problem(409, "set_by_environment")
        if not isinstance(value, str) or (value and not (len(value.strip()) == 32 and value.strip().isalnum())):
            return problem(400, "invalid_client_id")
        store.set_setting(CLIENT_ID_SETTING, value.strip())
        return JSONResponse(spotify_app(request), headers=NO_STORE)

    async def spotify_login(request: Request) -> Response:
        """The "Log in with Spotify" button: off to Spotify's consent page."""
        app = spotify_app(request)
        if admin_of(request) is None or not app["client_id"] or not app["usable"]:
            return RedirectResponse("/admin/", status_code=303)
        verifier, challenge = webapi.pkce()
        nonce = secrets.token_urlsafe(24)
        request.session["spotify"] = {"state": nonce, "verifier": verifier, "exp": int(time.time()) + SPOTIFY_SIGNIN_SECONDS}
        return RedirectResponse(webapi.authorize_url(app["client_id"], app["redirect_uri"], nonce, challenge, control=True),
                                status_code=303, headers=NO_STORE)

    async def spotify_callback(request: Request) -> Response:
        pending = request.session.pop("spotify", None)
        query = request.query_params

        def back(result: str) -> Response:
            return RedirectResponse(f"/admin/?spotify={result}", status_code=303, headers=NO_STORE)

        if admin_of(request) is None:
            return RedirectResponse("/admin/", status_code=303)
        if not isinstance(pending, dict) or pending["exp"] < time.time() or not hmac.compare_digest(query.get("state", ""), pending["state"]):
            return back("expired")
        if query.get("error") or not query.get("code"):
            return back("cancelled")
        try:
            async with webapi.client(transport) as http:
                app = spotify_app(request)
                found, username = await webapi.exchange(http, app["client_id"], query["code"], app["redirect_uri"], pending["verifier"])
            await hub.add_app(found, username)
        except Full:
            return back("no_room")
        except webapi.AppError as error:
            log.info("Spotify sign-in failed (%s)", error.args[0])
            return back("not_added" if error.args[0] == "not_added_to_the_app" else "failed")
        except Exception as error:
            log.info("Spotify sign-in failed (%s)", describe(error))
            return back("failed")
        return back("added")

    async def add_token(request: Request) -> Response:
        body = await json_body(request) or {}
        name, scope = clean_label(str(body.get("name") or "")), body.get("scope")
        if not name or scope not in SCOPES:
            return problem(400, "name_and_scope_required")
        return JSONResponse({"token": store.add_token(name, scope), "tokens": store.tokens()}, headers=NO_STORE)

    async def delete_token(request: Request) -> Response:
        removed = store.delete_token(request.path_params["token"])
        return Response(status_code=204, headers=NO_STORE) if removed else problem(404, "no_such_token")

    # ── the player ──────────────────────────────────────────────────────────

    def may(request: Request, scope: str) -> Response | None:
        """None when the caller may, else the answer to give."""
        header = request.headers.get("authorization", "")
        if header:
            kind, _, token = header.partition(" ")
            held = store.token_scope(token.strip()) if kind.lower() == "bearer" else None
            if held is None:
                return problem(401, "invalid_token")
            return None if held == "control" or scope == "read" else problem(403, "token_is_read_only")
        if admin_of(request) is None:
            return problem(401, "token_required", hint="Send Authorization: Bearer <token>. Tokens are made on /admin.")
        return None if request.method == "GET" or same_origin(request) else problem(403, "cross_origin")

    def account_of(request: Request) -> int | None:
        raw = request.query_params.get("account")
        if raw is None:
            return None
        if not raw.isdigit() or not 1 <= int(raw) <= 9:
            raise controls.ControlError("no_such_account", 404)
        return int(raw)

    def limits(request: Request, default: int, most: int) -> tuple[int, int]:
        """?limit= and ?offset="""
        values = []
        for name, fallback, low, high in (("limit", default, 1, most), ("offset", 0, 0, 100_000)):
            raw = request.query_params.get(name, str(fallback))
            if not raw.isdigit() or not low <= int(raw) <= high:
                raise controls.ControlError(f"invalid_{name}", 400)
            values.append(int(raw))
        return values[0], values[1]

    def answering(handler: Callable[[Request], Awaitable[Response]]) -> Callable[[Request], Awaitable[Response]]:
        """ControlError becomes the answer it describes; OPTIONS lets a page on another site ask."""

        async def answer(request: Request) -> Response:
            if request.method == "OPTIONS":
                return Response(status_code=204, headers={**PUBLIC, "access-control-allow-methods": "GET, POST, PUT, PATCH, DELETE",
                                                          "access-control-allow-headers": "authorization, content-type",
                                                          "access-control-max-age": "600"})
            try:
                return await handler(request)
            except controls.ControlError as error:
                return problem(error.status, error.code)

        return answer

    # ── the catalogue ───────────────────────────────────────────────────────

    def may_browse(request: Request) -> Response | None:
        if login and (request.headers.get("authorization") or admin_of(request) is not None):
            return may(request, "read")
        if not settings.public_catalogue:
            return problem(401, "token_required") if login else problem(404, "catalogue_off")
        return None if shelves.admit() else JSONResponse({"error": "too_many_questions"}, status_code=429, headers={**PUBLIC, "retry-after": "30"})

    async def search(request: Request) -> Response:
        if (refusal := may_browse(request)) is not None:
            return refusal
        query = " ".join(request.query_params.get("q", "").split())
        kinds = list(dict.fromkeys(k.strip() for k in request.query_params.get("type", "track,artist,album,playlist").split(",")))
        if not 1 <= len(query) <= 200:
            return problem(400, "invalid_q")
        if any(kind not in SEARCH_KINDS for kind in kinds):
            return problem(400, "invalid_type", types=list(SEARCH_KINDS))
        return JSONResponse(await shelves.search(query, kinds, limits(request, 10, 50)[0]), headers=PUBLIC)

    async def entity(request: Request) -> Response:
        if (refusal := may_browse(request)) is not None:
            return refusal
        group, id, name = request.path_params["group"], request.path_params["id"], request.path_params.get("name")
        if name is None:
            return JSONResponse(await shelves.entity(group, id, full=request.query_params.get("full") == "1"), headers=PUBLIC)
        if (group, name) == ("tracks", "preview"):
            return JSONResponse(await shelves.preview(id), headers=PUBLIC)
        if (group, name) not in LISTS:
            return problem(404, "not_found")
        return JSONResponse({"items": await shelves.listing(group, id, name, limits(request, 50, LIMIT_MAX)[0])}, headers=PUBLIC)

    async def lookup(request: Request) -> Response:
        """Any Spotify link or URI."""
        if (refusal := may_browse(request)) is not None:
            return refusal
        _, kind, id = controls.uri_of(request.query_params.get("url")).split(":")
        return JSONResponse(await shelves.entity(f"{kind}s", id), headers=PUBLIC)

    async def charts(request: Request) -> Response:
        if (refusal := may_browse(request)) is not None:
            return refusal
        return JSONResponse({"items": shelf.charts()}, headers=PUBLIC)

    # ── an account's own things ─────────────────────────────────────────────

    def words(request: Request, name: str, most: int = 200) -> str:
        value = " ".join(request.query_params.get(name, "").split())
        if len(value) > most or not value.isprintable():
            raise controls.ControlError(f"invalid_{name}", 400)
        return value

    async def accounts(request: Request) -> Response:
        return may(request, "read") or JSONResponse({"accounts": hub.accounts()}, headers=PUBLIC)

    async def me(request: Request) -> Response:
        """GET /api/me/{what}[/{id}[/tracks]]: one account's things."""
        if (refusal := may(request, "read")) is not None:
            return refusal
        client = hub.session(account_of(request))
        (limit, offset), id = limits(request, 50, 100), request.path_params.get("id", "")
        found: Any
        match (request.path_params["what"], bool(id), request.path_params.get("part", "")):
            case ("library", False, ""):
                filters = [f for f in (words(request, "filter"),) if f]
                folder = words(request, "folder") or None
                found = await library.library(client, limit, offset, words=words(request, "q"), filters=filters, folder=folder,
                                              order=request.query_params.get("order", "recent"))
            case ("playlists", False, ""):
                found = await library.library(client, limit, offset, words=words(request, "q"), filters=["Playlists"], flat=True,
                                              order=request.query_params.get("order", "recent"))
            case ("playlists", True, ""):
                found = await library.playlist(client, id, limit, offset)
            case ("playlists", True, "recommended"):
                found = {"items": await library.recommended(client, id, limit)}
            case ("liked", False, ""):
                found = await library.liked(client, limit, offset)
            case ("saved", False, ""):
                found = {"saved": await library.saved(client, library.uris_in({"uris": request.query_params.get("uris", "").split(",")}))}
            case ("lyrics", True, ""):
                found = await library.lyrics(client, id)
            case ("transcript", True, ""):
                found = await library.transcript(client, id)
            case ("top", False, ""):
                found = await library.top(client, request.query_params.get("period", "month"), limit)
            case ("recent", False, ""):
                found = {"items": await library.recent(client, limit)}
            case _:
                return problem(404, "not_found")
        return JSONResponse(found, headers=PUBLIC)

    async def change_me(request: Request) -> Response:
        """PUT, POST, PATCH and DELETE on the same addresses."""
        if (refusal := may(request, "control")) is not None:
            return refusal
        client, id = hub.session(account_of(request)), request.path_params.get("id", "")
        body = await json_body(request) if request.headers.get("content-type") else {}
        if body is None:
            return problem(400, "json_body_required")
        on = request.method == "PUT"
        match (request.path_params["what"], bool(id), request.path_params.get("part", ""), request.method):
            case ("liked", False, "", "PUT" | "DELETE"):
                await library.save(client, library.uris_in(body, "track", "episode"), on)
            case ("library", False, "", "PUT" | "DELETE"):
                await library.save(client, library.uris_in(body), on)
            case ("pins", False, "", "PUT" | "DELETE"):
                await library.pin(client, controls.uri_of(body.get("uri")), on)
            case ("playlists", False, "", "POST"):
                name = clean_label(str(body.get("name") or ""), NAME_MAX)
                if not name:
                    return problem(400, "name_required")
                return JSONResponse(await library.create_playlist(client, name, clean_label(str(body.get("description") or ""), DESCRIPTION_MAX)), headers=PUBLIC)
            case ("playlists", True, "", "PATCH"):
                name = clean_label(str(body["name"]), NAME_MAX) if body.get("name") is not None else None
                about = clean_label(str(body["description"]), DESCRIPTION_MAX) if body.get("description") is not None else None
                shown = body.get("on_profile")
                if name == "" or (shown is not None and type(shown) is not bool) or (name, about, shown) == (None, None, None):
                    return problem(400, "nothing_to_change")
                await library.edit_playlist(client, id, name, about, shown)
            case ("playlists", True, "", "DELETE"):
                await library.drop_playlist(client, id)
            case ("playlists", True, "tracks", "POST"):
                await library.add_to_playlist(client, id, library.uris_in(body, "track"))
            case ("playlists", True, "tracks", "DELETE"):
                await library.take_from_playlist(client, id, body)
            case ("playlists", True, "tracks", "PUT"):
                await library.move_in_playlist(client, id, body)
            case _:
                return problem(404, "not_found")
        return JSONResponse({"ok": True}, headers=PUBLIC)

    async def player(request: Request) -> Response:
        action = request.path_params.get("action")
        refusal = may(request, "control" if action else "read")
        if refusal is not None:
            return refusal
        if action is None:
            return JSONResponse(await hub.player(account_of(request)), headers=PUBLIC)
        body = await json_body(request) if request.headers.get("content-type") else {}
        if body is None:
            return problem(400, "json_body_required")
        sent_to = await hub.control(action, controls.arguments(action, body), account_of(request), wait=request.query_params.get("wait") != "0")
        return JSONResponse({"ok": True, "action": action, "account": sent_to}, headers=PUBLIC)

    async def player_events(request: Request) -> Response:
        """The player pushed on every change, for as long as the caller may read it."""
        if (refusal := may(request, "read")) is not None:
            return refusal
        updates = hub.player_updates(account_of(request))
        try:
            first = await anext(updates)
        except Full:
            return problem(503, "too_many_listeners")

        async def stream() -> AsyncIterator[str]:
            # Whoever watches the player searches next: the catalogue's connection is opened now and kept while they watch.
            warming = asyncio.create_task(shelves.warm(), name="now-catalogue-warm")
            try:
                yield "retry: 3000\n\n" + _event(first)
                async for update in updates:
                    if may(request, "read") is not None:
                        return
                    if update is None and warming.done():
                        warming = asyncio.create_task(shelves.warm(), name="now-catalogue-warm")
                    yield _event(update)
            finally:
                await updates.aclose()  # type: ignore[attr-defined]

        return StreamingResponse(stream(), media_type="text/event-stream", headers={**PUBLIC, "x-accel-buffering": "no"})

    # ── putting it together ─────────────────────────────────────────────────

    async def failed(_: Request, error: Exception) -> Response:
        log.warning("request failed (%s)", describe(error))
        return problem(500, "internal")

    @asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        logs.install_loop_handler(asyncio.get_running_loop())
        await hub.start()
        try:
            yield
        finally:
            await shelves.close()
            await hub.close()
            if on_close is not None:
                await on_close()

    routes: list[Any] = [
        Route("/healthz", healthz),
        Route("/api", about),
        Route("/api/now", api_now),
        Route("/api/events", events),
        Route("/card.svg", card_svg),
        Route("/play", play),
        Route("/openapi.json", openapi_json),
        Route("/api/search", answering(search)),
        Route("/api/lookup", answering(lookup)),
        Route("/api/charts", answering(charts)),
        *(Route(f"/api/{group}/{{id}}", answering(_named(entity, group))) for group in KINDS),
        *(Route(f"/api/{group}/{{id}}/{{name}}", answering(_named(entity, group))) for group in KINDS),
    ]
    if login:
        routes += [
            Route("/admin/login", password_login, methods=["POST"]),
            Route("/admin/oidc", oidc_login),
            Route("/admin/callback", oidc_callback),
            Route("/admin/logout", logout, methods=["POST"]),
            Route("/admin/spotify", spotify_login),
            Route("/admin/spotify/callback", spotify_callback),
            Route("/admin/api/state", admin_only(state)),
            Route("/admin/api/accounts", admin_only(add_session), methods=["POST"]),
            Route("/admin/api/accounts/{slot:int}", admin_only(account), methods=["PUT", "PATCH", "DELETE"]),
            Route("/admin/api/spotify-app", admin_only(set_app), methods=["PUT"]),
            Route("/admin/api/tokens", admin_only(add_token), methods=["POST"]),
            Route("/admin/api/tokens/{token:int}", admin_only(delete_token), methods=["DELETE"]),
            Route("/admin/api/{rest:path}", no_such_api),
            Route("/api/player", answering(player), methods=["GET", "OPTIONS"]),
            Route("/api/player/events", answering(player_events), methods=["GET", "OPTIONS"]),
            Route("/api/player/{action}", answering(player), methods=["POST", "OPTIONS"]),
            Route("/api/me", answering(accounts), methods=["GET", "OPTIONS"]),
            *(Route(f"/api/me/{{what}}{rest}", answering(handler), methods=methods) for rest in ("", "/{id}", "/{id}/{part}")
              for handler, methods in ((me, ["GET", "OPTIONS"]), (change_me, ["POST", "PUT", "PATCH", "DELETE"]))),
        ]
    else:
        routes += [Route("/admin", no_such_page), Route("/admin/{rest:path}", no_such_page)]
    routes += [
        Route("/api/{rest:path}", no_such_api, methods=["GET", "POST", "PUT", "PATCH", "DELETE"]),
        Mount("/", StaticFiles(directory=settings.static_dir, html=True, check_dir=False), name="site"),
    ]
    middleware = [Middleware(SecurityHeaders, settings=settings), Middleware(Sessions, settings=settings)]
    return Starlette(routes=routes, middleware=middleware, lifespan=lifespan, exception_handlers={Exception: failed})


def _event(update: tuple[str, Any] | None) -> str:
    return ": still here\n\n" if update is None else f"event: {update[0]}\ndata: {json.dumps(update[1])}\n\n"


def _named(handler: Callable[[Request], Awaitable[Response]], group: str) -> Callable[[Request], Awaitable[Response]]:
    """Give a handler the group its route stands for."""

    async def with_group(request: Request) -> Response:
        request.path_params["group"] = group
        return await handler(request)

    return with_group


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}" if url else ""


__all__ = ["LABEL_MAX", "create_app"]
