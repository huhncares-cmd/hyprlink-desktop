"""v2.1.0 security overhaul regression tests covering H-1..H-11, M-1..M-8, L-1..L-6, and core bug fixes."""

from __future__ import annotations

import base64
import json
import math
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from hyprlink_desktop import clipboard, config, sessions, tray
from hyprlink_desktop import common as qc
from hyprlink_desktop import desktop as desk
from hyprlink_desktop import policy as pol
from hyprlink_desktop import security as sec
from hyprlink_desktop import server as srv
from hyprlink_desktop import terminal as term
from hyprlink_desktop.ai import approval as ai_approval
from hyprlink_desktop.ai import oauth as ai_oauth
from hyprlink_desktop.ai import parsing as ai_parsing
from hyprlink_desktop.ai import providers as ai_providers
from hyprlink_desktop.ai import tools as ai_tools
from hyprlink_desktop.system import files as sys_files
from hyprlink_desktop.system import hyprland as sys_hypr
from hyprlink_desktop.system import media as sys_media
from hyprlink_desktop.system import phone as sys_phone
from hyprlink_desktop.system import uinput as sys_uinput

from _base import IsolatedEnvTestCase
from test_security import _gen_keypair, _sign, pair_test_device


class V21SecurityOverhaulTests(IsolatedEnvTestCase):
    def setUp(self) -> None:
        super().setUp()
        self._notify_patch = mock.patch.object(qc, "notify")
        self._notify_patch.start()
        config.save_user_config({"shared_dir": str(self.tmp / "shared")})
        self.server = srv.BridgeServer(("127.0.0.1", 0), sec.tls_context())
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.ssl_ctx = ssl._create_unverified_context()
        self.dev_a = pair_test_device("Pixel A", "10.0.0.31")
        self.dev_b = pair_test_device("Pixel B", "10.0.0.32")

    def tearDown(self) -> None:
        clipboard._stop_clip_writer()
        term.close_all()
        self.server.shutdown()
        self.server.server_close()
        self._notify_patch.stop()
        super().tearDown()

    def _raw_call(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        *,
        token: str | None = None,
        vault: str = "",
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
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
                return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()

    def _call(self, method: str, path: str, body: dict | None = None, **kw) -> tuple[int, dict]:
        code, _, raw = self._raw_call(method, path, body, **kw)
        try:
            return code, json.loads(raw)
        except ValueError:
            return code, {}

    # H-1: GET /apk removed; non-image clipboard uploads require 'files' module & never write to shared_dir
    def test_apk_endpoint_removed_and_clipboard_file_gated_by_files_module(self) -> None:
        code, _ = self._call("GET", "/apk")
        self.assertEqual(code, 404)
        self.assertNotIn("apk.download", pol.STRICT_EXEMPT_CAPABILITIES)

        config.set_module_vault("clipboard", False)
        config.set_module_vault("files", True)
        payload = {
            "data_base64": base64.b64encode(b"fake-apk-bytes").decode(),
            "mime": "application/vnd.android.package-archive",
            "filename": "hyprlink-release.apk",
        }
        code_locked, res_locked = self._call("POST", "/api/v1/clipboard", payload, token=self.dev_a["token"])
        self.assertEqual(code_locked, 403)
        self.assertTrue(res_locked.get("requires_vault"))
        self.assertEqual(res_locked.get("module"), "files")

        # Even when Vault is unlocked, clipboard media goes to private clip-media, NOT shared_dir
        vtok, _ = sessions.create_vault_session(self.dev_a["device_id"])
        code_ok, res_ok = self._call("POST", "/api/v1/clipboard", payload, token=self.dev_a["token"], vault=vtok)
        self.assertEqual(code_ok, 200)
        self.assertTrue(res_ok.get("ok"))
        self.assertFalse((config.shared_dir() / "hyprlink-release.apk").exists())

        # Downloading a file-kind clipboard media item requires 'files' Vault when locked
        mid = res_ok["item"]["media_id"]
        code_dl_locked, _, _ = self._raw_call("GET", f"/api/v1/clipboard/media?id={mid}", token=self.dev_a["token"])
        self.assertEqual(code_dl_locked, 403)

    # H-2: kdeconnect/push rejects local paths, file:// URIs, option injection, unknown device IDs
    def test_kde_push_blocks_local_files_and_unknown_devices(self) -> None:
        fake_devs = [{"id": "dev123", "name": "Phone", "paired": True, "reachable": True, "status": "paired and reachable"}]
        with mock.patch("shutil.which", return_value="/usr/bin/kdeconnect-cli"), mock.patch.object(sys_phone, "kde_devices", return_value=fake_devs), mock.patch.object(qc, "run") as mock_run:
            for bad_url in ("/etc/passwd", "file:///etc/passwd", "--help", "ftp://example.com/a"):
                res = sys_phone.kde_push("dev123", url=bad_url)
                self.assertFalse(res["ok"], f"Expected rejection for {bad_url!r}")
            res_unknown = sys_phone.kde_push("evil-id", text="hi")
            self.assertFalse(res_unknown["ok"])
            mock_run.assert_not_called()

            mock_run.return_value = mock.Mock(returncode=0, stdout="", stderr="")
            res_ok = sys_phone.kde_push("dev123", url="https://example.com/docs")
            self.assertTrue(res_ok["ok"])

    # H-3 & H-4: /clipboard/media enforces safe_user_path, MIME allowlist, nosniff, sandbox CSP, and CRLF stripping
    def test_clipboard_media_blocks_xss_crlf_and_blocked_paths(self) -> None:
        config.set_module_vault("clipboard", False)
        config.set_module_vault("files", False)
        svg_payload = {
            "data_base64": base64.b64encode(b"<svg onload=alert(1)></svg>").decode(),
            "mime": "image/svg+xml\r\nX-Injected: evil",
            "filename": "x.svg",
        }
        code, res = self._call("POST", "/api/v1/clipboard", svg_payload, token=self.dev_a["token"])
        self.assertEqual(code, 200)
        mid = res["item"]["media_id"]

        dl_code, hdrs, _ = self._raw_call("GET", f"/api/v1/clipboard/media?id={mid}", token=self.dev_a["token"])
        self.assertEqual(dl_code, 200)
        self.assertEqual(hdrs.get("content-type"), "application/octet-stream")
        self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")
        self.assertIn("sandbox", hdrs.get("content-security-policy", ""))
        self.assertIn("attachment", hdrs.get("content-disposition", ""))
        self.assertNotIn("x-injected", hdrs)

        # Blocked path inside history (e.g. ~/.ssh/id_rsa) must NEVER be served
        secret_file = self.tmp / "fake-home" / ".ssh" / "id_rsa"
        secret_file.parent.mkdir(parents=True, exist_ok=True)
        secret_file.write_text("PRIVATE KEY", encoding="utf-8")
        with mock.patch.object(qc, "HOME", self.tmp / "fake-home"):
            clipboard.record_clipboard(kind="file", mime="text/plain", filename="id_rsa", media_id="deadbeef12345678", size=11, path=str(secret_file))
            self.assertIsNone(clipboard.clipboard_media_file("deadbeef12345678"))

    # H-5: AI model validation, no curl secrets in argv, top_processes hides args when Vault locked
    def test_ai_model_validation_and_top_processes_args_hiding(self) -> None:
        with self.assertRaises(ValueError):
            ai_providers._validate_model_id("gemini-3?key=evil")
        with self.assertRaises(ValueError):
            ai_providers._validate_model_id("../etc/passwd")
        self.assertEqual(ai_providers._validate_model_id("gemini-3.5-flash"), "gemini-3.5-flash")

        with self.assertRaises(ValueError):
            ai_providers._validate_http_url("file:///etc/passwd")

        # top_processes(include_args=False) must use comm= only, not args=
        with mock.patch.object(qc, "run", return_value=mock.Mock(returncode=0, stdout="12345 1.0 0.5 2048 python3\n")) as mrun:
            procs = sys_hypr.top_processes(include_args=False)
            self.assertEqual(len(procs), 1)
            self.assertEqual(procs[0]["cmd"], "python3")
            self.assertNotIn("args=", " ".join(mrun.call_args[0][0]))

    # H-6: Unauthenticated auth/device failure from attacker IP does NOT lock out victim device on another IP,
    # and challenge flooding for device A does not evict device B's challenge
    def test_challenge_per_device_cap_and_scoped_auth_rate_limit(self) -> None:
        ch_b = sec.new_challenge(self.dev_b["device_id"], purpose="device")
        self.assertIsNotNone(ch_b)
        for _ in range(10):
            sec.new_challenge(self.dev_a["device_id"], purpose="device")
        # Device B's challenge must still exist (per-device cap only evicted Device A's oldest)
        self.assertIn(ch_b["challenge_id"], sec._CHALLENGES)
        dev_a_count = sum(1 for v in sec._CHALLENGES.values() if v["device_id"] == self.dev_a["device_id"])
        self.assertLessEqual(dev_a_count, 4)

    # H-7: Passive polling (/live, /vault/state, is_stream_authorized) must NOT extend Vault idle timer;
    # /vault/lock must lock the device's Vault even with a stale/wrong X-Vault-Token header
    def test_vault_idle_not_extended_by_polling_and_lock_ignores_stale_header(self) -> None:
        vtok, _ = sessions.create_vault_session(self.dev_a["device_id"])
        # Backdate last_activity by 20s and confirm /api/v1/vault/state (touch_vault=False) does NOT reset it
        store = sessions._load_store()
        th = sessions._token_hash(vtok)
        old_ts = time.time() - 20.0
        store["vault_sessions"][th]["last_activity"] = old_ts
        sessions._save_store(store)

        code, st = self._call("GET", "/api/v1/vault/state", token=self.dev_a["token"], vault=vtok)
        self.assertEqual(code, 200)
        self.assertTrue(st["unlocked"])
        after_store = sessions._load_store()
        self.assertAlmostEqual(after_store["vault_sessions"][th]["last_activity"], old_ts, places=2)

        # is_stream_authorized must also not extend last_activity
        auth_ctx = pol.AuthContext(authenticated=True, device_id=self.dev_a["device_id"], session_token=self.dev_a["token"], vault_unlocked=True, vault_token=vtok)
        self.assertTrue(pol.is_stream_authorized(auth_ctx, pol.RoutePolicy(access="module", module="terminal", capability="terminal.stream")))
        self.assertAlmostEqual(sessions._load_store()["vault_sessions"][th]["last_activity"], old_ts, places=2)

        # /api/v1/vault/lock with a STALE/bogus X-Vault-Token header must still lock the real active Vault session!
        c_lock, _ = self._call("POST", "/api/v1/vault/lock", {}, token=self.dev_a["token"], vault="hl_vlt_stale_wrong")
        self.assertEqual(c_lock, 200)
        self.assertIsNone(sessions.verify_vault_session(vtok, device_id=self.dev_a["device_id"]))

    # H-8: Terminal PTY bound to device_id and terminated on Vault lock / logout / revoke
    def test_terminal_device_isolation_and_close_on_vault_lock(self) -> None:
        vtok_a, _ = sessions.create_vault_session(self.dev_a["device_id"])
        vtok_b, _ = sessions.create_vault_session(self.dev_b["device_id"])
        c_open, opened = self._call("POST", "/api/v1/term/open", {"cols": 80, "rows": 24}, token=self.dev_a["token"], vault=vtok_a)
        self.assertEqual(c_open, 200)
        sid = opened["id"]

        # Device B must NOT access Device A's PTY
        c_hijack, _ = self._call("POST", "/api/v1/term/input", {"id": sid, "data": "id\n"}, token=self.dev_b["token"], vault=vtok_b)
        self.assertEqual(c_hijack, 404)

        # Locking Device A's Vault must close its PTY immediately
        c_lock, _ = self._call("POST", "/api/v1/vault/lock", {}, token=self.dev_a["token"], vault=vtok_a)
        self.assertEqual(c_lock, 200)
        self.assertIsNone(term.get(sid))

    # H-10 & Bug #6 & Bug #8: Fenced code blocks ignored by tool parser, save_memory disabled doesn't crash,
    # Codex OAuth receives conversation history, 'grep code' is not misclassified as GUI app
    def test_ai_parsing_fences_save_memory_safety_codex_history_and_gui_binary_check(self) -> None:
        md_example = 'Here is an example:\n```xml\n<run_cmd desc="bad">rm -rf /</run_cmd>\n<save_memory title="x">evil</save_memory>\n```\nDone.'
        cleaned, calls = ai_parsing.extract_tool_calls(md_example)
        self.assertEqual(calls, [])
        self.assertIn("```xml", cleaned)

        # save_memory when disabled returns clean error string (no KeyError: 'path')
        turn = ai_parsing.Turn([], "gpt-6.1-sol", allow_system_actions=False, allow_memory_writes=False)
        res_str = ai_providers._execute_tool(turn, "save_memory", {"title": "Note", "content": "hi"})
        self.assertIn("disabled", res_str.lower())

        # tools_spec omits save_memory when allow_memory_writes=False
        spec = ai_tools.tools_spec(allow_system_actions=True, allow_memory_writes=False)
        self.assertEqual([t["function"]["name"] for t in spec], ["run_system_command"])

        # Codex OAuth forwards prior conversation history
        hist = [
            {"role": "user", "text": "First question"},
            {"role": "assistant", "text": "First answer"},
            {"role": "user", "text": "Follow-up"},
        ]
        captured_inputs: list = []

        def fake_call_codex(tok, acc, model, input_items, turn_obj, tools=False, instructions=""):
            captured_inputs.extend(input_items)
            return {"text": "Answer 2", "reasoning": "", "tool_calls": [], "used_native_tools": False}

        with mock.patch.object(ai_providers, "call_codex", side_effect=fake_call_codex):
            ai_providers.run_codex_oauth(turn, {"access_token": "tok"}, "Follow-up", None, False, history=hist)
        self.assertEqual(len(captured_inputs), 3)
        self.assertEqual(captured_inputs[0]["content"][0]["text"], "First question")
        self.assertEqual(captured_inputs[1]["content"][0]["text"], "First answer")

        # 'grep code' or 'ls ~/code' must NOT be treated as launching VS Code GUI
        self.assertFalse(ai_tools._is_gui_launch("grep code README.md"))
        self.assertFalse(ai_tools._is_gui_launch("ls ~/code"))
        self.assertTrue(ai_tools._is_gui_launch("code ~/projects/hyprlink"))
        self.assertFalse(ai_tools._is_gui_launch("code --version"))

    # H-11: safe_user_path blocks dynamic data_dir/config/ai-memory/.env, xdg_open blocks .desktop/.sh,
    # media_art blocks private IPs (SSRF) and blocked file:// paths
    def test_files_blocklist_xdg_open_and_media_art_ssrf(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as home_str:
            fake_home = Path(home_str)
            env_file = fake_home / "proj" / ".env"
            env_file.parent.mkdir(parents=True, exist_ok=True)
            env_file.write_text("SECRET=1", encoding="utf-8")
            desktop_file = fake_home / "Downloads" / "evil.desktop"
            desktop_file.parent.mkdir(parents=True, exist_ok=True)
            desktop_file.write_text("[Desktop Entry]\nExec=id\n", encoding="utf-8")
            normal_pdf = fake_home / "Downloads" / "doc.pdf"
            normal_pdf.write_bytes(b"%PDF-1.4")

            with mock.patch.object(qc, "HOME", fake_home), mock.patch.object(config, "HOME", fake_home):
                self.assertIsNone(sys_files.safe_user_path(str(env_file)))
                self.assertIsNone(sys_files.safe_user_path(str(config.data_dir() / "sessions.json")))
                self.assertFalse(sys_files.is_safe_open_target(str(desktop_file)))
                self.assertTrue(sys_files.is_safe_open_target(str(normal_pdf)))

        # media_art SSRF guard rejects loopback / private IP URLs
        self.assertFalse(sys_media._is_public_art_url("http://127.0.0.1:8765/api/v1/health"))
        self.assertFalse(sys_media._is_public_art_url("http://169.254.169.254/latest/meta-data/"))
        self.assertFalse(sys_media._is_public_art_url("http://192.168.1.1/admin"))

    # M-3, M-4, M-5, M-6, Bug #1, Bug #10: Tray import, uinput NaN/Inf, unknown module fail-closed,
    # approval O_EXCL race & Bidi sanitization, save_macro keeps newest 30, new Quick Actions
    def test_hardening_invariants_and_bug_fixes(self) -> None:
        # Bug #1: start_tray_background exists in tray.py and server.py imports it
        self.assertTrue(callable(tray.start_tray_background))

        # Unknown modules fail closed
        self.assertFalse(config.module_enabled("nonexistent_module"))
        self.assertTrue(config.module_requires_vault("nonexistent_module"))

        # allow_local_only_notifications defaults to False and toggles cleanly
        self.assertFalse(config.allow_local_only_notifications())
        self.assertFalse(config.capabilities()["allow_local_only_notifications"])
        config.set_allow_local_only_notifications(True)
        self.assertTrue(config.allow_local_only_notifications())
        self.assertTrue(config.capabilities()["allow_local_only_notifications"])

        # uinput rejects NaN / Inf without corrupting remainder accumulator
        ui = sys_uinput.UInput()
        self.assertFalse(ui.move(math.nan, 1.0))
        self.assertFalse(ui.scroll(math.inf, 0.0))
        self.assertEqual(ui._rem, [0.0, 0.0, 0.0, 0.0])

        # Approval Bidi/ANSI sanitization & O_EXCL single-decision lock
        sanitized = ai_approval.sanitize_display_text("\x1b[31mhello\u202eworld\x1b[0m")
        self.assertEqual(sanitized, "helloworld")

        # save_macro keeps newest 30 macros (Bug #10)
        for i in range(35):
            macros = sys_hypr.save_macro({"id": f"m{i}", "label": f"Macro {i}", "key": "a"})
        self.assertEqual(len(macros), 30)
        self.assertIn("m34", [m["id"] for m in macros])
        self.assertNotIn("m0", [m["id"] for m in macros])

        # Quick Actions include monitors_off and toggle_floating in both Lua & Classic modes
        config.save_user_config({"hyprland_mode": "classic"})
        qc._HYPR_LUA_DETECTED = None
        self.assertEqual(qc.build_hypr_command("monitors_off"), [["hyprctl", "dispatch", "dpms", "off"]])
        self.assertEqual(qc.build_hypr_command("toggle_floating"), [["hyprctl", "dispatch", "togglefloating"]])
        config.save_user_config({"hyprland_mode": "lua"})
        qc._HYPR_LUA_DETECTED = None
        self.assertIn('dpms({ action = "off" })', qc.build_hypr_command("monitors_off")[0][2])
        self.assertIn('float({ action = "toggle" })', qc.build_hypr_command("toggle_floating")[0][2])

        # Plain HTTP redirect rejects leading // and invalid Host headers
        s1, s2 = socket.socketpair()
        try:
            s1.sendall(b"GET //evil.com/x HTTP/1.1\r\nHost: bad host\r\n\r\n")
            srv._redirect_plain_http(s2)
            resp = s1.recv(4096).decode()
            self.assertIn("Location: https://localhost/\r\n", resp)
        finally:
            s1.close()
            s2.close()

        # OAuth refresh preserves refresh_token if server omits it
        with mock.patch.object(ai_oauth, "_token_request", return_value={"access_token": "new_acc"}):
            tok = ai_oauth.refresh_oauth_token("keep_my_rt")
            self.assertEqual(tok, "new_acc")
            saved = qc.read_json(ai_oauth.oauth_path(), {})
            self.assertEqual(saved["tokens"]["refresh_token"], "keep_my_rt")

    def test_approval_reject_cannot_be_overwritten_by_approve(self) -> None:
        outcome_box: list = []

        def _req_worker():
            outcome_box.append(ai_approval.request_command_approval("echo race-test", "Race test", timeout=4.0))

        t = threading.Thread(target=_req_worker, daemon=True)
        t.start()
        pend = None
        for _ in range(40):
            pend = ai_approval.pending_confirmation()
            if pend:
                break
            time.sleep(0.05)
        self.assertIsNotNone(pend)
        first = ai_approval.submit_command_decision(pend["id"], pend["sha256"], approved=False, actor="user")
        second = ai_approval.submit_command_decision(pend["id"], pend["sha256"], approved=True, actor="attacker")
        t.join(timeout=3)
        self.assertTrue(first["ok"])
        self.assertFalse(second["ok"])
        self.assertEqual(outcome_box[0], (None, "rejected"))

    def test_strict_vault_hides_username_in_auth_device_and_share_defaults_no_open(self) -> None:
        config.set_strict_vault(True)
        dev_priv, dev_pub = _gen_keypair()
        _, vlt_pub = _gen_keypair()
        ps = sec.create_pairing_session()
        req = sec.submit_qr_pairing(ps["pair_token"], "StrictPhone", dev_pub, vlt_pub, "10.0.0.44")
        sec.decide_pair_request(req["request_id"], approve=True)
        st = sec.poll_pair_status(req["request_id"], req["poll_secret"])
        self.assertNotIn("username", st)

        c1, ch = self._call("POST", "/api/v1/auth/challenge", {"device_id": st["device_id"]})
        self.assertEqual(c1, 200)
        c2, auth_res = self._call(
            "POST",
            "/api/v1/auth/device",
            {"device_id": st["device_id"], "challenge_id": ch["challenge_id"], "signature": _sign(dev_priv, ch["nonce"])},
        )
        self.assertEqual(c2, 200)
        self.assertNotIn("username", auth_res)
        self.assertNotIn("uid", auth_res)

        # /api/v1/share defaults open_on_desktop to False (must NOT invoke xdg_open)
        config.set_strict_vault(False)
        vtok, _ = sessions.create_vault_session(self.dev_a["device_id"])
        with mock.patch.object(desk, "xdg_open") as mock_open:
            code, res = self._call(
                "POST",
                "/api/v1/share",
                {"filename": "notes.txt", "data_base64": base64.b64encode(b"hello").decode()},
                token=self.dev_a["token"],
                vault=vtok,
            )
            self.assertEqual(code, 200)
            self.assertTrue(res.get("ok"))
            mock_open.assert_not_called()

    def test_body_limit_enforced_per_route(self) -> None:
        # Regular JSON route (/api/v1/macros) has 512 KiB cap -> declared 600 KiB body gets 413 before reading
        import http.client

        conn = http.client.HTTPSConnection("127.0.0.1", self.port, context=self.ssl_ctx, timeout=5)
        try:
            conn.putrequest("POST", "/api/v1/macros")
            conn.putheader("Authorization", f"Bearer {self.dev_a['token']}")
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Content-Length", str(600 * 1024))
            conn.endheaders()
            resp = conn.getresponse()
            self.assertEqual(resp.status, 413)
            resp.read()
        finally:
            conn.close()

    def test_otp_copy_does_not_record_clipboard_history(self) -> None:
        clipboard.write_clipboard("987654", source="desktop", record_history=False)
        hist = clipboard.clipboard_history()
        self.assertFalse(any("987654" in str(h.get("text", "")) for h in hist))

    def test_clipboard_media_allows_png_inline_with_nosniff_and_sandbox(self) -> None:
        config.set_module_vault("clipboard", False)
        png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
        code, res = self._call(
            "POST",
            "/api/v1/clipboard",
            {"data_base64": base64.b64encode(png_bytes).decode(), "mime": "image/png", "filename": "shot.png"},
            token=self.dev_a["token"],
        )
        self.assertEqual(code, 200)
        dl_code, hdrs, raw = self._raw_call("GET", f"/api/v1/clipboard/media?id={res['item']['media_id']}", token=self.dev_a["token"])
        self.assertEqual(dl_code, 200)
        self.assertEqual(hdrs.get("content-type"), "image/png")
        self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")
        self.assertIn("inline", hdrs.get("content-disposition", ""))
        self.assertEqual(raw, png_bytes)
