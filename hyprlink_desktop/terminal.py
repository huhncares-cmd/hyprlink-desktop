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

import contextlib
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
INPUT_LIMIT = 4 * 1024 * 1024  # pasted text a program has not read yet
MAX_SESSIONS = 3
IDLE_LIMIT = 6 * 3600

_SESSIONS: dict[str, "TerminalSession"] = {}
_LOCK = threading.Lock()


def _set_size(fd: int, cols: int, rows: int) -> None:
    cols, rows = max(20, min(500, int(cols))), max(5, min(300, int(rows)))
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


_TIOCSIG = 0x40045436  # not in termios: sends a signal to the program in the foreground of the PTY


def _interrupt_past_input(master_fd: int, tty: str) -> bool:
    """Ctrl+C for a program that has not read its input. While the buffers of the PTY are full the kernel
    does not look at the character, so they are emptied and the signal is sent directly. False if the
    program wants to get Ctrl+C as a character (editors do)."""
    termios.tcflush(master_fd, termios.TCOFLUSH)
    slave_fd = os.open(tty, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        termios.tcflush(slave_fd, termios.TCIFLUSH)
    finally:
        os.close(slave_fd)
    if not termios.tcgetattr(master_fd)[3] & termios.ISIG:
        return False
    fcntl.ioctl(master_fd, _TIOCSIG, signal.SIGINT)
    return True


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
        self._fd_lock = threading.Lock()  # only for moments: never held while waiting for the PTY
        self._input = bytearray()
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
            self._tty = os.ttyname(slave_fd)
            self._proc = subprocess.Popen(
                argv,
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                cwd=str(qc.HOME),
                env=env,
                close_fds=True,
                start_new_session=new_session,
                umask=qc.user_umask(),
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
        # The PTY takes only a few kilobytes until the program reads them. A blocking write would hang
        # there forever, because the echo of the text has to be read at the same time.
        os.set_blocking(master_fd, False)
        self._wake = os.eventfd(0, os.EFD_NONBLOCK | os.EFD_CLOEXEC)
        self.fd: int | None = master_fd
        _wait_for_own_session(self.pid)
        threading.Thread(target=self._pump, daemon=True).start()

    def _feed(self, fd: int) -> None:
        """Hands the PTY as much of the waiting input as it takes."""
        while self._input:
            try:
                sent = os.write(fd, self._input[:4096])
            except BlockingIOError:
                return
            except OSError:
                self._input.clear()
                return
            del self._input[:sent]

    def _pump(self) -> None:
        while self.alive:
            with self._fd_lock:
                fd, waiting = self.fd, bool(self._input)
            if fd is None:
                break
            try:
                ready, writable, _ = select.select([fd, self._wake], [fd] if waiting else [], [], 0.25)
            except (OSError, ValueError):
                break
            if not ready and not writable:
                if self._proc.poll() is not None:
                    break
                continue
            with self._fd_lock:
                if self.fd != fd or not self.alive:
                    break
                if self._wake in ready:
                    os.eventfd_read(self._wake)
                self._feed(fd)
                if fd not in ready:
                    continue
                try:
                    chunk = os.read(fd, 65536)
                except BlockingIOError:
                    continue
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
                for fd in (self.fd, self._wake):
                    try:
                        os.close(fd)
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

    def write(self, data: str) -> bool:
        """Queues keystrokes or pasted text. False if the program is too far behind with reading."""
        self.touched = time.time()
        encoded = data.encode("utf-8", errors="replace")
        with self._fd_lock:
            if self.fd is None or not self.alive:
                return True
            if data == "\x03" and self._input:
                # Ctrl+C also stops a paste, otherwise it would wait behind it.
                self._input.clear()
                with contextlib.suppress(OSError, termios.error):
                    if _interrupt_past_input(self.fd, self._tty):
                        return True
            if len(self._input) + len(encoded) > INPUT_LIMIT:
                return False
            self._input += encoded
            os.eventfd_write(self._wake, 1)
        return True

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


def in_use() -> bool:
    with _LOCK:
        _reap()
        return bool(_SESSIONS)


def close_all() -> int:
    with _LOCK:
        sessions = list(_SESSIONS.values())
        _SESSIONS.clear()
    for sess in sessions:
        sess.close()
    return len(sessions)
