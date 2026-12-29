"""Cryptographic QR device pairing, two-key EC P-256 authentication, scoped rate limiting, and TLS."""

from __future__ import annotations

import base64
import getpass
import hashlib
import hmac
import os
import secrets
import socket
import ssl
import threading
import time
import urllib.parse
from pathlib import Path

from . import common as qc
from . import config
from . import qr
from . import sessions
from .i18n import tr

CURRENT_USER = getpass.getuser()

SESSION_TTL = sessions.SESSION_TTL
DEFAULT_PORT = 8765
PAIR_TTL = 180
CHALLENGE_TTL = 60
PAIR_SESSIONS_NAME = "pair-sessions.json"
PAIR_REQUESTS_NAME = "pair-requests.json"
LOCAL_KEY_NAME = "local-ipc.key"

_CONFIG_LOCK = threading.Lock()
_PAIR_LOCK = threading.Lock()
_CHALLENGE_LOCK = threading.Lock()
_TLS_LOCK = threading.Lock()
_CHALLENGES: dict[str, dict] = {}


def _config_path() -> Path:
    return config.data_dir() / "mobile-config.json"


def _devices_path() -> Path:
    return config.data_dir() / "paired-devices.json"


def _tls_dir() -> Path:
    return config.data_dir() / "tls"


# ---------------------------------------------------------------------------
# Bridge configuration (network/port only; session state lives in sessions.py)
# ---------------------------------------------------------------------------
def load_config() -> dict:
    with _CONFIG_LOCK:
        path = _config_path()
        cfg = qc.read_json(path, {})
        if not isinstance(cfg, dict):
            cfg = {}
        changed = False
        defaults = {
            "enabled": True,
            "host": "0.0.0.0",
            "port": DEFAULT_PORT,
        }
        for key, value in defaults.items():
            if key not in cfg:
                cfg[key] = value
                changed = True
        for dead in ("api_token", "pin", "auth_mode", "username", "hmac_secret", "vault_secret", "default_kde_device"):
            if cfg.pop(dead, None) is not None:
                changed = True
        ucfg = config.load_user_config()
        if "port" in ucfg:
            try:
                cfg["port"] = int(ucfg["port"])
            except (TypeError, ValueError):
                pass
        if "host" in ucfg and isinstance(ucfg["host"], str) and ucfg["host"].strip():
            cfg["host"] = ucfg["host"].strip()
        cfg["username"] = CURRENT_USER
        if changed:
            qc.private_dir(config.data_dir())
            qc.write_json(path, {k: v for k, v in cfg.items() if k != "username"}, indent=2)
        return cfg


def save_config(cfg: dict) -> None:
    with _CONFIG_LOCK:
        qc.private_dir(config.data_dir())
        qc.write_json(_config_path(), {k: v for k, v in cfg.items() if k != "username"}, indent=2)


def logout_all_sessions() -> int:
    """Invalidates every regular and Vault session across all devices and closes active terminals."""
    from . import terminal as term

    term.close_all()
    return sessions.purge_device("")


def lock_all_vaults() -> int:
    """Locks every active Vault session immediately and closes active terminals."""
    from . import terminal as term

    term.close_all()
    return sessions.lock_vault()


