"""Integration tests for the live HTTPS bridge server and the local Qt6/QML GUI bridge."""

from __future__ import annotations

import json
import ssl
import threading
import urllib.error
import urllib.request

from hyprlink_desktop import config, gui, sessions
from hyprlink_desktop import security as sec
from hyprlink_desktop import server as srv

from _base import IsolatedEnvTestCase
from test_security import pair_test_device


class LiveServerTests(IsolatedEnvTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.cfg = sec.load_config()
        self.server = srv.BridgeServer(("127.0.0.1", 0), sec.tls_context())
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.ssl_ctx = ssl._create_unverified_context()
        self.device = pair_test_device("Test Phone")
        self.token = self.device["token"]
        self.vault_token, _ = sessions.create_vault_session(self.device["device_id"])

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    def _req(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        *,
        auth: bool = True,
        token: str | None = None,
        vault: str = "",
        extra_headers: dict[str, str] | None = None,
    ) -> dict:
        headers: dict[str, str] = dict(extra_headers or {})
        if auth:
            headers["Authorization"] = f"Bearer {token if token is not None else self.token}"
        if vault:
            headers["X-Vault-Token"] = vault
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(f"https://127.0.0.1:{self.port}{path}", data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, context=self.ssl_ctx, timeout=5) as resp:
            return json.loads(resp.read())

    def test_public_health_is_minimal(self) -> None:
        health = self._req("GET", "/api/v1/health", auth=False)
        self.assertTrue(health["ok"])
        self.assertEqual(health["auth_protocol"], 2)
        self.assertNotIn("username", health)
        self.assertNotIn("ips", health)
        self.assertNotIn("capabilities", health)

    def test_linux_password_login_endpoint_removed(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req("POST", "/api/v1/auth/login", {"username": "x", "password": "y"}, auth=False)
        self.assertEqual(ctx.exception.code, 404)

    def test_authenticated_status_and_ai_403_when_disabled(self) -> None:
        status = self._req("GET", "/api/v1/status")
        self.assertTrue(status["ok"])
        self.assertTrue(status["ai_disabled"])

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req("POST", "/api/v1/chat", {"prompt": "hi"}, vault=self.vault_token)
        self.assertEqual(ctx.exception.code, 403)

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

    def test_strict_vault_blocks_and_allows_with_fresh_vault_token(self) -> None:
        config.set_strict_vault(True)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req("GET", "/api/v1/macros")
        self.assertEqual(ctx.exception.code, 403)

        # Previous Vault token created before Strict Vault enabled is epoch-invalidated
        with self.assertRaises(urllib.error.HTTPError) as ctx2:
            self._req("GET", "/api/v1/macros", vault=self.vault_token)
        self.assertEqual(ctx2.exception.code, 403)

        fresh_vault, _ = sessions.create_vault_session(self.device["device_id"])
        ok = self._req("GET", "/api/v1/macros", vault=fresh_vault)
        self.assertTrue(ok["ok"])

    def test_vault_lock_immediately_invalidates_only_calling_device_vault(self) -> None:
        config.set_strict_vault(True)
        vtok, _ = sessions.create_vault_session(self.device["device_id"])
        self.assertTrue(self._req("GET", "/api/v1/macros", vault=vtok)["ok"])

        lock = self._req("POST", "/api/v1/vault/lock", {}, vault=vtok)
        self.assertTrue(lock["locked"])

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req("GET", "/api/v1/macros", vault=vtok)
        self.assertEqual(ctx.exception.code, 403)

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
        self.assertIn("vault_modules", st["settings"])
        self.assertIn("vault_ttl", st["settings"])
        self.assertIn("discovery", st["settings"])
        self.assertIn("bind_host", st["settings"])

    def test_gui_local_bridge_security_and_qr_actions(self) -> None:
        r1 = self._gui_req("POST", "/api/action", {"action": "set_strict_vault", "enabled": True}, token=self.ui_token)
        self.assertTrue(r1["ok"])
        self.assertTrue(config.strict_vault_enabled())

        r_mod = self._gui_req("POST", "/api/action", {"action": "set_module_vault", "module": "clipboard", "required": True}, token=self.ui_token)
        self.assertTrue(r_mod["ok"])
        self.assertTrue(config.module_requires_vault("clipboard"))

        r_qr = self._gui_req("POST", "/api/action", {"action": "pair_start"}, token=self.ui_token)
        self.assertTrue(r_qr["ok"])
        self.assertTrue(r_qr["pairing_session"]["qr_svg_data_uri"].startswith("data:image/svg+xml;base64,"))

        r2 = self._gui_req("POST", "/api/action", {"action": "set_discovery", "enabled": False}, token=self.ui_token)
        self.assertTrue(r2["ok"])
        self.assertFalse(config.discovery_enabled())

        r3 = self._gui_req("POST", "/api/action", {"action": "set_bind_host", "host": "127.0.0.1"}, token=self.ui_token)
        self.assertTrue(r3["ok"])
        self.assertEqual(config.bind_host(), "127.0.0.1")

        r4 = self._gui_req("POST", "/api/action", {"action": "set_bind_host", "host": "bad-host"}, token=self.ui_token)
        self.assertFalse(r4["ok"])
