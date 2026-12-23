"""CLI: subcommand translation and local fallbacks when the daemon is not reachable."""

from __future__ import annotations

import contextlib
import io
import json
import unittest
from pathlib import Path
from unittest import mock

from _base import IsolatedEnvTestCase

from hyprlink_desktop import cli


def _run(argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cli.main(argv)
    out = buf.getvalue().strip()
    return json.loads(out) if out.startswith("{") else out


class TranslateTests(unittest.TestCase):
    def test_subcommands(self):
        t = cli._translate_subcommand
        cases = {
            ("status",): ["--info"],
            ("logout-all",): ["--logout-all"],
            ("pair", "approve", "r1"): ["--pair-approve", "r1"],
            ("pair", "approve"): ["--pair-requests"],
            ("pair", "qr"): ["--pair-qr"],
            ("devices", "revoke", "d1"): ["--vault-revoke", "d1"],
            ("devices", "revoke-all"): ["--vault-revoke-all"],
            ("devices",): ["--vault-devices"],
            ("phone", "share", "/tmp/x", "extra"): ["--phone-share-file", "/tmp/x"],
            ("adb", "pair", "1.2.3.4:5", "123456"): ["--adb-pair", "1.2.3.4:5", "123456"],
            ("adb", "pair", "1.2.3.4:5"): ["--adb-pair-services"],
            ("clipboard", "pin", "c1"): ["--clipboard-pin", "c1"],
            ("ai", "bogus"): ["--info"],
            ("--info",): ["--info"],
            ("unknown-cmd",): ["unknown-cmd"],
        }
        for argv, want in cases.items():
            self.assertEqual(t(list(argv)), want, argv)

    def test_every_translation_parses(self):
        p = cli._build_parser()
        for argv in (["status"], ["pair", "deny", "x"], ["devices", "revoke", "d"], ["clipboard", "clear"], ["ai", "on"]):
            p.parse_args(cli._translate_subcommand(argv))


class CliFallbackTests(IsolatedEnvTestCase):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(cli.srv, "bridge_info", return_value={"ok": True, "running": False})
        p.start()
        self.addCleanup(p.stop)

    def test_logout_all_falls_back_to_local_revocation(self):
        with mock.patch.object(cli.srv, "local_api_post", return_value=None), \
                mock.patch.object(cli.sec, "logout_all_sessions") as local:
            _run(["logout-all"])
        local.assert_called_once()

    def test_logout_all_uses_daemon_when_reachable(self):
        with mock.patch.object(cli.srv, "local_api_post", return_value={"ok": True}) as post, \
                mock.patch.object(cli.sec, "logout_all_sessions") as local:
            _run(["logout-all"])
        post.assert_called_once_with("/api/v1/auth/logout", {"everywhere": True})
        local.assert_not_called()

    def test_revoke_falls_back_locally(self):
        with mock.patch.object(cli.srv, "local_api_post", return_value={"ok": False}), \
                mock.patch.object(cli.sec, "revoke_devices", return_value=1) as rev:
            res = _run(["devices", "revoke", "dev-1"])
        rev.assert_called_once_with("dev-1")
        self.assertEqual(res["removed"], 1)

    def test_lock_falls_back_locally(self):
        with mock.patch.object(cli.srv, "local_api_post", return_value=None), \
                mock.patch.object(cli.sec, "lock_all_vaults", return_value=2) as lock:
            res = _run(["--vault-lock"])
        lock.assert_called_once()
        self.assertEqual(res["locked"], 2)

    def test_pair_approve_decides_dismisses_and_audits(self):
        with mock.patch.object(cli.sec, "decide_pair_request", return_value={"ok": True}) as decide, \
                mock.patch.object(cli.desk, "dismiss_pair_notification") as dismiss, \
                mock.patch.object(cli.sec, "audit") as audit, \
                mock.patch.object(cli, "_phone_bundle", side_effect=lambda extra=None, message="": {"ok": True, **(extra or {})}):
            _run(["pair", "approve", "req-1"])
        decide.assert_called_once_with("req-1", approve=True)
        dismiss.assert_called_once_with("req-1")
        audit.assert_called_once_with("desktop", "PAIR_APPROVED", "req-1")

    def test_pair_qr_prints_json_when_not_a_tty(self):
        res = _run(["pair", "qr"])
        self.assertTrue(res["uri"].startswith("hyprlink://"))

    def test_module_path_points_to_the_package(self):
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            cli.main(["--module-path"])
        self.assertTrue((Path(buf.getvalue().strip()) / "hyprlink_desktop" / "ai_agent.py").is_file())

    def test_phone_status_names_the_file_with_the_assistant_switch(self):
        with mock.patch.object(cli.desk, "phone_status", return_value={"ok": True}):
            path = Path(_run(["--phone-status"])["ai_switch_file"])
        for enabled in (True, False):
            cli.config.set_ai_enabled(enabled)
            self.assertIs(json.loads(path.read_text())["ai_enabled"], enabled)

    def test_version(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stdout(io.StringIO()) as buf:
            cli.main(["--version"])
        self.assertIn("hyprlink-desktop", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
