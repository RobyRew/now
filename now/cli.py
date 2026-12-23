"""The `now` command: `docker exec -it now now add` and friends.

It writes to the same file the service reads; the running service notices within a couple of seconds.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import sys
import urllib.parse
import urllib.request

from . import __version__, webapi
from .auth import PASSWORD_SETTING, hash_password
from .config import PASSWORD_MIN, ConfigError, Settings
from .crypto import Sealer
from .hub import SessionCheckFailed, SessionRefused, check_session, clean_label, cookie_from
from .observer import close_quietly
from .store import Store

APP_REDIRECT = "http://127.0.0.1:8898/callback"

SESSION_STEPS = """
1. Open a private window, go to https://open.spotify.com and log in to the account.
2. Open the developer tools (F12, or Cmd+Option+I on a Mac) and find the cookies of open.spotify.com:
     Chrome, Edge, Brave   Application > Cookies
     Firefox, Safari       Storage > Cookies   (Safari: first turn on Settings > Advanced > web developer features)
3. Copy the value of the cookie named sp_dc and paste it below. It stays hidden.
4. Close the private window without logging out. Logging out ends that session.
"""

APP_STEPS = f"""
1. Open https://developer.spotify.com/dashboard and create an app (the account that owns it needs Premium).
2. As its redirect URI, enter exactly:  {APP_REDIRECT}
3. Under "Which API/SDKs", tick Web API. For somebody else's account, add them under User Management.
4. Copy the app's Client ID.
"""


class Stop(Exception):
    """Ends the command with a message."""


def ask(question: str, *, hidden: bool = False) -> str:
    """A line from the terminal, or from a pipe (`echo "$SP_DC" | now add`)."""
    if not sys.stdin.isatty():
        return sys.stdin.readline().strip()
    return (getpass.getpass if hidden else input)(question).strip()


def is_login(settings: Settings, store: Store) -> bool:
    return bool(settings.admin_password or settings.oidc or store.setting(PASSWORD_SETTING))


def running(settings: Settings) -> dict[str, object] | None:
    """What the service on this machine says about itself, when it runs."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{settings.port}/api", timeout=3) as response:
            found = json.loads(response.read())
        return found if isinstance(found, dict) and found.get("name") == "now" else None
    except (OSError, ValueError):
        return None


def add(args: argparse.Namespace, settings: Settings, store: Store) -> None:
    slot = args.account or None
    login = _app_login(settings, control=is_login(settings, store)) if args.app else _session_login()
    kind, secret, username = asyncio.run(login)
    if slot is None:
        slot = next((r.slot for r in store.rows() if username and r.username == username), None) or store.free_slot()
    if slot is None:
        raise Stop("All 9 places are taken. Remove one first: now remove <number>")
    label = clean_label(args.name) if args.name else None
    if label is None and sys.stdin.isatty():
        label = clean_label(ask(f"Name to show on the page [{username}]: ")) or None
    store.put(slot, Sealer(settings.key, settings.previous_key).seal(secret, slot), username, label, kind)
    print(f"\nSaved as account {slot}: {label or username}")
    if running(settings):
        print(f"The running service picks it up in a moment. See it at {settings.public_url or f'http://localhost:{settings.port}'}")
    else:
        print("The service isn't running here; it will use this account when it starts.")


async def _session_login() -> tuple[str, str, str]:
    if sys.stdin.isatty():
        print(SESSION_STEPS)
    cookie = cookie_from(ask("sp_dc: ", hidden=True))
    if cookie is None:
        raise Stop("That doesn't look like an sp_dc value. Copy only the cookie's value.")
    print("Asking Spotify whose session it is...")
    try:
        client, username = await check_session(cookie)
    except SessionRefused:
        raise Stop("Spotify didn't accept that session. Log in again in a private window and copy sp_dc again.") from None
    except SessionCheckFailed as error:
        raise Stop(f"Spotify couldn't be reached ({error.args[0]}). Try again in a minute.") from None
    await close_quietly(client)
    return "session", cookie, username


async def _app_login(settings: Settings, *, control: bool) -> tuple[str, str, str]:
    client_id = settings.spotify_client_id
    if not client_id:
        print(APP_STEPS)
        client_id = ask("Client ID: ")
    if not (len(client_id) == 32 and client_id.isalnum()):
        raise Stop("A Client ID is 32 letters and digits.")
    verifier, challenge = webapi.pkce()
    state = webapi.secrets.token_urlsafe(16)
    print("\nOpen this address, log in and agree:\n\n  "
          + webapi.authorize_url(client_id, APP_REDIRECT, state, challenge, control=control)
          + "\n\nYour browser then goes to a page that can't load. That's expected: copy that page's whole address.")
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(ask("Address: ")).query))
    if query.get("state") != state or not query.get("code"):
        raise Stop("That address doesn't belong to this sign-in. Run the command again.")
    try:
        async with webapi.client() as http:
            login, username = await webapi.exchange(http, client_id, query["code"], APP_REDIRECT, verifier)
    except webapi.AppError as error:
        if error.args[0] == "not_added_to_the_app":
            raise Stop("Spotify says this account isn't allowed to use the app: add it under User Management.") from None
        raise Stop(f"Spotify didn't complete the sign-in ({error.args[0]}).") from None
    return "app", login.dump(), username


