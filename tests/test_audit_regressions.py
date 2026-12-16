"""Regression tests for v2.1.2 security audit findings."""

from __future__ import annotations

import base64
import http.client
import json
import os
import socket
import ssl
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from _base import IsolatedEnvTestCase

from hyprlink_desktop import ai_storage, config, gui, security as sec, server as srv
from hyprlink_desktop.ai import approval as ai_approval, oauth as ai_oauth, parsing as ai_parsing, providers as ai_providers, tools as ai_tools
from hyprlink_desktop.system import files as sys_files, media as sys_media, notifications as sys_notifs, phone as sys_phone, uinput as sys_uinput


class AuditRegressionTests(IsolatedEnvTestCase):
    def test_ai_approval_blocks_osc_escape_and_bidi_spoofing_fail_closed(self) -> None:
        # Crafted OSC sequence that previously disappeared from sanitize_display_text while executing in bash
        spoofed = "ls # \x1b]\nid\n# \x07"
        self.assertTrue(ai_approval.contains_unsafe_command_chars(spoofed))
        proof, outcome = ai_approval.request_command_approval(spoofed, "List files", timeout=1.0)
        self.assertIsNone(proof)
        self.assertEqual(outcome, "blocked_unsafe")
        with self.assertRaises(PermissionError):
            ai_tools.execute_system_command(spoofed, approval=None)

        # Bidi override also blocked fail-closed
        bidi_cmd = "echo hello\u202eworld"
        proof2, outcome2 = ai_approval.request_command_approval(bidi_cmd, "Echo", timeout=1.0)
        self.assertIsNone(proof2)
        self.assertEqual(outcome2, "blocked_unsafe")

    def test_ai_approval_proof_expiration_is_enforced(self) -> None:
        cmd = "echo expired-test"
        digest = ai_approval.command_hash(cmd)
        proof = ai_approval._issue_grant("exp-test-id", digest, "desktop", time.time())
        # Force expiry in server grant table
        with ai_approval._APPROVAL_LOCK:
            ai_approval._ISSUED_APPROVALS[proof.approval_id]["expires_at"] = time.time() - 1.0
        self.assertFalse(ai_approval.verify_proof(cmd, proof))
        self.assertFalse(ai_approval.consume_proof(cmd, proof))

    def test_save_memory_overwrite_hashes_full_content_and_blocks_symlinks(self) -> None:
        orig_mem = ai_storage.MEMORY_DIR
        mem_dir = self.tmp / "ai-memory"
        mem_dir.mkdir(mode=0o700)
        secret = self.tmp / "outside-secret.txt"
        secret.write_text("TOP_SECRET_VALUE", encoding="utf-8")
        link = mem_dir / "leak.md"
        link.symlink_to(secret)
        try:
            ai_storage.MEMORY_DIR = mem_dir
            # Symlink must be ignored by list_memories and rejected by save/delete
            mems = ai_storage.list_memories()
            self.assertFalse(any(m["filename"] == "leak.md" for m in mems))
            with self.assertRaises(ValueError):
                ai_storage.save_memory_entry("leak", "overwrite")
            del_res = ai_storage.delete_memory_entry("leak.md")
            self.assertFalse(del_res["ok"])
            self.assertTrue(secret.exists())

            # Full content (>300 chars) must be passed to request_command_approval on overwrite
            ai_storage.save_memory_entry("notes", "initial content")
            long_body = "A" * 350 + "HIDDEN_TAIL_INSTRUCTION"
            captured: list[str] = []

            def fake_approve(cmd_preview: str, _desc: str, **_kw):
                captured.append(cmd_preview)
                return None, "rejected"

            turn = ai_parsing.Turn([], "test-model", allow_memory_writes=True)
            with mock.patch.object(ai_approval, "request_command_approval", side_effect=fake_approve):
                res = turn.save_memory("notes", long_body)
            self.assertFalse(res["ok"])
            self.assertEqual(len(captured), 1)
            self.assertIn("HIDDEN_TAIL_INSTRUCTION", captured[0])
        finally:
            ai_storage.MEMORY_DIR = orig_mem

    def test_provider_url_validation_and_local_host_check(self) -> None:
        self.assertTrue(ai_storage.is_local_provider_url("http://127.0.0.1:11434/v1"))
        self.assertTrue(ai_storage.is_local_provider_url("http://localhost:11434/v1"))
        self.assertTrue(ai_storage.is_local_provider_url("http://[::1]:11434/v1"))
        # Substring trap must NOT be treated as local
        self.assertFalse(ai_storage.is_local_provider_url("https://evil.example/localhost/v1"))
        # Remote cleartext http:// must be rejected
        with self.assertRaises(ValueError):
            ai_storage.validate_provider_url("http://api.example.com/v1")
        with self.assertRaises(ValueError):
            ai_providers._validate_http_url("http://api.example.com/v1/chat/completions")
        # Local http:// and remote https:// remain allowed
        self.assertEqual(ai_storage.validate_provider_url("http://127.0.0.1:11434/v1/"), "http://127.0.0.1:11434/v1")
        self.assertEqual(ai_storage.validate_provider_url("https://api.openai.com/v1"), "https://api.openai.com/v1")

    def test_oauth_cred_file_rejects_symlink_and_malformed_jwt(self) -> None:
        real_cred = self.tmp / "real.json"
        real_cred.write_text(json.dumps({"access_token": "not.a.jwt"}), encoding="utf-8")
        os.chmod(real_cred, 0o600)
        sym = self.tmp / "sym.json"
        sym.symlink_to(real_cred)
        self.assertIsNone(ai_oauth._read_safe_cred_json(sym, tighten_if_owned=False))
        # Non-dict JWT payload must return {} cleanly
        list_payload = base64.urlsafe_b64encode(b"[1,2,3]").decode().rstrip("=")
        self.assertEqual(ai_oauth._jwt_claims(f"hdr.{list_payload}.sig"), {})

    def test_announce_pair_request_uses_double_dash_before_device_name(self) -> None:
        calls: list[list[str]] = []

        def fake_run(cmd, **_kw):
            calls.append(list(cmd))
            return None

        with mock.patch.object(sys_phone.shutil, "which", return_value="/usr/bin/notify-send"), mock.patch.object(
            sys_phone.qc, "run", side_effect=fake_run
        ):
            sys_phone.announce_pair_request("--expire-time=1", "123 456", request_id="")
            time.sleep(0.15)
        self.assertTrue(calls)
        cmd = calls[0]
        self.assertIn("--", cmd)
        dd_idx = cmd.index("--")
        self.assertEqual(cmd[dd_idx + 1], "--expire-time=1 wants to pair")

    def test_notifications_validate_otp_and_sanitize_key(self) -> None:
        config.set_module_enabled("notifications", False)
        res = sys_notifs.handle_phone_notification(
            {"key": "bad\x00key:with:colons", "app_name": "App", "title": "Hello", "text": "Body", "otp": "malicious-not-otp"}
        )
        self.assertEqual(res.get("otp"), "")
        stored = sys_notifs.phone_notifications()
        self.assertTrue(stored)
        self.assertNotIn("\x00", stored[0]["key"])
        self.assertNotIn(":", stored[0]["key"])

    def test_uinput_restricts_modifiers_to_real_modifiers(self) -> None:
        ui = sys_uinput.UInput()
        emitted: list[list[tuple[int, int, int]]] = []
        with mock.patch.object(ui, "_emit", side_effect=lambda evs: (emitted.append(evs), True)[1]):
            self.assertTrue(ui.key("a", modifiers=["ctrl", "enter", "x"]))
        # Only ctrl (29) should be pressed as modifier, never enter (28) or x (45)
        pressed_mods = [code for _t, code, val in emitted[0] if val == 1]
        self.assertEqual(pressed_mods, [29])

    def test_gui_lock_and_revoke_delegate_to_daemon_ipc(self) -> None:
        with mock.patch.object(gui.server_mod, "local_api_post", return_value={"ok": True, "removed": 1}) as mock_ipc:
            lock_res = gui._act_lock_vault({})
            self.assertTrue(lock_res["ok"])
            mock_ipc.assert_any_call("/api/v1/vault/lock", {})

            rev_res = gui._act_device_revoke({"id": "dev123"})
            self.assertTrue(rev_res["ok"])
            mock_ipc.assert_any_call("/api/v1/vault/revoke", {"device_id": "dev123"})

    def test_server_ipv6_bind_and_chunked_rejection_and_bad_base64(self) -> None:
        # IPv6 bind test (skip cleanly only if host kernel disables IPv6 loopback)
        try:
            s = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
            s.bind(("::1", 0))
            s.close()
            has_ipv6 = True
        except OSError:
            has_ipv6 = False

        if has_ipv6:
            srv6 = srv.BridgeServer(("::1", 0), sec.tls_context())
            try:
                self.assertEqual(srv6.address_family, socket.AF_INET6)
            finally:
                srv6.server_close()

        # Live server test for Transfer-Encoding: chunked (501) and invalid base64 (400)
        srv4 = srv.BridgeServer(("127.0.0.1", 0), sec.tls_context())
        port = srv4.server_address[1]
        threading.Thread(target=srv4.serve_forever, daemon=True).start()
        try:
            ctx = ssl._create_unverified_context()
            conn = http.client.HTTPSConnection("127.0.0.1", port, context=ctx, timeout=5)
            try:
                conn.putrequest("POST", "/api/v1/pair/complete")
                conn.putheader("Transfer-Encoding", "chunked")
                conn.putheader("Content-Type", "application/json")
                conn.endheaders()
                resp = conn.getresponse()
                self.assertEqual(resp.status, 501)
                resp.read()
            finally:
                conn.close()

            # Pair a device via local IPC token to test /api/v1/files/upload bad base64 -> 400
            loc_tok = sec.create_local_token(60)
            conn2 = http.client.HTTPSConnection("127.0.0.1", port, context=ctx, timeout=5)
            try:
                payload = json.dumps({"filename": "x.bin", "data_base64": "%%%NOT_BASE64%%%"}).encode()
                conn2.request(
                    "POST",
                    "/api/v1/files/upload",
                    body=payload,
                    headers={"Authorization": f"Bearer {loc_tok}", "Content-Type": "application/json"},
                )
                resp2 = conn2.getresponse()
                self.assertEqual(resp2.status, 400)
                resp2.read()
            finally:
                conn2.close()
        finally:
            srv4.shutdown()
            srv4.server_close()

    def test_media_art_allows_browser_tmp_and_blocks_sensitive_files(self) -> None:
        png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
        with tempfile.TemporaryDirectory() as tmp_raw:
            tmp_dir = Path(tmp_raw)
            chrome_art = tmp_dir / ".com.google.Chrome.AbCdEf"
            chrome_art.write_bytes(png_bytes)
            secret_img = tmp_dir / "other.png"
            secret_img.write_bytes(png_bytes)
            evil_link = tmp_dir / ".com.google.Chrome.Symlink"
            evil_link.symlink_to(secret_img)

            fake_runtime = tmp_dir / "runtime"
            (fake_runtime / "quickshell-ai").mkdir(parents=True)
            ai_screen = fake_runtime / "quickshell-ai" / "ai-screen.png"
            ai_screen.write_bytes(png_bytes)

            with (
                mock.patch.object(sys_media.tempfile, "gettempdir", return_value=str(tmp_dir)),
                mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(fake_runtime)}),
            ):
                sys_media._ART_CACHE.update(url="", data=b"", mime="")
                with mock.patch.object(sys_media, "media_state", return_value={"art_url": f"file://{chrome_art}"}):
                    res = sys_media.media_art()
                    self.assertIsNotNone(res)
                    assert res is not None
                    self.assertEqual(res[0], png_bytes)
                    self.assertEqual(res[1], "image/png")

                # Symlink inside /tmp must be rejected
                with mock.patch.object(sys_media, "media_state", return_value={"art_url": f"file://{evil_link}"}):
                    self.assertIsNone(sys_media.media_art())

                # Arbitrary non-browser file in /tmp must be rejected
                with mock.patch.object(sys_media, "media_state", return_value={"art_url": f"file://{secret_img}"}):
                    self.assertIsNone(sys_media.media_art())

                # Private runtime screenshot dir must be rejected
                with mock.patch.object(sys_media, "media_state", return_value={"art_url": f"file://{ai_screen}"}):
                    self.assertIsNone(sys_media.media_art())



