"""What released apps and shells rely on. Their versions stay in use for a long time (F-Droid, AUR,
GitHub are never updated together), so none of it may disappear or change its type.

A failure here means: this change breaks versions people have installed. Keep the old way working
next to the new one. If that is impossible, raise AUTH_PROTOCOL and MIN_APP_VERSION in version.py, so
that both sides say so at every start, and only then change data/compat.json.

After a release, `python3 tests/test_compat.py --add` adds what is new. It never removes anything.
"""

from __future__ import annotations

import contextlib
import io
import json
import ssl
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

from hyprlink_desktop import cli, config, updates
from hyprlink_desktop import common as qc
from hyprlink_desktop import security as sec
from hyprlink_desktop import server as srv
from hyprlink_desktop.version import AUTH_PROTOCOL, MIN_APP_VERSION

from _base import IsolatedEnvTestCase
from test_security import pair_test_device
import test_security_hardening as _hardening

FILE = Path(__file__).parent / "data" / "compat.json"
KNOWN = json.loads(FILE.read_text(encoding="utf-8"))
ASKED = ["health", "live", "status", "media", "clipboard", "files", "windows", "system", "display", "macros", "memory", "sessions", "vault/state"]


def shape(value: object, depth: int = 2) -> object:
    """The names in an answer and the kind of their values."""
    if isinstance(value, dict):
        return {k: shape(v, depth - 1) for k, v in value.items()} if depth else "object"
    if value is None:
        return "nothing"
    return {bool: "yes or no", int: "number", float: "number", str: "text", list: "list"}[type(value)]


def broken(old: object, new: object, path: str) -> list[str]:
    if isinstance(old, dict):
        if not isinstance(new, dict):
            return [] if new in ("object", "nothing") else [f"{path} is {new} now"]
        return [p for k, v in old.items() for p in (broken(v, new[k], f"{path}.{k}") if k in new else [f"{path}.{k} is gone"])]
    if "nothing" in (old, new) or old == new or (old == "object" and isinstance(new, dict)):
        return []
    return [f"{path} was {old}, is {new if isinstance(new, str) else 'object'} now"]


class CompatTests(IsolatedEnvTestCase):
    _raw_call = _hardening.SecurityHardeningTests._raw_call
    _call = _hardening.SecurityHardeningTests._call

    def answers(self) -> dict:
        config.set_ai_enabled(True)
        server = srv.BridgeServer(("127.0.0.1", 0), sec.tls_context())
        self.port, self.ssl_ctx = server.server_address[1], ssl._create_unverified_context()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        pair_test_device("Phone", "10.0.0.31")
        token = sec.create_local_token(ttl=120)
        out = {name: shape(self._call("GET", f"/api/v1/{name}", token=token)[1]) for name in ASKED}
        for option in ("--phone-status", "--clipboard-list"):
            text = io.StringIO()
            with contextlib.redirect_stdout(text), mock.patch.object(sys, "argv", ["hyprlink", option]):
                cli.main()
            out[option] = shape(json.loads(text.getvalue()))
        return out

    def test_every_route_of_released_apps_is_still_there(self):
        have = {f"{method} {path}" for method, path in srv.ROUTES}
        self.assertEqual(set(KNOWN["routes"]) - have, set())

    def test_every_option_of_released_shells_is_still_there(self):
        have = {o for action in cli._build_parser()._actions for o in action.option_strings}
        self.assertEqual(set(KNOWN["options"]) - have, set())
        self.assertEqual(cli._translate_subcommand(["gui", "--page", "settings"]), ["--gui", "--page", "settings"])

    def test_answers_keep_their_fields(self):
        now = self.answers()
        self.assertEqual([p for name, old in KNOWN["answers"].items() for p in broken(old, now[name], name)], [])
        self.assertGreater(len(KNOWN["answers"]["live"]), 8)

    def test_a_break_is_a_decision_and_never_an_accident(self):
        self.assertEqual((AUTH_PROTOCOL, MIN_APP_VERSION), (KNOWN["auth_protocol"], KNOWN["min_app_version"]))

    def test_a_removed_or_changed_field_is_noticed(self):
        old = {"a": "text", "b": {"c": "number"}, "d": "list"}
        self.assertEqual(broken(old, {"a": "text", "b": {"c": "number", "new": "text"}, "d": "nothing", "more": "text"}, "x"), [])
        self.assertEqual(broken(old, {"a": "number", "b": {}, "d": "list"}, "x"), ["x.a was text, is number now", "x.b.c is gone"])

    def test_every_start_names_phones_with_an_app_that_is_too_old(self):
        phone, other = pair_test_device("Pixel", "10.0.0.31"), pair_test_device("Tablet", "10.0.0.32")
        seen = {phone["device_id"]: {"version": "2.2.9"}, other["device_id"]: {"version": MIN_APP_VERSION}}
        with mock.patch.object(qc, "notify") as notify, mock.patch.object(srv.desk, "phone_app_versions", return_value=seen):
            srv.warn_outdated_phones()
            srv.warn_outdated_phones()
        self.assertEqual([c.args for c in notify.call_args_list], [("The app on Pixel is outdated", f"Version 2.2.9 is installed, this PC requires {MIN_APP_VERSION} or newer.")] * 2)
        self.assertTrue(updates.is_important({"auth_protocol": AUTH_PROTOCOL + 1}))


def add_new() -> None:
    def joined(old: object, new: object) -> object:
        if isinstance(old, dict) and isinstance(new, dict):
            return {**{k: joined(v, new.get(k, v)) for k, v in old.items()}, **{k: v for k, v in new.items() if k not in old}}
        return new if old == "nothing" else old

    case = CompatTests("answers")
    case.setUp()
    try:
        KNOWN["answers"] = joined(KNOWN["answers"], case.answers())
    finally:
        case.doCleanups()
        case.tearDown()
    FILE.write_text(json.dumps(KNOWN, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    if "--add" in sys.argv:
        add_new()
    else:
        unittest.main()
