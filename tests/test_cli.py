"""The `now` command, with its answers typed through a pipe."""

from __future__ import annotations

import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from now import cli
from now.auth import PASSWORD_SETTING
from now.store import Store
from tests.fakes import EXPIRED, GOOD, fake_sign_in, fake_username


class CliTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def run_now(self, *args: str, typed: str = "") -> str:
        async def check(cookie: str) -> tuple[object, str]:
            return await cli_check(cookie, fake_sign_in, fake_username)

        cli_check = cli.check_session
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"DATA_DIR": self.dir.name, "PORT": "1"}, clear=True), mock.patch("sys.stdin", io.StringIO(typed)), \
                mock.patch("now.cli.check_session", check), redirect_stdout(out):
            cli.main(list(args))
        return out.getvalue()

    def test_adding_naming_and_removing(self) -> None:
        self.assertIn("now add", self.run_now("accounts"))
        self.assertIn("Saved as account 1: Me", self.run_now("add", "--name", "Me", typed=GOOD + "\n"))
        self.assertNotIn(GOOD.encode(), (Path(self.dir.name) / "now.db").read_bytes())
        self.assertIn("Saved as account 1", self.run_now("add", typed=f"sp_dc={GOOD}\n"))  # the same account again
        self.run_now("rename", "1", "Kitchen")
        self.assertIn("Kitchen", self.run_now("accounts"))
        self.assertIn("Removed", self.run_now("remove", "1"))
        for typed, message in (("nope\n", "doesn't look like"), (EXPIRED + "\n", "didn't accept")):
            with self.assertRaisesRegex(SystemExit, message):
                self.run_now("add", typed=typed)

    def test_password_and_tokens(self) -> None:
        with self.assertRaisesRegex(SystemExit, "read-only"):
            self.run_now("token", "Shortcut")
        with self.assertRaisesRegex(SystemExit, "at least"):
            self.run_now("password", typed="short\n")
        self.assertIn("Restart", self.run_now("password", typed="a long password\n"))
        token = self.run_now("token", "Shortcut").strip().splitlines()[0]
        store = Store(Path(self.dir.name) / "now.db")
        self.addCleanup(store.close)
        self.assertEqual(store.token_scope(token), "control")
        self.assertNotIn("a long password", store.setting(PASSWORD_SETTING))
        self.assertIn("Shortcut", self.run_now("token"))
        self.assertIn("Password removed", self.run_now("password", "--off"))


if __name__ == "__main__":
    unittest.main()
