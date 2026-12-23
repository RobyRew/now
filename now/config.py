"""Settings. Every variable is optional: without any, the service runs read-only on port 8080.

There are two modes, and the variables decide which:
- read-only (the default): no login exists, so there is no admin page and no player control. Spotify accounts are
  added on the server, with `now add` or SPOTIFY_SP_DC.
- login: an admin password (ADMIN_PASSWORD, or `now password`) or an OpenID Connect provider (OIDC_*) is set. That
  adds /admin and the player API.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
from dataclasses import dataclass, field
from pathlib import Path

PASSWORD_MIN = 10


class ConfigError(RuntimeError):
    """A malformed setting. The message names the variable, never its value."""


@dataclass(frozen=True, slots=True)
class Oidc:
    """Sign-in to /admin with an OpenID Connect provider (Logto, Authentik, Keycloak, Google, ...)."""

    issuer: str
    client_id: str
    client_secret: str
    allowed: frozenset[str]
    """User ids (`sub`) that may sign in."""


@dataclass(frozen=True, slots=True)
class Settings:
    data_dir: Path
    key: bytes
    """Seals the Spotify logins at rest."""
    previous_key: bytes | None = None
    session_secret: str = ""
    """Signs the admin session cookie."""
    public_url: str = ""
    """The address people use, without a trailing slash. Empty: taken from each request."""
    admin_password: str = ""
    oidc: Oidc | None = None
    spotify_client_id: str = ""
    """Your own Spotify app, for "Log in with Spotify" (optional; the web session needs none)."""
    public_catalogue: bool = True
    """PUBLIC_CATALOGUE=off: search and lookups need a token (so a read-only install has none)."""
    env_sessions: dict[int, str] = field(default_factory=dict)
    env_names: dict[int, str] = field(default_factory=dict)
    static_dir: Path = Path("site/dist")
    host: str = "0.0.0.0"
    port: int = 8080

    @classmethod
    def from_env(cls) -> Settings:
        data_dir = Path(_env("DATA_DIR") or "/data")
        public_url = _env("PUBLIC_URL").rstrip("/")
        if public_url and not public_url.startswith(("https://", "http://")):
            raise ConfigError("PUBLIC_URL must start with https:// or http://")
        password = os.environ.get("ADMIN_PASSWORD", "")
        if password and len(password) < PASSWORD_MIN:
            raise ConfigError(f"ADMIN_PASSWORD must be at least {PASSWORD_MIN} characters")
        try:
            port = int(_env("PORT") or "8080")
        except ValueError:
            raise ConfigError("PORT must be a number") from None
        key = _key("NOW_KEY") or key_file(data_dir)
        session_secret = _env("SESSION_SECRET")
        if session_secret and len(session_secret) < 32:
            raise ConfigError("SESSION_SECRET must be at least 32 characters, or unset")
        default_static = Path(__file__).resolve().parent.parent / "site" / "dist"
        return cls(
            data_dir=data_dir,
            key=key,
            previous_key=_key("NOW_KEY_PREVIOUS"),
            session_secret=session_secret or hmac.new(key, b"now:session-cookie", hashlib.sha256).hexdigest(),
            public_url=public_url,
            admin_password=password,
            oidc=_oidc(),
            spotify_client_id=_env("SPOTIFY_CLIENT_ID"),
            public_catalogue=_env("PUBLIC_CATALOGUE").lower() not in ("off", "no", "false", "0"),
            env_sessions={n: v for n in range(1, 10) if (v := _numbered("SPOTIFY_SP_DC", n))},
            env_names={n: v for n in range(1, 10) if (v := _numbered("SPOTIFY_NAME", n))},
            static_dir=Path(_env("STATIC_DIR") or default_static),
            host=_env("HOST") or "0.0.0.0",
            port=port,
        )


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def _numbered(name: str, n: int) -> str:
    """NAME_1 to NAME_9; NAME alone means NAME_1."""
    return _env(f"{name}_{n}") or (_env(name) if n == 1 else "")


def _key(name: str) -> bytes | None:
    raw = _env(name)
    return _decode(raw, name) if raw else None


def _decode(raw: str, name: str) -> bytes:
    try:
        key = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        raise ConfigError(f"{name} is not valid base64 (openssl rand -base64 32)") from None
    if len(key) != 32:
        raise ConfigError(f"{name} must decode to exactly 32 bytes (openssl rand -base64 32)")
    return key


def key_file(data_dir: Path) -> bytes:
    """The key kept next to the data, made on the first run. NOW_KEY keeps it off the volume instead."""
    path = data_dir / "secret.key"
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        try:
            with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as handle:
                handle.write(base64.b64encode(os.urandom(32)).decode() + "\n")
        except FileExistsError:
            pass
        return _decode(path.read_text().strip(), str(path))
    except OSError as error:
        raise ConfigError(
            f"cannot use {data_dir} ({type(error).__name__}). Mount a named volume there (-v now-data:/data), or let "
            f"user id {os.getuid()} write to the folder you mounted"
        ) from None


def _oidc() -> Oidc | None:
    """OIDC_*; the older LOGTO_* and ADMIN_SUBS names are read as well."""
    issuer = _env("OIDC_ISSUER").rstrip("/")
    if not issuer and _env("LOGTO_APP_ID"):
        issuer = _env("LOGTO_ENDPOINT").rstrip("/") + "/oidc" if _env("LOGTO_ENDPOINT") else ""
    client_id = _env("OIDC_CLIENT_ID") or _env("LOGTO_APP_ID")
    secret = _env("OIDC_CLIENT_SECRET") or _env("LOGTO_APP_SECRET")
    allowed = frozenset(s.strip() for s in (_env("OIDC_ALLOWED") or _env("ADMIN_SUBS")).split(",") if s.strip())
    given = [bool(issuer), bool(client_id), bool(secret), bool(allowed)]
    if not any(given):
        return None
    if not all(given):
        raise ConfigError("sign-in with OIDC needs all of OIDC_ISSUER, OIDC_CLIENT_ID, OIDC_CLIENT_SECRET, OIDC_ALLOWED")
    return Oidc(issuer, client_id, secret, allowed)
