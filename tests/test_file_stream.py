"""Files of any size between phone and PC: in pieces, continued after a broken connection."""

from __future__ import annotations

import os
import socket
import ssl
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

from hyprlink_desktop import common as qc
from hyprlink_desktop import config
from hyprlink_desktop import security as sec
from hyprlink_desktop import server as srv
from hyprlink_desktop.routes import bridge
from hyprlink_desktop.system import phone, uploads

from _base import IsolatedEnvTestCase
from test_security import pair_test_device
import test_security_hardening as _hardening

STREAM = "/api/v1/files/stream"
ID = "upload-0123456789abcdef"


class FileStreamTests(IsolatedEnvTestCase):
    _raw_call = _hardening.SecurityHardeningTests._raw_call
    _call = _hardening.SecurityHardeningTests._call

    def setUp(self) -> None:
        super().setUp()
        config.save_user_config({"shared_dir": str(self.tmp / "shared")})
        config.set_module_vault("files", False)
        server = srv.BridgeServer(("127.0.0.1", 0), sec.tls_context())
        self.port = server.server_address[1]
        self.ssl_ctx = ssl._create_unverified_context()
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.phone = pair_test_device("phone")
        self.token = self.phone["token"]
        home = tempfile.TemporaryDirectory()  # not in self.tmp: next to the settings nothing is served
        self.addCleanup(home.cleanup)
        self.notified: list[tuple] = []
        for target, name, value in (
            (qc, "notify", lambda *a: self.notified.append(a)),
            (qc, "HOME", Path(home.name)),
            (bridge.desk, "xdg_open", mock.Mock(return_value=True)),
        ):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _send(self, data: bytes, *, size: int | None = None, offset: int = 0, token: str = "", announce: int | None = None, **query) -> tuple[int, bytes]:
        """POST with the bytes as they are. `announce` promises more than is sent, then the connection breaks."""
        params = {"id": ID, "name": "film.mkv", "size": len(data) if size is None else size, "offset": offset, **query}
        head = (
            f"POST {STREAM}?{urllib.parse.urlencode(params)} HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {token or self.token}\r\n"
            f"Content-Length: {len(data) if announce is None else announce}\r\n\r\n"
        )
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as raw, self.ssl_ctx.wrap_socket(raw, server_hostname="127.0.0.1") as tls:
            tls.sendall(head.encode() + data)
            if announce is not None:
                # What is still on its way when a connection breaks is lost, that would make the test random.
                deadline = time.monotonic() + 5
                while self._offset(params["size"])["offset"] < offset + len(data) and time.monotonic() < deadline:
                    time.sleep(0.02)
                return 0, b""
            answer = b""
            while b"\r\n\r\n" not in answer or not answer.rstrip().endswith(b"}"):
                chunk = tls.recv(65536)
                if not chunk:
                    break
                answer += chunk
        return int(answer.split()[1]), answer

    def _offset(self, size: int, **kw) -> dict:
        return self._call("GET", f"{STREAM}?id={ID}&size={size}", token=kw.get("token", self.token))[1]

    def _parts(self) -> list:
        return list(config.shared_dir().glob(".hyprlink-*.part"))

    def test_a_broken_upload_goes_on_where_it_stopped(self) -> None:
        data = os.urandom(700_000)
        self.assertEqual(self._offset(len(data)), {"ok": True, "offset": 0})
        self._send(data[:300_000], size=len(data), announce=len(data))
        self.assertEqual(self._offset(len(data))["offset"], 300_000)
        self.assertEqual([p.name for p in config.shared_dir().iterdir() if not p.name.startswith(".")], [])

        code, _ = self._send(data[300_000:], size=len(data), offset=300_000, open=1)
        self.assertEqual(code, 200)
        saved = config.shared_dir() / "film.mkv"
        self.assertEqual(saved.read_bytes(), data)
        self.assertEqual(self._parts(), [])
        bridge.desk.xdg_open.assert_called_once_with(str(saved))
        self.assertEqual(len(self.notified), 1)
        # The answer may get lost: asked again, the PC knows that it has the file.
        self.assertEqual(self._offset(len(data)), {"ok": True, "offset": len(data), "filename": "film.mkv", "path": str(saved)})

    def test_names_are_cleaned_and_nothing_is_overwritten(self) -> None:
        for number in range(2):
            self.assertEqual(self._send(b"x", name="../../.ssh/keys", id=f"{ID}{number}")[0], 200)
        names = sorted(p.name for p in config.shared_dir().iterdir())
        self.assertEqual(len(names), 2)
        self.assertTrue(all("/" not in n and not n.startswith(".") for n in names), names)

    def test_an_empty_file_arrives_too(self) -> None:
        self.assertEqual(self._send(b"", name="empty.txt")[0], 200)
        self.assertEqual((config.shared_dir() / "empty.txt").read_bytes(), b"")

    def test_an_upload_belongs_to_one_phone(self) -> None:
        with mock.patch.object(uploads, "claim_incoming_name", side_effect=AssertionError):
            self.assertEqual(self._send(b"abc", size=10)[0], 409)
        self.assertEqual(self._offset(10)["offset"], 3)
        other = pair_test_device("other")["token"]
        self.assertEqual(self._offset(10, token=other)["offset"], 0)
        self.assertEqual(self._send(b"defghij", size=10, offset=3, token=other)[0], 409)

    def test_more_than_announced_and_gaps_are_not_written(self) -> None:
        self.assertEqual(self._send(b"abcdef", size=3)[0], 200)
        self.assertEqual((config.shared_dir() / "film.mkv").read_bytes(), b"abc")
        self.assertEqual(self._send(b"def", size=6, offset=3)[0], 409)
        for bad in ({"id": "short"}, {"id": "../../../../../etc/passwd"}, {"size": "-1"}, {"offset": "-1"}):
            self.assertEqual(self._send(b"x", **bad)[0], 400, bad)

    def test_a_full_disk_is_told_before_anything_is_sent(self) -> None:
        with mock.patch.object(uploads.shutil, "disk_usage", return_value=mock.Mock(free=uploads._KEEP_FREE + 100)):
            self.assertEqual(self._offset(100)["offset"], 0)
            code, res = self._call("GET", f"{STREAM}?id={ID}&size=101", token=self.token)
        self.assertEqual((code, res["ok"]), (507, False))

    def test_locked_or_unknown_phones_leave_nothing(self) -> None:
        config.set_module_vault("files", True)
        self.assertEqual(self._send(b"x" * 10_000)[0], 403)
        code, answer = self._send(b"GET / HTTP/1.1\r\n\r\n")  # small bodies are not the next request either
        self.assertEqual((code, answer.count(b"HTTP/1.1 "), b"Connection: close" in answer), (403, 1, True))
        self.assertEqual(self._send(b"x" * 10_000, token="wrong")[0], 401)
        self.assertEqual(self._parts(), [])

    def test_several_files_are_announced_once(self) -> None:
        for number, count in enumerate((0, 0, 3)):
            self._send(b"x", id=f"{ID}{number}", name=f"{number}.txt", count=count)
        self.assertEqual(len(self.notified), 1)
        self.assertIn("3", self.notified[0][0])

    def test_forgotten_pieces_are_removed(self) -> None:
        self._send(b"abc", size=10)
        old = time.time() - uploads._KEEP_PARTS_S - 1
        os.utime(self._parts()[0], (old, old))
        self._offset(99)
        self.assertEqual(self._parts(), [])

    def test_a_download_goes_on_where_it_stopped(self) -> None:
        file = qc.HOME / "film.mkv"
        file.write_bytes(bytes(range(256)) * 10)
        address = f"/api/v1/files/download?path={file}"

        def get(**headers) -> tuple[int, dict, bytes]:
            return self._raw_call("GET", address, token=self.token, headers={k.replace("_", "-"): v for k, v in headers.items()})

        code, head, body = get()
        self.assertEqual((code, len(body), head["accept-ranges"]), (200, 2560, "bytes"))
        code, part, body = get(Range="bytes=2550-", If_Range=head["etag"])
        self.assertEqual((code, part["content-range"], body), (206, "bytes 2550-2559/2560", bytes(range(246, 256))))
        # Changed in between, or a wish we do not know: the whole file.
        self.assertEqual(get(Range="bytes=2550-", If_Range='"other"')[0], 200)
        for wish in ("bytes=0-", "bytes=9999-", "bytes=-5", "bytes=1-2,5-6", "lines=1-"):
            self.assertEqual((get(Range=wish)[0], len(get(Range=wish)[2])), (200, 2560), wish)

    def test_a_pushed_file_is_done_when_its_end_was_sent(self) -> None:
        file = self.tmp / "a.txt"
        file.write_bytes(b"0123456789")
        with mock.patch.object(phone, "phone_status", return_value={}):
            phone.phone_share_file(str(file))
        device = self.phone["device_id"]
        with mock.patch.object(phone, "_target_device", return_value=device):
            phone.phone_share_file(str(file))
        pushed = phone.take_pending_pushes(device_id=device)["pending_file"]
        code, _, body = self._raw_call("GET", f"/api/v1/push/file?id={pushed['id']}", token=self.token, headers={"Range": "bytes=4-"})
        self.assertEqual((code, body), (206, b"456789"))
        waiting = phone._phone_state().get(f"pending_file@{device}") or []
        self.assertNotIn(pushed["id"], [i["id"] for i in waiting])


if __name__ == "__main__":
    unittest.main()
