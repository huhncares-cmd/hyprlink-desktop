"""Native Qt6 / QML desktop application for hyprlink-desktop.

Starts a strictly local (127.0.0.1 ephemeral port), token-authenticated JSON bridge in Python
and launches `/usr/bin/qml6` with `argv[0] = "hyprlink"` (so Wayland `app_id = "hyprlink"`).
Zero GTK dependency, smooth 60fps UI, live 3-tier desktop theming, and full standalone AI chat
with session management, credentials/OAuth configuration, and Markdown memory.
"""

from __future__ import annotations

import http.server
import json
import os
import secrets
import shutil
import socketserver
import subprocess
import sys
import threading
import time
import urllib.parse
from pathlib import Path

from . import ai_agent
from . import ai_storage
from . import common as qc
from . import config
from . import desktop as desk
from . import security as sec
from . import server as server_mod
from . import theme as theme_mod

PKG_DIR = Path(__file__).resolve().parent
QML_DIR = PKG_DIR / "qml"
ICON_PATH = PKG_DIR / "assets" / "hyprlink.svg"


class _BridgeState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.ai_busy = False
        self.oauth_busy = False
        self.oauth_result: dict | None = None
        self.last_ai_error = ""
        self.adb_connected: bool | None = None
        self.adb_serial: str = ""
        self.adb_checked_at: float = 0.0


def _fast_phone_snapshot(bs: _BridgeState | None = None) -> dict:
    st = desk._phone_state()
    app_recent = time.time() - st.get("last_seen", 0) < 45
    cached_adb = bool(bs.adb_connected) if (bs is not None and bs.adb_connected is not None) else False
    modes = [m for m, on in (("HyprLink", app_recent), ("ADB", cached_adb)) if on]
    return {
        "connected": bool(modes),
        "name": st.get("name") or "Smartphone",
        "ip": st.get("ip") or "",
        "battery": int(st.get("battery", -1)) if st.get("battery") is not None else -1,
        "charging": bool(st.get("charging", False)),
        "connection_type": " · ".join(modes) or "Checking…",
        "last_seen": st.get("last_seen", 0),
        "adb_connected": cached_adb,
        "adb_serial": (bs.adb_serial if bs is not None else ""),
        "adb_installed": bool(shutil.which("adb")),
        "scrcpy_installed": bool(shutil.which("scrcpy")),
        "uinput_ready": desk.uinput_status()["ready"],
    }


