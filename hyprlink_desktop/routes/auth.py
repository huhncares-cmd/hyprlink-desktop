"""Public web app, health, PAM login/logout, live status, device pairing, and 2FA vault routes."""

from __future__ import annotations

import os
import socket
from pathlib import Path

from .. import common as qc
from .. import config
from .. import desktop as desk
from .. import security as sec
from ..version import APP_NAME, SERVICE_ID, VERSION
from . import LIMITER, WEB_INDEX, Request, chat_busy, lan_ips, public_ai_state, route, run_agent

_AI_PRIVATE_KEYS = ("history", "sessions", "memories", "session", "oauth")


@route("GET", "/", auth=False)
def web_app(r: Request):
    html = WEB_INDEX.read_text(encoding="utf-8").replace("__USER__", sec.CURRENT_USER)
    r.h.send_bytes(
        200,
        html.encode(),
        "text/html; charset=utf-8",
        {"Content-Security-Policy": "default-src 'self' 'unsafe-inline'"},
    )


@route("GET", "/apk", auth=False)
def apk(r: Request):
    ucfg = config.load_user_config()
    candidates = [
        Path(str(ucfg.get("apk_path") or sec.load_config().get("apk_path") or "/nonexistent")).expanduser(),
        config.shared_dir() / "hyprlink-release.apk",
    ]
    apk_path = next((p for p in candidates if p.is_file()), None)
    if not apk_path:
        return 404, {"ok": False, "error": "APK not found"}
    r.h.send_file(apk_path)


@route("GET", "/api/v1/health", auth=False)
def health(r: Request):
    cfg = sec.load_config()
    disc = config.discovery_enabled()
    return {
        "ok": True,
        "service": SERVICE_ID,
        "app": APP_NAME,
        "version": VERSION,
        "hostname": socket.gethostname(),
        "username": sec.CURRENT_USER if disc else "",
        "auth_mode": "linux_pam",
        "busy": chat_busy(),
        "port": int(cfg.get("port", sec.DEFAULT_PORT)),
        "ips": lan_ips() if disc else [],
        "cert_sha256": sec.ensure_tls()[2],
        "capabilities": config.capabilities(),
    }


@route("POST", "/api/v1/auth/login", auth=False)
def login(r: Request):
    if LIMITER.blocked(r.ip):
        return 429, {"ok": False, "error": "Too many failed attempts — please try again later."}
    cfg = sec.load_config()
    if not sec.verify_password(str(r.b("username") or sec.CURRENT_USER).strip(), str(r.b("password") or ""), cfg):
        LIMITER.fail(r.ip)
        return 401, {"ok": False, "error": "Invalid username or password."}
    token = sec.create_session_token(cfg, int(r.b("ttl_seconds") or sec.SESSION_TTL))
    return {
        "ok": True,
        "token": token,
        "token_type": "Bearer",
        "expires_in": sec.SESSION_TTL,
        "username": sec.CURRENT_USER,
        "hostname": socket.gethostname(),
        "uid": os.getuid(),
    }


@route("POST", "/api/v1/auth/logout")
def logout(r: Request):
    sec.rotate_secret()
    return {"ok": True, "message": "All sessions signed out."}


@route("GET", "/api/v1/auth/me")
def me(r: Request):
    return {"ok": True, "user": {"username": sec.CURRENT_USER, "uid": os.getuid(), "hostname": socket.gethostname()}}


@route("GET", "/api/v1/status")
def status(r: Request):
    if sec.list_devices():
        desk.maybe_autoconnect_adb(r.ip, trusted=True)
    caps = config.capabilities()
    mods = caps.get("modules") or {}
    if caps["ai"]:
        state = public_ai_state(run_agent(["--status"]))
        if not r.h.vault_open({}):
            state = {k: v for k, v in state.items() if k not in _AI_PRIVATE_KEYS}
            state["ai_locked"] = True
    else:
        state = {"ok": True, "busy": False, "ai_disabled": True, "ai_locked": True}
    state.update(
        user={"username": sec.CURRENT_USER, "hostname": socket.gethostname()},
        kde_devices=desk.kde_devices(),
        theme=desk.theme_palette(),
        media=desk.media_state() if mods.get("media", True) else {},
        lan_ips=lan_ips(),
        port=int(sec.load_config().get("port", sec.DEFAULT_PORT)),
        capabilities=caps,
    )
    return state


