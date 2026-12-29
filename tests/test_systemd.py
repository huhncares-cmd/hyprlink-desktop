"""The service under systemd: who starts it, and which permissions the programs of the user get."""

from __future__ import annotations

import os
import subprocess
import sys
import time
import unittest
from unittest import mock

from hyprlink_desktop import common as qc
from hyprlink_desktop import events
from hyprlink_desktop import server as srv

from _base import IsolatedEnvTestCase


class StartTests(IsolatedEnvTestCase):
    def _start(self, *, enabled: int = 0, started: int = 0, own_folders: bool = False) -> tuple[list[str], int]:
        asked: list[str] = []

        def run(cmd, timeout=3.0, **_kw):
            asked.append(cmd[2])
            return subprocess.CompletedProcess(cmd, {"is-enabled": enabled, "start": started}.get(cmd[2], 0), "", "")

        env = {} if own_folders else {k: "" for k in ("HYPRLINK_CONFIG", "HYPRLINK_DATA_DIR", "HYPRLINK_RUNTIME_DIR")}
        with mock.patch.object(qc, "run", side_effect=run), mock.patch.object(srv, "_spawn_daemon") as spawn, \
                mock.patch.object(srv.sec, "load_config", return_value={}), mock.patch.object(srv, "bridge_info", return_value={}), \
                mock.patch.object(srv, "is_running", side_effect=[False, True]), mock.patch.dict(os.environ, env):
            srv.start_daemon()
        return asked, spawn.call_count

    def test_systemd_starts_the_service_if_its_unit_is_on(self) -> None:
        self.assertEqual(self._start(), (["is-enabled", "reset-failed", "start"], 0))

    def test_without_the_unit_it_starts_as_before(self) -> None:
        self.assertEqual(self._start(enabled=1), (["is-enabled"], 1))
        self.assertEqual(self._start(started=1)[1], 1)
        self.assertEqual(self._start(own_folders=True), ([], 1))

    def test_switched_off_stays_off_after_the_next_login(self) -> None:
        srv.sec.save_config({"enabled": False})
        with mock.patch.dict(os.environ, {"SYSTEMD_EXEC_PID": str(os.getpid())}), mock.patch.object(srv, "BridgeServer") as server, \
                self.assertLogs("hyprlink_desktop.server", "WARNING"):
            srv.serve()
        server.assert_not_called()


class TrayRestartTests(unittest.TestCase):
    def _restart(self, here) -> list[str]:
        """Clicks "Restart" in the tray menu; returns the commands that were started for it."""
        from hyprlink_desktop import tray

        with mock.patch.object(srv, "restart_here", here), mock.patch.object(tray.subprocess, "Popen") as popen, \
                mock.patch.object(tray.shutil, "which", return_value="/usr/bin/hyprlink"), \
                mock.patch.object(tray.threading, "Thread", side_effect=lambda target, daemon: mock.Mock(start=target)):
            tray.HyprLinkTray._on_menu_action(mock.Mock(), 31)
        return [call.args[0] for call in popen.call_args_list]

    def test_the_service_restarts_itself(self) -> None:
        # systemd stops everything the service started, so a helper could not start it again.
        here = mock.Mock()
        self.assertEqual(self._restart(here), [])
        here.assert_called_once_with()

    def test_a_tray_of_its_own_asks_the_command(self) -> None:
        self.assertEqual(self._restart(None), [["/usr/bin/hyprlink", "restart"]])


class UmaskTests(unittest.TestCase):
    CODE = "import os, sys; sys.path.insert(0, sys.argv[1]); os.environ.update(SYSTEMD_EXEC_PID=str(os.getpid()) if sys.argv[2] else ''); from hyprlink_desktop import common; print(common.user_umask())"

    def _umask(self, *, unit: bool) -> int:
        out = subprocess.run([sys.executable, "-c", self.CODE, str(srv.PKG_DIR.parent), "1" if unit else ""], capture_output=True, text=True, umask=0o077, timeout=20)
        self.assertEqual(out.stderr, "")
        return int(out.stdout)

    def test_programs_of_the_user_get_the_usual_permissions(self) -> None:
        before = os.umask(0o027)
        try:
            self.assertEqual(self._umask(unit=True), 0o027)
            os.umask(0)
            self.assertEqual(self._umask(unit=True), 0o022)  # never writable for everybody
            self.assertEqual(self._umask(unit=False), -1)
        finally:
            os.umask(before)


class StopTests(unittest.TestCase):
    def test_nothing_is_left_after_the_service_ended(self) -> None:
        watcher = events.Watcher("x", [["sleep", "60"]], lambda _line: None)
        watcher.LINGER = watcher.RETRY = 0.1
        with watcher.needed():
            until = time.monotonic() + 5
            while not watcher.alive and time.monotonic() < until:
                time.sleep(0.05)
            proc = watcher._proc
            watcher.stop()
            self.assertIsNotNone(proc.wait(timeout=5))
        watcher._thread.join(5)


if __name__ == "__main__":
    unittest.main()
