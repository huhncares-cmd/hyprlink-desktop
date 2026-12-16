"""Per-device server-side session & Vault session state with instant individual revocation.

Tokens are opaque high-entropy random strings (`hl_dev_...` and `hl_vlt_...`) whose SHA-256
hashes are persisted in `sessions.json` (mode 0600). Revoking one device immediately invalidates
every regular session and every Vault session belonging to that device without touching other
paired devices or rotating a global secret.
"""

from __future__ import annotations

import hashlib
import secrets
import threading
import time
from pathlib import Path

from . import common as qc
from . import config

SESSION_TTL = 7 * 86400
_LOCK = threading.Lock()
_TOUCH_INTERVAL = 30.0


def _sessions_path() -> Path:
    return config.data_dir() / "sessions.json"


def _devices_path() -> Path:
    return config.data_dir() / "paired-devices.json"


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _load_devices() -> dict[str, dict]:
    data = qc.read_json(_devices_path(), {})
    return data if isinstance(data, dict) else {}


def _load_store() -> dict[str, dict]:
    raw = qc.read_json(_sessions_path(), {})
    if not isinstance(raw, dict):
        raw = {}
    dev = raw.get("device_sessions")
    vlt = raw.get("vault_sessions")
    return {
        "device_sessions": dev if isinstance(dev, dict) else {},
        "vault_sessions": vlt if isinstance(vlt, dict) else {},
    }


def _save_store(store: dict[str, dict]) -> None:
    qc.private_dir(config.data_dir())
    qc.write_json(_sessions_path(), store, indent=2)


def _prune(store: dict[str, dict], now: float, valid_devices: set[str]) -> bool:
    changed = False
    for h in list(store["device_sessions"].keys()):
        rec = store["device_sessions"][h]
        if not isinstance(rec, dict) or rec.get("expires", 0) <= now or rec.get("device_id") not in valid_devices:
            store["device_sessions"].pop(h, None)
            changed = True
    for h in list(store["vault_sessions"].keys()):
        rec = store["vault_sessions"][h]
        if (
            not isinstance(rec, dict)
            or rec.get("expires", 0) <= now
            or (now - rec.get("last_activity", 0)) > rec.get("idle_timeout", config.DEFAULT_VAULT_IDLE_TIMEOUT)
            or rec.get("device_id") not in valid_devices
        ):
            store["vault_sessions"].pop(h, None)
            changed = True
    return changed


def create_device_session(device_id: str, ttl: int = SESSION_TTL) -> tuple[str, dict]:
    """Creates a per-device regular session token; returns (plaintext_token, record)."""
    now = time.time()
    clamped_ttl = max(300, min(int(ttl), SESSION_TTL))
    token = "hl_dev_" + secrets.token_urlsafe(32)
    h = _token_hash(token)
    rec = {
        "session_id": secrets.token_hex(8),
        "device_id": device_id,
        "created": now,
        "expires": now + clamped_ttl,
        "last_seen": now,
    }
    with _LOCK, qc.file_lock(_sessions_path()):
        devices = set(_load_devices().keys())
        if device_id not in devices:
            raise ValueError("Cannot create session for unknown device")
        store = _load_store()
        _prune(store, now, devices)
        # Cap concurrent regular sessions per device to 4 (oldest evicted)
        mine = sorted(
            [(k, v) for k, v in store["device_sessions"].items() if v.get("device_id") == device_id],
            key=lambda kv: kv[1].get("created", 0),
        )
        for old_hash, _ in mine[:-3]:
            store["device_sessions"].pop(old_hash, None)
        store["device_sessions"][h] = rec
        _save_store(store)
    return token, dict(rec)


def verify_device_session(token: str) -> dict | None:
    """Validates an opaque device session token against active, non-revoked devices."""
    if not token or not token.startswith("hl_dev_"):
        return None
    h = _token_hash(token)
    now = time.time()
    with _LOCK, qc.file_lock(_sessions_path()):
        devices = set(_load_devices().keys())
        store = _load_store()
        rec = store["device_sessions"].get(h)
        if not isinstance(rec, dict):
            return None
        if rec.get("expires", 0) <= now or rec.get("device_id") not in devices:
            store["device_sessions"].pop(h, None)
            _save_store(store)
            return None
        if now - rec.get("last_seen", 0) >= _TOUCH_INTERVAL:
            rec["last_seen"] = now
            _save_store(store)
        return dict(rec)


def revoke_device_session(token: str) -> bool:
    """Logs out only the specific calling session token."""
    if not token or not token.startswith("hl_dev_"):
        return False
    h = _token_hash(token)
    with _LOCK, qc.file_lock(_sessions_path()):
        store = _load_store()
        removed = store["device_sessions"].pop(h, None) is not None
        if removed:
            _save_store(store)
        return removed