# ---------------------------------------------------------------------------
# Loopback-only internal IPC token (for local CLI -> running daemon calls)
# ---------------------------------------------------------------------------
def _local_secret() -> str:
    path = qc.runtime_path(LOCAL_KEY_NAME)
    try:
        val = path.read_text(encoding="utf-8").strip()
        if len(val) >= 32:
            return val
    except OSError:
        pass
    val = secrets.token_hex(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(val)
    return val


def create_local_token(ttl: int = 120) -> str:
    exp = int(time.time()) + max(10, min(int(ttl), 300))
    payload = f"local:{os.getuid()}:{exp}"
    sig = hmac.new(_local_secret().encode(), payload.encode(), hashlib.sha256).hexdigest()
    raw = f"{payload}:{sig}".encode()
    return "hl_loc_" + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def verify_local_token(token: str) -> bool:
    if not token or not token.startswith("hl_loc_"):
        return False
    try:
        b64 = token[len("hl_loc_") :]
        decoded = base64.urlsafe_b64decode(b64 + "=" * (-len(b64) % 4)).decode()
        kind, uid_s, exp_s, sig = decoded.split(":", 3)
        if kind != "local" or int(uid_s) != os.getuid() or int(exp_s) < time.time():
            return False
        expected = hmac.new(_local_secret().encode(), f"{kind}:{uid_s}:{exp_s}".encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig, expected)
    except (ValueError, UnicodeDecodeError):
        return False


# ---------------------------------------------------------------------------
# Scoped Rate Limiter (per-operation, per-IP, per-device — ZERO global lockout)
# ---------------------------------------------------------------------------
MAX_ID = 80  # "address:device", which anybody can send


class RateLimiter:
    """Sliding-window rate limiter isolated by (operation, ip) and (operation, device_id).

    Intentionally avoids any global failure counter so attackers cannot DoS legitimate users.
    """

    DEFAULT_LIMITS: dict[str, tuple[int, float]] = {
        "pair_complete": (5, 600.0),
        "device_auth": (6, 600.0),
        "vault_unlock": (6, 600.0),
        "challenge": (24, 60.0),
        # Public, unauthenticated pairing poll (each request reads pair-requests.json): the app
        # polls every 1.4 s (~43/min), so 90/min per IP leaves headroom without unbounded disk I/O.
        "pair_status": (90, 60.0),
        "invalid_token": (30, 60.0),
    }

    def __init__(self, limits: dict[str, tuple[int, float]] | None = None, max_buckets: int = 1024):
        self.limits = dict(self.DEFAULT_LIMITS)
        if limits:
            self.limits.update(limits)
        self.max_buckets = max(64, int(max_buckets))
        self._buckets: dict[tuple[str, str], list[float]] = {}
        self._lock = threading.Lock()

    def _rule(self, op: str) -> tuple[int, float]:
        return self.limits.get(op, (10, 600.0))

    def _recent(self, key: tuple[str, str], window: float, now: float) -> list[float]:
        return [t for t in self._buckets.get(key, []) if now - t < window]

    def _evict_if_needed(self) -> None:
        if len(self._buckets) <= self.max_buckets:
            return
        oldest = sorted(self._buckets, key=lambda k: max(self._buckets[k] or [0.0]))[: len(self._buckets) // 2]
        for k in oldest:
            self._buckets.pop(k, None)

    def blocked(self, op: str, *, ip: str = "", device_id: str = "") -> bool:
        limit, window = self._rule(op)
        now = time.monotonic()  # setting the clock must not give new attempts
        device_id = device_id[:MAX_ID]
        with self._lock:
            if ip:
                ip_key = (f"{op}:ip", ip)
                recent_ip = self._recent(ip_key, window, now)
                if recent_ip:
                    self._buckets[ip_key] = recent_ip
                else:
                    self._buckets.pop(ip_key, None)
                if len(recent_ip) >= limit:
                    return True
            if device_id:
                dev_key = (f"{op}:dev", device_id)
                recent_dev = self._recent(dev_key, window, now)
                if recent_dev:
                    self._buckets[dev_key] = recent_dev
                else:
                    self._buckets.pop(dev_key, None)
                if len(recent_dev) >= limit:
                    return True
            return False

    def fail(self, op: str, *, ip: str = "", device_id: str = "") -> None:
        now = time.monotonic()
        device_id = device_id[:MAX_ID]
        with self._lock:
            if ip:
                self._buckets.setdefault((f"{op}:ip", ip), []).append(now)
            if device_id:
                self._buckets.setdefault((f"{op}:dev", device_id), []).append(now)
            self._evict_if_needed()

    def reset(self, op: str, *, ip: str = "", device_id: str = "") -> None:
        device_id = device_id[:MAX_ID]
        with self._lock:
            if ip:
                self._buckets.pop((f"{op}:ip", ip), None)
            if device_id:
                self._buckets.pop((f"{op}:dev", device_id), None)


# ---------------------------------------------------------------------------
# EC P-256 public key helpers & device store
# ---------------------------------------------------------------------------
def _load_public_key(public_key_b64: str):
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import load_der_public_key

    der = base64.b64decode(public_key_b64, validate=True)
    key = load_der_public_key(der)
    if not isinstance(key, ec.EllipticCurvePublicKey) or key.curve.name != "secp256r1":
        raise ValueError("Only EC P-256 public keys are supported.")
    return key, der


def _devices() -> dict[str, dict]:
    data = qc.read_json(_devices_path(), {})
    return data if isinstance(data, dict) else {}


def device_name(device_id: str) -> str:
    """Display name the user gave a paired device ('' if unknown)."""
    dev = _devices().get(device_id or "")
    return str(dev.get("name") or "") if isinstance(dev, dict) else ""


def _clean_hw_level(raw: str) -> str:
    val = (raw or "").strip().lower()
    return val if val in ("strongbox", "trusted_environment", "tee", "software", "unknown") else "unknown"


# ---------------------------------------------------------------------------
# Cryptographic QR Pairing (Protocol v2 — single-use token + cert pin + SAS)
# ---------------------------------------------------------------------------
def _load_pair_sessions() -> dict[str, dict]:
    data = qc.read_json(qc.runtime_path(PAIR_SESSIONS_NAME), {})
    now = time.time()
    if not isinstance(data, dict):
        return {}
    return {
        k: v
        for k, v in data.items()
        if isinstance(v, dict) and v.get("expires", 0) > now
    }


def _save_pair_sessions(data: dict[str, dict]) -> None:
    qc.write_json(qc.runtime_path(PAIR_SESSIONS_NAME), data)


def _pair_requests_path() -> Path:
    return qc.runtime_path(PAIR_REQUESTS_NAME)


def _write_pair_requests(requests: dict[str, dict]) -> None:
    qc.write_json(_pair_requests_path(), requests)


def _pair_requests() -> dict[str, dict]:
    data = qc.read_json(_pair_requests_path(), {})
    now = time.time()
    return (
        {k: v for k, v in data.items() if isinstance(v, dict) and now - v.get("created", 0) < PAIR_TTL}
        if isinstance(data, dict)
        else {}
    )


def _lan_urls_for_qr() -> list[str]:
    cfg = load_config()
    port = int(cfg.get("port", DEFAULT_PORT))
    host = str(cfg.get("host") or "0.0.0.0").strip()
    if host not in ("", "0.0.0.0", "::", "*"):
        url_host = f"[{host}]" if ":" in host else host
        return [f"https://{url_host}:{port}"]
    res = qc.run(["ip", "-4", "-br", "addr"])
    ips = [
        a.split("/")[0]
        for line in (res.stdout.splitlines() if res else [])
        if not line.startswith("lo ")
        for a in line.split()[2:]
        if "/" in a
    ]
    if not ips:
        ips = ["127.0.0.1"]
    return [f"https://{ip}:{port}" for ip in ips[:3]]


def compute_pairing_sas(pair_token: str, device_der: bytes, vault_der: bytes, cert_der: bytes) -> str:
    """Deterministic 6-digit Short Authentication String computed independently on both devices."""
    digest = hashlib.sha256(
        b"hyprlink-pair-v2:" + pair_token.encode("utf-8") + device_der + vault_der + cert_der
    ).digest()
    num = int.from_bytes(digest[:4], "big") % 1_000_000
    raw = f"{num:06d}"
    return f"{raw[:3]} {raw[3:]}"


def compute_renewal_sas(salt: str, device_der: bytes, vault_der: bytes, cert_der: bytes) -> str:
    """Like compute_pairing_sas, for a phone that is already paired and brings a new Vault Key."""
    digest = hashlib.sha256(b"hyprlink-vault-key-v1:" + salt.encode() + device_der + vault_der + cert_der).digest()
    raw = f"{int.from_bytes(digest[:4], 'big') % 1_000_000:06d}"
    return f"{raw[:3]} {raw[3:]}"


def submit_vault_key(device_id: str, vault_public_key_b64: str, ip: str, *, vault_key_hw: str = "unknown") -> dict | None:
    """A paired phone asks to replace its Vault Key. None: this phone is not paired.

    Android deletes that key when the screen lock is removed. Someone at the PC has to allow the new
    one like a new phone: whoever holds an unlocked phone must not get into the Vault this way.
    """
    _, vault_der = _load_public_key(vault_public_key_b64)
    with _PAIR_LOCK, qc.file_lock(_devices_path()), qc.file_lock(_pair_requests_path()):
        device = _devices().get(device_id or "")
        if not device:
            return None
        _, device_der = _load_public_key(device["device_public_key"])
        if vault_der in (device_der, base64.b64decode(device.get("vault_public_key") or "")):
            raise ValueError("The Vault Key has to be a new one.")
        salt, request_id, poll_secret = secrets.token_urlsafe(16), secrets.token_urlsafe(12), secrets.token_urlsafe(24)
        code = compute_renewal_sas(salt, device_der, vault_der, tls_cert_der())
        requests = {k: v for k, v in _pair_requests().items() if v.get("renew_device_id") != device_id}
        requests[request_id] = {
            "name": device.get("name") or "Smartphone",
            "renew_device_id": device_id,
            "vault_public_key": vault_public_key_b64,
            "vault_key_hw": _clean_hw_level(vault_key_hw),
            "code": code,
            "ip": ip,
            "created": time.time(),
            "status": "pending",
            "poll_secret_hash": hashlib.sha256(poll_secret.encode("utf-8")).hexdigest(),
        }
        _write_pair_requests(requests)
    return {"request_id": request_id, "poll_secret": poll_secret, "salt": salt, "code": code, "name": requests[request_id]["name"], "expires_in": PAIR_TTL}


def create_pairing_session(*, urls: list[str] | None = None) -> dict:
    """Creates a fresh short-lived, single-use QR pairing session on the desktop."""
    _, _, fp = ensure_tls()
    fp_compact = fp.replace(":", "").lower()
    pair_token = secrets.token_urlsafe(32)
    session_id = secrets.token_urlsafe(12)
    now = time.time()
    expires = now + PAIR_TTL
    qr_urls = urls if urls else _lan_urls_for_qr()
    qs = urllib.parse.urlencode(
        {
            "v": "2",
            "t": pair_token,
            "fp": fp_compact,
            "h": socket.gethostname()[:40],
            "u": ",".join(qr_urls),
        }
    )
    uri = f"hyprlink://pair?{qs}"
    svg_uri = qr.to_data_uri(uri)
    rec = {
        "session_id": session_id,
        "token_hash": hashlib.sha256(pair_token.encode("utf-8")).hexdigest(),
        "created": now,
        "expires": expires,
        "used": False,
        "uri": uri,
        "fingerprint": fp,
        "urls": qr_urls,
    }
    with _PAIR_LOCK:
        # Only one active unused QR session at a time to reduce attack surface
        _save_pair_sessions({session_id: rec})
    return {
        "ok": True,
        "session_id": session_id,
        "pair_token": pair_token,
        "uri": uri,
        "qr_svg_data_uri": svg_uri,
        "fingerprint": fp,
        "urls": qr_urls,
        "expires_at": int(expires),
        "expires_in": PAIR_TTL,
    }


def active_pairing_session() -> dict | None:
    """Returns the currently active unused QR pairing session for local desktop QR display."""
    with _PAIR_LOCK:
        sess_map = _load_pair_sessions()
        for rec in sess_map.values():
            if not rec.get("used"):
                rem = int(max(0, rec["expires"] - time.time()))
                if rem > 0:
                    return {
                        "session_id": rec["session_id"],
                        "uri": rec["uri"],
                        "qr_svg_data_uri": qr.to_data_uri(rec["uri"]),
                        "fingerprint": rec["fingerprint"],
                        "urls": rec["urls"],
                        "expires_at": int(rec["expires"]),
                        "expires_in": rem,
                    }
    return None


def cancel_pairing_session() -> None:
    with _PAIR_LOCK:
        _save_pair_sessions({})


def submit_qr_pairing(
    pair_token: str,
    name: str,
    device_public_key_b64: str,
    vault_public_key_b64: str,
    ip: str,
    *,
    device_key_hw: str = "unknown",
    vault_key_hw: str = "unknown",
    signature_version: object = 1,
) -> dict:
    """Consumes a single-use QR pair_token and registers a pending desktop-approval request."""
    clean_tok = (pair_token or "").strip()
    if len(clean_tok) < 20:
        raise ValueError(tr("This QR code is not valid"))
    _, dev_der = _load_public_key(device_public_key_b64)
    _, vlt_der = _load_public_key(vault_public_key_b64)
    if dev_der == vlt_der:
        raise ValueError("Device Key and Vault Key must be distinct cryptographic keys.")

    tok_hash = hashlib.sha256(clean_tok.encode("utf-8")).hexdigest()
    now = time.time()
    with _PAIR_LOCK, qc.file_lock(_pair_requests_path()):
        sess_map = _load_pair_sessions()
        matched_sid = None
        for sid, rec in sess_map.items():
            if not rec.get("used") and hmac.compare_digest(str(rec.get("token_hash") or ""), tok_hash):
                matched_sid = sid
                break
        if matched_sid is None:
            raise PermissionError(tr("This QR code has expired or was already used. Create a new one on the PC."))

        # Immediately consume the single-use pairing token (prevents replay & races)
        sess_map[matched_sid]["used"] = True
        _save_pair_sessions(sess_map)

        cert_der = tls_cert_der()
        sas_code = compute_pairing_sas(clean_tok, dev_der, vlt_der, cert_der)
        request_id = secrets.token_urlsafe(12)
        poll_secret = secrets.token_urlsafe(24)

        requests = _pair_requests()
        requests = {k: v for k, v in requests.items() if v.get("device_public_key") != device_public_key_b64}
        requests[request_id] = {
            "name": (name or "Smartphone").strip()[:60],
            "device_public_key": device_public_key_b64,
            "vault_public_key": vault_public_key_b64,
            "device_key_hw": _clean_hw_level(device_key_hw),
            "vault_key_hw": _clean_hw_level(vault_key_hw),
            "signature_version": SIGNATURE_VERSION if signature_version == SIGNATURE_VERSION else 1,
            "code": sas_code,
            "ip": ip,
            "created": now,
            "status": "pending",
            "poll_secret_hash": hashlib.sha256(poll_secret.encode("utf-8")).hexdigest(),
        }
        _write_pair_requests(requests)

    return {
        "request_id": request_id,
        "poll_secret": poll_secret,
        "code": sas_code,
        "expires_in": PAIR_TTL,
    }


def pending_pair_requests() -> list[dict]:
    return [
        {
            "id": k,
            "request_id": k,
            "name": v["name"],
            "code": v["code"],
            "ip": v.get("ip", ""),
            "device_key_hw": v.get("device_key_hw", "unknown"),
            "vault_key_hw": v.get("vault_key_hw", "unknown"),
            "renews": bool(v.get("renew_device_id")),
            "expires_in": int(max(0, PAIR_TTL - (time.time() - v["created"]))),
        }
        for k, v in _pair_requests().items()
        if v.get("status") == "pending"
    ]


def decide_pair_request(request_id: str, approve: bool) -> dict:
    with _PAIR_LOCK, qc.file_lock(_devices_path()), qc.file_lock(_pair_requests_path()):
        requests = _pair_requests()
        req = requests.get(request_id or "")
        if not req or req.get("status") != "pending":
            return {"ok": False, "error": tr("The pairing request has expired")}
        if approve and req.get("renew_device_id"):
            device_id = req["renew_device_id"]
            devices = _devices()
            if device_id not in devices:  # removed in the meantime
                return {"ok": False, "error": tr("The pairing request has expired")}
            devices[device_id].update(vault_public_key=req["vault_public_key"], vault_key_hw=req.get("vault_key_hw", "unknown"))
            qc.write_json(_devices_path(), devices, indent=2)
            sessions.lock_vault(device_id=device_id)  # opened with the key that is gone
            req.update(status="approved", device_id=device_id, token_issued=True)  # it is signed in already
        elif approve:
            device_id = secrets.token_hex(8)
            devices = _devices()
            devices[device_id] = {
                "name": req["name"],
                "device_public_key": req["device_public_key"],
                "vault_public_key": req["vault_public_key"],
                "device_key_hw": req.get("device_key_hw", "unknown"),
                "vault_key_hw": req.get("vault_key_hw", "unknown"),
                "signature_version": req.get("signature_version", 1),
                "created": int(time.time()),
                "last_used": int(time.time()),
            }
            qc.private_dir(config.data_dir())
            qc.write_json(_devices_path(), devices, indent=2)
            # No session token is minted here: approval can happen in another process (CLI, GUI,
            # notification action), and a token written to pair-requests.json would sit there in
            # plaintext. The daemon mints it on the phone's first authorized poll instead.
            req.update(status="approved", device_id=device_id, token_issued=False)
        else:
            req["status"] = "denied"
        _write_pair_requests(requests)
    return {"ok": True, "status": req["status"], **({"device_id": req["device_id"]} if req.get("device_id") else {})}


def poll_pair_status(request_id: str, poll_secret: str) -> dict:
    """Returns pairing status; hands over the initial device session token ONCE to the rightful phone."""
    with _PAIR_LOCK, qc.file_lock(_pair_requests_path()):
        raw = qc.read_json(_pair_requests_path(), {})
        requests = _pair_requests()
        if isinstance(raw, dict) and len(raw) != len(requests):
            _write_pair_requests(requests)  # actively drop expired requests (and any legacy tokens)
        req = requests.get(request_id or "")
        if not req:
            return {"status": "expired"}
        expected_hash = str(req.get("poll_secret_hash") or "")
        got_hash = hashlib.sha256((poll_secret or "").encode("utf-8")).hexdigest()
        if not expected_hash or not hmac.compare_digest(expected_hash, got_hash):
            return {"status": "unauthorized"}
        status = req.get("status", "pending")
        out: dict = {"status": status}
        if status == "approved":
            device_id = str(req.get("device_id") or "")
            out["device_id"] = device_id
            legacy_token = req.pop("issued_token", "")  # written by <= 2.1.2 before an upgrade
            if device_id and (legacy_token or not req.get("token_issued", True)):
                req["token_issued"] = True
                _write_pair_requests(requests)  # mark first, so a crash can never hand out two tokens
                try:
                    tok = legacy_token or sessions.create_device_session(device_id)[0]
                except ValueError:  # device revoked between approval and first poll
                    return {"status": "denied"}
                out["token"] = tok
                out["token_type"] = "Bearer"
                out["expires_in"] = SESSION_TTL
                if not config.strict_vault_enabled():
                    out["username"] = CURRENT_USER
                    out["hostname"] = socket.gethostname()
        return out


# ---------------------------------------------------------------------------
# Separate Device Auth & Vault Auth Challenge-Response (purpose-bound!)
# ---------------------------------------------------------------------------
SIGNATURE_VERSION = 2


def signed_message(purpose: str, device_id: str, nonce: bytes, version: int = SIGNATURE_VERSION) -> bytes:
    """What the phone signs. Version 1 is the bare nonce, so the answer to one PC also fits another one
    that passed its nonce on. Version 2 says which PC (its certificate, as the phone sees it) and what for."""
    if version < 2:
        return nonce
    return b"\0".join([b"hyprlink-auth-v2", purpose.encode(), device_id.encode(), hashlib.sha256(tls_cert_der()).digest() + nonce])


def new_challenge(device_id: str, purpose: str = "vault") -> dict | None:
    if purpose not in ("device", "vault"):
        raise ValueError(f"Unsupported challenge purpose: {purpose!r}")
    devices = _devices()
    dev = devices.get(device_id or "")
    if not dev:
        return None
    key_field = "device_public_key" if purpose == "device" else "vault_public_key"
    if not dev.get(key_field):
        return None
    now = time.monotonic()
    with _CHALLENGE_LOCK:
        for cid in [k for k, v in _CHALLENGES.items() if now - v["created"] > CHALLENGE_TTL]:
            _CHALLENGES.pop(cid, None)
        # Bound active challenges per device (max 4) so one device cannot evict another device's challenges
        same_dev = sorted(
            [k for k, v in _CHALLENGES.items() if v.get("device_id") == device_id],
            key=lambda k: _CHALLENGES[k]["created"],
        )
        for cid in same_dev[:-3]:
            _CHALLENGES.pop(cid, None)
        if len(_CHALLENGES) >= 512:
            oldest = sorted(_CHALLENGES, key=lambda k: _CHALLENGES[k]["created"])[:128]
            for cid in oldest:
                _CHALLENGES.pop(cid, None)
        challenge_id = secrets.token_urlsafe(12)
        nonce = secrets.token_bytes(32)
        _CHALLENGES[challenge_id] = {
            "device_id": device_id,
            "purpose": purpose,
            "nonce": nonce,
            "created": now,
        }
    return {
        "challenge_id": challenge_id,
        "purpose": purpose,
        "nonce": base64.b64encode(nonce).decode(),
        "signature_version": SIGNATURE_VERSION,
        "expires_in": CHALLENGE_TTL,
    }


def verify_challenge(device_id: str, challenge_id: str, signature_b64: str, purpose: str = "vault", version: object = 1) -> bool | None:
    """Verifies a single-use EC P-256 signature strictly bound to (device_id, purpose).

    Released apps sign in `version` 1. A phone that has used 2 once can never go back.

    Returns:
      True  -> valid signature with the exact key for `purpose`
      False -> invalid/expired/wrong-purpose signature
      None  -> unknown or revoked device
    """
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec

    if purpose not in ("device", "vault"):
        return False
    with _CHALLENGE_LOCK:
        challenge = _CHALLENGES.pop(challenge_id or "", None)
    with _PAIR_LOCK, qc.file_lock(_devices_path()):
        devices = _devices()
        dev = devices.get(device_id or "")
        if not dev:
            return None
        if (
            not challenge
            or challenge["device_id"] != device_id
            or challenge["purpose"] != purpose
            or time.monotonic() - challenge["created"] > CHALLENGE_TTL
        ):
            return False
        version = SIGNATURE_VERSION if version == SIGNATURE_VERSION else 1
        if version < int(dev.get("signature_version") or 1):
            return False
        key_field = "device_public_key" if purpose == "device" else "vault_public_key"
        pub_b64 = dev.get(key_field) or ""
        if not pub_b64:
            return False
        try:
            pub_key, _ = _load_public_key(pub_b64)
            sig_bytes = base64.b64decode(signature_b64, validate=True)
            pub_key.verify(sig_bytes, signed_message(purpose, device_id, challenge["nonce"], version), ec.ECDSA(hashes.SHA256()))
        except (InvalidSignature, ValueError, TypeError):
            return False
        dev["last_used"] = int(time.time())
        dev["signature_version"] = version
        qc.write_json(_devices_path(), devices, indent=2)
        return True


def list_devices() -> list[dict]:
    counts = sessions.active_counts_by_device()
    out: list[dict] = []
    for k, v in _devices().items():
        if not isinstance(v, dict):
            continue
        meta = counts.get(k, {"sessions": 0, "vault_unlocked": False})
        out.append(
            {
                "device_id": k,
                "name": v.get("name", "Smartphone"),
                "created": v.get("created", 0),
                # A login is good for days, so its time alone says little.
                "last_used": max(int(v.get("last_used") or 0), int(meta.get("last_seen", 0))),
                "device_key_hw": v.get("device_key_hw", "unknown"),
                "vault_key_hw": v.get("vault_key_hw", "unknown"),
                "active_sessions": int(meta.get("sessions", 0)),
                "vault_unlocked": bool(meta.get("vault_unlocked", False)),
            }
        )
    return out


def revoke_devices(device_id: str = "") -> int:
    """Revokes one device (or all if empty) AND immediately invalidates all its sessions & Vault permissions."""
    with _PAIR_LOCK, qc.file_lock(_devices_path()):
        devices = _devices()
        before = len(devices)
        devices = {k: v for k, v in devices.items() if device_id and k != device_id}
        qc.private_dir(config.data_dir())
        qc.write_json(_devices_path(), devices, indent=2)
        removed = before - len(devices)
    with _CHALLENGE_LOCK:
        for cid in [k for k, v in _CHALLENGES.items() if not device_id or v.get("device_id") == device_id]:
            _CHALLENGES.pop(cid, None)
    sessions.purge_device(device_id)
    from . import terminal as term

    if device_id:
        term.close_device(device_id)
    else:
        term.close_all()
    return removed


AUDIT_MAX_BYTES = 4 * 1024 * 1024


def _rotate_audit_log(path: Path) -> None:
    """Keeps one previous file, so the log never takes more than about twice AUDIT_MAX_BYTES."""

    def full() -> bool:
        try:
            return path.stat().st_size >= AUDIT_MAX_BYTES
        except OSError:
            return False

    if full():
        # Daemon, GUI and CLI all write here: only the first one to get the lock may rotate.
        with qc.file_lock(path):
            if full():
                os.replace(path, path.with_name(f"{path.name}.1"))


def audit(ip: str, event: str, detail: str = "", exit_code: int = 0) -> None:
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] ip={ip} exit={exit_code} {event} {detail[:500]!r}\n"
    path = qc.data_path("shell-audit.log")
    _rotate_audit_log(path)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as fh:
        fh.write(line)


# ---------------------------------------------------------------------------
# TLS (self-signed EC P-256, authenticated out-of-band via QR fingerprint)
# ---------------------------------------------------------------------------
def _write_private_bytes(path: Path, data: bytes, mode: int) -> None:
    """Writes `data` atomically; the file is created with `mode` from the start (no umask window)."""
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), mode)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as fh:
            fd = -1
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        if fd >= 0:
            os.close(fd)
        tmp.unlink(missing_ok=True)
        raise


