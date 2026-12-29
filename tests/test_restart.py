"""After an update the service starts again by itself, but not in the middle of something."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from hyprlink_desktop import restart, server
from hyprlink_desktop.version import VERSION

from _base import IsolatedEnvTestCase


class UpdateWatchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.stamp, self.installed, self.busy = (1, 1, 1), VERSION, False
        self.notes: list[str] = []
        self.restarts = 0
        for target, name, value in (
            (restart, "_stamp", lambda: self.stamp), (restart, "installed_version", lambda: self.installed),
            (restart.qc, "notify", lambda title, *_: self.notes.append(title)),
        ):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

        def again() -> None:
            self.restarts += 1

        self.watch = restart.UpdateWatch(lambda: self.busy, again)

    def test_a_new_version_starts_once_its_files_are_complete(self) -> None:
        self.assertFalse(self.watch.tick())
        self.stamp, self.installed = (2, 2, 2), "9.9.9"
        self.assertFalse(self.watch.tick())  # changed just now
        self.stamp = None
        self.assertFalse(self.watch.tick())  # and again
        self.assertTrue(self.watch.tick())
        self.assertEqual((self.restarts, self.notes), (1, []))

    def test_a_broken_or_equal_version_changes_nothing(self) -> None:
        self.stamp, self.installed = (2, 2, 2), ""
        self.assertEqual([self.watch.tick() for _ in range(4)], [False] * 4)
        self.installed = VERSION
        self.assertEqual([self.watch.tick() for _ in range(4)], [False] * 4)
        self.assertEqual(self.restarts, 0)

    def test_it_waits_for_the_phone_and_says_so_once(self) -> None:
        self.stamp, self.installed, self.busy = (2, 2, 2), "9.9.9", True
        for _ in range(5):
            self.assertFalse(self.watch.tick())
        self.assertEqual((len(self.notes), self.restarts), (1, 0))
        self.busy = False
        self.assertTrue(self.watch.tick())

    def test_long_polls_do_not_count_as_use(self) -> None:
        with server._working("/api/v1/media/wait"):
            self.assertFalse(server._in_use())
        with server._working("/api/v1/files/stream"):
            self.assertTrue(server._in_use())
        self.assertFalse(server._in_use())


class RealRestartTests(IsolatedEnvTestCase):
    def test_the_same_process_goes_on_with_the_new_version(self) -> None:
        package = Path(server.__file__).parent
        shutil.copytree(package, self.tmp / "hyprlink_desktop", ignore=shutil.ignore_patterns("__pycache__", "qml"))
        start = (
            "import runpy, sys; from hyprlink_desktop import config, restart, server; restart.CHECK_INTERVAL = 0.3; config.tray_icon_enabled = lambda: False; "
            "print(server.VERSION, flush=True); sys.argv = ['x', '--serve', '--port', '0', '--host', '127.0.0.1']; "
            "runpy.run_module('hyprlink_desktop', run_name='__main__')"
        )
        env = {**os.environ, "PYTHONPATH": str(self.tmp), "PYTHONDONTWRITEBYTECODE": "1"}
        proc = subprocess.Popen([sys.executable, "-c", start], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=env, cwd=self.tmp)
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        self.assertEqual(proc.stdout.readline().strip(), VERSION)
        time.sleep(1.0)
        version = self.tmp / "hyprlink_desktop" / "version.py"
        version.write_text(version.read_text().replace(f'VERSION = "{VERSION}"', 'VERSION = "9.9.9"', 1))
        self.assertEqual(proc.stdout.readline().strip(), "9.9.9")
        self.assertIsNone(proc.poll())


if __name__ == "__main__":
    unittest.main()
