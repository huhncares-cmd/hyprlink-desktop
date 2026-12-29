"""Public info, minimal health, cryptographic QR pairing, Device Key auth, and Vault routes."""

from __future__ import annotations

import os
import re
import socket

from .. import common as qc
from .. import config
from .. import desktop as desk
from .. import policy as pol
from .. import security as sec
from .. import sessions
from .. import terminal as term
from ..i18n import tr
from ..version import APP_NAME, AUTH_PROTOCOL, MIN_APP_VERSION, SERVICE_ID, VERSION
from . import LIMITER, WEB_INDEX, Request, chat_busy, lan_ips, public_ai_state, route, run_agent

_AI_PRIVATE_KEYS = ("history", "sessions", "memories", "session", "oauth")


@route("GET", "/", access="public", capability="web.info", strict_exempt=True)
def web_app(r: Request):
    html = re.sub(r"\{\{(.+?)\}\}", lambda m: tr(m[1]), WEB_INDEX.read_text(encoding="utf-8"))
    r.h.send_bytes(
        200,
        html.encode(),
        "text/html; charset=utf-8",
        {"Content-Security-Policy": "default-src 'self' 'unsafe-inline'"},
    )


@route("GET", "/api/v1/health", access="public", capability="health.minimal", strict_exempt=True)
def health(r: Request):
    """Minimal unauthenticated liveness check (no username, LAN IPs, or capability disclosure)."""
    return {
        "ok": True,
        "service": SERVICE_ID,
        "app": APP_NAME,
        "version": VERSION,
        # The app asks before it signs in: with a changed protocol it could not find out otherwise.
        "auth_protocol": AUTH_PROTOCOL,
        "min_app_version": MIN_APP_VERSION,
    }


# ---------------------------------------------------------------------------
# Cryptographic QR Pairing (Protocol v2 — zero Linux password)
# ---------------------------------------------------------------------------
@route("POST", "/api/v1/pair/complete", access="public", capability="pair.complete", strict_exempt=True)
def pair_complete(r: Request):
    if LIMITER.blocked("pair_complete", ip=r.ip):
        return 429, {"ok": False, "error": tr("Too many failed attempts. Try again later.")}
    try:
        req = sec.submit_qr_pairing(
            pair_token=str(r.b("pair_token") or ""),
            name=str(r.b("name") or ""),
            device_public_key_b64=str(r.b("device_public_key") or ""),
            vault_public_key_b64=str(r.b("vault_public_key") or ""),
            ip=r.ip,
            device_key_hw=str(r.b("device_key_hw") or "unknown"),
            vault_key_hw=str(r.b("vault_key_hw") or "unknown"),
            signature_version=r.b("signature_version", 1),
        )
    except PermissionError as exc:
        LIMITER.fail("pair_complete", ip=r.ip)
        sec.audit(r.ip, "PAIR_REJECTED", str(exc))
        return 403, {"ok": False, "error": str(exc)}
    except (ValueError, TypeError) as exc:
        LIMITER.fail("pair_complete", ip=r.ip)
        return 400, {"ok": False, "error": tr("Pairing failed: {error}", error=exc)}
    sec.audit(r.ip, "PAIR_REQUESTED", str(r.b("name") or ""))
    desk.announce_pair_request(str(r.b("name") or "Smartphone"), req["code"], req["request_id"])
    return {"ok": True, **req}


@route("GET", "/api/v1/pair/status", access="public", capability="pair.status", strict_exempt=True)
def pair_status(r: Request):
    if LIMITER.blocked("pair_status", ip=r.ip):
        return 429, {"ok": False, "error": tr("Too many requests. Try again in a moment.")}
    LIMITER.fail("pair_status", ip=r.ip)  # counts every poll, not only failures
    rid = r.q("id")[:48]
    psec = (r.h.headers.get("X-Pair-Secret") or r.q("secret"))[:96]
    res = sec.poll_pair_status(rid, psec)
    if res.get("status") == "unauthorized":
        return 403, {"ok": False, "error": "Invalid pairing poll secret."}
    return {"ok": True, **res}


# ---------------------------------------------------------------------------
# Device Key Challenge-Response Authentication (Regular Session)
# ---------------------------------------------------------------------------
@route("POST", "/api/v1/auth/challenge", access="public", capability="auth.device.challenge", strict_exempt=True)
def auth_device_challenge(r: Request):
    if LIMITER.blocked("challenge", ip=r.ip):
        return 429, {"ok": False, "error": tr("Too many requests. Try again in a moment.")}
    device_id = str(r.b("device_id") or "").strip()
    scoped_dev = f"{r.ip}:{device_id}" if device_id else ""
    if LIMITER.blocked("device_auth", ip=r.ip, device_id=scoped_dev):
        return 429, {"ok": False, "error": tr("Too many failed attempts. Try again later.")}
    LIMITER.fail("challenge", ip=r.ip)
    ch = sec.new_challenge(device_id, purpose="device")
    if not ch:
        return 401, {"ok": False, "device_unknown": True, "error": tr("This phone is not paired")}
    return {"ok": True, **ch}


