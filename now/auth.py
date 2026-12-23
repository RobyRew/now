"""Signing in to /admin: with a password, with an OpenID Connect provider, or either.

Without one of them there is no login, and web.py does not create the admin and player routes at all.

- Password: ADMIN_PASSWORD, or one set on the server with `now password` (kept as an scrypt hash). Wrong attempts are
  limited for everybody together, not per address: behind a proxy or tunnel all visitors share one.
- OpenID Connect: Authlib runs the authorization code flow with PKCE, state and nonce and checks the ID token. Only
  the user ids in OIDC_ALLOWED get a session. The redirect address is <this site>/admin/callback.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import time
from collections import deque
from typing import Any

from authlib.integrations.starlette_client import OAuth
from starlette.requests import Request
from starlette.responses import Response

from .config import Settings
from .store import Store

PASSWORD_SETTING = "admin_password"
ATTEMPTS, WINDOW = 20, 300  # wrong passwords allowed per WINDOW seconds
_SCRYPT = {"n": 2**14, "r": 8, "p": 1, "dklen": 32}


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


def _matches(password: str, stored: str) -> bool:
    try:
        _, salt, digest = stored.split("$")
        made = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), **_SCRYPT)
        return hmac.compare_digest(made, base64.b64decode(digest))
    except ValueError:
        return False


class Auth:
    def __init__(self, settings: Settings, store: Store, *, client_kwargs: dict[str, Any] | None = None) -> None:
        self.settings = settings
        self._store = store
        self._wrong: deque[float] = deque()
        self._client: Any = None
        if settings.oidc is not None:
            oauth = OAuth()
            oauth.register(
                name="oidc",
                client_id=settings.oidc.client_id,
                client_secret=settings.oidc.client_secret,
                server_metadata_url=f"{settings.oidc.issuer}/.well-known/openid-configuration",
                client_kwargs={"scope": "openid profile", "code_challenge_method": "S256", **(client_kwargs or {})},
            )
            self._client = oauth.create_client("oidc")

    @property
    def password(self) -> bool:
        return bool(self.settings.admin_password or self._store.setting(PASSWORD_SETTING))

    @property
    def oidc(self) -> bool:
        return self._client is not None

    @property
    def enabled(self) -> bool:
        return self.password or self.oidc

    def fingerprint(self) -> str:
        """Changes with the password, so a changed password ends the sessions made with the old one."""
        secret = self.settings.admin_password + "\0" + self._store.setting(PASSWORD_SETTING)
        return hmac.new(self.settings.session_secret.encode(), secret.encode(), hashlib.sha256).hexdigest()[:16]

    def check_password(self, password: str) -> bool | None:
        """Whether it is right; None while too many wrong ones came in."""
        now = time.monotonic()
        while self._wrong and now - self._wrong[0] > WINDOW:
            self._wrong.popleft()
        if len(self._wrong) >= ATTEMPTS:
            return None
        given, stored = self.settings.admin_password, self._store.setting(PASSWORD_SETTING)
        right = bool(given) and hmac.compare_digest(password.encode(), given.encode())
        right = (bool(stored) and _matches(password, stored)) or right
        if not right:
            self._wrong.append(now)
        return right

    def allowed(self, sub: str) -> bool:
        return self.settings.oidc is not None and sub in self.settings.oidc.allowed

    async def begin(self, request: Request, redirect_uri: str) -> Response:
        """The redirect to the provider's sign-in page. State, nonce and the PKCE verifier go into the session cookie."""
        return await self._client.authorize_redirect(request, redirect_uri)

    async def finish(self, request: Request) -> tuple[str, str]:
        """The signed-in user's id and name, from the checked ID token. Raises on any failure."""
        token = await self._client.authorize_access_token(request)
        claims = token.get("userinfo") or {}
        sub = claims.get("sub")
        if not isinstance(sub, str) or not sub:
            raise ValueError("the ID token has no subject")
        return sub, str(claims.get("username") or claims.get("preferred_username") or claims.get("name") or "")