def _collect_state(full: bool = False, bs: _BridgeState | None = None) -> dict:
    st = server_mod.bridge_info()
    pid = None
    try:
        pid = int((config.runtime_dir() / "bridge.pid").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        pid = None
    # Refresh full ADB check when requested or when cached ADB status is older than 12s
    stale_adb = bs is not None and (bs.adb_checked_at > 0 and (time.time() - bs.adb_checked_at) > 12.0)
    if full or stale_adb:
        phone = desk.phone_status()
        if bs is not None:
            bs.adb_connected = bool(phone.get("adb_connected"))
            bs.adb_serial = str(phone.get("adb_serial") or "")
            bs.adb_checked_at = time.time()
    else:
        phone = _fast_phone_snapshot(bs)
    raw_notifs = desk.phone_notifications()
    notifs = raw_notifs.get("notifications") if isinstance(raw_notifs, dict) else (raw_notifs if isinstance(raw_notifs, list) else [])
    pending = sec.pending_pair_requests()
    devices = sec.list_devices()
    clip = desk.clipboard_history()
    cfg = config.load_user_config()
    return {
        "ok": True,
        "daemon": {
            "running": bool(st.get("running")),
            "pid": pid if st.get("running") else None,
            "host": st.get("host", "0.0.0.0"),
            "port": st.get("port", 8765),
            "ips": st.get("lan_ips") or st.get("ips") or [],
            "fingerprint": st.get("cert_sha256") or st.get("tls_fingerprint") or st.get("fingerprint") or "",
        },
        "phone": phone,
        "notifications": notifs[:25],
        "pending_pairs": pending,
        "devices": devices,
        "clipboard": clip[:40],
        "settings": {
            "tray_icon": config.tray_icon_enabled(),
            "theme_sync": config.theme_sync_enabled(),
            "phone_notifications": config.phone_notifications_enabled(),
            "ai_enabled": config.ai_enabled(),
            "strict_vault": config.strict_vault_enabled(),
            "discovery": config.discovery_enabled(),
            "bind_host": config.bind_host(),
            "modules": config.modules(),
            "hyprland_mode": config.hyprland_mode(),
            "shared_dir": str(config.shared_dir()),
            "data_dir": str(config.data_dir()),
            "config_path": str(config.config_file_path()),
            "custom_ai_hook": bool(cfg.get("ai_agent") or cfg.get("ai_agent_cmd")),
            "uinput_ready": desk.uinput_status()["ready"],
            "uinput_command": desk.UINPUT_SETUP_CMD,
        },
    }


def _ai_state_snapshot(bs: _BridgeState, fetch_models: bool = False) -> dict:
    enabled = config.ai_enabled()
    cfg = ai_storage.load_config()
    oauth = ai_agent.get_oauth_status()
    sid = ai_storage.active_session_id()
    sess = ai_storage.load_session(sid) or {}
    models = ai_storage.fetch_live_models(cfg, force=True if fetch_models else None)
    history = list(sess.get("history") or [])
    live_status = ""
    if bs.ai_busy:
        live = qc.read_json(ai_agent.live_state_path(), None)
        if isinstance(live, dict):
            live_status = str(live.get("live_status") or "")
            if isinstance(live.get("history"), list) and live["history"]:
                history = live["history"]
    keys = cfg.get("api_keys") or {}
    public_cfg = {
        "provider": cfg["provider"],
        "model": cfg["model"],
        "base_url": cfg["base_url"],
        "provider_models": cfg["provider_models"],
        "screen_context": bool(cfg["screen_context"]),
        "attach_screenshot": bool(cfg["attach_screenshot"]),
        "system_actions": bool(cfg["system_actions"]),
        "api_keys_set": {k: bool(v) for k, v in keys.items()},
    }
    return {
        "ok": True,
        "ai_enabled": enabled,
        "config": public_cfg,
        "oauth": {
            "connected": bool(oauth.get("connected")),
            "email": oauth.get("email") or "",
            "plan": oauth.get("plan") or "",
        },
        "models": models,
        "session": {"id": sid, "title": sess.get("title") or "New Chat"},
        "sessions": ai_storage.list_sessions(limit=60),
        "history": history,
        "memories": ai_storage.list_memories(),
        "busy": bs.ai_busy,
        "oauth_busy": bs.oauth_busy,
        "oauth_result": bs.oauth_result,
        "live_status": live_status,
        "last_error": bs.last_ai_error,
    }


def _handle_action(body: dict) -> dict:
    act = str(body.get("action") or "").strip()
    if act == "daemon_start":
        res = server_mod.start_daemon(force=True)
        return {"ok": True, "message": "Daemon started" if res.get("running") else "Could not start daemon"}
    if act == "daemon_stop":
        server_mod.stop_daemon(disable=False)
        return {"ok": True, "message": "Daemon stopped"}
    if act == "daemon_restart":
        server_mod.stop_daemon(disable=False)
        res = server_mod.start_daemon(force=True)
        return {"ok": True, "message": "Daemon restarted" if res.get("running") else "Restart failed"}
    if act == "send_clipboard":
        res = desk.phone_send_clipboard()
        return {"ok": True, "message": res.get("action_message") or "Clipboard sent"}
    if act == "send_file":
        raw_path = str(body.get("path") or "").strip()
        if raw_path.startswith("file://"):
            raw_path = urllib.parse.unquote(urllib.parse.urlparse(raw_path).path)
        res = desk.phone_share_file(raw_path)
        return {"ok": True, "message": res.get("action_message") or "File queued"}
    if act == "scrcpy":
        res = desk.launch_scrcpy()
        return {
            "ok": bool(res.get("ok", True)),
            "adb_missing": bool(res.get("adb_missing")),
            "message": res.get("action_message") or res.get("error") or "Opening phone screen",
        }
    if act == "scrcpy_app":
        pkg = str(body.get("package") or "").strip()
        app_name = str(body.get("app_name") or "").strip()
        res = desk.launch_scrcpy(package=pkg, app_name=app_name)
        return {
            "ok": bool(res.get("ok", True)),
            "adb_missing": bool(res.get("adb_missing")),
            "message": res.get("action_message") or res.get("error") or f"Opening {app_name or pkg or 'phone'}",
        }
    if act == "setup_uinput":
        res = desk.setup_uinput_permission()
        return {"ok": bool(res.get("ok")), "uinput_ready": bool(res.get("uinput_ready")), "message": res.get("message") or ""}
    if act == "adb_pair":
        res = desk.pair_wireless_adb(str(body.get("host_port") or ""), str(body.get("code") or ""))
        return {"ok": bool(res.get("ok")), "adb_paired": bool(res.get("adb_paired")), "message": res.get("action_message") or res.get("error") or ""}
    if act == "ring_phone":
        res = desk.phone_ping()
        return {"ok": True, "message": res.get("action_message") or "Ringing phone…"}
    if act == "open_shared_dir":
        d = config.shared_dir()
        d.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["xdg-open", str(d)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=qc.wayland_env())
        return {"ok": True, "message": f"Opened {d}"}
    if act == "copy_text":
        media_id = str(body.get("media_id") or "").strip()
        if media_id:
            info = desk.clipboard_media_file(media_id)
            if info:
                p, mime, fname = info
                res = desk.write_clipboard_media(p.read_bytes(), mime, fname, source="desktop")
                return {"ok": bool(res.get("ok")), "message": f"Copied {fname}" if res.get("ok") else str(res.get("error") or "Copy failed")}
            return {"ok": False, "message": "Media no longer cached"}
        txt = str(body.get("text") or "")
        desk.write_clipboard(txt)
        return {"ok": True, "message": "Copied to clipboard"}
    if act == "send_clip_item":
        media_id = str(body.get("media_id") or "").strip()
        if media_id:
            info = desk.clipboard_media_file(media_id)
            if info:
                p, _, fname = info
                res = desk.phone_share_file(str(p))
                return {"ok": bool(res.get("ok", True)), "message": res.get("action_message") or f"Sent {fname} to phone"}
            return {"ok": False, "message": "Media no longer cached"}
        txt = str(body.get("text") or "")
        if txt:
            desk.write_clipboard(txt)
            desk.phone_send_clipboard()
        return {"ok": True, "message": "Sent to phone"}
    if act == "pair_approve":
        rid = str(body.get("id") or "")
        res = sec.decide_pair_request(rid, approve=True)
        if res.get("ok"):
            sec.audit("desktop-gui", "PAIR_APPROVED", rid)
        return {"ok": bool(res.get("ok")), "message": "Device paired!" if res.get("ok") else str(res.get("error") or "Failed")}
    if act == "pair_deny":
        rid = str(body.get("id") or "")
        res = sec.decide_pair_request(rid, approve=False)
        if res.get("ok"):
            sec.audit("desktop-gui", "PAIR_DENIED", rid)
        return {"ok": bool(res.get("ok")), "message": "Pairing denied"}
    if act == "device_revoke":
        did = str(body.get("id") or "")
        removed = sec.revoke_devices(did)
        if removed:
            sec.audit("desktop-gui", "DEVICE_REVOKED", did)
        return {"ok": bool(removed), "message": "Device revoked" if removed else "Device not found"}
    if act == "set_tray":
        enabled = bool(body.get("enabled"))
        config.save_user_config({"tray_icon": enabled})
        return {"ok": True, "message": "Tray icon updated (restart daemon to apply)"}
    if act == "set_theme_sync":
        enabled = bool(body.get("enabled"))
        config.save_user_config({"theme_sync": enabled})
        return {"ok": True, "message": "Automatic theme sync enabled" if enabled else "Automatic theme sync disabled"}
    if act == "set_phone_notifications":
        enabled = bool(body.get("enabled"))
        config.set_module_enabled("notifications", enabled)
        return {"ok": True, "message": "Phone notifications enabled" if enabled else "Phone notifications muted"}
    if act == "set_module":
        mod = str(body.get("module") or "").strip()
        enabled = bool(body.get("enabled"))
        if mod not in config.DEFAULT_MODULES:
            return {"ok": False, "message": f"Unknown module: {mod}"}
        config.set_module_enabled(mod, enabled)
        return {"ok": True, "modules": config.modules(), "message": f"{mod.replace('_', ' ').title()} {'enabled' if enabled else 'disabled'}"}
    if act == "reset_modules":
        config.reset_modules()
        return {"ok": True, "modules": config.modules(), "message": "Modules reset to defaults"}
    if act == "set_strict_vault":
        enabled = config.set_strict_vault(bool(body.get("enabled")))
        return {
            "ok": True,
            "strict_vault": enabled,
            "message": "Strict 2FA Vault enabled" if enabled else "Strict 2FA Vault disabled",
        }
    if act == "set_discovery":
        enabled = config.set_discovery_enabled(bool(body.get("enabled")))
        return {
            "ok": True,
            "discovery": enabled,
            "message": "LAN auto-discovery enabled" if enabled else "LAN auto-discovery disabled",
        }
    if act == "set_bind_host":
        ok, detail = config.set_bind_host(str(body.get("host") or ""))
        if not ok:
            return {"ok": False, "message": detail}
        return {"ok": True, "bind_host": detail, "message": f"Listen address set to {detail} (restart daemon to apply)"}
    if act == "lock_vault":
        sec.rotate_vault_secret()
        sec.audit("desktop-gui", "VAULT_LOCKED")
        return {"ok": True, "message": "All active 2FA vault sessions locked"}
    if act == "clear_notifications":
        desk.clear_phone_notifications()
        return {"ok": True, "message": "Notifications cleared"}
    if act == "set_shared_dir":
        raw_dir = str(body.get("path") or "").strip()
        if raw_dir.startswith("file://"):
            raw_dir = urllib.parse.unquote(urllib.parse.urlparse(raw_dir).path)
        if not raw_dir:
            return {"ok": False, "message": "No folder selected"}
        target = Path(raw_dir).expanduser().resolve()
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return {"ok": False, "message": f"Cannot use folder: {exc}"}
        config.save_user_config({"shared_dir": str(target)})
        return {"ok": True, "message": f"Received files folder set to {target}"}
    if act == "set_ai_enabled":
        enabled = bool(body.get("enabled"))
        config.set_ai_enabled(enabled)
        return {"ok": True, "message": "AI Assistant enabled" if enabled else "AI Assistant disabled"}
    if act == "set_hyprland_mode":
        mode = str(body.get("mode") or "auto").strip().lower()
        if mode in ("auto", "lua", "classic"):
            config.save_user_config({"hyprland_mode": mode})
            qc._HYPR_LUA_DETECTED = None
            return {"ok": True, "message": f"Hyprland mode set to {mode}"}
        return {"ok": False, "message": "Invalid mode"}
    return {"ok": False, "message": f"Unknown action: {act}"}


def _start_local_bridge(token: str, bs: _BridgeState) -> tuple[socketserver.ThreadingTCPServer, int]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def _auth_ok(self, query_token: str = "") -> bool:
            hdr = self.headers.get("X-HyprLink-UI-Token", "")
            if hdr and secrets.compare_digest(hdr, token):
                return True
            return bool(query_token) and secrets.compare_digest(query_token, token)

        def _send_json(self, code: int, payload: dict) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _read_body(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 2 * 1024 * 1024:
                return {}
            try:
                data = json.loads(self.rfile.read(length).decode("utf-8"))
                return data if isinstance(data, dict) else {}
            except ValueError:
                return {}

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            path = parsed.path
            qtoken = qs.get("token", [""])[0] if path == "/api/clipboard/media" else ""
            if not self._auth_ok(qtoken):
                self._send_json(403, {"ok": False, "error": "Forbidden"})
                return

            try:
                if path == "/api/theme":
                    self._send_json(200, {"ok": True, "theme": theme_mod.resolve_theme()})
                elif path == "/api/clipboard/media":
                    media_id = qs.get("id", [""])[0]
                    info = desk.clipboard_media_file(media_id)
                    if not info:
                        self._send_json(404, {"ok": False, "error": "Not found"})
                        return
                    fpath, mime, _ = info
                    raw = fpath.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", mime)
                    self.send_header("Content-Length", str(len(raw)))
                    self.send_header("Cache-Control", "private, max-age=300")
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                elif path == "/api/state":
                    full = (qs.get("full", ["0"])[0] == "1")
                    self._send_json(200, _collect_state(full=full, bs=bs))
                elif path == "/api/adb/discover":
                    self._send_json(200, {"ok": True, "services": desk.adb_pairing_services()})
                elif path == "/api/ai/state":
                    fetch = (qs.get("fetch_models", ["0"])[0] == "1")
                    self._send_json(200, _ai_state_snapshot(bs, fetch_models=fetch))
                elif path == "/api/ai/live":
                    live = qc.read_json(ai_agent.live_state_path(), None) if bs.ai_busy else None
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "busy": bs.ai_busy,
                            "oauth_busy": bs.oauth_busy,
                            "oauth_result": bs.oauth_result,
                            "live_status": (live or {}).get("live_status", ""),
                            "history": (live or {}).get("history") if isinstance(live, dict) else None,
                        },
                    )
                else:
                    self._send_json(404, {"ok": False, "error": "Not found"})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})

        def do_POST(self):
            if not self._auth_ok():
                self._send_json(403, {"ok": False, "error": "Forbidden"})
                return
            path = urllib.parse.urlparse(self.path).path
            body = self._read_body()
            try:
                if path == "/api/action":
                    self._send_json(200, _handle_action(body))
                elif path == "/api/ai/session":
                    act = str(body.get("action") or "")
                    sid = str(body.get("id") or "")
                    if act == "new":
                        cur = ai_storage.load_session(ai_storage.active_session_id())
                        if not cur or cur.get("history"):
                            ai_storage.create_session()
                    elif act == "switch" and sid and ai_storage.load_session(sid):
                        ai_storage.set_active_session(sid)
                    elif act == "delete" and sid:
                        ai_storage.delete_session(sid)
                    elif act == "rename" and sid:
                        ai_storage.rename_session(sid, str(body.get("title") or ""))
                    elif act == "clear":
                        ai_storage.save_history([])
                    self._send_json(200, _ai_state_snapshot(bs))
                elif path == "/api/ai/config":
                    updates = dict(body)
                    # Strip empty api_keys entries unless explicitly clearing
                    if isinstance(updates.get("api_keys"), dict):
                        cleaned_keys = {}
                        for k, v in updates["api_keys"].items():
                            if isinstance(v, str) and v.strip():
                                cleaned_keys[k] = v.strip()
                        if cleaned_keys:
                            updates["api_keys"] = cleaned_keys
                        else:
                            updates.pop("api_keys", None)
                    _, refetch = ai_storage.apply_config_update(updates)
                    self._send_json(200, _ai_state_snapshot(bs, fetch_models=refetch))
                elif path == "/api/ai/models":
                    self._send_json(200, _ai_state_snapshot(bs, fetch_models=True))
                elif path == "/api/ai/memory":
                    act = str(body.get("action") or "")
                    if act == "save":
                        ai_storage.save_memory_entry(
                            str(body.get("title") or "Note"),
                            str(body.get("content") or ""),
                            str(body.get("filename") or ""),
                        )
                    elif act == "delete":
                        ai_storage.delete_memory_entry(str(body.get("filename") or ""))
                    self._send_json(200, _ai_state_snapshot(bs))
                elif path == "/api/ai/oauth":
                    with bs.lock:
                        if bs.oauth_busy:
                            self._send_json(200, {"ok": True, "oauth_busy": True})
                            return
                        bs.oauth_busy = True
                        bs.oauth_result = None

                    def _do_oauth():
                        try:
                            res = ai_agent.run_oauth_pkce_login()
                            bs.oauth_result = res
                        except Exception as exc:
                            bs.oauth_result = {"ok": False, "error": str(exc)}
                        finally:
                            bs.oauth_busy = False

                    threading.Thread(target=_do_oauth, daemon=True).start()
                    self._send_json(200, {"ok": True, "oauth_busy": True})
                elif path == "/api/ai/send":
                    text = str(body.get("text") or "").strip()
                    sid = str(body.get("session_id") or "")
                    if not text:
                        self._send_json(400, {"ok": False, "error": "Empty message"})
                        return
                    with bs.lock:
                        if bs.ai_busy:
                            self._send_json(409, {"ok": False, "error": "Assistant is already responding"})
                            return
                        bs.ai_busy = True
                        bs.last_ai_error = ""

                    def _do_send():
                        try:
                            ai_agent.send_chat_message(text, sid)
                        except Exception as exc:
                            bs.last_ai_error = str(exc)
                        finally:
                            bs.ai_busy = False

                    threading.Thread(target=_do_send, daemon=True).start()
                    self._send_json(200, {"ok": True, "busy": True})
                else:
                    self._send_json(404, {"ok": False, "error": "Not found"})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})

    class ThreadingServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True
        allow_reuse_address = True

    srv = ThreadingServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, port