def _generate_tls_pair(cert: Path, key: Path) -> None:
    import datetime as dt

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    safe_host = "".join(c for c in socket.gethostname() if c.isalnum() or c in "-._")[:48] or "desktop"
    private_key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"hyprlink-{safe_host}")])
    now = dt.datetime.now(dt.timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=3650))
        # A plain server certificate: even if someone adds it to a trust store, its key must
        # not be able to issue certificates for other hosts.
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(private_key.public_key()), critical=False)
        .sign(private_key, hashes.SHA256())
    )
    key_pem = private_key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    # Key first: a cert without its key is regenerated on the next start, never served.
    _write_private_bytes(key, key_pem, 0o600)
    _write_private_bytes(cert, certificate.public_bytes(serialization.Encoding.PEM), 0o644)


def ensure_tls() -> tuple[Path, Path, str]:
    """Returns (cert, key, SHA-256 fingerprint of the DER certificate)."""
    tls_dir = _tls_dir()
    cert, key = tls_dir / "cert.pem", tls_dir / "key.pem"
    with _TLS_LOCK:
        if not cert.exists() or not key.exists():
            qc.private_dir(tls_dir)
            # Cross-process lock: GUI, CLI and daemon must never generate two different pairs.
            with qc.file_lock(tls_dir / "key.pem"):
                if not cert.exists() or not key.exists():
                    _generate_tls_pair(cert, key)
        der = ssl.PEM_cert_to_DER_cert(cert.read_text())
    digest = hashlib.sha256(der).hexdigest().upper()
    return cert, key, ":".join(digest[i : i + 2] for i in range(0, len(digest), 2))


def tls_cert_der() -> bytes:
    cert, _, _ = ensure_tls()
    return ssl.PEM_cert_to_DER_cert(cert.read_text())


def tls_context() -> ssl.SSLContext:
    cert, key, _ = ensure_tls()
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(str(cert), str(key))
    return ctx
