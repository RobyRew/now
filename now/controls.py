"""Player commands: their names, their arguments, and the errors a caller can get.

Both sources (observer.py and webapi.py) take the same commands, so the API reads the same whichever way an account
was connected.
"""

from __future__ import annotations

import re
from typing import Any

ACTIONS: dict[str, str] = {
    "play": "Resume, or start `uri` (a Spotify link or URI: track, album, playlist, artist, episode).",
    "pause": "Pause.",
    "next": "Skip to the next track.",
    "previous": "Go back to the previous track.",
    "seek": "Jump to `position_ms`.",
    "volume": "Set the volume to `percent` (0 to 100).",
    "shuffle": "Turn shuffle on or off with `on`.",
    "repeat": "Set repeat to `mode`: off, context or track.",
    "transfer": "Move playback to `device`, a device id from GET /api/player.",
    "queue": "Add `uri` (a track or episode) to the queue.",
}

_LINK = re.compile(r"https://open\.spotify\.com/(?:intl-[a-z-]+/)?(track|album|playlist|artist|episode|show)/([A-Za-z0-9]{10,40})(?:[?#].*)?")
_URI = re.compile(r"spotify:(track|album|playlist|artist|episode|show):([A-Za-z0-9]{10,40})")
_DEVICE = re.compile(r"[A-Za-z0-9_-]{8,80}")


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

    match action:
        case "play":
            return {"uri": uri_of(body["uri"])} if body.get("uri") else {}
        case "pause" | "next" | "previous":
            return {}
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
            device = body.get("device")
            if not isinstance(device, str) or not _DEVICE.fullmatch(device):
                raise ControlError("invalid_device", 400)
            return {"device": device}
        case "queue":
            uri = uri_of(body.get("uri"))
            if uri.split(":")[1] not in ("track", "episode"):
                raise ControlError("invalid_uri", 400)
            return {"uri": uri}
    raise ControlError("unknown_action", 404)
