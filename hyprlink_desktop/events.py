"""Tells the service when something changed on the PC, so that it does not have to ask all the time.

Three small programs report changes and are silent in between:
- `busctl monitor` (or `dbus-monitor`): a media player starts, stops, changes the track or is moved
- `pactl subscribe`: the volume
- `wl-paste --watch`: the clipboard
They only run while somebody waits for them. Without one of them, that part is asked for regularly.
"""

from __future__ import annotations

import atexit
import logging
import selectors
import shutil
import subprocess
import threading
import time
from contextlib import contextmanager
from typing import Callable, Iterator

from . import common as qc

logger = logging.getLogger(__name__)


class Changes:
    """Counts changes. Whoever saw number 5 waits for number 6, so none is missed in between."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._count = 0

    @property
    def count(self) -> int:
        with self._cond:
            return self._count

    def notify(self) -> None:
        with self._cond:
            self._count += 1
            self._cond.notify_all()

    def wait(self, seen: int, timeout: float) -> int:
        with self._cond:
            self._cond.wait_for(lambda: self._count != seen, max(0.0, timeout))
            return self._count


#: Player, volume or clipboard: one number for all, whoever wakes up looks at what it waits for.
CHANGES = Changes()


class Watcher:
    """Runs one program and calls `on_line` for its lines, as long as somebody needs it."""

    LINGER = 60.0  # A phone asks again right after every answer, so it is not worth a restart.
    RETRY = 10.0
    MAX_LINE = 1024 * 1024  # Some players send the cover along.

    def __init__(self, name: str, commands: list[list[str]], on_line: Callable[[bytes], None]) -> None:
        self.name, self.commands, self.on_line = name, commands, on_line
        self._lock = threading.Lock()
        self._users = 0
        self._until = 0.0
        self._thread: threading.Thread | None = None
        self._proc: subprocess.Popen | None = None
        self._alive = threading.Event()

    @property
    def alive(self) -> bool:
        """True while changes are reported. If not, the caller has to look for itself."""
        return self._alive.is_set()

    @contextmanager
    def needed(self) -> Iterator[None]:
        with self._lock:
            self._users += 1
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name=f"hyprlink-{self.name}", daemon=True)
                self._thread.start()
        try:
            yield
        finally:
            with self._lock:
                self._users -= 1
                self._until = time.monotonic() + self.LINGER

    def stop(self) -> None:
        """At the end of the service. The threads end with it, but the programs would go on."""
        if self._proc is not None:
            self._proc.terminate()

    def _done(self) -> bool:
        return self._users == 0 and time.monotonic() >= self._until

    def _run(self) -> None:
        while True:
            for command in self.commands:
                if shutil.which(command[0]) and self._follow(command):
                    break
            pause = time.monotonic() + self.RETRY
            while time.monotonic() < pause and not self._done():
                time.sleep(0.5)
            with self._lock:
                if self._done():
                    self._thread = None
                    return

    def _follow(self, command: list[str]) -> bool:
        """Until nobody needs it or it ends. False if it did not even start properly."""
        started = time.monotonic()
        try:
            proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=qc.wayland_env(), bufsize=0)
        except OSError:
            return False
        assert proc.stdout is not None
        self._proc = proc
        rest = b""
        try:
            with selectors.DefaultSelector() as sel:
                sel.register(proc.stdout, selectors.EVENT_READ)
                while not self._done():
                    if not self._alive.is_set() and time.monotonic() - started > 0.5:
                        self._alive.set()
                        CHANGES.notify()  # Something may have changed before it listened.
                    if not sel.select(1.0 if self._alive.is_set() else 0.25):
                        continue
                    data = proc.stdout.read(65536)
                    if not data:
                        logger.debug("%s ended", command[0])
                        break
                    *lines, rest = (rest + data).split(b"\n")
                    if len(rest) > self.MAX_LINE:
                        lines, rest = [*lines, rest], b""
                    for line in lines:
                        self.on_line(line)
        finally:
            self._alive.clear()
            proc.terminate()
            try:
                proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            proc.stdout.close()
        return time.monotonic() - started > 1.0


def _on_volume(line: bytes) -> None:
    # Other lines are about programs that connect, also about our own.
    if b" on sink #" in line or b" on server" in line:
        CHANGES.notify()


def _on_player(line: bytes) -> None:
    if b"PropertiesChanged" in line or b"Seeked" in line or b"NameOwnerChanged" in line:
        CHANGES.notify()


_PLAYER = "type='signal',path='/org/mpris/MediaPlayer2'"
_PLAYERS = "type='signal',sender='org.freedesktop.DBus',member='NameOwnerChanged',arg0namespace='org.mpris.MediaPlayer2'"

PLAYER = Watcher(
    "players",
    [
        ["busctl", "--user", "monitor", "--json=short", f"--match={_PLAYER}", f"--match={_PLAYERS}"],
        ["dbus-monitor", "--session", _PLAYER, _PLAYERS],
    ],
    _on_player,
)
VOLUME = Watcher("volume", [["pactl", "subscribe"]], _on_volume)

#: The clipboard has a number of its own: the service reads it first, then the phones hear about it.
CLIPBOARD_CHANGES = Changes()
CLIPBOARD = Watcher(
    "clipboard",
    # wl-paste hands over the content. It is read, because some programs do not expect a closed pipe.
    # If nobody listens any more because the service crashed, wl-paste has to end, too.
    [["wl-paste", "--watch", "sh", "-c", "trap '' PIPE; echo changed 2> /dev/null || kill $PPID; exec timeout 5 cat > /dev/null"]],
    lambda _line: CLIPBOARD_CHANGES.notify(),
)


@atexit.register
def stop_all() -> None:
    for watcher in (PLAYER, VOLUME, CLIPBOARD):
        watcher.stop()
