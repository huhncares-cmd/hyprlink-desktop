"""Focused tests for file-browser denylist, xdg-open URL validation and file downloads."""

from __future__ import annotations

import os
import tempfile
import threading
from pathlib import Path
from unittest import mock

from hyprlink_desktop import common as qc
from hyprlink_desktop import server as srv
from hyprlink_desktop.system import files as sys_files

from _base import IsolatedEnvTestCase


class DenylistTests(IsolatedEnvTestCase):
    def setUp(self) -> None:
        super().setUp()
        # Separate from self.tmp: the isolated config dir there is itself a blocked root.
        self._home_dir = tempfile.TemporaryDirectory()
        self.home = Path(self._home_dir.name).resolve()
        self._home = mock.patch.object(qc, "HOME", self.home)
        self._home.start()

    def tearDown(self) -> None:
        self._home.stop()
        self._home_dir.cleanup()
        super().tearDown()

    def _blocked(self, rel: str) -> bool:
        target = self.home / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("secret")
        return sys_files.safe_user_path(str(target)) is None

    def test_password_manager_and_browser_profiles_are_blocked(self):
        for rel in (
            ".config/keepassxc/keepassxc.ini",
            ".config/KeePassXC/keepassxc.ini",
            ".config/1Password/settings/settings.json",
            ".config/vivaldi/Default/Login Data",
            ".config/microsoft-edge/Default/Cookies",
            ".librewolf/profile/logins.json",
            ".var/app/org.mozilla.firefox/.mozilla/firefox/x/key4.db",
            ".var/app/com.bitwarden.desktop/config/data.json",
        ):
            with self.subTest(rel):
                self.assertTrue(self._blocked(rel))

    def test_matching_is_case_insensitive(self):
        for rel in (".SSH/id_ed25519", ".Config/GH/hosts.yml", ".GnuPG/private-keys-v1.d/x.key", ".Mozilla/firefox/p/cookies.sqlite"):
            with self.subTest(rel):
                self.assertTrue(self._blocked(rel))

    def test_regular_user_files_stay_accessible(self):
        for rel in (
            "Documents/report.pdf",
            "Downloads/photo.jpg",
            "Downloads/HyprLink/shared.pdf",  # default share folder
            ".config/kitty/kitty.conf",
            "Music/Var/app.mp3",
        ):
            with self.subTest(rel):
                self.assertFalse(self._blocked(rel))


class OpenTargetUrlTests(IsolatedEnvTestCase):
    def test_loopback_in_any_spelling_is_rejected(self):
        for url in (
            "http://2130706433/",
            "http://0x7f000001/",
            "http://0x7F.0.0.1:8765/api",
            "http://0177.0.0.1/",
            "http://127.1/",
            "http://127.0.0.1:8765/",
            "http://[::1]/",
            "http://[::ffff:127.0.0.1]/",
            "http://[::ffff:7f00:1]/",
            "http://localhost./",
            "http://LOCALHOST/",
            "http://app.localhost/",
            "http://0.0.0.0:8765/",
            "http://0/",
            "http://169.254.169.254/latest/meta-data/",
            "http://[fe80::1]/",
            "http://224.0.0.1/",
        ):
            with self.subTest(url):
                self.assertFalse(sys_files.is_safe_open_target(url))

    def test_malformed_hosts_are_rejected(self):
        for url in ("http://1.2.3.4.5/", "http://0x/", "http://a..b/", "http://evil.123/", "http://-bad.example/", "https:///path"):
            with self.subTest(url):
                self.assertFalse(sys_files.is_safe_open_target(url))

    def test_public_and_lan_urls_are_allowed(self):
        for url in (
            "https://example.com/path?q=1",
            "https://sub-domain.example.co.uk",
            "http://192.168.1.1/",
            "https://8.8.8.8/",
            "https://bücher.de/",
            "https://[2001:db8::1]:8443/",
            "https://my_host.example.org/",
        ):
            with self.subTest(url):
                self.assertTrue(sys_files.is_safe_open_target(url))


class SendFileTests(IsolatedEnvTestCase):
    def _serve(self, path: Path) -> tuple[int, dict, bytes]:
        captured: dict = {}
        # Drive Handler.send_file directly through a tiny fake request handler.
        handler = srv.Handler.__new__(srv.Handler)
        handler.request_version = "HTTP/1.1"
        handler.requestline = "GET /x HTTP/1.1"
        handler.command = "GET"
        handler.client_address = ("127.0.0.1", 0)
        handler.close_connection = False
        handler._headers_buffer = []
        out = _Buffer()
        handler.wfile = out
        handler.send_file(path)
        head, _, body = out.getvalue().partition(b"\r\n\r\n")
        lines = head.decode("latin-1").split("\r\n")
        code = int(lines[0].split()[1])
        for line in lines[1:]:
            k, _, v = line.partition(":")
            captured[k.strip().lower()] = v.strip()
        return code, captured, body

    def test_regular_file_is_sent_with_hardening_headers(self):
        f = self.tmp / "shared" / "note.txt"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"hello")
        code, headers, body = self._serve(f)
        self.assertEqual(code, 200)
        self.assertEqual(body, b"hello")
        self.assertEqual(headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(headers.get("cache-control"), "no-store")

    def test_fifo_is_refused_without_blocking(self):
        fifo = self.tmp / "shared" / "pipe"
        fifo.parent.mkdir(parents=True, exist_ok=True)
        os.mkfifo(fifo)
        result: list = []
        t = threading.Thread(target=lambda: result.append(self._serve(fifo)), daemon=True)
        t.start()
        t.join(timeout=3)
        self.assertFalse(t.is_alive(), "send_file blocked on a FIFO")
        self.assertEqual(result[0][0], 404)

    def test_directory_and_symlink_are_refused(self):
        d = self.tmp / "shared" / "dir"
        d.mkdir(parents=True)
        self.assertEqual(self._serve(d)[0], 404)
        link = self.tmp / "shared" / "link"
        link.symlink_to(self.tmp / "config.json")
        self.assertEqual(self._serve(link)[0], 404)


class _Buffer:
    def __init__(self) -> None:
        self._chunks: list[bytes] = []

    def write(self, data: bytes) -> int:
        self._chunks.append(bytes(data))
        return len(data)

    def flush(self) -> None:
        pass

    def getvalue(self) -> bytes:
        return b"".join(self._chunks)


if __name__ == "__main__":
    import unittest

    unittest.main()
