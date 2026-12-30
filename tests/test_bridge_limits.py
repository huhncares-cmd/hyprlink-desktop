"""Connection slots, header-only tokens, audit log size, certificate and redirect hardening."""

from __future__ import annotations

import http.server
import shlex
import socket
import ssl
import threading
import time
import unittest
import urllib.error
from unittest import mock

from _base import IsolatedEnvTestCase
from cryptography import x509
from test_security import pair_test_device

from hyprlink_desktop import policy as pol
from hyprlink_desktop import security as sec
from hyprlink_desktop import server as srv
from hyprlink_desktop.ai import oauth
from hyprlink_desktop.system import phone as phone_mod


class ConnectionSlotTests(IsolatedEnvTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.server = srv.BridgeServer(("127.0.0.1", 0), sec.tls_context())
        self.addCleanup(self.server.server_close)

    def _fill(self, hosts: int = 20) -> int:
        """Many LAN hosts open as many connections as they can; returns how many places are taken."""
        for host in range(1, hosts + 1):
            for port in range(srv.MAX_CONNS_PER_IP):
                self.server._admit_locked((f"10.0.1.{host}", port))
        return len(self.server._unknown_conns)

    def test_unknown_hosts_cannot_take_all_slots(self):
        self.server.note_authenticated(("10.0.0.5", 1))
        self.assertEqual(self._fill(), srv.MAX_UNKNOWN_CONNS)
        self.assertLess(srv.MAX_UNKNOWN_CONNS, srv.MAX_CONCURRENT_CONNS - srv.MAX_CONNS_PER_IP)
        self.assertTrue(self.server._admit_locked(("10.0.0.5", 2)))

    def test_a_new_phone_gets_in_while_others_take_all_places(self):
        for hosts in (2, 20, 200):  # also when every address has only one connection
            self._fill(hosts)
            self.assertTrue(self.server._admit_locked(("10.0.0.6", hosts)), hosts)
            self.assertIn(("10.0.0.6", hosts), self.server._unknown_conns)
            self.assertEqual(len(self.server._unknown_conns), srv.MAX_UNKNOWN_CONNS)

    def test_real_connections_are_closed_to_make_room(self):
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        port = self.server.server_address[1]
        context = ssl._create_unverified_context()

        def connect(ip: str) -> socket.socket:
            sock = socket.create_connection(("127.0.0.1", port), timeout=5, source_address=(ip, 0))
            self.addCleanup(sock.close)
            return sock

        with mock.patch.object(srv, "_is_loopback_host", return_value=False):
            for ip in ("127.0.0.2", "127.0.0.3"):
                for i in range(srv.MAX_CONNS_PER_IP):
                    if i % 2:
                        connect(ip).sendall(b"\x16\x03\x01")  # a handshake that never goes on
                    else:
                        self.addCleanup(context.wrap_socket(connect(ip)).close)  # signed in to nothing, silent
            deadline = time.monotonic() + 5
            while len(self.server._unknown_conns) < srv.MAX_UNKNOWN_CONNS and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(len(self.server._unknown_conns), srv.MAX_UNKNOWN_CONNS)
            for _ in range(4):
                tls = context.wrap_socket(connect("127.0.0.9"))
                self.addCleanup(tls.close)
                tls.sendall(b"GET /api/v1/health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
                self.assertIn(b" 200 ", tls.recv(100))
            deadline = time.monotonic() + 5
            while sum(self.server._ip_counts.values()) > srv.MAX_UNKNOWN_CONNS and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertLessEqual(sum(self.server._ip_counts.values()), srv.MAX_UNKNOWN_CONNS)  # really gone

    def test_known_hosts_still_have_a_limit_and_expire(self):
        self.server.note_authenticated(("10.0.0.5", 1))
        self.assertEqual(sum(self.server._admit_locked(("10.0.0.5", p)) for p in range(40)), srv.MAX_CONNS_PER_IP)
        self.server._ip_counts.clear()
        self._fill()
        self.assertTrue(self.server._admit_locked(("10.0.0.5", 98)))
        self.assertNotIn(("10.0.0.5", 98), self.server._unknown_conns)
        self.server._known_hosts["10.0.0.5"] -= srv.KNOWN_HOST_TTL + 1
        self.assertTrue(self.server._admit_locked(("10.0.0.5", 99)))
        self.assertIn(("10.0.0.5", 99), self.server._unknown_conns)

    def test_signing_in_frees_the_unknown_slot(self):
        self.assertTrue(self.server._admit_locked(("10.0.0.7", 1)))
        self.assertEqual(len(self.server._unknown_conns), 1)
        self.server.note_authenticated(("10.0.0.7", 1))
        self.assertEqual(self.server._unknown_conns, {})
        for i in range(srv.MAX_KNOWN_HOSTS + 10):
            self.server.note_authenticated((f"10.1.0.{i}", 1))
        self.assertEqual(len(self.server._known_hosts), srv.MAX_KNOWN_HOSTS)


class HeaderOnlyTokenTests(IsolatedEnvTestCase):
    def test_tokens_in_the_url_are_ignored(self):
        self.server = srv.BridgeServer(("127.0.0.1", 0), sec.tls_context())
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        import http.client
        import ssl

        token = pair_test_device("Phone A", "10.0.0.31")["token"]
        for path, headers, expected in (
            (f"/api/v1/auth/me?token={token}", {}, 401),
            ("/api/v1/auth/me", {"Authorization": f"Bearer {token}"}, 200),
        ):
            conn = http.client.HTTPSConnection("127.0.0.1", self.server.server_address[1], timeout=5, context=ssl._create_unverified_context())
            conn.request("GET", path, headers=headers)
            self.assertEqual(conn.getresponse().status, expected)
            conn.close()
        self.assertEqual(pol.extract_vault_token({"X-Vault-Token": "v"}), "v")


class AuditAndCertificateTests(IsolatedEnvTestCase):
    def test_audit_log_is_rotated_and_stays_private(self):
        with mock.patch.object(sec, "AUDIT_MAX_BYTES", 1000):
            for i in range(60):
                sec.audit("10.0.0.1", "EVENT", f"n{i}")
        log = sec.qc.data_path("shell-audit.log")
        old = log.with_name("shell-audit.log.1")
        self.assertLess(log.stat().st_size, 1100)
        self.assertLess(old.stat().st_size, 1100)
        self.assertEqual([p.stat().st_mode & 0o777 for p in (log, old)], [0o600, 0o600])
        lines = (old.read_text() + log.read_text()).splitlines()
        self.assertIn("'n59'", lines[-1])
        numbers = [int(line.rsplit("'n", 1)[1].rstrip("'")) for line in lines]
        self.assertEqual(numbers, list(range(numbers[0], 60)), "no event may get lost while rotating")

    def test_new_certificate_cannot_sign_others_and_an_existing_one_is_kept(self):
        cert_path, _, fingerprint = sec.ensure_tls()
        cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
        self.assertFalse(cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca)
        self.assertEqual(sec.ensure_tls()[2], fingerprint)


class OAuthRedirectTests(unittest.TestCase):
    def test_token_request_never_follows_a_redirect(self):
        hits: list[str] = []

        class Redirecting(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                hits.append(self.path)
                self.send_response(302)
                self.send_header("Location", "/elsewhere")
                self.end_headers()

            def do_GET(self):
                hits.append(self.path)
                self.send_response(200)
                self.end_headers()

            def log_message(self, *_):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Redirecting)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with mock.patch.object(oauth, "OPENAI_TOKEN_URL", f"http://127.0.0.1:{server.server_address[1]}/token"):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                oauth._token_request({"refresh_token": "secret"})
            ctx.exception.close()
        self.assertEqual(hits, ["/token"])


class AdbDeviceChoiceTests(IsolatedEnvTestCase):
    EMULATOR = "emulator-5554 device product:sdk model:sdk_gphone64 device:emu"
    WIFI = "10.0.0.31:40123 device product:x model:Pixel_11_Pro device:y"
    USB = "2B041FDH2 device product:x model:Pixel_11_Pro device:y"

    def test_the_paired_phone_wins_over_other_attached_devices(self):
        phone_mod.update_phone(ip="10.0.0.31", name="Pixel 11 Pro")
        self.assertEqual(phone_mod._pick_adb_device([self.EMULATOR, self.WIFI])["serial"], "10.0.0.31:40123")
        self.assertEqual(phone_mod._pick_adb_device([self.EMULATOR, self.USB])["serial"], "2B041FDH2")
        self.assertNotIn("ambiguous", phone_mod._pick_adb_device([self.EMULATOR]))
        self.assertEqual(phone_mod._pick_adb_device(["", "abc offline"]), {})

    def test_a_file_is_only_queued_for_the_app(self):
        """A copy over ADB as well would arrive twice."""
        shared = self.tmp / "report.pdf"
        shared.write_bytes(b"x")
        listing = mock.Mock(returncode=0, stdout=f"List of devices attached\n{self.USB}\n", stderr="")
        with mock.patch.object(phone_mod.qc, "run", return_value=listing) as run:
            phone_mod.phone_share_file(str(shared))
        self.assertFalse([c.args[0] for c in run.call_args_list if "push" in c.args[0]])

    def test_no_device_is_woken_up_when_it_is_unclear_which(self):
        listing = mock.Mock(returncode=0, stdout=f"List of devices attached\n{self.EMULATOR}\n{self.USB}\n", stderr="")
        with mock.patch.object(phone_mod.qc, "run", return_value=listing) as run:
            phone_mod.phone_ping()
        commands = [c.args[0] for c in run.call_args_list]
        self.assertFalse([c for c in commands if "keyevent" in c], commands)

    def test_the_whole_text_arrives_on_the_phone(self):
        listing = mock.Mock(returncode=0, stdout=f"List of devices attached\n{self.USB}\n", stderr="")
        with mock.patch.object(phone_mod.qc, "run", return_value=listing) as run:
            phone_mod.phone_ping()
        post = next(c.args[0] for c in run.call_args_list if "notification" in c.args[0][-1])
        self.assertEqual(shlex.split(post[-1])[-2:], ["hyprlink_ping", "Your PC is looking for this phone"])  # what the shell there reads


if __name__ == "__main__":
    unittest.main()
