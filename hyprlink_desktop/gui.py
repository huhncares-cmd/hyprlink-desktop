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
import platform
import secrets
import shutil
import socket
import socketserver
import subprocess
import sys
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Callable

from . import ai_agent
from . import ai_storage
from . import common as qc
from . import config
from . import desktop as desk
from . import i18n
from .i18n import tr
from . import security as sec
from . import server as server_mod
from . import theme as theme_mod
from .system import network
from .ai import approval as ai_approval
from . import updates
from .version import AUTH_PROTOCOL, VERSION

PKG_DIR = Path(__file__).resolve().parent
QML_DIR = PKG_DIR / "qml"
ICON_PATH = PKG_DIR / "assets" / "hyprlink.svg"
_CACHED_BUILD_TAG: str | None = None


def _build_tag() -> str:
    global _CACHED_BUILD_TAG
    if _CACHED_BUILD_TAG is not None:
        return _CACHED_BUILD_TAG
    tag = ""
    repo_root = PKG_DIR.parent
    if (repo_root / ".git").exists():
        res = qc.run(["git", "-C", str(repo_root), "describe", "--tags", "--always"], timeout=2)
        if res and res.returncode == 0:
            tag = res.stdout.strip()[:48]
    _CACHED_BUILD_TAG = tag
    return tag


class _BridgeState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.ai_busy = False
        self.oauth_busy = False
        self.oauth_result: dict | None = None
        self.last_ai_error = ""
        self.adb_connected: bool | None = None
        self.adb_serial: str = ""
        self.adb_name: str = ""
        self.adb_checked_at: float = 0.0


def _fast_phone_snapshot(bs: _BridgeState | None = None, *, has_paired: bool = False) -> dict:
    st = desk._phone_state() if has_paired else {}
    app_recent = has_paired and (time.time() - st.get("last_seen", 0) < 45)
    cached_adb = bool(bs.adb_connected) if (bs is not None and bs.adb_connected is not None) else False
    modes = [m for m, on in (("HyprLink", app_recent), ("ADB", cached_adb)) if on]
    return {
        "paired": has_paired,
        "connected": bool(modes),
        "name": (st.get("name") or "") if has_paired else (bs.adb_name if (bs is not None and cached_adb) else ""),
        "ip": st.get("ip") or "" if has_paired else "",
        "battery": int(st.get("battery", -1)) if (has_paired and st.get("battery") is not None) else -1,
        "charging": bool(st.get("charging", False)) if has_paired else False,
        "connection_type": " · ".join(modes) or ("Not paired" if not has_paired else "Checking…"),
        "last_seen": st.get("last_seen", 0) if has_paired else 0,
        "adb_connected": cached_adb,
        "adb_serial": (bs.adb_serial if bs is not None else ""),
        "adb_installed": bool(shutil.which("adb")),
        "scrcpy_installed": bool(shutil.which("scrcpy")),
        "uinput_ready": desk.uinput_status()["ready"],
    }


