"""Shared isolated temporary XDG/runtime environment base class for unit tests."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from hyprlink_desktop import common as qc
from hyprlink_desktop import security as sec


class IsolatedEnvTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        # Runs after everything a test cleans up itself: a service it started still writes into the folder.
        self.addCleanup(self._leave)
        self._orig_env = {
            k: os.environ.get(k)
            for k in ("HYPRLINK_CONFIG", "HYPRLINK_DATA_DIR", "HYPRLINK_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "LC_ALL")
        }
        os.environ["HYPRLINK_CONFIG"] = str(self.tmp / "config.json")
        os.environ["HYPRLINK_DATA_DIR"] = str(self.tmp / "data")
        os.environ["HYPRLINK_RUNTIME_DIR"] = str(self.tmp / "runtime")
        os.environ["LC_ALL"] = "C.UTF-8"  # the texts in the tests are English on every machine
        # Tests must never show notifications on (or talk to) the real desktop session.
        os.environ["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={self.tmp}/no-bus"
        qc._HYPR_LUA_DETECTED = None
        sec._CHALLENGES.clear()
        from hyprlink_desktop import routes

        routes.LIMITER._buckets.clear()

    def _leave(self) -> None:
        for k, v in self._orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        qc._HYPR_LUA_DETECTED = None
        sec._CHALLENGES.clear()
        self._tmp.cleanup()
