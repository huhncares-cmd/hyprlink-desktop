"""Limits that keep one odd request, file, clock or command from doing more than it should."""

from __future__ import annotations

import ssl
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from hyprlink_desktop import security as sec
from hyprlink_desktop import server as srv
from hyprlink_desktop import sessions
from hyprlink_desktop.ai import approval, tools
from hyprlink_desktop.system import files as sys_files
from hyprlink_desktop.system import phone

from _base import IsolatedEnvTestCase
from test_security import pair_test_device
import test_security_hardening as _hardening


class RequestTests(IsolatedEnvTestCase):
    _raw_call = _hardening.SecurityHardeningTests._raw_call

    def test_thousands_of_brackets_and_long_names(self) -> None:
        server = srv.BridgeServer(("127.0.0.1", 0), sec.tls_context())
        self.port, self.ssl_ctx = server.server_address[1], ssl._create_unverified_context()
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with mock.patch.object(_hardening.json, "dumps", return_value="[" * 60000):
            code, _, _ = self._raw_call("POST", "/api/v1/auth/challenge", {})
        self.assertEqual(code, 401)
        code, _, _ = self._raw_call("POST", "/api/v1/auth/device", {"device_id": "x" * 50000})
        self.assertEqual(code, 401)
        self.assertLess(sec.qc.data_path("shell-audit.log").stat().st_size, 2000)

    def test_a_long_name_is_no_way_around_the_limit(self) -> None:
        limiter = sec.RateLimiter({"x": (2, 60.0)})
        for end in "ab":
            limiter.fail("x", device_id="i" * 5000 + end)
        self.assertTrue(limiter.blocked("x", device_id="i" * 5000 + "c"))
        self.assertLess(max(len(key[1]) for key in limiter._buckets), 200)


class ClockTests(IsolatedEnvTestCase):
    def test_setting_the_clock_back_keeps_nothing_open(self) -> None:
        phone_ = pair_test_device()
        vault, _ = sessions.create_vault_session(phone_["device_id"])
        now = time.time()
        for back in (0, -200):
            with mock.patch.object(sessions.time, "time", return_value=now + back):
                self.assertIsNotNone(sessions.verify_vault_session(vault))
        with mock.patch.object(sessions.time, "time", return_value=now - 86400):
            self.assertIsNone(sessions.verify_vault_session(vault))
            self.assertIsNone(sessions.verify_device_session(phone_["token"]))

    def test_nor_does_it_give_new_attempts(self) -> None:
        limiter = sec.RateLimiter({"x": (1, 60.0)})
        limiter.fail("x", ip="10.0.0.9")
        with mock.patch.object(sec.time, "time", return_value=time.time() + 86400):
            self.assertTrue(limiter.blocked("x", ip="10.0.0.9"))


class OpenTests(IsolatedEnvTestCase):
    def test_only_files_that_are_shown_or_played(self) -> None:
        with mock.patch.object(sys_files, "safe_user_path", side_effect=lambda p: Path(p)):
            for name, allowed in (("a.pdf", True), ("photo.JPG", True), ("film.mkv", True), ("notes.txt", True), ("backup.tar.gz", True),
                                  ("a.xht", False), ("a.xml", False), ("a.mht", False), ("a.so", False), ("a.html", False), ("a.svg", False),
                                  ("a.desktop", False), ("a.py", False), ("a.docm", False), ("a.blend", False), ("noending", False)):
                path = self.tmp / name
                path.write_text("x")
                self.assertEqual(sys_files.is_safe_open_target(str(path)), allowed, name)
            path = self.tmp / "tool.pdf"
            path.write_text("x")
            path.chmod(0o755)
            self.assertFalse(sys_files.is_safe_open_target(str(path)))


class CommandTests(IsolatedEnvTestCase):
    def _run(self, command: str) -> tuple[str, int]:
        with mock.patch.object(tools.ai_approval, "consume_proof", return_value=True):
            return tools.execute_system_command(command, approval=mock.Mock(spec=approval.ApprovalProof))

    def test_output_is_kept_as_before(self) -> None:
        self.assertEqual(self._run("echo out; echo err >&2; exit 3"), ("out\nerr", 3))
        self.assertEqual(self._run("true"), ("(no output)", 0))

    def test_endless_output_does_not_fill_the_memory(self) -> None:
        out = tools.tempfile.TemporaryFile()
        with mock.patch.object(tools, "_KEPT_OUTPUT", 5000):
            with mock.patch.object(tools.tempfile, "TemporaryFile", return_value=mock.MagicMock(__enter__=lambda s: out, __exit__=lambda *a: False)):
                text, code = self._run("head -c 80000000 /dev/zero | tr '\\0' x")
        self.addCleanup(out.close)
        self.assertEqual((code, len(text) < 4000, out.seek(0, 2)), (0, True, 5000))

    def test_a_window_left_open_does_not_hold_us(self) -> None:
        start = time.monotonic()
        text, code = self._run("(sleep 6; echo late) & echo started")
        self.assertEqual((text, code), ("started", 0))
        self.assertLess(time.monotonic() - start, 4)


class AdbTests(IsolatedEnvTestCase):
    def test_the_code_is_not_an_argument(self) -> None:
        with mock.patch.object(phone.shutil, "which", return_value="/usr/bin/adb"), mock.patch.object(phone, "_connect_wireless_adb_sync", return_value=""), \
                mock.patch.object(phone.qc, "run", return_value=mock.Mock(returncode=0, stdout="Enter pairing code: Successfully paired to 10.0.0.4:37000", stderr="")) as run:
            self.assertTrue(phone.pair_wireless_adb("10.0.0.4:37000", "482 913")["ok"])
        call = next(c for c in run.call_args_list if "pair" in c.args[0])
        self.assertEqual((call.args[0], call.kwargs["input"]), (["adb", "pair", "10.0.0.4:37000"], "482913\n"))


if __name__ == "__main__":
    unittest.main()