def accounts(_: argparse.Namespace, settings: Settings, store: Store) -> None:
    rows = store.rows()
    if not rows:
        print("No Spotify account yet. Add one: now add")
    for row in rows:
        how = "Spotify app" if row.kind == "app" else "web session"
        print(f"{row.slot}  {row.label or row.username or '(name not known yet)':28} {how:12} added {row.added_at[:10]}")


def rename(args: argparse.Namespace, _: Settings, store: Store) -> None:
    if not store.set_label(args.account, clean_label(args.name)):
        raise Stop(f"There is no account {args.account}.")
    print("Renamed.")


def remove(args: argparse.Namespace, _: Settings, store: Store) -> None:
    if not store.delete(args.account):
        raise Stop(f"There is no account {args.account}.")
    print("Removed, with its saved login.")


def password(args: argparse.Namespace, settings: Settings, store: Store) -> None:
    if args.off:
        store.set_setting(PASSWORD_SETTING, "")
        print("Password removed. Restart the service; without a login it is read-only.")
        return
    first = ask(f"New admin password ({PASSWORD_MIN}+ characters): ", hidden=True)
    if len(first) < PASSWORD_MIN:
        raise Stop(f"Use at least {PASSWORD_MIN} characters.")
    if sys.stdin.isatty() and ask("Again: ", hidden=True) != first:
        raise Stop("The two didn't match.")
    was_login = is_login(settings, store)
    store.set_setting(PASSWORD_SETTING, hash_password(first))
    print("Password changed; sessions made with the old one have ended." if was_login else
          "Password set. Restart the service to switch on /admin and the player: docker restart now")


def token(args: argparse.Namespace, settings: Settings, store: Store) -> None:
    if args.remove:
        if not store.delete_token(args.remove):
            raise Stop(f"There is no token {args.remove}.")
        print("Removed.")
    elif args.name:
        if not is_login(settings, store):
            raise Stop("This install is read-only: its API needs no token. Set a password first: now password")
        value = store.add_token(clean_label(args.name), "read" if args.read else "control")
        print(f"{value}\n\nThis is the only time it is shown.", file=sys.stderr if not sys.stdout.isatty() else sys.stdout)
        if not sys.stdout.isatty():
            print(value)
    else:
        for found in store.tokens():
            print(f"{found['id']}  {found['name']:28} {found['scope']:8} made {found['created_at'][:10]}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="now", description="Your own Spotify API and page.")
    parser.add_argument("--version", action="version", version=f"now {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="command")
    commands.add_parser("serve", help="run the service (what the container does)")
    found = commands.add_parser("add", help="connect a Spotify account")
    found.add_argument("--name", help="name to show on the page")
    found.add_argument("--account", type=int, choices=range(1, 10), metavar="N", help="replace account N instead of adding")
    found.add_argument("--app", action="store_true", help="sign in through your own Spotify app instead (official, needs Premium)")
    found.set_defaults(run=add)
    commands.add_parser("accounts", help="list the connected accounts").set_defaults(run=accounts)
    found = commands.add_parser("rename", help="change the name an account shows")
    found.add_argument("account", type=int)
    found.add_argument("name")
    found.set_defaults(run=rename)
    found = commands.add_parser("remove", help="remove an account and its saved login")
    found.add_argument("account", type=int)
    found.set_defaults(run=remove)
    found = commands.add_parser("password", help="set the admin password: switches on /admin and the player")
    found.add_argument("--off", action="store_true", help="remove it: back to read-only")
    found.set_defaults(run=password)
    found = commands.add_parser("token", help="make an API token for the player; without a name, list them")
    found.add_argument("name", nargs="?")
    found.add_argument("--read", action="store_true", help="may read the player but not control it")
    found.add_argument("--remove", type=int, metavar="ID", help="remove a token")
    found.set_defaults(run=token)
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    if args.command in (None, "serve"):
        from .__main__ import serve

        serve()
        return
    try:
        settings = Settings.from_env()
        store = Store(settings.data_dir / "now.db")
        try:
            args.run(args, settings, store)
        finally:
            store.close()
    except (Stop, ConfigError) as error:
        sys.exit(str(error))
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nStopped, nothing changed.")
