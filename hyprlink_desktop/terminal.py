"""Real PTY login shell sessions for the HyprLink app.

Output is kept in a ring buffer with absolute byte offsets so the app can stream
live output and replay after reconnects, while keystrokes go directly to the PTY.
"""

from __future__ import annotations

import fcntl
import os
import pty
import pwd
import secrets
import signal
import struct
import termios
import threading
import time

from . import common as qc

BUFFER_LIMIT = 768 * 1024
MAX_SESSIONS = 3
IDLE_LIMIT = 6 * 3600

_SESSIONS: dict[str, "TerminalSession"] = {}
_LOCK = threading.Lock()


def _set_size(fd: int, cols: int, rows: int) -> None:
    cols, rows = max(20, min(500, int(cols))), max(5, min(300, int(rows)))
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


class TerminalSession:
    def __init__(self, cols: int, rows: int) -> None:
        self.id = secrets.token_hex(6)
        self.created = self.touched = time.time()
        self._buf = bytearray()
        self._base = 0
        self._cond = threading.Condition()
        self.alive = True
        self.exit_code: int | None = None

        shell = pwd.getpwuid(os.getuid()).pw_shell or "/bin/bash"
        env = {
            **qc.wayland_env(),
            "TERM": "xterm-256color",
            "COLORTERM": "truecolor",
            "TERM_PROGRAM": "HyprLink",
            "HOME": str(qc.HOME),
            "SHELL": shell,
        }
        for key in ("COLUMNS", "LINES", "INVOCATION_ID", "JOURNAL_STREAM"):
            env.pop(key, None)
        pid, fd = pty.fork()
        if pid == 0:
            try:
                os.chdir(qc.HOME)
                os.execvpe(shell, [f"-{os.path.basename(shell)}"], env)
            finally:
                os._exit(127)
        self.pid, self.fd = pid, fd
        _set_size(fd, cols, rows)
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        while True:
            try:
                chunk = os.read(self.fd, 65536)
            except OSError:
                chunk = b""
            with self._cond:
                if not chunk:
                    self.alive = False
                    self._cond.notify_all()
                    break
                self._buf += chunk
                overflow = len(self._buf) - BUFFER_LIMIT
                if overflow > 0:
                    del self._buf[:overflow]
                    self._base += overflow
                self._cond.notify_all()
        try:
            _, status = os.waitpid(self.pid, 0)
            self.exit_code = os.waitstatus_to_exitcode(status)
        except ChildProcessError:
            pass
        try:
            os.close(self.fd)
        except OSError:
            pass

    @property
    def end(self) -> int:
        return self._base + len(self._buf)

    def read(self, offset: int, timeout: float) -> tuple[bytes, int]:
        self.touched = time.time()
        with self._cond:
            if offset >= self.end and self.alive:
                self._cond.wait(timeout)
            start = max(offset, self._base)
            data = bytes(self._buf[start - self._base:])
            return data, start + len(data)

    def write(self, data: str) -> None:
        self.touched = time.time()
        if self.alive and data:
            os.write(self.fd, data.encode("utf-8", errors="replace"))

    def resize(self, cols: int, rows: int) -> None:
        if self.alive:
            _set_size(self.fd, cols, rows)

    def close(self) -> None:
        if self.alive:
            try:
                os.killpg(os.getpgid(self.pid), signal.SIGHUP)
            except (ProcessLookupError, PermissionError):
                pass

    def info(self) -> dict:
        return {
            "id": self.id,
            "alive": self.alive,
            "end": self.end,
            "created": int(self.created),
            "exit_code": self.exit_code,
        }


def _reap() -> None:
    now = time.time()
    for sid, sess in list(_SESSIONS.items()):
        if not sess.alive or now - sess.touched > IDLE_LIMIT:
            sess.close()
            _SESSIONS.pop(sid, None)


def open_session(cols: int, rows: int, session_id: str = "") -> TerminalSession:
    with _LOCK:
        _reap()
        sess = _SESSIONS.get(session_id)
        if sess and sess.alive:
            sess.resize(cols, rows)
            return sess
        while len(_SESSIONS) >= MAX_SESSIONS:
            oldest = min(_SESSIONS.values(), key=lambda s: s.touched)
            oldest.close()
            _SESSIONS.pop(oldest.id, None)
        sess = TerminalSession(cols, rows)
        _SESSIONS[sess.id] = sess
        return sess


def get(session_id: str) -> TerminalSession | None:
    return _SESSIONS.get(session_id or "")


def close_session(session_id: str) -> bool:
    with _LOCK:
        sess = _SESSIONS.pop(session_id or "", None)
    if sess:
        sess.close()
    return sess is not None


def close_all() -> None:
    with _LOCK:
        for sess in _SESSIONS.values():
            sess.close()
        _SESSIONS.clear()
