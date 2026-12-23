"""python -m now: the `now` command; without arguments, the service on one uvicorn worker (the watchers live in it)."""

from __future__ import annotations

import asyncio
import logging
import sys

import uvicorn

from . import logs
from .auth import Auth
from .config import ConfigError, Settings
from .crypto import Sealer
from .hub import Hub
from .store import Store
from .web import create_app


def serve() -> None:
    logs.setup()
    log = logging.getLogger("now")
    try:
        settings = Settings.from_env()
    except ConfigError as error:
        sys.exit(f"now: {error}")
    store = Store(settings.data_dir / "now.db")
    auth = Auth(settings, store)
    hub = Hub(store, Sealer(settings.key, settings.previous_key), controls=auth.enabled,
              env_sessions=settings.env_sessions, env_names=settings.env_names)

    async def closed() -> None:
        await asyncio.to_thread(store.close)

    app = create_app(settings, store, hub, auth, on_close=closed)
    log.info("listening on port %d: %s", settings.port, settings.public_url or f"http://localhost:{settings.port}")
    if not store.rows() and not settings.env_sessions:
        log.info("no Spotify account yet. Connect one with: docker exec -it <container> now add%s",
                 ", or on /admin" if auth.enabled else "")
    uvicorn.run(
        app,
        host=settings.host,
        port=settings.port,
        log_config=None,
        access_log=False,
        proxy_headers=False,
        server_header=False,
        workers=1,
        timeout_graceful_shutdown=3,  # live listeners (/api/events) never finish by themselves
    )


if __name__ == "__main__":
    from .cli import main

    main()
