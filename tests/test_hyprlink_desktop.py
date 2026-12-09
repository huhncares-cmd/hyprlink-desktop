"""Automated unit and integration tests for hyprlink-desktop."""

from __future__ import annotations

import base64
import json
import os
import ssl
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from hyprlink_desktop import common as qc
from hyprlink_desktop import config
from hyprlink_desktop import desktop as desk
from hyprlink_desktop import security as sec
from hyprlink_desktop import server as srv


class HyprLinkDesktopTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self._orig_env = {
            k: os.environ.get(k)
            for k in ("HYPRLINK_CONFIG", "HYPRLINK_DATA_DIR", "HYPRLINK_RUNTIME_DIR")
        }
        os.environ["HYPRLINK_CONFIG"] = str(self.tmp / "config.json")
        os.environ["HYPRLINK_DATA_DIR"] = str(self.tmp / "data")
        os.environ["HYPRLINK_RUNTIME_DIR"] = str(self.tmp / "runtime")
        qc._HYPR_LUA_DETECTED = None

    def tearDown(self) -> None:
        for k, v in self._orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        qc._HYPR_LUA_DETECTED = None
        self._tmp.cleanup()

    def test_dual_hyprland_dispatcher_lua_and_classic(self) -> None:
        config.save_user_config({"hyprland_mode": "lua"})
        lua_ws = qc.build_hypr_command("workspace", workspace=3)
        self.assertEqual(lua_ws, [["hyprctl", "dispatch", "hl.dsp.focus({ workspace = 3 })"]])
        lua_close = qc.build_hypr_command("close_address", address="0x1234")
        self.assertEqual(lua_close, [["hyprctl", "dispatch", 'hl.dsp.window.close({ window = "address:0x1234" })']])

        config.save_user_config({"hyprland_mode": "classic"})
        cls_ws = qc.build_hypr_command("workspace", workspace=3)
        self.assertEqual(cls_ws, [["hyprctl", "dispatch", "workspace", "3"]])
        cls_close = qc.build_hypr_command("close_address", address="0x1234")
        self.assertEqual(cls_close, [["hyprctl", "dispatch", "closewindow", "address:0x1234"]])
        cls_cur = qc.build_hypr_command("move_cursor", x=500, y=300)
        self.assertEqual(cls_cur, [["hyprctl", "dispatch", "movecursor", "500", "300"]])

    def test_standalone_capabilities_and_ai_toggle(self) -> None:
        # Standalone default: built-in AI backend is available, but disabled until user enables it
        caps = config.capabilities()
        self.assertTrue(caps["ai_available"])
        self.assertFalse(caps["ai"])

        # Enable AI via toggle (no dotfiles required!)
        res = config.set_ai_enabled(True)
        self.assertTrue(res["ai_available"])
        self.assertTrue(res["ai_enabled"])
        self.assertTrue(config.capabilities()["ai"])

        # Disable AI via toggle
        res = config.set_ai_enabled(False)
        self.assertTrue(res["ai_available"])
        self.assertFalse(res["ai_enabled"])
        self.assertFalse(config.capabilities()["ai"])

        # Built-in AI storage: session create, rename, delete + credential config update
        from hyprlink_desktop import ai_storage, theme as theme_mod

        s1 = ai_storage.create_session()
        ai_storage.rename_session(s1["id"], "My Standalone Chat")
        loaded = ai_storage.load_session(s1["id"])
        self.assertEqual(loaded["title"], "My Standalone Chat")
        ai_storage.delete_session(s1["id"])
        self.assertIsNone(ai_storage.load_session(s1["id"]))

        cfg, refetch = ai_storage.apply_config_update(
            {"provider": "custom", "base_url": "http://localhost:11434/v1", "api_keys": {"custom": "test-key"}}
        )
        self.assertTrue(refetch)
        self.assertEqual(cfg["provider"], "custom")
        self.assertEqual(cfg["base_url"], "http://localhost:11434/v1")
        self.assertEqual(cfg["api_keys"]["custom"], "test-key")

        pal = theme_mod.resolve_theme()
        self.assertIn("bgBase", pal)
        self.assertIn("accent", pal)
        self.assertIn("source", pal)

        # Disabling theme sync falls back cleanly to Graphite Default
        config.save_user_config({"theme_sync": False})
        self.assertFalse(config.theme_sync_enabled())
        off_pal = theme_mod.resolve_theme()
        self.assertEqual(off_pal["bgBase"], config.DEFAULT_PALETTE["bgBase"])
        self.assertIn("off", off_pal["source"].lower())

        # Unicode filenames keep umlauts/special chars while stripping unsafe path/FS characters
        self.assertEqual(
            qc.sanitize_filename("Übung 04 (Lösung) — Straße.pdf"),
            "Übung 04 (Lösung) — Straße.pdf",
        )
        self.assertEqual(qc.sanitize_filename("../../etc/passwd"), "passwd")
        self.assertEqual(qc.sanitize_filename("a:b*c?d<e>.txt"), "a_b_c_d_e_.txt")
        hdr = qc.content_disposition("attachment", "Übung.pdf")
        self.assertIn("filename*=UTF-8''%C3%9Cbung.pdf", hdr)

    def test_tokens_rate_limiter_and_ec_vault_pairing(self) -> None:
        cfg = sec.load_config()
        sess = sec.create_session_token(cfg)
        self.assertTrue(sec.verify_session_token(sess, cfg))
        self.assertFalse(sec.verify_shell_token(sess, cfg))

        shell = sec.create_shell_token(cfg)
        self.assertTrue(sec.verify_shell_token(shell, cfg))
        self.assertFalse(sec.verify_session_token(shell, cfg))

        # Rate limiter blocks after limit
        rl = sec.RateLimiter(limit=2, window=60)
        self.assertFalse(rl.blocked("10.0.0.5"))
        rl.fail("10.0.0.5")
        rl.fail("10.0.0.5")
        self.assertTrue(rl.blocked("10.0.0.5"))

        # EC P-256 hardware-style pairing + challenge-response verification
        priv = ec.generate_private_key(ec.SECP256R1())
        pub_der = priv.public_key().public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        pub_b64 = base64.b64encode(pub_der).decode()

        req = sec.create_pair_request("Pixel Test", pub_b64, "10.0.0.9")
        self.assertEqual(len(req["code"].replace(" ", "")), 6)
        self.assertEqual(len(sec.pending_pair_requests()), 1)

        decision = sec.decide_pair_request(req["request_id"], approve=True)
        self.assertTrue(decision["ok"])
        st = sec.pair_status(req["request_id"])
        self.assertEqual(st["status"], "approved")
        dev_id = st["device_id"]

        chal = sec.new_challenge(dev_id)
        assert chal is not None
        nonce = base64.b64decode(chal["nonce"])
        sig = priv.sign(nonce, ec.ECDSA(hashes.SHA256()))
        sig_b64 = base64.b64encode(sig).decode()
        self.assertTrue(sec.verify_challenge(dev_id, chal["challenge_id"], sig_b64))
        # Replay of same challenge must fail
        self.assertFalse(sec.verify_challenge(dev_id, chal["challenge_id"], sig_b64))

        # Revoke device
        self.assertEqual(sec.revoke_devices(dev_id), 1)
        self.assertIsNone(sec.new_challenge(dev_id))

    def test_otp_extraction(self) -> None:
        self.assertEqual(desk.extract_otp("GitHub", "Your 2FA code is 482-910"), "482910")
        self.assertEqual(desk.extract_otp("Bank", "TAN Bestätigung: 912044"), "912044")
        self.assertEqual(desk.extract_otp("Chat", "Treffen um 1830 bei dir?"), "")

    def test_live_https_standalone_server(self) -> None:
        cfg = sec.load_config()
        ssl_ctx = sec.tls_context()
        server = srv.BridgeServer(("127.0.0.1", 0), ssl_ctx)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            unverified = ssl._create_unverified_context()
            # 1. Public /api/v1/health
            with urllib.request.urlopen(f"https://127.0.0.1:{port}/api/v1/health", context=unverified, timeout=5) as r:
                health = json.loads(r.read())
            self.assertTrue(health["ok"])
            self.assertEqual(health["service"], "quickshell-ai-mobile-bridge")
            self.assertFalse(health["capabilities"]["ai"])

            # 2. Authenticated /api/v1/status (standalone, no AI agent)
            token = sec.create_session_token(cfg)
            req = urllib.request.Request(
                f"https://127.0.0.1:{port}/api/v1/status",
                headers={"Authorization": f"Bearer {token}"},
            )
            with urllib.request.urlopen(req, context=unverified, timeout=5) as r:
                status = json.loads(r.read())
            self.assertTrue(status["ok"])
            self.assertTrue(status["ai_disabled"])
            self.assertFalse(status["capabilities"]["ai"])

            # 3. /api/v1/chat returns 503 when AI is disabled (with valid vault token)
            shell_tok = sec.create_shell_token(cfg)
            chat_req = urllib.request.Request(
                f"https://127.0.0.1:{port}/api/v1/chat",
                data=json.dumps({"prompt": "hi"}).encode(),
                headers={
                    "Authorization": f"Bearer {token}",
                    "X-Shell-Token": shell_tok,
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(chat_req, context=unverified, timeout=5)
            self.assertEqual(ctx.exception.code, 503)

            # 4. Macros roundtrip
            m_req = urllib.request.Request(
                f"https://127.0.0.1:{port}/api/v1/macros",
                data=json.dumps({"label": "Mute", "kind": "action", "action": "vol_mute"}).encode(),
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(m_req, context=unverified, timeout=5) as r:
                m_res = json.loads(r.read())
            self.assertEqual(len(m_res["macros"]), 1)
            self.assertEqual(m_res["macros"][0]["label"], "Mute")

            # 5. Disabling modules enforces HTTP 403 feature_disabled on the server
            config.set_module_enabled("macropad", False)
            self.assertFalse(config.module_enabled("macropad"))
            self.assertFalse(config.capabilities()["modules"]["macropad"])
            blocked_req = urllib.request.Request(
                f"https://127.0.0.1:{port}/api/v1/macros",
                headers={"Authorization": f"Bearer {token}"},
            )
            with self.assertRaises(urllib.error.HTTPError) as m_ctx:
                urllib.request.urlopen(blocked_req, context=unverified, timeout=5)
            self.assertEqual(m_ctx.exception.code, 403)

            config.set_module_enabled("media", False)
            media_req = urllib.request.Request(
                f"https://127.0.0.1:{port}/api/v1/media",
                headers={"Authorization": f"Bearer {token}"},
            )
            with self.assertRaises(urllib.error.HTTPError) as media_ctx:
                urllib.request.urlopen(media_req, context=unverified, timeout=5)
            self.assertEqual(media_ctx.exception.code, 403)

            config.set_module_enabled("notifications", False)
            notif_req = urllib.request.Request(
                f"https://127.0.0.1:{port}/api/v1/phone/notification",
                data=json.dumps({"title": "Test", "text": "Hello"}).encode(),
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as notif_ctx:
                urllib.request.urlopen(notif_req, context=unverified, timeout=5)
            self.assertEqual(notif_ctx.exception.code, 403)

            config.reset_modules()
            self.assertTrue(config.module_enabled("macropad"))
            self.assertTrue(config.module_enabled("media"))
            self.assertTrue(config.module_enabled("notifications"))
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