def create_vault_session(device_id: str) -> tuple[str, dict]:
    """Creates a time-limited, idle-monitored, policy-epoch-bound Vault session for one device."""
    now = time.time()
    ttl = config.vault_session_ttl()
    idle = config.vault_idle_timeout()
    epoch = config.policy_epoch()
    token = "hl_vlt_" + secrets.token_urlsafe(32)
    h = _token_hash(token)
    rec = {
        "vault_id": secrets.token_hex(8),
        "device_id": device_id,
        "created": now,
        "expires": now + ttl,
        "idle_timeout": idle,
        "last_activity": now,
        "policy_epoch": epoch,
    }
    with _LOCK, qc.file_lock(_sessions_path()):
        devices = set(_load_devices().keys())
        if device_id not in devices:
            raise ValueError("Cannot create Vault session for unknown device")
        store = _load_store()
        _prune(store, now, devices)
        # Replace any older Vault sessions for this same device cleanly
        for old_h in [k for k, v in store["vault_sessions"].items() if v.get("device_id") == device_id]:
            store["vault_sessions"].pop(old_h, None)
        store["vault_sessions"][h] = rec
        _save_store(store)
    return token, dict(rec)


def verify_vault_session(token: str, *, device_id: str | None = None, touch: bool = True) -> dict | None:
    """Validates a per-device Vault session, checking expiry, inactivity timeout, device binding, and policy epoch."""
    if not token or not token.startswith("hl_vlt_"):
        return None
    h = _token_hash(token)
    now = time.time()
    cur_epoch = config.policy_epoch()
    with _LOCK, qc.file_lock(_sessions_path()):
        devices = set(_load_devices().keys())
        store = _load_store()
        rec = store["vault_sessions"].get(h)
        if not isinstance(rec, dict):
            return None
        rec_dev = rec.get("device_id")
        if device_id and rec_dev != device_id:
            return None
        expired = rec.get("expires", 0) <= now
        idle_limit = min(int(rec.get("idle_timeout", config.DEFAULT_VAULT_IDLE_TIMEOUT)), config.vault_idle_timeout())
        idle_expired = (now - rec.get("last_activity", 0)) > idle_limit
        epoch_stale = int(rec.get("policy_epoch", 0)) < cur_epoch
        if expired or idle_expired or epoch_stale or rec_dev not in devices:
            store["vault_sessions"].pop(h, None)
            _save_store(store)
            return None
        if touch and (now - rec.get("last_activity", 0)) >= 5.0:
            rec["last_activity"] = now
            _save_store(store)
        return dict(rec)


def lock_vault(*, device_id: str | None = None, token: str = "") -> int:
    """Locks one Vault token, one device's Vault sessions, or all Vault sessions (when both omitted)."""
    with _LOCK, qc.file_lock(_sessions_path()):
        store = _load_store()
        before = len(store["vault_sessions"])
        if token and token.startswith("hl_vlt_"):
            store["vault_sessions"].pop(_token_hash(token), None)
        elif device_id:
            store["vault_sessions"] = {
                k: v for k, v in store["vault_sessions"].items() if v.get("device_id") != device_id
            }
        else:
            store["vault_sessions"] = {}
        removed = before - len(store["vault_sessions"])
        if removed:
            _save_store(store)
        return removed


def purge_device(device_id: str = "") -> int:
    """Immediately purges all regular sessions AND Vault sessions for one device (or all if empty)."""
    with _LOCK, qc.file_lock(_sessions_path()):
        store = _load_store()
        before = len(store["device_sessions"]) + len(store["vault_sessions"])
        if device_id:
            store["device_sessions"] = {
                k: v for k, v in store["device_sessions"].items() if v.get("device_id") != device_id
            }
            store["vault_sessions"] = {
                k: v for k, v in store["vault_sessions"].items() if v.get("device_id") != device_id
            }
        else:
            store["device_sessions"] = {}
            store["vault_sessions"] = {}
        removed = before - (len(store["device_sessions"]) + len(store["vault_sessions"]))
        if removed:
            _save_store(store)
        return removed


def active_counts_by_device() -> dict[str, dict[str, int | bool]]:
    """Returns per-device active session counts & Vault unlock state for desktop UI visibility."""
    now = time.time()
    cur_epoch = config.policy_epoch()
    with _LOCK, qc.file_lock(_sessions_path()):
        devices = set(_load_devices().keys())
        store = _load_store()
        if _prune(store, now, devices):
            _save_store(store)
        out: dict[str, dict[str, int | bool]] = {}
        for dev_id in devices:
            sess_count = sum(1 for v in store["device_sessions"].values() if v.get("device_id") == dev_id)
            vlt_open = any(
                v.get("device_id") == dev_id and int(v.get("policy_epoch", 0)) >= cur_epoch
                for v in store["vault_sessions"].values()
            )
            out[dev_id] = {"sessions": sess_count, "vault_unlocked": vlt_open}
        return out
