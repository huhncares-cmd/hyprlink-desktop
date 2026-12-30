"""Remote kill_process must never hit the bridge itself, hyprlock or the session processes."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
import unittest
from pathlib import Path
from unittest import mock

from hyprlink_desktop.routes import control as control_routes

from _base import IsolatedEnvTestCase


class _Req:
    def __init__(self, body: dict, vault: bool = True):
        self.body = body
        self.ip = "10.0.0.7"
        self.auth = mock.Mock(vault_unlocked=vault)

    def b(self, key, default=None):
        return self.body.get(key, default)


class KillProcessTests(IsolatedEnvTestCase):
    def setUp(self) -> None:
        super().setUp()
        for name in ("hypr_windows", "top_processes"):
            p = mock.patch.object(control_routes.desk, name, return_value=[])
            p.start()
            self.addCleanup(p.stop)
        self.procs: list[subprocess.Popen] = []

    def tearDown(self) -> None:
        for proc in self.procs:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=5)
        super().tearDown()

    def _spawn(self, exe_name: str = "sleep") -> subprocess.Popen:
        exe = shutil.which("sleep")
        assert exe
        if exe_name != "sleep":
            copy = self.tmp / exe_name
            shutil.copy(exe, copy)
            exe = str(copy)
        proc = subprocess.Popen([exe, "30"])
        self.procs.append(proc)
        # Popen returns a moment before the kernel gives the process its new name.
        until = time.monotonic() + 5
        while Path(f"/proc/{proc.pid}/comm").read_text().strip() != exe_name and time.monotonic() < until:
            time.sleep(0.01)
        return proc

    def _kill(self, pid: int, vault: bool = True):
        return control_routes.window_action(_Req({"action": "kill_process", "pid": pid}, vault=vault))

    def test_regular_user_process_is_terminated(self):
        proc = self._spawn()
        res = self._kill(proc.pid)
        self.assertTrue(res["ok"])
        self.assertEqual(proc.wait(timeout=5), -15)

    def test_bridge_daemon_and_parent_are_protected(self):
        for pid in (os.getpid(), os.getppid()):
            with self.subTest(pid=pid):
                code, body = self._kill(pid)
                self.assertEqual(code, 403)
                self.assertFalse(body["ok"])

    def test_hyprlock_and_compositor_are_protected(self):
        for name in ("hyprlock", "Hyprland"):
            with self.subTest(name):
                proc = self._spawn(name)
                code, _ = self._kill(proc.pid)
                self.assertEqual(code, 403)
                self.assertIsNone(proc.poll(), f"{name} must still be running")

    def test_requires_unlocked_vault_and_valid_pid(self):
        proc = self._spawn()
        code, _ = self._kill(proc.pid, vault=False)
        self.assertEqual(code, 403)
        self.assertIsNone(proc.poll())
        for bad in (0, 1, -5, 999_999_999):
            with self.subTest(bad):
                code, _ = self._kill(bad)
                self.assertEqual(code, 400)


if __name__ == "__main__":
    unittest.main()
