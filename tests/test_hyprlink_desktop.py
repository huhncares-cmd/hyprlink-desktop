"""Integration tests for the live HTTPS bridge server and the local Qt6/QML GUI bridge."""

from __future__ import annotations

import json
import ssl
import threading
import urllib.error
import urllib.request

from hyprlink_desktop import config
from hyprlink_desktop import gui
from hyprlink_desktop import security as sec
from hyprlink_desktop import server as srv

from _base import IsolatedEnvTestCase


class LiveServerTests(IsolatedEnvTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.cfg = sec.load_config()
        self.server = srv.BridgeServer(("127.0.0.1", 0), sec.tls_context())
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.ssl_ctx = ssl._create_unverified_context()
        self.token = sec.create_session_token(self.cfg)
        self.shell_token = sec.create_shell_token(self.cfg)

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    def _req(self, method: str, path: str, body: dict | None = None, *, auth: bool = True, shell: str = "") -> dict:
        headers: dict[str, str] = {}
        if auth:
            headers["Authorization"] = f"Bearer {self.token}"
        if shell:
            headers["X-Shell-Token"] = shell
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(f"https://127.0.0.1:{self.port}{path}", data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, context=self.ssl_ctx, timeout=5) as resp:
            return json.loads(resp.read())

    def test_public_health_and_discovery_privacy(self) -> None:
        health = self._req("GET", "/api/v1/health", auth=False)
        self.assertTrue(health["ok"])
        self.assertEqual(health["service"], "quickshell-ai-mobile-bridge")
        self.assertFalse(health["capabilities"]["ai"])
        self.assertEqual(health["username"], sec.CURRENT_USER)

        config.set_discovery_enabled(False)
        hidden = self._req("GET", "/api/v1/health", auth=False)
        self.assertEqual(hidden["username"], "")
        self.assertEqual(hidden["ips"], [])

    def test_authenticated_status_and_ai_503_when_disabled(self) -> None:
        status = self._req("GET", "/api/v1/status")
        self.assertTrue(status["ok"])
        self.assertTrue(status["ai_disabled"])

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req("POST", "/api/v1/chat", {"prompt": "hi"}, shell=self.shell_token)
        self.assertEqual(ctx.exception.code, 503)

    def test_macros_roundtrip(self) -> None:
        res = self._req("POST", "/api/v1/macros", {"label": "Mute", "kind": "action", "action": "vol_mute"})
        self.assertEqual(len(res["macros"]), 1)
        self.assertEqual(res["macros"][0]["label"], "Mute")

    def test_module_disable_enforces_403_on_macropad_media_notifications(self) -> None:
        config.set_module_enabled("macropad", False)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req("GET", "/api/v1/macros")
        self.assertEqual(ctx.exception.code, 403)

        config.set_module_enabled("media", False)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req("GET", "/api/v1/media")
        self.assertEqual(ctx.exception.code, 403)

        config.set_module_enabled("notifications", False)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req("POST", "/api/v1/phone/notification", {"title": "Test", "text": "Hello"})
        self.assertEqual(ctx.exception.code, 403)

    def test_strict_vault_blocks_and_allows_with_shell_token(self) -> None:
        config.set_strict_vault(True)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req("GET", "/api/v1/macros")
        self.assertEqual(ctx.exception.code, 403)

        ok = self._req("GET", "/api/v1/macros", shell=self.shell_token)
        self.assertTrue(ok["ok"])

    def test_shell_lock_immediately_invalidates_shell_token(self) -> None:
        config.set_strict_vault(True)
        self.assertTrue(self._req("GET", "/api/v1/macros", shell=self.shell_token)["ok"])

        lock = self._req("POST", "/api/v1/shell/lock", {})
        self.assertTrue(lock["locked"])

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req("GET", "/api/v1/macros", shell=self.shell_token)
        self.assertEqual(ctx.exception.code, 403)

    def test_global_rate_limit_does_not_block_valid_bearer_session(self) -> None:
        orig_fails = dict(srv.LIMITER._fails)
        try:
            for idx in range(10):
                for _ in range(5):
                    srv.LIMITER.fail(f"198.51.100.{idx}")
            self.assertTrue(self._req("GET", "/api/v1/auth/me")["ok"])
        finally:
            srv.LIMITER._fails.clear()
            srv.LIMITER._fails.update(orig_fails)

    def test_unauthenticated_post_rejected_before_body(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req("POST", "/api/v1/macros", {"label": "x"}, auth=False)
        self.assertEqual(ctx.exception.code, 401)


class GuiLocalBridgeTests(IsolatedEnvTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ui_token = "test-gui-token-123"
        self.bs = gui._BridgeState()
        self.srv, self.port = gui._start_local_bridge(self.ui_token, self.bs)

    def tearDown(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def _gui_req(self, method: str, path: str, body: dict | None = None, *, token: str | None = None) -> dict:
        headers: dict[str, str] = {}
        if token is not None:
            headers["X-HyprLink-UI-Token"] = token
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=5) as resp:
            return json.loads(resp.read())

    def test_gui_local_bridge_auth_and_state(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._gui_req("GET", "/api/state", token="wrong-token")
        self.assertEqual(ctx.exception.code, 403)

        st = self._gui_req("GET", "/api/state", token=self.ui_token)
        self.assertTrue(st["ok"])
        self.assertIn("strict_vault", st["settings"])
        self.assertIn("discovery", st["settings"])
        self.assertIn("bind_host", st["settings"])

    def test_gui_local_bridge_settings_actions(self) -> None:
        r1 = self._gui_req("POST", "/api/action", {"action": "set_strict_vault", "enabled": True}, token=self.ui_token)
        self.assertTrue(r1["ok"])
        self.assertTrue(config.strict_vault_enabled())

        r2 = self._gui_req("POST", "/api/action", {"action": "set_discovery", "enabled": False}, token=self.ui_token)
        self.assertTrue(r2["ok"])
        self.assertFalse(config.discovery_enabled())

        r3 = self._gui_req("POST", "/api/action", {"action": "set_bind_host", "host": "127.0.0.1"}, token=self.ui_token)
        self.assertTrue(r3["ok"])
        self.assertEqual(config.bind_host(), "127.0.0.1")

        r4 = self._gui_req("POST", "/api/action", {"action": "set_bind_host", "host": "bad-host"}, token=self.ui_token)
        self.assertFalse(r4["ok"])
