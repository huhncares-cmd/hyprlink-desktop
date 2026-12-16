"""Half-open connections must not hold one of the bridge's connection slots for long."""

from __future__ import annotations

import socket
import ssl
import threading
import time
import unittest
from unittest import mock

from hyprlink_desktop import security as sec
from hyprlink_desktop import server as srv

from _base import IsolatedEnvTestCase


class HandshakeTimeoutTests(IsolatedEnvTestCase):
    def setUp(self) -> None:
        super().setUp()
        patcher = mock.patch.object(srv, "HANDSHAKE_TIMEOUT", 0.5)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.server = srv.BridgeServer(("127.0.0.1", 0), sec.tls_context())
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def _closed_within(self, sock: socket.socket, seconds: float) -> bool:
        sock.settimeout(seconds)
        start = time.monotonic()
        try:
            while sock.recv(1024):
                pass
        except (socket.timeout, TimeoutError):
            return False
        except OSError:
            pass
        return time.monotonic() - start < seconds

    def test_silent_tcp_connection_is_dropped(self):
        with socket.create_connection(("127.0.0.1", self.port)) as raw:
            self.assertTrue(self._closed_within(raw, 3.0))

    def test_tls_connection_without_request_is_dropped(self):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with socket.create_connection(("127.0.0.1", self.port)) as raw, ctx.wrap_socket(raw) as tls:
            self.assertTrue(self._closed_within(tls, 3.0))

    def test_a_prompt_request_is_still_served(self):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with socket.create_connection(("127.0.0.1", self.port)) as raw, ctx.wrap_socket(raw) as tls:
            tls.sendall(b"GET /api/v1/health HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
            tls.settimeout(3)
            data = b""
            while chunk := tls.recv(4096):
                data += chunk
        self.assertTrue(data.startswith(b"HTTP/1.1 200"), data[:60])


if __name__ == "__main__":
    unittest.main()