def _collect_state(full: bool = False, bs: _BridgeState | None = None) -> dict:
    st = server_mod.bridge_info()
    devices = sec.list_devices()
    has_paired = bool(devices)
    pid = None
    try:
        pid = int((config.runtime_dir() / "bridge.pid").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        pid = None
    stale_adb = bs is not None and (bs.adb_checked_at > 0 and (time.time() - bs.adb_checked_at) > 12.0)
    if full or stale_adb:
        phone = desk.phone_status()
        if bs is not None:
            bs.adb_connected = bool(phone.get("adb_connected"))
            bs.adb_serial = str(phone.get("adb_serial") or "")
            bs.adb_name = str(phone.get("name") or "") if bs.adb_connected else ""
            bs.adb_checked_at = time.time()
    else:
        phone = _fast_phone_snapshot(bs, has_paired=has_paired)
    raw_notifs = desk.phone_notifications() if has_paired else []
    notifs = raw_notifs.get("notifications") if isinstance(raw_notifs, dict) else (raw_notifs if isinstance(raw_notifs, list) else [])
    cfg = config.load_user_config()
    updates.maybe_check_async()  # no-op unless enabled and the 24 h cache is stale
    return {
        "ok": True,
        "update": updates.status(),
        "app_compat": updates.app_compat_warnings(
            desk.phone_app_versions(), {d["device_id"]: d.get("name", "") for d in devices}
        ),
        "daemon": {
            "running": bool(st.get("running")),
            "pid": pid if st.get("running") else None,
            "host": st.get("host", "0.0.0.0"),
            "port": st.get("port", 8765),
            "ips": st.get("lan_ips") or st.get("ips") or [],
            "fingerprint": st.get("cert_sha256") or st.get("tls_fingerprint") or st.get("fingerprint") or "",
            "version": VERSION,
            "auth_protocol": AUTH_PROTOCOL,
        },
        "about": {
            "app_name": "HyprLink Desktop",
            "version": VERSION,
            "build_tag": _build_tag(),
            "auth_protocol": AUTH_PROTOCOL,
            "license": "GPL-3.0-or-later",
            "author": "Raphael Matjeschk",
            "repo_url": "https://github.com/huhncares-cmd/hyprlink-desktop",
            "android_repo_url": "https://github.com/huhncares-cmd/hyprlink",
            "python_version": platform.python_version(),
            "hostname": socket.gethostname(),
            "config_path": str(config.config_file_path()),
            "data_dir": str(config.data_dir()),
        },
        "phone": phone,
        "notifications": notifs[:25],
        "pending_pairs": sec.pending_pair_requests(),
        "pairing_session": sec.active_pairing_session(),
        "pending_confirmation": ai_approval.pending_confirmation(),
        "remote_ai_busy": ai_agent.live_state_path().is_file(),
        "devices": devices,
        "clipboard": desk.clipboard_history()[:40],
        "settings": {
            "language": i18n.choice(),
            "language_active": i18n.pc_language(),
            "language_of_shell": bool(i18n.shell_language()),
            "tray_icon": config.tray_icon_enabled(),
            "theme_sync": config.theme_sync_enabled(),
            "phone_notifications": config.phone_notifications_enabled(),
            "allow_local_only_notifications": config.allow_local_only_notifications(),
            "ai_enabled": config.ai_enabled(),
            "strict_vault": config.strict_vault_enabled(),
            "vault_modules": config.vault_modules(),
            "vault_ttl": config.vault_session_ttl(),
            "discovery": config.discovery_enabled(),
            "update_check": updates.enabled(),
            "bind_host": config.bind_host(),
            "bind_exposure": network.bind_exposure(config.bind_host()),
            "bind_candidates": network.bind_candidates(),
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
        "memory_writes": bool(cfg.get("memory_writes", False)),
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
        "pending_confirmation": ai_approval.pending_confirmation(),
        "last_error": bs.last_ai_error,
    }


# ---------------------------------------------------------------------------
# Declarative action dispatch for POST /api/action
# ---------------------------------------------------------------------------
def _strip_file_url(raw: str) -> str:
    val = (raw or "").strip()
    return urllib.parse.unquote(urllib.parse.urlparse(val).path) if val.startswith("file://") else val


def _act_daemon_start(_body: dict) -> dict:
    res = server_mod.start_daemon(force=True)
    return {"ok": True, "message": tr("HyprLink is on") if res.get("running") else tr("HyprLink couldn't start")}


def _act_daemon_stop(_body: dict) -> dict:
    server_mod.stop_daemon(disable=False)
    return {"ok": True, "message": tr("HyprLink is off")}


def _act_daemon_restart(_body: dict) -> dict:
    server_mod.stop_daemon(disable=False)
    res = server_mod.start_daemon(force=True)
    return {"ok": True, "message": tr("HyprLink restarted") if res.get("running") else tr("HyprLink couldn't restart")}


def _act_send_file(body: dict) -> dict:
    res = desk.phone_share_file(_strip_file_url(str(body.get("path") or "")))
    return {"ok": bool(res.get("ok", True)), "message": res.get("action_message") or tr("File is being sent")}


def _act_scrcpy(body: dict) -> dict:
    pkg = str(body.get("package") or "").strip()
    app_name = str(body.get("app_name") or "").strip()
    res = desk.launch_scrcpy(package=pkg, app_name=app_name) if pkg else desk.launch_scrcpy()
    return {
        "ok": bool(res.get("ok", True)),
        "adb_missing": bool(res.get("adb_missing")),
        "message": res.get("action_message") or res.get("error") or tr("Opening {name}…", name=app_name or pkg or tr("Phone")),
    }


def _act_copy_text(body: dict) -> dict:
    media_id = str(body.get("media_id") or "").strip()
    if media_id:
        info = desk.clipboard_media_file(media_id)
        if not info:
            return {"ok": False, "message": tr("This item is no longer available")}
        p, mime, fname = info
        res = desk.write_clipboard_media(p.read_bytes(), mime, fname, source="desktop")
        return {"ok": bool(res.get("ok")), "message": tr("{name} copied", name=fname) if res.get("ok") else str(res.get("error") or tr("Couldn't copy"))}
    desk.write_clipboard(str(body.get("text") or ""))
    return {"ok": True, "message": tr("Copied")}


def _act_send_clip_item(body: dict) -> dict:
    media_id = str(body.get("media_id") or "").strip()
    if media_id:
        info = desk.clipboard_media_file(media_id)
        if not info:
            return {"ok": False, "message": tr("This item is no longer available")}
        p, _, fname = info
        res = desk.phone_share_file(str(p))
        return {"ok": bool(res.get("ok", True)), "message": res.get("action_message") or tr("{name} sent to phone", name=fname)}
    txt = str(body.get("text") or "")
    if txt:
        desk.write_clipboard(txt)
        desk.phone_send_clipboard()
    return {"ok": True, "message": tr("Sent to phone")}


def _act_copy_code(body: dict) -> dict:
    """Copies a one-time code from a notification without leaving it in the clipboard history."""
    res = server_mod.local_api_post("/api/v1/phone/copy-code", {"key": str(body.get("ref") or "")})
    ok = isinstance(res, dict) and bool(res.get("ok"))
    return {"ok": ok, "message": tr("Code copied") if ok else tr("This code is no longer available")}


def _act_notification(body: dict, *, reply: bool) -> dict:
    """Answers or dismisses a phone notification. The daemon holds the connection to the phone."""
    ref = str(body.get("ref") or "")
    text = str(body.get("text") or "").strip()
    if not ref or (reply and not text):
        return {"ok": False, "message": tr("Nothing to send")}
    res = server_mod.local_api_post(f"/api/v1/phone/{'reply' if reply else 'dismiss'}", {"key": ref, **({"text": text} if reply else {})})
    ok = isinstance(res, dict) and bool(res.get("ok"))
    if not ok and not reply:
        # The phone cannot be told, but the entry still leaves the list.
        dev, key = desk.split_notification_ref(ref)
        desk.forget_phone_notification(key, device_id=dev)
        return {"ok": True, "message": ""}
    return {"ok": ok, "message": (tr("Reply sent") if ok else tr("Couldn't send the reply")) if reply else ""}


def _act_pair_decision(body: dict, *, approve: bool) -> dict:
    rid = str(body.get("id") or "")
    res = sec.decide_pair_request(rid, approve=approve)
    desk.dismiss_pair_notification(rid)
    if res.get("ok"):
        sec.audit("desktop-gui", "PAIR_APPROVED" if approve else "PAIR_DENIED", rid)
    msg = (tr("Phone paired") if res.get("ok") else str(res.get("error") or tr("Pairing failed"))) if approve else tr("Pairing denied")
    return {"ok": bool(res.get("ok")), "message": msg}


def _act_set_module(body: dict) -> dict:
    mod = str(body.get("module") or "").strip()
    enabled = bool(body.get("enabled"))
    if mod not in config.DEFAULT_MODULES:
        return {"ok": False, "message": f"Unknown module: {mod}"}
    config.set_module_enabled(mod, enabled)
    return {"ok": True, "modules": config.modules(), "message": tr("{name} turned on" if enabled else "{name} turned off", name=tr(config.MODULE_NAMES.get(mod, mod)))}


def _act_set_shared_dir(body: dict) -> dict:
    raw_dir = _strip_file_url(str(body.get("path") or ""))
    if not raw_dir:
        return {"ok": False, "message": tr("No folder selected")}
    target = Path(raw_dir).expanduser().resolve()
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return {"ok": False, "message": tr("This folder can't be used: {error}", error=exc)}
    config.save_user_config({"shared_dir": str(target)})
    return {"ok": True, "message": tr("Received files are saved in {folder}", folder=target)}


def _act_set_hyprland_mode(body: dict) -> dict:
    mode = str(body.get("mode") or "auto").strip().lower()
    if mode not in ("auto", "lua", "classic"):
        return {"ok": False, "message": "Invalid mode"}
    config.save_user_config({"hyprland_mode": mode})
    qc._HYPR_LUA_DETECTED = None
    return {"ok": True, "message": tr("Saved")}


def _act_open_shared_dir(_body: dict) -> dict:
    d = config.shared_dir()
    d.mkdir(parents=True, exist_ok=True)
    subprocess.Popen(["xdg-open", str(d)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=qc.wayland_env())
    return {"ok": True, "message": tr("{folder} opened", folder=d)}


def _act_device_revoke(body: dict) -> dict:
    did = str(body.get("id") or "").strip()
    if not did:
        return {"ok": False, "message": tr("Phone not found")}
    res = server_mod.local_api_post("/api/v1/vault/revoke", {"device_id": did})
    if isinstance(res, dict) and res.get("ok"):
        removed = int(res.get("removed") or 0)
    else:
        removed = sec.revoke_devices(did)
    if removed:
        sec.audit("desktop-gui", "DEVICE_REVOKED", did)
        if not sec.list_devices():
            from .system import phone as phone_mod

            phone_mod.clear_phone_state()
            desk.clear_phone_notifications()
    return {"ok": bool(removed), "message": tr("Phone removed") if removed else tr("Phone not found")}


def _act_set_bind_host(body: dict) -> dict:
    ok, detail = config.set_bind_host(str(body.get("host") or ""))
    if not ok:
        return {"ok": False, "message": detail}
    return {"ok": True, "bind_host": detail, "message": tr("Saved. Restart HyprLink to apply the change.")}


def _act_set_module_vault(body: dict) -> dict:
    mod = str(body.get("module") or "").strip()
    required = bool(body.get("required"))
    if mod not in config.DEFAULT_VAULT_MODULES:
        return {"ok": False, "message": f"Unknown module: {mod}"}
    vmods = config.set_module_vault(mod, required)
    label = tr(config.MODULE_NAMES.get(mod, mod))
    return {
        "ok": True,
        "vault_modules": vmods,
        "message": tr("{name}: fingerprint required" if required else "{name}: no fingerprint required", name=label),
    }


def _act_lock_vault(_body: dict) -> dict:
    res = server_mod.local_api_post("/api/v1/vault/lock", {})
    if not (isinstance(res, dict) and res.get("ok")):
        sec.lock_all_vaults()
    sec.audit("desktop-gui", "VAULT_LOCKED")
    return {"ok": True, "message": tr("All phones are locked")}


def _act_pair_start(_body: dict) -> dict:
    sess = sec.create_pairing_session()
    return {"ok": True, "pairing_session": sess, "message": tr("Scan the QR code with HyprLink on your phone")}


def _act_pair_cancel(_body: dict) -> dict:
    sec.cancel_pairing_session()
    return {"ok": True, "message": tr("Pairing cancelled")}


def _act_set_vault_ttl(body: dict) -> dict:
    ttl = config.set_vault_session_ttl(int(body.get("seconds") or config.DEFAULT_VAULT_TTL))
    return {"ok": True, "vault_ttl": ttl, "message": tr("Locks again after {n} min", n=ttl // 60)}


_ACTION_HANDLERS: dict[str, Callable[[dict], dict]] = {
    "daemon_start": _act_daemon_start,
    "daemon_stop": _act_daemon_stop,
    "daemon_restart": _act_daemon_restart,
    "send_clipboard": lambda _: {"ok": True, "message": desk.phone_send_clipboard().get("action_message") or tr("Clipboard sent")},
    "send_file": _act_send_file,
    "scrcpy": _act_scrcpy,
    "scrcpy_app": _act_scrcpy,
    "setup_uinput": lambda _: (
        lambda r: {"ok": bool(r.get("ok")), "uinput_ready": bool(r.get("uinput_ready")), "message": r.get("message") or ""}
    )(desk.setup_uinput_permission()),
    "adb_pair": lambda b: (
        lambda r: {"ok": bool(r.get("ok")), "adb_paired": bool(r.get("adb_paired")), "message": r.get("action_message") or r.get("error") or ""}
    )(desk.pair_wireless_adb(str(b.get("host_port") or ""), str(b.get("code") or ""))),
    "ring_phone": lambda _: {"ok": True, "message": desk.phone_ping().get("action_message") or tr("Ringing your phone…")},
    "open_shared_dir": _act_open_shared_dir,
    "copy_text": _act_copy_text,
    "send_clip_item": _act_send_clip_item,
    "copy_code": _act_copy_code,
    "notification_reply": lambda b: _act_notification(b, reply=True),
    "notification_dismiss": lambda b: _act_notification(b, reply=False),
    "pair_start": _act_pair_start,
    "pair_cancel": _act_pair_cancel,
    "pair_approve": lambda b: _act_pair_decision(b, approve=True),
    "pair_deny": lambda b: _act_pair_decision(b, approve=False),
    "device_revoke": _act_device_revoke,
    "set_tray": lambda b: (config.save_user_config({"tray_icon": bool(b.get("enabled"))}), {"ok": True, "message": tr("Saved. Restart HyprLink to apply the change.")})[1],
    "set_theme_sync": lambda b: (
        lambda v: (config.save_user_config({"theme_sync": v}), {"ok": True, "message": tr("HyprLink uses your desktop colours") if v else tr("HyprLink uses its own colours")})[1]
    )(bool(b.get("enabled"))),
    "set_phone_notifications": lambda b: (
        lambda v: (config.set_module_enabled("notifications", v), {"ok": True, "message": tr("Phone notifications appear on this PC") if v else tr("Phone notifications are muted")})[1]
    )(bool(b.get("enabled"))),
    "set_allow_local_only_notifications": lambda b: (
        lambda v: {"ok": True, "allow_local_only_notifications": v, "message": tr("Private notifications appear on this PC") if v else tr("Private notifications stay on the phone")}
    )(config.set_allow_local_only_notifications(bool(b.get("enabled")))),
    "set_module": _act_set_module,
    "set_module_vault": _act_set_module_vault,
    "reset_modules": lambda _: (config.reset_modules(), config.reset_vault_modules(), {"ok": True, "modules": config.modules(), "vault_modules": config.vault_modules(), "message": tr("Defaults restored")})[2],
    "set_strict_vault": lambda b: (
        lambda v: {"ok": True, "strict_vault": v, "message": tr("Every feature requires your fingerprint") if v else tr("Only locked features require your fingerprint")}
    )(config.set_strict_vault(bool(b.get("enabled")))),
    "set_vault_ttl": _act_set_vault_ttl,
    "set_discovery": lambda b: (
        lambda v: {"ok": True, "discovery": v, "message": tr("Phones can find this PC") if v else tr("Phones need this PC's address to connect")}
    )(config.set_discovery_enabled(bool(b.get("enabled")))),
    "set_bind_host": _act_set_bind_host,
    "set_update_check": lambda b: (
        lambda v: (
            updates.maybe_check_async(force=True) if v else None,
            {"ok": True, "update_check": v, "message": tr("HyprLink checks for updates once a day") if v else tr("Automatic update checks are off")},
        )[1]
    )(updates.set_enabled(bool(b.get("enabled")))),
    "update_check_now": lambda _: {"ok": updates.maybe_check_async(force=True) or True, "message": tr("Checking for updates…")},
    "update_later": lambda b: {"ok": True, "update": updates.snooze(shell=b.get("part") == "shell"), "message": tr("You will be reminded tomorrow")},
    "update_ignore": lambda b: (
        lambda r: {"ok": bool(r.get("ok")), "update": r, "message": tr("Version ignored") if r.get("ok") else r.get("error", "")}
    )(updates.ignore(shell=b.get("part") == "shell")),
    "set_language": lambda b: {"ok": True, "language": i18n.set_choice(str(b.get("language") or "")), "message": tr("Saved")},
    "lock_vault": _act_lock_vault,
    "clear_notifications": lambda _: (desk.clear_phone_notifications(), {"ok": True, "message": tr("Notifications cleared")})[1],
    "set_shared_dir": _act_set_shared_dir,
    "set_ai_enabled": lambda b: (
        lambda v: (config.set_ai_enabled(v), {"ok": True, "message": tr("The assistant is on") if v else tr("The assistant is off")})[1]
    )(bool(b.get("enabled"))),
    "set_hyprland_mode": _act_set_hyprland_mode,
}


def _handle_action(body: dict) -> dict:
    act = str(body.get("action") or "").strip()
    fn = _ACTION_HANDLERS.get(act)
    return fn(body) if fn else {"ok": False, "message": f"Unknown action: {act}"}


# ---------------------------------------------------------------------------
# Declarative local bridge routes (same style as server.py)
# ---------------------------------------------------------------------------
_GUI_ROUTES: dict[tuple[str, str], tuple[Callable, bool]] = {}


def _gui_route(method: str, path: str, *, allow_query_token: bool = False):
    def deco(fn: Callable):
        _GUI_ROUTES[(method, path)] = (fn, allow_query_token)
        return fn
    return deco


@_gui_route("GET", "/api/theme")
def _gui_theme(h: "_GuiBridgeHandler", _qs: dict, _body: dict):
    return 200, {"ok": True, "theme": theme_mod.resolve_theme()}


@_gui_route("GET", "/api/clipboard/media", allow_query_token=True)
def _gui_clip_media(h: "_GuiBridgeHandler", qs: dict, _body: dict):
    info = desk.clipboard_media_file(qs.get("id", [""])[0])
    if not info:
        return 404, {"ok": False, "error": "Not found"}
    fpath, mime, fname = info
    out_mime, extra_headers = desk.safe_media_response_headers(mime, fname)
    raw = fpath.read_bytes()
    h.send_response(200)
    h.send_header("Content-Type", out_mime)
    h.send_header("Content-Length", str(len(raw)))
    h.send_header("Cache-Control", "private, max-age=300")
    for hk, hv in extra_headers.items():
        h.send_header(hk, hv)
    h.end_headers()
    h.wfile.write(raw)
    return None


@_gui_route("GET", "/api/state")
def _gui_state(h: "_GuiBridgeHandler", qs: dict, _body: dict):
    return 200, _collect_state(full=(qs.get("full", ["0"])[0] == "1"), bs=h.server.bs)


@_gui_route("GET", "/api/adb/discover")
def _gui_adb_discover(_h: "_GuiBridgeHandler", _qs: dict, _body: dict):
    return 200, {"ok": True, "services": desk.adb_pairing_services()}


@_gui_route("GET", "/api/ai/state")
def _gui_ai_state(h: "_GuiBridgeHandler", qs: dict, _body: dict):
    return 200, _ai_state_snapshot(h.server.bs, fetch_models=(qs.get("fetch_models", ["0"])[0] == "1"))


@_gui_route("GET", "/api/ai/live")
def _gui_ai_live(h: "_GuiBridgeHandler", _qs: dict, _body: dict):
    bs = h.server.bs
    live_path = ai_agent.live_state_path()
    live = qc.read_json(live_path, None) if (bs.ai_busy or live_path.is_file()) else None
    busy = bs.ai_busy or isinstance(live, dict)
    return 200, {
        "ok": True,
        "busy": busy,
        "oauth_busy": bs.oauth_busy,
        "oauth_result": bs.oauth_result,
        "live_status": (live or {}).get("live_status", ""),
        "pending_confirmation": ai_approval.pending_confirmation() or ((live or {}).get("pending_confirmation") if isinstance(live, dict) else None),
        "history": (live or {}).get("history") if isinstance(live, dict) else None,
    }


@_gui_route("POST", "/api/ai/confirm")
def _gui_ai_confirm(_h: "_GuiBridgeHandler", _qs: dict, body: dict):
    approved = ai_approval.parse_strict_bool(body.get("approved"))
    if approved is None:
        return 400, {"ok": False, "error": "Field 'approved' must be a JSON boolean (true or false)."}
    res = ai_approval.submit_command_decision(
        str(body.get("id") or ""),
        str(body.get("sha256") or ""),
        approved=approved,
        actor="desktop-gui",
    )
    return (200 if res.get("ok") else 400), res


@_gui_route("POST", "/api/action")
def _gui_action(_h: "_GuiBridgeHandler", _qs: dict, body: dict):
    return 200, _handle_action(body)


@_gui_route("POST", "/api/ai/session")
def _gui_ai_session(h: "_GuiBridgeHandler", _qs: dict, body: dict):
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
    return 200, _ai_state_snapshot(h.server.bs)


@_gui_route("POST", "/api/ai/config")
def _gui_ai_config(h: "_GuiBridgeHandler", _qs: dict, body: dict):
    updates = dict(body)
    if isinstance(updates.get("api_keys"), dict):
        cleaned = {k: v.strip() for k, v in updates["api_keys"].items() if isinstance(v, str) and v.strip()}
        if cleaned:
            updates["api_keys"] = cleaned
        else:
            updates.pop("api_keys", None)
    _, refetch = ai_storage.apply_config_update(updates)
    return 200, _ai_state_snapshot(h.server.bs, fetch_models=refetch)


@_gui_route("POST", "/api/ai/models")
def _gui_ai_models(h: "_GuiBridgeHandler", _qs: dict, _body: dict):
    return 200, _ai_state_snapshot(h.server.bs, fetch_models=True)


@_gui_route("POST", "/api/ai/memory")
def _gui_ai_memory(h: "_GuiBridgeHandler", _qs: dict, body: dict):
    act = str(body.get("action") or "")
    if act == "save":
        ai_storage.save_memory_entry(str(body.get("title") or "Note"), str(body.get("content") or ""), str(body.get("filename") or ""))
    elif act == "delete":
        ai_storage.delete_memory_entry(str(body.get("filename") or ""))
    return 200, _ai_state_snapshot(h.server.bs)


@_gui_route("POST", "/api/ai/oauth")
def _gui_ai_oauth(h: "_GuiBridgeHandler", _qs: dict, _body: dict):
    bs = h.server.bs
    with bs.lock:
        if bs.oauth_busy:
            return 200, {"ok": True, "oauth_busy": True}
        bs.oauth_busy = True
        bs.oauth_result = None

    def _do_oauth() -> None:
        try:
            bs.oauth_result = ai_agent.run_oauth_pkce_login()
        except Exception as exc:
            bs.oauth_result = {"ok": False, "error": str(exc)}
        finally:
            bs.oauth_busy = False

    threading.Thread(target=_do_oauth, daemon=True).start()
    return 200, {"ok": True, "oauth_busy": True}


@_gui_route("POST", "/api/ai/send")
def _gui_ai_send(h: "_GuiBridgeHandler", _qs: dict, body: dict):
    text = str(body.get("text") or "").strip()
    sid = str(body.get("session_id") or "")
    if not text:
        return 400, {"ok": False, "error": "Empty message"}
    bs = h.server.bs
    with bs.lock:
        if bs.ai_busy:
            return 409, {"ok": False, "error": tr("The assistant is still responding")}
        bs.ai_busy = True
        bs.last_ai_error = ""

    def _do_send() -> None:
        try:
            ai_agent.send_chat_message(text, sid)
        except Exception as exc:
            bs.last_ai_error = str(exc)
        finally:
            bs.ai_busy = False

    threading.Thread(target=_do_send, daemon=True).start()
    return 200, {"ok": True, "busy": True}


class _LocalBridgeServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], token: str, bs: _BridgeState) -> None:
        self.token = token
        self.bs = bs
        super().__init__(address, _GuiBridgeHandler)


class _GuiBridgeHandler(http.server.BaseHTTPRequestHandler):
    server: _LocalBridgeServer

    def log_message(self, *_) -> None:
        pass

    def _auth_ok(self, query_token: str = "") -> bool:
        tok = self.server.token
        hdr = self.headers.get("X-HyprLink-UI-Token", "")
        if hdr and secrets.compare_digest(hdr, tok):
            return True
        return bool(query_token) and secrets.compare_digest(query_token, tok)

    def _send_json(self, code: int, payload: dict) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _read_body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return {}
        if length <= 0 or length > 2 * 1024 * 1024:
            return {}
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except ValueError:
            return {}

    def _dispatch(self, method: str) -> None:
        host_hdr = (self.headers.get("Host") or "").strip().lower()
        port = self.server.server_address[1]
        if host_hdr and host_hdr not in (f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"):
            self._send_json(403, {"ok": False, "error": "Invalid Host header"})
            return
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)
        entry = _GUI_ROUTES.get((method, parsed.path))
        if not entry:
            self._send_json(404, {"ok": False, "error": "Not found"})
            return
        fn, allow_qtok = entry
        qtok = qs.get("token", [""])[0] if allow_qtok else ""
        if not self._auth_ok(qtok):
            self._send_json(403, {"ok": False, "error": "Forbidden"})
            return
        body = self._read_body() if method == "POST" else {}
        try:
            res = fn(self, qs, body)
        except Exception as exc:
            self._send_json(500, {"ok": False, "error": str(exc)})
            return
        if res is not None:
            code, payload = res
            self._send_json(code, payload)

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")


def _start_local_bridge(token: str, bs: _BridgeState) -> tuple[_LocalBridgeServer, int]:
    srv = _LocalBridgeServer(("127.0.0.1", 0), token, bs)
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
    token_file.unlink(missing_ok=True)  # stale file from a crashed GUI with the same PID
    fd = os.open(token_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(token)

    bs = _BridgeState()
    srv, port = _start_local_bridge(token, bs)

    env = qc.wayland_env()
    env["QT_QUICK_CONTROLS_STYLE"] = "Basic"
    env.setdefault("QML_XHR_ALLOW_FILE_READ", "1")

    argv = ["hyprlink", "-I", str(QML_DIR), "--qwindowtitle", "HyprLink"]
    if ICON_PATH.is_file():
        argv += ["--qwindowicon", str(ICON_PATH)]
    argv += [
        str(main_qml),
        "--",
        f"--url=http://127.0.0.1:{port}",
        f"--token-file={token_file}",
        f"--icon={ICON_PATH}",
        f"--version={VERSION}",
        f"--language={i18n.pc_language()}",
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