def run_gui(open_send_file: bool = False, initial_page: str = "") -> int:
    qml_bin = shutil.which("qml6") or shutil.which("qml")
    if not qml_bin:
        print("Error: Qt6 QML runtime (`qml6`) not found. Install `qt6-declarative`.", file=sys.stderr)
        return 1

    main_qml = QML_DIR / "Main.qml"
    if not main_qml.is_file():
        print(f"Error: QML entrypoint missing at {main_qml}", file=sys.stderr)
        return 1

    token = secrets.token_urlsafe(32)
    token_file = qc.runtime_path(f"gui-token-{os.getpid()}")
    fd = os.open(token_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(token)

    bs = _BridgeState()
    srv, port = _start_local_bridge(token, bs)

    env = qc.wayland_env()
    env["QT_QUICK_CONTROLS_STYLE"] = "Basic"
    env.setdefault("QML_XHR_ALLOW_FILE_READ", "1")

    argv = [
        "hyprlink",
        "-I",
        str(QML_DIR),
        "--qwindowtitle",
        "HyprLink",
    ]
    if ICON_PATH.is_file():
        argv += ["--qwindowicon", str(ICON_PATH)]
    argv += [
        str(main_qml),
        "--",
        f"--url=http://127.0.0.1:{port}",
        f"--token-file={token_file}",
        f"--icon={ICON_PATH}",
    ]
    if initial_page in ("overview", "clipboard", "assistant", "settings"):
        argv.append(f"--page={initial_page}")
    if open_send_file:
        argv.append("--send-file")

    try:
        proc = subprocess.Popen(argv, executable=qml_bin, env=env)
        return proc.wait()
    finally:
        token_file.unlink(missing_ok=True)
        srv.shutdown()
        srv.server_close()


def main() -> None:
    open_send = "--send-file" in sys.argv[1:]
    page = ""
    for arg in sys.argv[1:]:
        if arg.startswith("--page="):
            page = arg.split("=", 1)[1].strip()
    raise SystemExit(run_gui(open_send_file=open_send, initial_page=page))


if __name__ == "__main__":
    main()