@route("POST", "/api/v1/auth/device", access="public", capability="auth.device.verify", strict_exempt=True)
def auth_device_verify(r: Request):
    device_id = str(r.b("device_id") or "").strip()
    scoped_dev = f"{r.ip}:{device_id}" if device_id else ""
    if LIMITER.blocked("device_auth", ip=r.ip, device_id=scoped_dev):
        return 429, {"ok": False, "error": tr("Too many failed attempts. Try again later.")}
    ok = sec.verify_challenge(
        device_id,
        str(r.b("challenge_id") or ""),
        str(r.b("signature") or ""),
        purpose="device",
        version=r.b("signature_version", 1),
    )
    if not ok:
        LIMITER.fail("device_auth", ip=r.ip, device_id=scoped_dev)
        sec.audit(r.ip, "DEVICE_AUTH_FAILED", f"device={device_id}")
        return 401, {
            "ok": False,
            "device_unknown": ok is None,
            "error": tr("This phone is not paired") if ok is None else tr("The sign-in has expired. Try again."),
        }
    LIMITER.reset("device_auth", ip=r.ip, device_id=scoped_dev)
    token, _ = sessions.create_device_session(device_id)
    sec.audit(r.ip, "DEVICE_AUTH_OK", f"device={device_id}")
    payload: dict = {
        "ok": True,
        "token": token,
        "token_type": "Bearer",
        "device_id": device_id,
        "expires_in": sec.SESSION_TTL,
    }
    if not config.strict_vault_enabled():
        payload["hostname"] = socket.gethostname()
        payload["username"] = sec.CURRENT_USER
        payload["uid"] = os.getuid()
    return payload


@route("POST", "/api/v1/auth/logout", access="device", capability="auth.logout", strict_exempt=True)
def logout(r: Request):
    """Signs out the calling session, or ALL active device & Vault sessions when `everywhere: true`.

    Explicitly preserves paired device keys in paired-devices.json; use `/api/v1/vault/revoke`
    (or Desktop Settings) to unpair a device identity.
    """
    raw_everywhere = r.body.get("everywhere", False)
    if not isinstance(raw_everywhere, bool):
        return 400, {"ok": False, "error": "Field 'everywhere' must be a JSON boolean."}
    if raw_everywhere:
        term.close_all()
        purged = sessions.purge_device("")
        sec.audit(r.ip, "SESSION_LOGOUT_ALL", f"by={r.auth.device_id} purged={purged}")
        return {
            "ok": True,
            "everywhere": True,
            "revoked_sessions": purged,
            "devices_unpaired": False,
            "message": "Signed out all active device and Vault sessions (paired devices remain paired).",
        }
    sessions.revoke_device_session(r.auth.session_token)
    if r.auth.device_id and not r.auth.is_local:
        sessions.lock_vault(device_id=r.auth.device_id)
        term.close_device(r.auth.device_id)
    sec.audit(r.ip, "SESSION_LOGOUT", f"device={r.auth.device_id}")
    return {"ok": True, "everywhere": False, "devices_unpaired": False, "message": "Signed out."}


@route("GET", "/api/v1/auth/me", access="device", capability="auth.me", strict_exempt=True)
def me(r: Request):
    strict = config.strict_vault_enabled()
    payload: dict = {
        "ok": True,
        "device_id": r.auth.device_id,
        "vault_unlocked": r.auth.vault_unlocked,
        "strict_vault": strict,
    }
    # Do not expose desktop user/UID/hostname while Strict Vault is active and locked
    if not strict or r.auth.vault_unlocked:
        payload["user"] = {"username": sec.CURRENT_USER, "uid": os.getuid(), "hostname": socket.gethostname()}
    return payload


# ---------------------------------------------------------------------------
# Vault Authentication (Separate Biometric Vault Key + Time-Limited Sessions)
# ---------------------------------------------------------------------------
@route("POST", "/api/v1/vault/challenge", access="device", capability="vault.challenge", strict_exempt=True)
def vault_challenge(r: Request):
    device_id = r.auth.device_id if not r.auth.is_local else str(r.b("device_id") or "")
    if LIMITER.blocked("challenge", ip=r.ip):
        return 429, {"ok": False, "error": tr("Too many requests. Try again in a moment.")}
    if LIMITER.blocked("vault_unlock", ip=r.ip, device_id=device_id):
        return 429, {"ok": False, "error": tr("Too many failed attempts. Try again later.")}
    req_dev = str(r.b("device_id") or "").strip()
    if req_dev and not r.auth.is_local and req_dev != r.auth.device_id:
        return 403, {"ok": False, "error": "Device ID mismatch."}
    LIMITER.fail("challenge", ip=r.ip)
    challenge = sec.new_challenge(device_id, purpose="vault")
    if not challenge:
        return 401, {"ok": False, "device_unknown": True, "error": tr("This phone is not paired")}
    return {"ok": True, **challenge}