@route("GET", "/api/v1/live")
def live(r: Request):
    battery, charging = r.q("battery"), r.q("charging").lower()
    desk.update_phone(
        ip=r.ip,
        name=r.q("model"),
        battery=int(battery) if battery.isdigit() else None,
        charging={"1": True, "true": True, "0": False, "false": False}.get(charging),
    )
    if sec.list_devices():
        desk.maybe_autoconnect_adb(r.ip, trusted=True)
    caps = config.capabilities()
    mods = caps.get("modules") or {}
    vault_ok = r.h.vault_open({})
    allow_sensitive = vault_ok or not caps.get("strict_vault", False)
    live_state = qc.read_json(config.runtime_dir() / "ai-live.json", None) if (caps["ai"] and vault_ok) else None
    return {
        "ok": True,
        "busy": chat_busy() if caps["ai"] else False,
        "live": live_state,
        "capabilities": caps,
        "media": desk.media_state() if mods.get("media", True) else {},
        "active_window": desk.active_window_brief() if (mods.get("macropad", True) and allow_sensitive) else {},
        "clipboard": desk.clipboard_live_state() if (mods.get("clipboard", True) and allow_sensitive) else {"seq": 0, "kind": "text", "text": ""},
        "desktop_push": desk.take_pending_pushes(),
    }


@route("POST", "/api/v1/pair/request")
def pair_request(r: Request):
    try:
        req = sec.create_pair_request(str(r.b("name") or ""), str(r.b("public_key") or ""), r.ip)
    except (ValueError, TypeError) as exc:
        return 400, {"ok": False, "error": f"Invalid device key: {exc}"}
    sec.audit(r.ip, "PAIR_REQUESTED", str(r.b("name") or ""))
    desk.announce_pair_request(str(r.b("name") or "Smartphone"), req["code"], req["request_id"])
    return {"ok": True, **req}


@route("GET", "/api/v1/pair/status")
def pair_status(r: Request):
    return {"ok": True, **sec.pair_status(r.q("id")[:40])}


@route("POST", "/api/v1/vault/challenge")
def vault_challenge(r: Request):
    challenge = sec.new_challenge(str(r.b("device_id") or ""))
    if not challenge:
        return 401, {"ok": False, "device_unknown": True, "error": "This phone is not paired."}
    return {"ok": True, **challenge}


@route("POST", "/api/v1/shell/unlock")
def vault_unlock(r: Request):
    if LIMITER.blocked(r.ip):
        return 429, {"ok": False, "error": "Too many failed attempts — please try again later."}
    device_id = str(r.b("device_id") or "")
    ok = sec.verify_challenge(device_id, str(r.b("challenge_id") or ""), str(r.b("signature") or ""))
    if not ok:
        LIMITER.fail(r.ip)
        return 401, {
            "ok": False,
            "device_unknown": ok is None,
            "error": "This phone is not paired." if ok is None else "Signature invalid or expired.",
        }
    sec.audit(r.ip, "VAULT_UNLOCKED", f"device={device_id}")
    return {"ok": True, "shell_token": sec.create_shell_token(sec.load_config()), "expires_in": sec.SHELL_TOKEN_TTL}


@route("POST", "/api/v1/shell/lock")
def vault_lock(r: Request):
    sec.rotate_vault_secret()
    sec.audit(r.ip, "VAULT_LOCKED")
    return {"ok": True, "locked": True}


@route("GET", "/api/v1/shell/state")
def shell_state(r: Request):
    return {"ok": True, "unlocked": r.h.vault_open({})}


@route("GET", "/api/v1/vault/devices", vault=True)
def vault_devices(r: Request):
    return {"ok": True, "devices": sec.list_devices()}


@route("POST", "/api/v1/vault/revoke")
def vault_revoke(r: Request):
    target = str(r.b("device_id") or "").strip()
    if not target:
        return 400, {"ok": False, "error": "device_id required"}
    removed = sec.revoke_devices(target)
    sec.audit(r.ip, "DEVICE_UNPAIRED", target)
    return {"ok": True, "removed": removed}
