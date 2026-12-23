"""What is on disk: one SQLite file with the accounts, the settings and the API tokens.

An account's `session` column is its Spotify login, sealed (see crypto.py): an sp_dc cookie (kind "session") or the
refresh token of your own Spotify app (kind "app"). API tokens and the admin password are stored as hashes only.
The `now` command writes here from its own process; the running service notices through data_version().
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SLOTS = range(1, 10)
KINDS = ("session", "app")
SCOPES = ("read", "control")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    slot      INTEGER PRIMARY KEY CHECK (slot BETWEEN 1 AND 9),
    session   BLOB    NOT NULL,
    label     TEXT    NOT NULL DEFAULT '',
    username  TEXT    NOT NULL DEFAULT '',
    added_at  TEXT    NOT NULL,
    record    TEXT,
    record_at REAL
);
CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tokens (
    id         INTEGER PRIMARY KEY,
    name       TEXT NOT NULL,
    hash       TEXT NOT NULL UNIQUE,
    scope      TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


@dataclass(frozen=True, slots=True)
class Row:
    slot: int
    session: bytes
    kind: str
    label: str
    username: str
    added_at: str
    record: dict[str, Any] | None
    record_at: float | None


class Store:
    """Small and synchronous: every call is one short local transaction."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=10)
        self._lock = threading.Lock()
        with self._lock:
            self._db.executescript(_SCHEMA)
            if "kind" not in {row[1] for row in self._db.execute("PRAGMA table_info(accounts)")}:
                self._db.execute("ALTER TABLE accounts ADD COLUMN kind TEXT NOT NULL DEFAULT 'session'")

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def data_version(self) -> int:
        """Changes when another process has written to the file."""
        with self._lock:
            return int(self._db.execute("PRAGMA data_version").fetchone()[0])

    # ── accounts ────────────────────────────────────────────────────────────

    def rows(self) -> list[Row]:
        with self._lock:
            found = self._db.execute(
                "SELECT slot, session, kind, label, username, added_at, record, record_at FROM accounts ORDER BY slot"
            ).fetchall()
        return [Row(r[0], bytes(r[1]), r[2], r[3], r[4], r[5], json.loads(r[6]) if r[6] else None, r[7]) for r in found]

    def row(self, slot: int) -> Row | None:
        return next((r for r in self.rows() if r.slot == slot), None)

    def free_slot(self) -> int | None:
        used = {r.slot for r in self.rows()}
        return next((slot for slot in SLOTS if slot not in used), None)

    def put(self, slot: int, session: bytes, username: str, label: str | None = None, kind: str = "session") -> None:
        """A new or replaced login. A replaced one keeps its label unless a new one is given, and keeps its last play
        when it is the same Spotify account."""
        if slot not in SLOTS:
            raise ValueError("slot must be 1 to 9")
        if kind not in KINDS:
            raise ValueError("unknown kind")
        with self._lock:
            self._db.execute(
                "INSERT INTO accounts (slot, session, kind, label, username, added_at) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (slot) DO UPDATE SET session = excluded.session, kind = excluded.kind, "
                "username = excluded.username, added_at = excluded.added_at, "
                "label = CASE WHEN ? IS NULL THEN accounts.label ELSE excluded.label END, "
                "record = CASE WHEN accounts.username = excluded.username THEN accounts.record END, "
                "record_at = CASE WHEN accounts.username = excluded.username THEN accounts.record_at END",
                (slot, session, kind, label or "", username, _now(), label),
            )

    def reseal(self, slot: int, session: bytes) -> None:
        self._run("UPDATE accounts SET session = ? WHERE slot = ?", session, slot)

    def set_label(self, slot: int, label: str) -> bool:
        return self._run("UPDATE accounts SET label = ? WHERE slot = ?", label, slot) == 1

    def set_username(self, slot: int, username: str) -> None:
        self._run("UPDATE accounts SET username = ? WHERE slot = ?", username, slot)

    def save_record(self, slot: int, record: dict[str, Any], at: float) -> None:
        self._run("UPDATE accounts SET record = ?, record_at = ? WHERE slot = ?",
                  json.dumps(record, separators=(",", ":")), at, slot)

    def delete(self, slot: int) -> bool:
        return self._run("DELETE FROM accounts WHERE slot = ?", slot) == 1

    # ── settings ────────────────────────────────────────────────────────────

    def setting(self, name: str) -> str:
        with self._lock:
            found = self._db.execute("SELECT value FROM settings WHERE name = ?", (name,)).fetchone()
        return found[0] if found else ""

    def set_setting(self, name: str, value: str) -> None:
        if value:
            self._run("INSERT INTO settings (name, value) VALUES (?, ?) "
                      "ON CONFLICT (name) DO UPDATE SET value = excluded.value", name, value)
        else:
            self._run("DELETE FROM settings WHERE name = ?", name)

    # ── API tokens ──────────────────────────────────────────────────────────

    def add_token(self, name: str, scope: str) -> str:
        """A new token. This is the only time its value exists outside its owner's hands: the table keeps a hash."""
        if scope not in SCOPES:
            raise ValueError("scope must be read or control")
        token = "now_" + secrets.token_urlsafe(32)
        self._run("INSERT INTO tokens (name, hash, scope, created_at) VALUES (?, ?, ?, ?)", name, _hash(token), scope, _now())
        return token

    def tokens(self) -> list[dict[str, Any]]:
        with self._lock:
            found = self._db.execute("SELECT id, name, scope, created_at FROM tokens ORDER BY id").fetchall()
        return [{"id": i, "name": n, "scope": s, "created_at": c} for i, n, s, c in found]

    def token_scope(self, token: str) -> str | None:
        with self._lock:
            found = self._db.execute("SELECT scope FROM tokens WHERE hash = ?", (_hash(token),)).fetchone()
        return found[0] if found else None

    def delete_token(self, token_id: int) -> bool:
        return self._run("DELETE FROM tokens WHERE id = ?", token_id) == 1

    def _run(self, sql: str, *values: Any) -> int:
        with self._lock:
            return self._db.execute(sql, values).rowcount


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _hash(token: str) -> str:
    # Tokens carry 256 random bits, so a plain hash is enough; the admin password uses scrypt (auth.py).
    return hashlib.sha256(token.encode()).hexdigest()
