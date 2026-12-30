"""Remote PTY shells: no Python code between fork and exec, and a real controlling terminal."""

from __future__ import annotations

import inspect
import shutil
import signal
import subprocess
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from hyprlink_desktop import terminal as term

from _base import IsolatedEnvTestCase


class SpawnArgvTests(unittest.TestCase):
    def test_uses_setsid_ctty_when_available(self) -> None:
        with mock.patch.object(term.shutil, "which", return_value="/usr/bin/setsid"):
            argv, new_session = term.spawn_argv("/bin/zsh")
        self.assertEqual(argv, ["/usr/bin/setsid", "--ctty", "/bin/zsh"])
        # setsid itself creates the session; a second one from Popen would make it fork away.
        self.assertFalse(new_session)

    def test_falls_back_to_plain_new_session(self) -> None:
        with mock.patch.object(term.shutil, "which", return_value=None):
            argv, new_session = term.spawn_argv("/bin/bash")
        self.assertEqual(argv, ["/bin/bash"])
        self.assertTrue(new_session)

    def test_popen_never_gets_preexec_fn(self) -> None:
        self.assertNotIn("preexec_fn=", inspect.getsource(term))

    def test_never_signals_the_daemons_own_process_group(self) -> None:
        sess = object.__new__(term.TerminalSession)
        sess.pid = 4242
        with mock.patch.object(term.os, "getpgid", return_value=term.os.getpgrp()), \
                mock.patch.object(term.os, "killpg") as killpg, \
                mock.patch.object(term.os, "kill") as kill:
            sess._terminate_pg(term.signal.SIGHUP)
        killpg.assert_not_called()
        kill.assert_called_once_with(4242, term.signal.SIGHUP)


@unittest.skipUnless(shutil.which("setsid") and shutil.which("ps"), "needs util-linux setsid and ps")
class LivePtyTests(IsolatedEnvTestCase):
    def _session(self) -> term.TerminalSession:
        fake_pw = SimpleNamespace(pw_shell="/bin/sh")
        with mock.patch.object(term.pwd, "getpwuid", return_value=fake_pw):
            sess = term.TerminalSession(80, 24, device_id="dev-test")
        self.addCleanup(sess.close)
        return sess

    def _run(self, sess: term.TerminalSession, command: str, marker: str) -> str:
        sess.write(command + f"; echo {marker[:3]}''{marker[3:]}\n")
        out, offset, deadline = b"", 0, time.monotonic() + 10
        while time.monotonic() < deadline and marker.encode() not in out:
            data, offset = sess.read(offset, 0.5)
            out += data
        self.assertIn(marker.encode(), out, out.decode(errors="replace"))
        return out.decode(errors="replace")

    def test_shell_owns_the_pty_as_controlling_terminal(self) -> None:
        sess = self._session()
        out = self._run(sess, "tty; ps -o tty= -p $$", "DONE_TTY")
        self.assertNotIn("not a tty", out)
        self.assertRegex(out, r"pts/\d+")

    def test_shell_leads_its_own_session_with_the_reported_pid(self) -> None:
        sess = self._session()
        sid = subprocess.run(["ps", "-o", "sid=", "-p", str(sess.pid)], capture_output=True, text=True).stdout.strip()
        self.assertEqual(sid, str(sess.pid))
        out = self._run(sess, "echo PID=$$", "DONE_PID")
        self.assertIn(f"PID={sess.pid}", out)

    def test_long_text_arrives_while_the_program_still_answers(self) -> None:
        """A PTY holds about 4 kB: the rest has to wait without blocking output, Ctrl+C or resizing."""
        sess = self._session()
        self._run(sess, "stty -echo", "DONE_ECHO")
        lines = "".join(f"{n:06d} {'x' * 90}\n" for n in range(3000))  # about 300 kB
        started = time.monotonic()
        self.assertTrue(sess.write(f"cat > '{self.tmp}/pasted.txt'\n"))
        self.assertTrue(sess.write(lines + "\x04"))
        sess.resize(100, 30)
        self.assertLess(time.monotonic() - started, 1.0)
        self._run(sess, "true", "DONE_PASTE")
        self.assertEqual((self.tmp / "pasted.txt").read_text(), lines)

    def test_ctrl_c_gets_past_text_nobody_reads(self) -> None:
        # Like the daemon. Started from a script with "&", every program ignores Ctrl+C otherwise.
        self.addCleanup(signal.signal, signal.SIGINT, signal.signal(signal.SIGINT, signal.default_int_handler))
        sess = self._session()
        self._run(sess, "stty -echo", "DONE_ECHO")
        sess.write("sleep 60\n")
        time.sleep(0.3)
        sess.write("true # never read\n" * 20_000)
        time.sleep(0.3)
        started = time.monotonic()
        sess.write("\x03")
        time.sleep(0.5)  # the shell drops what is typed before it is back
        self._run(sess, "true", "DONE_INT")
        self.assertLess(time.monotonic() - started, 5)

    def test_endless_input_is_refused(self) -> None:
        sess = self._session()
        with mock.patch.object(term, "INPUT_LIMIT", 1000):
            self.assertFalse(sess.write("x" * 1001))
            self.assertTrue(sess.write("x"))

    def test_close_terminates_the_shell(self) -> None:
        sess = self._session()
        sess.close()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and sess._proc.poll() is None:
            time.sleep(0.05)
        self.assertIsNotNone(sess._proc.poll())


if __name__ == "__main__":
    unittest.main()