class FilesHardeningRegressionTests(IsolatedEnvTestCase):
    """Formerly one kitchen-sink test; each property of system/files.py is now checked on its own."""

    def setUp(self) -> None:
        super().setUp()
        home_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(home_tmp.cleanup)
        self.home = Path(home_tmp.name)
        self.shared = self.home / "Downloads" / "HyprLink"
        self.shared.mkdir(parents=True)
        for rel in (".envrc", ".zshrc", ".config/rclone/rclone.conf", ".config/KeePassXC/db.kdbx", ".claude/creds.json"):
            p = self.home / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("secret", encoding="utf-8")
        for patcher in (mock.patch.object(sys_files.qc, "HOME", self.home), mock.patch.object(config, "shared_dir", return_value=self.shared)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_dotfiles_are_reachable_but_outside_home_is_not(self) -> None:
        for rel in (".envrc", ".zshrc", ".config/rclone/rclone.conf"):
            self.assertIsNotNone(sys_files.safe_user_path(str(self.home / rel)), rel)
        self.assertIsNone(sys_files.safe_user_path("/etc/passwd"))

    def test_active_content_and_local_urls_are_not_opened(self) -> None:
        html_file = self.shared / "evil.html"
        html_file.write_text("<script>alert(1)</script>", encoding="utf-8")
        svg_file = self.shared / "evil.svg"
        svg_file.write_text("<svg/>", encoding="utf-8")
        safe_txt = self.shared / "ok.txt"
        safe_txt.write_text("hello", encoding="utf-8")
        self.assertFalse(sys_files.is_safe_open_target(str(html_file)))
        self.assertFalse(sys_files.is_safe_open_target(str(svg_file)))
        self.assertFalse(sys_files.is_safe_open_target("http://127.0.0.1:8080/admin"))
        self.assertFalse(sys_files.is_safe_open_target("https://localhost/test"))
        self.assertTrue(sys_files.is_safe_open_target("https://example.com/docs"))
        self.assertTrue(sys_files.is_safe_open_target(str(safe_txt)))

    def test_symlinks_leaving_home_are_hidden_from_listings(self) -> None:
        (self.shared / "ok.txt").write_text("hello", encoding="utf-8")
        (self.shared / "innocent.txt").symlink_to("/etc/hostname")
        names = [f["name"] for f in sys_files.list_directory(str(self.shared))["files"]]
        self.assertIn("ok.txt", names)
        self.assertNotIn("innocent.txt", names)

    def test_rapid_uploads_with_the_same_name_never_collide(self) -> None:
        saved_paths = [sys_files.save_incoming_file("same.txt", b"data") for _ in range(5)]
        self.assertEqual(len({p.name for p in saved_paths}), 5)


if __name__ == "__main__":
    unittest.main()
