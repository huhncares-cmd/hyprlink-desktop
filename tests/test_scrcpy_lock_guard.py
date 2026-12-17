"""scrcpy mirror: keeps the phone awake only while mirroring and never outlives the desktop lock."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from hyprlink_desktop.system import phone

from _base import IsolatedEnvTestCase


class LaunchGuardTests(IsolatedEnvTestCase):
    def test_refuses_while_desktop_is_locked(self) -> None:
        with mock.patch.object(phone.shutil, "which", return_value="/usr/bin/scrcpy"), \
                mock.patch.object(phone, "_desktop_locked", return_value=True), \
                mock.patch.object(phone, "_ensure_adb_serial") as serial, \
                mock.patch.object(phone.subprocess, "Popen") as popen:
            res = phone.launch_scrcpy()
        self.assertFalse(res["ok"])
        serial.assert_not_called()
        popen.assert_not_called()

    def test_passes_bounded_timeout_and_untrusted_values_as_arguments(self) -> None:
        with mock.patch.object(phone.shutil, "which", return_value="/usr/bin/scrcpy"), \
                mock.patch.object(phone, "_desktop_locked", return_value=False), \
                mock.patch.object(phone, "_ensure_adb_serial", return_value="dev:5555"), \
                mock.patch.object(phone, "phone_status", return_value={"ok": True}), \
                mock.patch.object(phone.subprocess, "Popen") as popen:
            phone.launch_scrcpy("com.example.app", "Evil $(id)")
        argv = popen.call_args.args[0]
        self.assertEqual(argv[:3], ["sh", "-c", phone._SCRCPY_SCRIPT])
        self.assertEqual(argv[4:], ["dev:5555", "HyprLink · Evil $(id)", "com.example.app", "app", str(phone.SCRCPY_SCREEN_OFF_TIMEOUT)])
        self.assertLessEqual(phone.SCRCPY_SCREEN_OFF_TIMEOUT, 3600)

    def test_desktop_locked_detects_hyprlock_and_logind(self) -> None:
        ok = subprocess.CompletedProcess([], 0, "1234\n", "")
        missing = subprocess.CompletedProcess([], 1, "", "")
        with mock.patch.object(phone.qc, "run", side_effect=[ok]):
            self.assertTrue(phone._desktop_locked())
        with mock.patch.object(phone.qc, "run", side_effect=[missing, subprocess.CompletedProcess([], 0, "yes\n", "")]):
            self.assertTrue(phone._desktop_locked())
        with mock.patch.object(phone.qc, "run", side_effect=[missing, subprocess.CompletedProcess([], 0, "no\n", "")]):
            self.assertFalse(phone._desktop_locked())


@unittest.skipUnless(shutil.which("sh"), "needs sh")
class MirrorScriptTests(unittest.TestCase):
    """Runs the real launcher script against stub adb/scrcpy/pidof/loginctl binaries."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        self.log = self.dir / "scrcpy.log"
        self.lock_flag = self.dir / "locked"
        self._stub("scrcpy", f'echo "$*" >> "{self.log}"; trap "echo TERM >> {self.log}; exit 0" TERM; while :; do sleep 0.1; done')
        self._stub("adb", "exit 0")
        self._stub("pidof", f'[ -e "{self.lock_flag}" ]')
        self._stub("loginctl", "echo no")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _stub(self, name: str, body: str) -> None:
        path = self.bin / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)

    def test_mirror_is_closed_when_desktop_locks(self) -> None:
        env = dict(os.environ, PATH=f"{self.bin}:{os.environ.get('PATH', '')}")
        proc = subprocess.Popen(
            ["sh", "-c", phone._SCRCPY_SCRIPT, "_", "dev:5555", "HyprLink · Phone", "", "", "600"],
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        try:
            time.sleep(1)
            self.assertIsNone(proc.poll(), "mirror must keep running while the desktop is unlocked")
            self.lock_flag.touch()
            self.assertEqual(proc.wait(timeout=10), 0)
        finally:
            if proc.poll() is None:
                proc.kill()
        log = self.log.read_text()
        self.assertIn("--power-off-on-close", log)
        self.assertIn("--screen-off-timeout=600", log)
        self.assertIn("TERM", log)
        self.assertEqual(log.count("-s dev:5555"), 1, "no fallback relaunch after the lock")


if __name__ == "__main__":
    unittest.main()
