"""Restarts the service after its files were replaced by an update.

A package manager only replaces the files. The service went on with the old version, for days if
nobody logged out, and loaded the rest of its modules from the new one.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable

from . import common as qc
from .i18n import tr_pc
from .version import VERSION

logger = logging.getLogger(__name__)
CHECK_INTERVAL = 60.0
_FILE = Path(__file__).with_name("version.py")


def _stamp() -> tuple[int, int, int] | None:
    try:
        st = _FILE.stat()
        return st.st_ino, st.st_mtime_ns, st.st_size
    except OSError:
        return None  # a new Python version has its packages in another folder


def installed_version() -> str:
    """The version that would start now. A process of its own has to look, this one knows the old files."""
    try:
        res = subprocess.run(
            [sys.executable, "-c", "from hyprlink_desktop.version import VERSION; print(VERSION)"],
            capture_output=True, text=True, timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return res.stdout.strip() if res.returncode == 0 else ""


class UpdateWatch:
    """Calls `restart` once another version is installed and nobody is using the service."""

    def __init__(self, busy: Callable[[], bool], restart: Callable[[], None]) -> None:
        self.busy, self.restart = busy, restart
        self._running = self._last = _stamp()
        self._newer = ""
        self._told = False

    def tick(self) -> bool:
        """One look; True after the restart was asked for."""
        if not self._newer:
            now = _stamp()
            if now == self._running or now != self._last:
                self._last = now  # Changed just now: the other files may still be on their way.
                return False
            found = installed_version()
            if not found:
                return False
            self._running = now
            if found == VERSION:
                return False
            self._newer = found
        if self.busy():
            if not self._told:
                self._told = True
                qc.notify(
                    tr_pc("HyprLink {version} is installed", version=self._newer),
                    tr_pc("It starts as soon as your phone has finished with the terminal, the assistant and all files."),
                )
            return False
        logger.warning("Version %s is installed, restarting", self._newer)
        self.restart()
        return True

    def start(self) -> None:
        def run() -> None:
            pause = threading.Event()
            while not pause.wait(CHECK_INTERVAL):
                try:
                    if self.tick():
                        return
                except Exception as exc:
                    logger.warning("Looking for an update failed: %s", exc)

        threading.Thread(target=run, name="hyprlink-restart", daemon=True).start()


def start_again() -> None:
    """Replaces this process by a new one with the same arguments. The PID stays, also for systemd."""
    logging.shutdown()
    os.execv(sys.executable, [sys.executable, *sys.orig_argv[1:]])
