"""Player commands: their names, their arguments, and the errors a caller can get.

Both sources (observer.py and webapi.py) take the same commands, so the API reads the same whichever way an account
was connected.
"""

from __future__ import annotations

import re
from typing import Any

ACTIONS: dict[str, str] = {
    "play": "Resume, or start `uri` (a Spotify link or URI: track, album, playlist, artist, episode, or spotify:collection:tracks "
            "for Liked Songs). `track` picks the song to start with inside an album or a playlist, `position_ms` where in it, and "
            "`device` where to play when nothing is active.",
    "pause": "Pause.",
    "toggle": "Pause when playing, resume when paused.",
    "next": "Skip to the next track.",
    "previous": "Go back to the previous track.",
    "restart": "Back to the start of the song.",
    "seek": "Jump to `position_ms`.",
    "volume": "Set the volume to `percent` (0 to 100).",
    "shuffle": "Turn shuffle on or off with `on`.",
    "repeat": "Set repeat to `mode`: off, context or track.",
    "transfer": "Move playback to `device`, a device id from GET /api/player.",
    "queue": "Add `uri` (a track or episode) to the queue.",
    "unqueue": "Take one upcoming song out: its `uid` from GET /api/player.",
    "arrange-queue": "Put the upcoming songs in the order of `uids`; the ones left out follow in their old order.",
    "clear-queue": "Take out everything that was added by hand. The album or playlist goes on.",
    "sleep": "Pause after `seconds`; 0 cancels. The timer runs in the service and ends when the account reconnects.",
}
LIKED = "spotify:collection:tracks"

_LINK = re.compile(r"https://open\.spotify\.com/(?:intl-[a-z-]+/)?(track|album|playlist|artist|episode|show)/([A-Za-z0-9]{10,40})(?:[?#].*)?")
_URI = re.compile(r"spotify:(track|album|playlist|artist|episode|show):([A-Za-z0-9]{10,40})")
_LIKED = re.compile(r"https://open\.spotify\.com/collection/tracks/?(?:[?#].*)?|spotify:collection(?::tracks)?|spotify:user:[^:]{1,80}:collection")
_DEVICE = re.compile(r"[A-Za-z0-9_-]{8,80}")
_UID = re.compile(r"[A-Za-z0-9_-]{1,80}")
UIDS_MAX = 100


class ControlError(Exception):
    """A command that was not carried out. `code` is what the API answers with."""

    def __init__(self, code: str, status: int = 409) -> None:
        super().__init__(code)
        self.code, self.status = code, status


def uri_of(text: object) -> str:
    """A Spotify URI from a URI or an open.spotify.com link."""
    match = isinstance(text, str) and (_LINK.fullmatch(text.strip()) or _URI.fullmatch(text.strip()))
    if not match:
        raise ControlError("invalid_uri", 400)
    return f"spotify:{match[1]}:{match[2]}"


def arguments(action: str, body: dict[str, Any]) -> dict[str, Any]:
    """The checked arguments of a command; ControlError when one is missing or malformed."""

    def whole(name: str, low: int, high: int) -> int:
        value = body.get(name)
        if type(value) is not int or not low <= value <= high:
            raise ControlError(f"invalid_{name}", 400)
        return value

    def device() -> str:
        value = body.get("device")
        if not isinstance(value, str) or not _DEVICE.fullmatch(value):
            raise ControlError("invalid_device", 400)
        return value

    match action:
        case "play":
            found: dict[str, Any] = {"device": device()} if body.get("device") else {}
            if not body.get("uri"):
                return found
            found["uri"] = LIKED if isinstance(body["uri"], str) and _LIKED.fullmatch(body["uri"].strip()) else uri_of(body["uri"])
            if body.get("position_ms") is not None:
                found["position_ms"] = whole("position_ms", 0, 86_400_000)
            if body.get("track"):
                found["track"] = uri_of(body["track"])
                if not found["track"].startswith("spotify:track:") or found["uri"].split(":")[1] in ("track", "episode"):
                    raise ControlError("invalid_track", 400)
            return found
        case "pause" | "toggle" | "next" | "previous" | "restart" | "clear-queue":
            return {}
        case "unqueue" | "arrange-queue":
            given = [body.get("uid")] if action == "unqueue" else body.get("uids")
            if not isinstance(given, list) or not 1 <= len(given) <= UIDS_MAX or not all(isinstance(u, str) and _UID.fullmatch(u) for u in given):
                raise ControlError("invalid_uid" if action == "unqueue" else "invalid_uids", 400)
            return {"uids": list(dict.fromkeys(given))}
        case "sleep":
            return {"seconds": whole("seconds", 0, 86_400)}
        case "seek":
            return {"position_ms": whole("position_ms", 0, 86_400_000)}
        case "volume":
            return {"percent": whole("percent", 0, 100)}
        case "shuffle":
            if type(body.get("on")) is not bool:
                raise ControlError("invalid_on", 400)
            return {"on": body["on"]}
        case "repeat":
            if body.get("mode") not in ("off", "context", "track"):
                raise ControlError("invalid_mode", 400)
            return {"mode": body["mode"]}
        case "transfer":
            return {"device": device()}
        case "queue":
            uri = uri_of(body.get("uri"))
            if uri.split(":")[1] not in ("track", "episode"):
                raise ControlError("invalid_uri", 400)
            return {"uri": uri}
    raise ControlError("unknown_action", 404)
