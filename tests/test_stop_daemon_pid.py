"""`hyprlink stop` must only ever signal the bridge daemon, never a recycled PID."""

from __future__ import annotations

import subprocess
import sys
import time
from unittest import mock

from hyprlink_desktop import common as qc
from hyprlink_desktop import server as srv

from _base import IsolatedEnvTestCase


class StopDaemonPidTests(IsolatedEnvTestCase):
    def _spawn(self, argv: list[str]) -> subprocess.Popen:
        proc = subprocess.Popen(argv)
        self.addCleanup(lambda: (proc.kill(), proc.wait()))
        time.sleep(0.2)  # let exec finish so /proc/<pid>/cmdline is final
        return proc

    def _stop(self, pid: int) -> None:
        qc.runtime_path("bridge.pid").write_text(str(pid))
        with mock.patch.object(srv, "is_running", return_value=False), \
                mock.patch.object(srv, "bridge_info", return_value={}):
            srv.stop_daemon(disable=False)

    def test_stale_pid_of_unrelated_process_is_left_alone(self) -> None:
        proc = self._spawn(["sleep", "30"])
        self.assertFalse(srv.is_bridge_process(proc.pid))
        self._stop(proc.pid)
        time.sleep(0.2)
        self.assertIsNone(proc.poll(), "an unrelated process was signalled")
        self.assertFalse(qc.runtime_path("bridge.pid").exists())

    def test_real_bridge_command_line_is_stopped(self) -> None:
        # Same argv shape as `python3 -m hyprlink_desktop --serve`, without running a server.
        proc = self._spawn([sys.executable, "-c", "import time; time.sleep(30)", "hyprlink_desktop", "--serve"])
        self.assertTrue(srv.is_bridge_process(proc.pid))
        self._stop(proc.pid)
        self.assertIsNotNone(proc.wait(timeout=5))

    def test_installed_entry_point_shape_is_recognised(self) -> None:
        argv = b"/usr/bin/python\0/usr/bin/hyprlink\0serve\0"
        with mock.patch("pathlib.Path.read_bytes", return_value=argv), \
                mock.patch("pathlib.Path.stat", return_value=mock.Mock(st_uid=srv.os.getuid())):
            self.assertTrue(srv.is_bridge_process(424242))

    def test_own_process_and_init_are_never_targets(self) -> None:
        self.assertFalse(srv.is_bridge_process(srv.os.getpid()))
        self.assertFalse(srv.is_bridge_process(1))