@route("POST", "/api/v1/vault/key", access="device", capability="vault.key", strict_exempt=True)
def vault_key(r: Request):
    """A paired phone whose Vault Key is gone brings a new one. Somebody has to allow it at the PC."""
    if r.auth.is_local:
        return 400, {"ok": False, "error": "Only for phones."}
    if LIMITER.blocked("pair_complete", ip=r.ip, device_id=r.auth.device_id):
        return 429, {"ok": False, "error": tr("Too many failed attempts. Try again later.")}
    LIMITER.fail("pair_complete", ip=r.ip, device_id=r.auth.device_id)  # every request opens a window at the PC
    try:
        req = sec.submit_vault_key(r.auth.device_id, str(r.b("vault_public_key") or ""), r.ip, vault_key_hw=str(r.b("vault_key_hw") or "unknown"))
    except (ValueError, TypeError) as exc:
        return 400, {"ok": False, "error": tr("Pairing failed: {error}", error=exc)}
    if req is None:
        return 401, {"ok": False, "device_unknown": True, "error": tr("This phone is not paired")}
    sec.audit(r.ip, "VAULT_KEY_REQUESTED", f"device={r.auth.device_id}")
    desk.announce_pair_request(req["name"], req["code"], req["request_id"], renews=True)
    return {"ok": True, **req}


def _do_vault_unlock(r: Request):
    device_id = r.auth.device_id if not r.auth.is_local else str(r.b("device_id") or "")
    req_dev = str(r.b("device_id") or "").strip()
    if req_dev and not r.auth.is_local and req_dev != r.auth.device_id:
        return 403, {"ok": False, "error": "Device ID mismatch."}
    if LIMITER.blocked("vault_unlock", ip=r.ip, device_id=device_id):
        return 429, {"ok": False, "error": tr("Too many failed attempts. Try again later.")}
    ok = sec.verify_challenge(
        device_id,
        str(r.b("challenge_id") or ""),
        str(r.b("signature") or ""),
        purpose="vault",
        version=r.b("signature_version", 1),
    )
    if not ok:
        LIMITER.fail("vault_unlock", ip=r.ip, device_id=device_id)
        sec.audit(r.ip, "VAULT_UNLOCK_FAILED", f"device={device_id}")
        return 401, {
            "ok": False,
            "device_unknown": ok is None,
            "error": tr("This phone is not paired") if ok is None else tr("The fingerprint check has expired. Try again."),
        }
    LIMITER.reset("vault_unlock", ip=r.ip, device_id=device_id)
    vtok, rec = sessions.create_vault_session(device_id)
    ttl = int(rec["expires"] - rec["created"])
    sec.audit(r.ip, "VAULT_UNLOCKED", f"device={device_id}")
    return {
        "ok": True,
        "vault_token": vtok,
        "shell_token": vtok,
        "expires_in": ttl,
        "policy_epoch": int(rec["policy_epoch"]),
    }


@route("POST", "/api/v1/vault/unlock", access="device", capability="vault.unlock", strict_exempt=True)
def vault_unlock_v2(r: Request):
    return _do_vault_unlock(r)


@route("POST", "/api/v1/shell/unlock", access="device", capability="vault.unlock", strict_exempt=True)
def vault_unlock_compat(r: Request):
    return _do_vault_unlock(r)


def _do_vault_lock(r: Request):
    if r.auth.is_local:
        sessions.lock_vault()
        term.close_all()
    else:
        sessions.lock_vault(device_id=r.auth.device_id)
        term.close_device(r.auth.device_id)
    sec.audit(r.ip, "VAULT_LOCKED", f"device={r.auth.device_id}")
    return {"ok": True, "locked": True}


@route("POST", "/api/v1/vault/lock", access="device", capability="vault.lock", strict_exempt=True)
def vault_lock_v2(r: Request):
    return _do_vault_lock(r)


@route("POST", "/api/v1/shell/lock", access="device", capability="vault.lock", strict_exempt=True)
def vault_lock_compat(r: Request):
    return _do_vault_lock(r)


@route("GET", "/api/v1/vault/state", access="device", capability="vault.state", strict_exempt=True)
def vault_state(r: Request):
    return {
        "ok": True,
        "unlocked": r.auth.vault_unlocked,
        "strict_vault": config.strict_vault_enabled(),
        "policy_epoch": config.policy_epoch(),
        "capabilities": config.capabilities(),
    }


