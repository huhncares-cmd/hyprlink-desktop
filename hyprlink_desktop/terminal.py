"""Real PTY login shell sessions for the HyprLink app.

Output is kept in a ring buffer with absolute byte offsets so the app can stream
live output and replay after reconnects, while keystrokes go directly to the PTY.
Each session is bound to the owning `device_id` and is terminated aggressively
(SIGHUP -> SIGTERM -> SIGKILL) on Vault lock, logout, device revocation, or daemon
shutdown.

The shell is spawned via `os.openpty()` + `subprocess.Popen` without `pty.fork()` or
`preexec_fn`: both run Python code between fork and exec, which can deadlock the child
of a multithreaded server. util-linux `setsid --ctty` starts the new session and makes
the PTY (its stdin) the controlling terminal instead, so job control keeps working.
"""

from __future__ import annotations

import fcntl
import os
import pwd
import secrets
import select
import shutil
import signal
import struct
import subprocess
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


def spawn_argv(shell: str) -> tuple[list[str], bool]:
    """Returns (argv, start_new_session) for a PTY shell without any Python code in the child.

    `setsid --ctty` (util-linux) calls setsid() and TIOCSCTTY on its stdin, the PTY slave, then
    execs the shell in place, so the shell keeps the PID Popen reports and leads its own process
    group. Without setsid the shell still gets its own session, just no controlling terminal.
    """
    setsid_bin = shutil.which("setsid")
    if setsid_bin:
        return [setsid_bin, "--ctty", shell], False
    return [shell], True


def _wait_for_own_session(pid: int, timeout: float = 2.0) -> bool:
    """Waits until `pid` leads its own session (setsid runs just after Popen returns)."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            if os.getsid(pid) == pid:
                return True
        except OSError:
            return False  # already gone
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.005)


class TerminalSession:
    def __init__(self, cols: int, rows: int, *, device_id: str = "") -> None:
        self.id = secrets.token_hex(6)
        self.device_id = str(device_id or "")
        self.created = self.touched = time.time()
        self._buf = bytearray()
        self._base = 0
        self._cond = threading.Condition()
        self._fd_lock = threading.Lock()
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

        argv, new_session = spawn_argv(shell)
        master_fd, slave_fd = os.openpty()
        try:
            _set_size(slave_fd, cols, rows)
            self._proc = subprocess.Popen(
                argv,
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                cwd=str(qc.HOME),
                env=env,
                close_fds=True,
                start_new_session=new_session,
            )
        except Exception:
            try:
                os.close(master_fd)
            except OSError:
                pass
            raise
        finally:
            try:
                os.close(slave_fd)
            except OSError:
                pass

        self.pid = self._proc.pid
        self.fd: int | None = master_fd
        _wait_for_own_session(self.pid)
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        while self.alive:
            with self._fd_lock:
                fd = self.fd
            if fd is None:
                break
            try:
                ready, _, _ = select.select([fd], [], [], 0.25)
            except (OSError, ValueError):
                break
            if not ready:
                if self._proc.poll() is not None:
                    break
                continue
            with self._fd_lock:
                if self.fd != fd or not self.alive:
                    break
                try:
                    chunk = os.read(fd, 65536)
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
        with self._cond:
            self.alive = False
            self._cond.notify_all()
        try:
            self.exit_code = self._proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self._terminate_pg(signal.SIGKILL)
            try:
                self.exit_code = self._proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.exit_code = -9
        except OSError:
            pass
        with self._fd_lock:
            if self.fd is not None:
                try:
                    os.close(self.fd)
                except OSError:
                    pass
                self.fd = None

    def _terminate_pg(self, sig: int) -> None:
        try:
            pgid = os.getpgid(self.pid)
            if pgid == os.getpgrp():
                # The shell has not left our process group (yet): never signal the daemon's own group.
                raise PermissionError("shell still shares the daemon's process group")
            os.killpg(pgid, sig)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                os.kill(self.pid, sig)
            except (ProcessLookupError, PermissionError, OSError):
                pass

    @property
    def end(self) -> int:
        return self._base + len(self._buf)

    def owned_by(self, device_id: str) -> bool:
        if not self.device_id or device_id == "__local__":
            return True
        return self.device_id == device_id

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
        if not self.alive or not data:
            return
        encoded = data.encode("utf-8", errors="replace")
        with self._fd_lock:
            if self.fd is not None and self.alive:
                try:
                    os.write(self.fd, encoded)
                except OSError:
                    pass

    def resize(self, cols: int, rows: int) -> None:
        if not self.alive:
            return
        with self._fd_lock:
            if self.fd is not None and self.alive:
                try:
                    _set_size(self.fd, cols, rows)
                except OSError:
                    pass

    def close(self) -> None:
        with self._cond:
            self.alive = False
            self._cond.notify_all()
        if self._proc.poll() is not None:
            return
        self._terminate_pg(signal.SIGHUP)
        if self._proc.poll() is None:
            def _escalate() -> None:
                for sig, wait_s in ((signal.SIGTERM, 0.35), (signal.SIGKILL, 0.35)):
                    if self._proc.poll() is not None:
                        return
                    time.sleep(wait_s)
                    if self._proc.poll() is None:
                        self._terminate_pg(sig)
            threading.Thread(target=_escalate, daemon=True).start()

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


def open_session(cols: int, rows: int, session_id: str = "", *, device_id: str = "") -> TerminalSession:
    with _LOCK:
        _reap()
        sess = _SESSIONS.get(session_id)
        if sess and sess.alive and sess.owned_by(device_id):
            sess.resize(cols, rows)
            return sess
        while len(_SESSIONS) >= MAX_SESSIONS:
            oldest = min(_SESSIONS.values(), key=lambda s: s.touched)
            oldest.close()
            _SESSIONS.pop(oldest.id, None)
        sess = TerminalSession(cols, rows, device_id=device_id)
        _SESSIONS[sess.id] = sess
        return sess


def get(session_id: str, *, device_id: str = "") -> TerminalSession | None:
    with _LOCK:
        sess = _SESSIONS.get(session_id or "")
    if sess is None:
        return None
    if device_id and not sess.owned_by(device_id):
        return None
    return sess


def close_session(session_id: str, *, device_id: str = "") -> bool:
    with _LOCK:
        sess = _SESSIONS.get(session_id or "")
        if sess is None or (device_id and not sess.owned_by(device_id)):
            return False
        _SESSIONS.pop(session_id or "", None)
    sess.close()
    return True


def close_device(device_id: str) -> int:
    if not device_id:
        return close_all()
    to_close: list[TerminalSession] = []
    with _LOCK:
        for sid, sess in list(_SESSIONS.items()):
            if sess.device_id == device_id:
                to_close.append(_SESSIONS.pop(sid))
    for sess in to_close:
        sess.close()
    return len(to_close)


def close_all() -> int:
    with _LOCK:
        sessions = list(_SESSIONS.values())
        _SESSIONS.clear()
    for sess in sessions:
        sess.close()
    return len(sessions)
