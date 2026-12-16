"""The GUI's local HTTP bridge: loopback-only, token-gated, DNS-rebinding resistant."""

from __future__ import annotations

import http.client
import json
import os
import stat
import unittest
from pathlib import Path
from unittest import mock

from _base import IsolatedEnvTestCase

from hyprlink_desktop import gui


class GuiBridgeTests(IsolatedEnvTestCase):
    TOKEN = "t0k3n-for-tests-0123456789abcdef"

    def setUp(self):
        super().setUp()
        self.srv, self.port = gui._start_local_bridge(self.TOKEN, gui._BridgeState())
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def _req(self, method, path, *, token=None, host=None, body=None, raw_body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(conn.close)
        headers = {}
        if token is not None:
            headers["X-HyprLink-UI-Token"] = token
        data = raw_body if raw_body is not None else (json.dumps(body).encode() if body is not None else None)
        if data is not None:
            headers["Content-Type"] = "application/json"
        conn.putrequest(method, path, skip_host=host is not None)
        if host is not None:
            conn.putheader("Host", host)
        for k, v in headers.items():
            conn.putheader(k, v)
        if data is not None:
            conn.putheader("Content-Length", str(len(data)))
        conn.endheaders(data)
        resp = conn.getresponse()
        payload = resp.read()
        try:
            return resp.status, json.loads(payload or b"{}")
        except ValueError:
            return resp.status, {}

    def test_listens_on_loopback_only(self):
        self.assertEqual(self.srv.server_address[0], "127.0.0.1")

    def test_token_is_required(self):
        self.assertEqual(self._req("GET", "/api/theme")[0], 403)
        self.assertEqual(self._req("GET", "/api/theme", token="wrong")[0], 403)
        self.assertEqual(self._req("GET", "/api/theme", token="")[0], 403)
        code, res = self._req("GET", "/api/theme", token=self.TOKEN)
        self.assertEqual(code, 200)
        self.assertTrue(res["ok"])

    def test_foreign_host_header_is_rejected_even_with_token(self):
        # DNS rebinding: a web page resolving evil.example to 127.0.0.1 sends its own Host.
        code, res = self._req("GET", "/api/theme", token=self.TOKEN, host=f"evil.example:{self.port}")
        self.assertEqual(code, 403)
        self.assertIn("Host", res["error"])
        for ok_host in (f"127.0.0.1:{self.port}", f"localhost:{self.port}"):
            self.assertEqual(self._req("GET", "/api/theme", token=self.TOKEN, host=ok_host)[0], 200)

    def test_query_token_only_works_for_the_media_route(self):
        self.assertEqual(self._req("GET", f"/api/theme?token={self.TOKEN}")[0], 403)
        # Media route accepts the query token (for <Image source>); unknown id -> 404, not 403.
        self.assertEqual(self._req("GET", f"/api/clipboard/media?id=abc&token={self.TOKEN}")[0], 404)
        self.assertEqual(self._req("GET", "/api/clipboard/media?id=abc&token=nope")[0], 403)

    def test_unknown_routes_and_bad_bodies(self):
        self.assertEqual(self._req("GET", "/api/nope", token=self.TOKEN)[0], 404)
        with mock.patch.dict(gui._GUI_ROUTES, {("POST", "/api/echo"): (lambda h, qs, body: (200, {"body": body}), False)}):
            self.assertEqual(self._req("POST", "/api/echo", token=self.TOKEN, raw_body=b"{not json")[1]["body"], {})
            self.assertEqual(self._req("POST", "/api/echo", token=self.TOKEN, raw_body=b"[1,2]")[1]["body"], {})
            self.assertEqual(self._req("POST", "/api/echo", token=self.TOKEN, body={"a": 1})[1]["body"], {"a": 1})

    def test_handler_errors_become_json_500(self):
        def boom(h, qs, body):
            raise RuntimeError("kaputt")

        with mock.patch.dict(gui._GUI_ROUTES, {("GET", "/api/boom"): (boom, False)}):
            code, res = self._req("GET", "/api/boom", token=self.TOKEN)
        self.assertEqual(code, 500)
        self.assertFalse(res["ok"])


class RunGuiTokenFileTests(IsolatedEnvTestCase):
    def test_token_file_is_private_and_removed_after_exit(self):
        seen = {}

        class _Proc:
            def __init__(self, argv, executable=None, env=None):
                tf = next(a for a in argv if a.startswith("--token-file=")).split("=", 1)[1]
                seen["path"] = tf
                seen["mode"] = stat.S_IMODE(os.stat(tf).st_mode)
                seen["token"] = Path(tf).read_text(encoding="utf-8")
                seen["argv"] = argv

            def wait(self):
                return 0

        with mock.patch.object(gui.shutil, "which", return_value="/usr/bin/qml6"), \
                mock.patch.object(gui.subprocess, "Popen", _Proc):
            self.assertEqual(gui.run_gui(initial_page="settings"), 0)
        self.assertEqual(seen["mode"], 0o600)
        self.assertGreaterEqual(len(seen["token"]), 32)
        self.assertNotIn(seen["token"], " ".join(seen["argv"]), "token must not appear in argv")
        self.assertIn("--page=settings", seen["argv"])
        self.assertFalse(os.path.exists(seen["path"]))

    def test_unknown_page_is_not_forwarded(self):
        argv = {}

        class _Proc:
            def __init__(self, a, executable=None, env=None):
                argv["a"] = a

            def wait(self):
                return 0

        with mock.patch.object(gui.shutil, "which", return_value="/usr/bin/qml6"), \
                mock.patch.object(gui.subprocess, "Popen", _Proc):
            gui.run_gui(initial_page="--evil")
        self.assertFalse(any(x.startswith("--page=") for x in argv["a"]))


if __name__ == "__main__":
    unittest.main()