@route("GET", "/api/v1/shell/state", access="device", capability="vault.state", strict_exempt=True)
def shell_state(r: Request):
    return {
        "ok": True,
        "unlocked": r.auth.vault_unlocked,
        "strict_vault": config.strict_vault_enabled(),
        "policy_epoch": config.policy_epoch(),
    }


@route("GET", "/api/v1/vault/devices", access="vault_always", capability="vault.devices")
def vault_devices(r: Request):
    return {"ok": True, "devices": sec.list_devices()}


@route("POST", "/api/v1/vault/revoke", access="vault_always", capability="vault.revoke")
def vault_revoke(r: Request):
    target = str(r.b("device_id") or "").strip()
    if target == "__all__" and r.auth.is_local:
        removed = sec.revoke_devices("")
        sec.audit(r.ip, "DEVICE_UNPAIRED_ALL", f"removed={removed}")
        return {"ok": True, "removed": removed}
    if not target:
        return 400, {"ok": False, "error": "device_id required"}
    removed = sec.revoke_devices(target)
    sec.audit(r.ip, "DEVICE_UNPAIRED", target)
    return {"ok": True, "removed": removed}


# ---------------------------------------------------------------------------
# Composite Status & Live Polling (strictly governed by centralized policy!)
# ---------------------------------------------------------------------------
@route("GET", "/api/v1/status", access="device", capability="status.read")
def status(r: Request):
    if sec.list_devices() and pol.feature_allowed(r.auth, "scrcpy"):
        desk.maybe_autoconnect_adb(r.ip, trusted=True)
    caps = config.capabilities()
    ai_ok = pol.feature_allowed(r.auth, "ai")
    if caps["ai"] and ai_ok:
        state = public_ai_state(run_agent(["--status"]))
    elif caps["ai"]:
        state = {"ok": True, "busy": False, "ai_locked": True}
    else:
        state = {"ok": True, "busy": False, "ai_disabled": True, "ai_locked": True}
    state.update(
        user={"username": sec.CURRENT_USER, "hostname": socket.gethostname()},
        device_id=r.auth.device_id,
        vault_unlocked=r.auth.vault_unlocked,
        theme=desk.theme_palette(),
        media=desk.media_state() if pol.feature_allowed(r.auth, "media") else {},
        lan_ips=lan_ips(),
        port=int(sec.load_config().get("port", sec.DEFAULT_PORT)),
        capabilities=caps,
    )
    return state


@route("GET", "/api/v1/live", access="device", capability="live.poll")
def live(r: Request):
    battery, charging = r.q("battery"), r.q("charging").lower()
    desk.update_phone(
        ip=r.ip,
        name=r.q("model"),
        battery=int(battery) if battery.isdigit() else None,
        charging={"1": True, "true": True, "0": False, "false": False}.get(charging),
        device_id=r.auth.device_id,
        app_version=r.q("app_version")[:16],
        file_stream=r.q("file_stream") == "1",
    )
    if sec.list_devices() and pol.feature_allowed(r.auth, "scrcpy"):
        desk.maybe_autoconnect_adb(r.ip, trusted=True)
    caps = config.capabilities()
    allow_media = pol.feature_allowed(r.auth, "media")
    allow_macro = pol.feature_allowed(r.auth, "macropad")
    allow_clip = pol.feature_allowed(r.auth, "clipboard")
    allow_files = pol.feature_allowed(r.auth, "files")
    allow_notifs = pol.feature_allowed(r.auth, "notifications")
    allow_ai = pol.feature_allowed(r.auth, "ai")

    # Gate every desktop push key by its corresponding policy (prevents clipboard/file/notif leakage!)
    allowed_push_keys: set[str] = {"pending_ping"}
    if allow_clip:
        allowed_push_keys.add("pending_clipboard")
    if allow_files:
        allowed_push_keys.add("pending_file")
    if allow_notifs:
        allowed_push_keys.update({"pending_reply", "pending_notif_action", "pending_dismiss"})

    live_state = qc.read_json(config.runtime_dir() / "ai-live.json", None) if (caps["ai"] and allow_ai) else None
    return {
        "ok": True,
        # Lets the app warn when it and the desktop do not fit together (same data as /health).
        "desktop_version": VERSION,
        "auth_protocol": AUTH_PROTOCOL,
        "min_app_version": MIN_APP_VERSION,
        "vault_unlocked": r.auth.vault_unlocked,
        "busy": chat_busy() if (caps["ai"] and allow_ai) else False,
        "live": live_state,
        "capabilities": caps,
        "media": desk.media_state() if allow_media else {},
        "active_window": desk.active_window_brief() if allow_macro else {},
        "clipboard": desk.clipboard_live_state() if allow_clip else {"seq": 0, "kind": "text", "text": ""},
        "desktop_push": desk.take_pending_pushes(allowed_push_keys, device_id="" if r.auth.is_local else r.auth.device_id),
    }
