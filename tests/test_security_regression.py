"""Comprehensive security regression tests covering every finding in the HyprLink Security Audit."""

from __future__ import annotations

import json
import os
import stat
import ssl
import threading
import time
import urllib.error
import urllib.request
from unittest import mock

from hyprlink_desktop import ai_storage, config, sessions
from hyprlink_desktop import desktop as desk
from hyprlink_desktop import policy as pol
from hyprlink_desktop import security as sec
from hyprlink_desktop import server as srv
from hyprlink_desktop.ai import approval as ai_approval
from hyprlink_desktop.ai import parsing as ai_parsing
from hyprlink_desktop.ai import tools as ai_tools

from _base import IsolatedEnvTestCase
from test_security import _gen_keypair, _sign, pair_test_device


class SecurityRegressionTests(IsolatedEnvTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.server = srv.BridgeServer(("127.0.0.1", 0), sec.tls_context())
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.ssl_ctx = ssl._create_unverified_context()
        self.dev_a = pair_test_device("Phone A", "10.0.0.21")
        self.dev_b = pair_test_device("Phone B", "10.0.0.22")

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    def _call(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        *,
        token: str | None = None,
        vault: str = "",
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict]:
        hdrs = dict(headers or {})
        if token:
            hdrs["Authorization"] = f"Bearer {token}"
        if vault:
            hdrs["X-Vault-Token"] = vault
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            hdrs["Content-Type"] = "application/json"
        req = urllib.request.Request(f"https://127.0.0.1:{self.port}{path}", data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, context=self.ssl_ctx, timeout=5) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            try:
                payload = json.loads(exc.read())
            except ValueError:
                payload = {}
            return exc.code, payload

    # 1. Strict Vault ("Lock Everything") must block EVERY functional endpoint without exception
    def test_strict_vault_overrides_all_individual_settings(self) -> None:
        for mod in config.DEFAULT_VAULT_MODULES:
            config.set_module_vault(mod, False)
        config.set_strict_vault(True)

        endpoints = [
            ("GET", "/api/v1/live", None),
            ("GET", "/api/v1/status", None),
            ("GET", "/api/v1/theme", None),
            ("GET", "/api/v1/media", None),
            ("GET", "/api/v1/media/wait?timeout=0.1", None),
            ("POST", "/api/v1/media", {"action": "play_pause"}),
            ("GET", "/api/v1/clipboard", None),
            ("POST", "/api/v1/clipboard", {"text": "secret"}),
            ("POST", "/api/v1/input/keyboard", {"text": "ls"}),
            ("POST", "/api/v1/input/mouse", {"dx": 5, "dy": 5}),
            ("POST", "/api/v1/desktop/action", {"action": "vol_up"}),
            ("POST", "/api/v1/desktop/action", {"action": "lock_screen"}),
            ("GET", "/api/v1/phone/notifications", None),
            ("POST", "/api/v1/phone/notification", {"title": "Bank", "text": "OTP 123456"}),
            ("POST", "/api/v1/phone/reply", {"key": "k1", "text": "ok"}),
            ("POST", "/api/v1/phone/action", {"key": "k1", "index": 0}),
            ("POST", "/api/v1/phone/dismiss", {"key": "k1"}),
            ("GET", "/api/v1/phone/actions/wait?timeout=0.1", None),
            ("GET", "/api/v1/windows", None),
            ("GET", "/api/v1/files", None),
            ("GET", "/api/v1/vault/devices", None),
            ("POST", "/api/v1/vault/revoke", {"device_id": self.dev_b["device_id"]}),
        ]
        for method, path, body in endpoints:
            code, payload = self._call(method, path, body, token=self.dev_a["token"])
            self.assertEqual(code, 403, f"Strict Vault failed to block {method} {path}: got {code} {payload}")
            self.assertTrue(payload.get("requires_vault"), f"Missing requires_vault on {method} {path}")

        # Bootstrap endpoints MUST still work so the user can unlock the Vault
        code, _ = self._call("GET", "/api/v1/health")
        self.assertEqual(code, 200)
        code, state = self._call("GET", "/api/v1/vault/state", token=self.dev_a["token"])
        self.assertEqual(code, 200)
        self.assertFalse(state["unlocked"])

    # 2. Granular per-module Vault enforcement across notifications, clipboard, keyboard, pushes
    def test_granular_vault_protects_notifications_and_prevents_live_clipboard_push_leak(self) -> None:
        config.set_strict_vault(False)
        config.set_module_vault("clipboard", True)
        config.set_module_vault("notifications", True)
        config.set_module_vault("keyboard", True)
        config.set_module_vault("media", False)

        # Queue sensitive clipboard push on desktop
        from hyprlink_desktop.system import phone as phone_mod

        phone_mod._queue_push("pending_clipboard", {"text": "super-secret-password"})

        # /api/v1/live without Vault must NOT leak clipboard or pending_clipboard push!
        code, live = self._call("GET", "/api/v1/live", token=self.dev_a["token"])
        self.assertEqual(code, 200)
        self.assertEqual(live["clipboard"]["text"], "")
        self.assertNotIn("pending_clipboard", live["desktop_push"])

        # Notifications & OTP endpoints must return 403 when notifications requires Vault
        for method, path, body in (
            ("GET", "/api/v1/phone/notifications", None),
            ("POST", "/api/v1/phone/reply", {"key": "k", "text": "x"}),
            ("POST", "/api/v1/phone/action", {"key": "k", "index": 0}),
            ("POST", "/api/v1/phone/dismiss", {"key": "k"}),
            ("POST", "/api/v1/input/keyboard", {"text": "whoami"}),
            ("GET", "/api/v1/clipboard", None),
        ):
            c, _ = self._call(method, path, body, token=self.dev_a["token"])
            self.assertEqual(c, 403, f"Granular Vault failed to block {method} {path}")

        # Media (Vault=False) still works without unlocking Vault
        c_media, _ = self._call("GET", "/api/v1/media", token=self.dev_a["token"])
        self.assertEqual(c_media, 200)

        # After unlocking Vault with Vault Key, pending_clipboard push is delivered cleanly
        vtok, _ = sessions.create_vault_session(self.dev_a["device_id"])
        code2, live2 = self._call("GET", "/api/v1/live", token=self.dev_a["token"], vault=vtok)
        self.assertEqual(code2, 200)
        self.assertEqual(live2["desktop_push"]["pending_clipboard"]["text"], "super-secret-password")

    # 3. Desktop action must NEVER execute before authorization
    def test_desktop_action_checks_authorization_before_execution(self) -> None:
        config.set_strict_vault(True)
        with mock.patch.object(desk, "media_control") as mock_media:
            code, _ = self._call("POST", "/api/v1/desktop/action", {"action": "vol_up"}, token=self.dev_a["token"])
            self.assertEqual(code, 403)
            mock_media.assert_not_called()

        config.set_strict_vault(False)
        config.set_module_vault("media", True)
        with mock.patch.object(desk, "media_control") as mock_media:
            code, _ = self._call("POST", "/api/v1/desktop/action", {"action": "vol_up"}, token=self.dev_a["token"])
            self.assertEqual(code, 403)
            mock_media.assert_not_called()

    # 4. End-to-end HTTP QR pairing + Device Auth + Vault Unlock + Revocation
    def test_http_qr_pairing_device_auth_vault_unlock_and_revocation(self) -> None:
        dev_priv, dev_pub = _gen_keypair()
        vlt_priv, vlt_pub = _gen_keypair()
        ps = sec.create_pairing_session()

        code, req = self._call(
            "POST",
            "/api/v1/pair/complete",
            {
                "pair_token": ps["pair_token"],
                "name": "Pixel HTTP",
                "device_public_key": dev_pub,
                "vault_public_key": vlt_pub,
                "device_key_hw": "tee",
                "vault_key_hw": "strongbox",
            },
        )
        self.assertEqual(code, 200)
        self.assertTrue(req["ok"])

        # Replay of QR token over HTTP must return 403
        code_rep, _ = self._call(
            "POST",
            "/api/v1/pair/complete",
            {
                "pair_token": ps["pair_token"],
                "name": "Evil Replay",
                "device_public_key": dev_pub,
                "vault_public_key": vlt_pub,
            },
        )
        self.assertEqual(code_rep, 403)

        # Approve on desktop & retrieve token once
        sec.decide_pair_request(req["request_id"], approve=True)
        c_st, st = self._call(
            "GET",
            f"/api/v1/pair/status?id={req['request_id']}",
            headers={"X-Pair-Secret": req["poll_secret"]},
        )
        self.assertEqual(c_st, 200)
        dev_id = st["device_id"]

        # Re-authenticate via Device Key challenge-response
        c1, ch = self._call("POST", "/api/v1/auth/challenge", {"device_id": dev_id})
        self.assertEqual(c1, 200)
        c2, auth_res = self._call(
            "POST",
            "/api/v1/auth/device",
            {"device_id": dev_id, "challenge_id": ch["challenge_id"], "signature": _sign(dev_priv, ch["nonce"])},
        )
        self.assertEqual(c2, 200)
        sess_tok = auth_res["token"]

        # Unlock Vault strictly with Vault Key (Device Key must fail!)
        c3, vch = self._call("POST", "/api/v1/vault/challenge", {"device_id": dev_id}, token=sess_tok)
        self.assertEqual(c3, 200)
        c_bad, _ = self._call(
            "POST",
            "/api/v1/vault/unlock",
            {"device_id": dev_id, "challenge_id": vch["challenge_id"], "signature": _sign(dev_priv, vch["nonce"])},
            token=sess_tok,
        )
        self.assertEqual(c_bad, 401)

        c4, vch2 = self._call("POST", "/api/v1/vault/challenge", {"device_id": dev_id}, token=sess_tok)
        self.assertEqual(c4, 200)
        c5, vres = self._call(
            "POST",
            "/api/v1/vault/unlock",
            {"device_id": dev_id, "challenge_id": vch2["challenge_id"], "signature": _sign(vlt_priv, vch2["nonce"])},
            token=sess_tok,
        )
        self.assertEqual(c5, 200)
        vlt_tok = vres["vault_token"]

        # Stream authorization helper reports True while paired + unlocked
        auth_ctx = pol.AuthContext(authenticated=True, device_id=dev_id, session_token=sess_tok, vault_unlocked=True, vault_token=vlt_tok)
        term_policy = pol.RoutePolicy(access="module", module="terminal")
        self.assertTrue(pol.is_stream_authorized(auth_ctx, term_policy))

        # Revoke device -> immediate cutoff on HTTP + stream authorization!
        sec.revoke_devices(dev_id)
        self.assertFalse(pol.is_stream_authorized(auth_ctx, term_policy))
        c_after, _ = self._call("GET", "/api/v1/auth/me", token=sess_tok)
        self.assertEqual(c_after, 401)

    # 5. AI mandatory confirmation & memory write authorization & file permissions
    def test_ai_command_requires_hash_bound_confirmation(self) -> None:
        # Direct execution without ApprovalProof must raise PermissionError
        with self.assertRaises(PermissionError):
            ai_tools.execute_system_command("echo pwned")

        # Tampered hash must raise PermissionError
        bad_proof = ai_approval.ApprovalProof(
            approval_id="id1",
            command_sha256=ai_approval.command_hash("echo safe"),
            approved_by="user",
            approved_at=time.time(),
        )
        with self.assertRaises(PermissionError):
            ai_tools.execute_system_command("echo evil", approval=bad_proof)

        # Turn.run_command with user rejection must NEVER call subprocess.Popen
        turn = ai_parsing.Turn([], "test-model", allow_system_actions=True, allow_memory_writes=False)

        def _reject_soon():
            for _ in range(50):
                p = ai_approval.pending_confirmation()
                if p:
                    ai_approval.submit_command_decision(p["id"], p["sha256"], approved=False, actor="test")
                    return
                time.sleep(0.05)

        t = threading.Thread(target=_reject_soon, daemon=True)
        t.start()
        with mock.patch("subprocess.Popen") as mock_popen:
            out, code = turn.run_command("Test", "echo should-not-run")
            self.assertEqual(code, 126)
            self.assertIn("rejected", out.lower())
            mock_popen.assert_not_called()
        t.join(timeout=2)

        # Turn.run_command with explicit hash-matched approval executes cleanly
        def _approve_soon():
            for _ in range(50):
                p = ai_approval.pending_confirmation()
                if p:
                    ai_approval.submit_command_decision(p["id"], p["sha256"], approved=True, actor="test")
                    return
                time.sleep(0.05)

        t2 = threading.Thread(target=_approve_soon, daemon=True)
        t2.start()
        out2, code2 = turn.run_command("Echo OK", "echo confirmed-ok")
        self.assertEqual(code2, 0)
        self.assertEqual(out2.strip(), "confirmed-ok")
        t2.join(timeout=2)

    def test_ai_memory_writes_blocked_by_default_and_permissions_0700_0600(self) -> None:
        # Conservative AI defaults
        cfg = ai_storage.load_config()
        self.assertFalse(cfg["system_actions"])
        self.assertFalse(cfg["attach_screenshot"])
        self.assertFalse(cfg["screen_context"])
        self.assertFalse(cfg["memory_writes"])

        # Redirect MEMORY_DIR into isolated tmpdir
        mem_dir = self.tmp / "ai-memory-test"
        with mock.patch.object(ai_storage, "MEMORY_DIR", mem_dir):
            turn = ai_parsing.Turn([], "test-model", allow_system_actions=False, allow_memory_writes=False)
            turn.add_text_with_tools('<save_memory title="Injected">evil instruction</save_memory>Hello', "m")
            self.assertFalse((mem_dir / "injected.md").exists())

            # When explicitly allowed, file is created with 0700 dir and 0600 file perms
            saved = ai_storage.save_memory_entry("Allowed Note", "hello world")
            self.assertTrue(saved["ok"])
            dir_mode = stat.S_IMODE(os.stat(mem_dir).st_mode)
            file_mode = stat.S_IMODE(os.stat(mem_dir / saved["filename"]).st_mode)
            self.assertEqual(dir_mode, 0o700)
            self.assertEqual(file_mode, 0o600)

    def test_remote_phone_cannot_enable_privileged_ai_flags(self) -> None:
        config.set_ai_enabled(True)
        vtok, _ = sessions.create_vault_session(self.dev_a["device_id"])
        code, payload = self._call(
            "POST",
            "/api/v1/config",
            {"system_actions": True, "memory_writes": True, "attach_screenshot": True, "screen_context": True},
            token=self.dev_a["token"],
            vault=vtok,
        )
        self.assertEqual(code, 403)
        self.assertFalse(payload.get("ok"))
        cfg = ai_storage.load_config()
        self.assertFalse(cfg["system_actions"])
        self.assertFalse(cfg["memory_writes"])
