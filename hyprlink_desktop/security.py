"""Authentication (Linux PAM), HMAC session tokens, EC P-256 vault pairing, and self-signed TLS."""

from __future__ import annotations

import base64
import ctypes
import getpass
import hashlib
import hmac
import os
import secrets
import shutil
import socket
import ssl
import subprocess
import threading
import time
from ctypes import POINTER, Structure, c_char_p, c_int, c_void_p, cast, sizeof
from pathlib import Path

from . import common as qc
from . import config

CURRENT_USER = getpass.getuser()

SESSION_TTL = 30 * 86400
SHELL_TOKEN_TTL = 3600
DEFAULT_PORT = 8765
PAIR_TTL = 180
CHALLENGE_TTL = 60
PAIR_REQUESTS_NAME = "pair-requests.json"

_CONFIG_LOCK = threading.Lock()
_PAM_LOCK = threading.Lock()
_PAM_CACHE: dict[str, float] = {}
_PAIR_LOCK = threading.Lock()
_CHALLENGES: dict[str, dict] = {}


def _config_path() -> Path:
    return config.data_dir() / "mobile-config.json"


def _devices_path() -> Path:
    return config.data_dir() / "paired-devices.json"


def _tls_dir() -> Path:
    return config.data_dir() / "tls"


# ---------------------------------------------------------------------------
# Bridge configuration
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
            "hmac_secret": "",
            "vault_secret": "",
            "default_kde_device": "",
        }
        for key, value in defaults.items():
            if key not in cfg:
                cfg[key] = value
                changed = True
        if not cfg["hmac_secret"]:
            cfg["hmac_secret"] = secrets.token_hex(32)
            changed = True
        if not cfg["vault_secret"]:
            cfg["vault_secret"] = secrets.token_hex(32)
            changed = True
        for dead in ("api_token", "pin", "auth_mode", "username"):
            if cfg.pop(dead, None) is not None:
                changed = True
        # Allow ~/.config/hyprlink/config.json to override host/port if explicitly set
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


def rotate_secret() -> None:
    """Invalidates every session and shell token at once."""
    cfg = load_config()
    cfg["hmac_secret"] = secrets.token_hex(32)
    cfg["vault_secret"] = secrets.token_hex(32)
    save_config(cfg)
    _PAM_CACHE.clear()


def rotate_vault_secret() -> None:
    """Invalidates every issued 2FA vault (shell) token immediately without signing out sessions."""
    cfg = load_config()
    cfg["vault_secret"] = secrets.token_hex(32)
    save_config(cfg)


# ---------------------------------------------------------------------------
# Linux PAM (libpam via ctypes, unix_chkpwd fallback)
# ---------------------------------------------------------------------------
class _PamMessage(Structure):
    _fields_ = [("msg_style", c_int), ("msg", c_char_p)]


class _PamResponse(Structure):
    _fields_ = [("resp", c_void_p), ("resp_retcode", c_int)]


_CONV_FUNC = ctypes.CFUNCTYPE(c_int, c_int, POINTER(POINTER(_PamMessage)), POINTER(POINTER(_PamResponse)), c_void_p)


class _PamConv(Structure):
    _fields_ = [("conv", _CONV_FUNC), ("appdata_ptr", c_void_p)]


def _pam_authenticate(username: str, password: str) -> bool | None:
    try:
        libpam = ctypes.CDLL("libpam.so.0")
        libc = ctypes.CDLL("libc.so.6")
    except OSError:
        return None
    libc.calloc.restype = c_void_p
    libc.calloc.argtypes = [ctypes.c_size_t, ctypes.c_size_t]
    libc.strdup.restype = c_void_p
    libc.strdup.argtypes = [c_char_p]
    libpam.pam_start.argtypes = [c_char_p, c_char_p, POINTER(_PamConv), POINTER(c_void_p)]
    libpam.pam_authenticate.argtypes = [c_void_p, c_int]
    libpam.pam_end.argtypes = [c_void_p, c_int]
    pw_bytes = password.encode("utf-8")

    @_CONV_FUNC
    def conv(n_messages, messages, p_response, _data):
        arr = libc.calloc(n_messages, sizeof(_PamResponse))
        p_response[0] = cast(arr, POINTER(_PamResponse))
        for i in range(n_messages):
            if messages[i].contents.msg_style in (1, 2):  # PAM_PROMPT_ECHO_OFF / _ON
                p_response[0][i].resp = libc.strdup(pw_bytes)
        return 0

    handle = c_void_p()
    if libpam.pam_start(b"login", username.encode("utf-8"), ctypes.byref(_PamConv(conv, None)), ctypes.byref(handle)) != 0:
        return None
    rc = libpam.pam_authenticate(handle, 0)
    libpam.pam_end(handle, rc)
    return rc == 0


def _unix_chkpwd(username: str, password: str) -> bool:
    helper = shutil.which("unix_chkpwd") or "/usr/bin/unix_chkpwd"
    if not Path(helper).exists():
        return False
    try:
        proc = subprocess.run([helper, username, "nullok"], input=password.encode() + b"\0", capture_output=True, timeout=4)
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def verify_password(username: str, password: str, cfg: dict) -> bool:
    if (username or "").strip() != CURRENT_USER or not password:
        return False
    key = hmac.new(cfg["hmac_secret"].encode(), f"{username}:{password}".encode(), hashlib.sha256).hexdigest()
    if _PAM_CACHE.get(key, 0) > time.time():
        return True
    with _PAM_LOCK:
        ok = _pam_authenticate(username, password)
        if ok is None:
            ok = _unix_chkpwd(username, password)
    if ok:
        _PAM_CACHE[key] = time.time() + 600
    return bool(ok)


# ---------------------------------------------------------------------------
# Brute-force protection
# ---------------------------------------------------------------------------
class RateLimiter:
    """Blocks an IP after `limit` failures within `window` seconds (plus a global cap)."""

    def __init__(self, limit: int = 6, window: float = 600, global_limit: int = 40):
        self.limit, self.window, self.global_limit = limit, window, global_limit
        self._fails: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, ip: str, now: float) -> list[float]:
        return [t for t in self._fails.get(ip, []) if now - t < self.window]

    def blocked(self, ip: str) -> bool:
        now = time.time()
        with self._lock:
            mine = self._recent(ip, now)
            self._fails[ip] = mine
            total = sum(len(self._recent(k, now)) for k in self._fails)
            return len(mine) >= self.limit or total >= self.global_limit

    def fail(self, ip: str) -> None:
        with self._lock:
            self._fails.setdefault(ip, []).append(time.time())
            if len(self._fails) > 256:
                oldest = sorted(self._fails, key=lambda k: max(self._fails[k] or [0]))[:128]
                for k in oldest:
                    self._fails.pop(k, None)


# ---------------------------------------------------------------------------
# Signed tokens (session + shell vault)
# ---------------------------------------------------------------------------
def _sign(cfg: dict, payload: str, secret_key: str = "hmac_secret") -> str:
    secret = cfg.get(secret_key) or cfg["hmac_secret"]
    return hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()


def _make_token(prefix: str, cfg: dict, kind: str, ttl: int, secret_key: str = "hmac_secret") -> str:
    payload = f"{kind}:{CURRENT_USER}:{int(time.time()) + ttl}"
    raw = f"{payload}:{_sign(cfg, payload, secret_key)}".encode()
    return prefix + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _check_token(token: str, prefix: str, cfg: dict, kind: str, secret_key: str = "hmac_secret") -> bool:
    if not token or not token.startswith(prefix):
        return False
    try:
        b64 = token[len(prefix):]
        decoded = base64.urlsafe_b64decode(b64 + "=" * (-len(b64) % 4)).decode()
        tkind, user, exp, sig = decoded.split(":", 3)
        if tkind != kind or user != CURRENT_USER or int(exp) < time.time():
            return False
        return hmac.compare_digest(sig, _sign(cfg, f"{tkind}:{user}:{exp}", secret_key))
    except (ValueError, UnicodeDecodeError):
        return False


def create_session_token(cfg: dict, ttl: int = SESSION_TTL) -> str:
    return _make_token("qs_sess_", cfg, "session", max(300, min(int(ttl), SESSION_TTL)), "hmac_secret")


def verify_session_token(token: str, cfg: dict) -> bool:
    return _check_token(token, "qs_sess_", cfg, "session", "hmac_secret")


def create_shell_token(cfg: dict) -> str:
    return _make_token("qs_shell_", cfg, "shell", SHELL_TOKEN_TTL, "vault_secret")


def verify_shell_token(token: str, cfg: dict) -> bool:
    return _check_token(token, "qs_shell_", cfg, "shell", "vault_secret")


# ---------------------------------------------------------------------------
# Vault factor 2: EC P-256 paired devices
# ---------------------------------------------------------------------------
def _load_public_key(public_key_b64: str):
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import load_der_public_key

    der = base64.b64decode(public_key_b64, validate=True)
    key = load_der_public_key(der)
    if not isinstance(key, ec.EllipticCurvePublicKey) or key.curve.name != "secp256r1":
        raise ValueError("Only EC P-256 public keys are supported.")
    return key


def _devices() -> dict:
    data = qc.read_json(_devices_path(), {})
    return data if isinstance(data, dict) else {}


def _pair_requests() -> dict:
    data = qc.read_json(qc.runtime_path(PAIR_REQUESTS_NAME), {})
    now = time.time()
    return {k: v for k, v in data.items() if isinstance(v, dict) and now - v.get("created", 0) < PAIR_TTL} if isinstance(data, dict) else {}


def create_pair_request(name: str, public_key_b64: str, ip: str) -> dict:
    _load_public_key(public_key_b64)
    request_id = secrets.token_urlsafe(12)
    digest = hashlib.sha256(base64.b64decode(public_key_b64) + request_id.encode()).digest()
    code = f"{int.from_bytes(digest[:4], 'big') % 1_000_000:06d}"
    with _PAIR_LOCK:
        requests = _pair_requests()
        requests = {k: v for k, v in requests.items() if v.get("public_key") != public_key_b64 and v.get("ip") != ip}
        requests[request_id] = {
            "name": (name or "Smartphone").strip()[:60],
            "public_key": public_key_b64,
            "code": code,
            "ip": ip,
            "created": time.time(),
            "status": "pending",
        }
        qc.write_json(qc.runtime_path(PAIR_REQUESTS_NAME), requests)
    return {"request_id": request_id, "code": f"{code[:3]} {code[3:]}", "expires_in": PAIR_TTL}


def pending_pair_requests() -> list[dict]:
    return [
        {
            "id": k,
            "name": v["name"],
            "code": f"{v['code'][:3]} {v['code'][3:]}",
            "ip": v.get("ip", ""),
            "expires_in": int(PAIR_TTL - (time.time() - v["created"])),
        }
        for k, v in _pair_requests().items()
        if v.get("status") == "pending"
    ]


def pair_status(request_id: str) -> dict:
    req = _pair_requests().get(request_id or "")
    if not req:
        return {"status": "expired"}
    return {"status": req.get("status", "pending"), **({"device_id": req["device_id"]} if req.get("device_id") else {})}


def decide_pair_request(request_id: str, approve: bool) -> dict:
    with _PAIR_LOCK:
        requests = _pair_requests()
        req = requests.get(request_id or "")
        if not req or req.get("status") != "pending":
            return {"ok": False, "error": "Pairing request expired or unknown."}
        if approve:
            device_id = secrets.token_hex(8)
            devices = _devices()
            devices[device_id] = {
                "name": req["name"],
                "public_key": req["public_key"],
                "created": int(time.time()),
                "last_used": 0,
            }
            qc.private_dir(config.data_dir())
            qc.write_json(_devices_path(), devices, indent=2)
            req.update(status="approved", device_id=device_id)
        else:
            req["status"] = "denied"
        qc.write_json(qc.runtime_path(PAIR_REQUESTS_NAME), requests)
    return {"ok": True, "status": req["status"]}


def new_challenge(device_id: str) -> dict | None:
    if (device_id or "") not in _devices():
        return None
    now = time.time()
    for cid in [k for k, v in _CHALLENGES.items() if now - v["created"] > CHALLENGE_TTL]:
        _CHALLENGES.pop(cid, None)
    challenge_id, nonce = secrets.token_urlsafe(12), secrets.token_bytes(32)
    _CHALLENGES[challenge_id] = {"device_id": device_id, "nonce": nonce, "created": now}
    return {"challenge_id": challenge_id, "nonce": base64.b64encode(nonce).decode(), "expires_in": CHALLENGE_TTL}


def verify_challenge(device_id: str, challenge_id: str, signature_b64: str) -> bool | None:
    """True = valid signature, False = invalid/expired, None = unknown (revoked) device."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec

    challenge = _CHALLENGES.pop(challenge_id or "", None)
    with _PAIR_LOCK:
        devices = _devices()
        dev = devices.get(device_id or "")
        if not dev:
            return None
        if not challenge or challenge["device_id"] != device_id or time.time() - challenge["created"] > CHALLENGE_TTL:
            return False
        try:
            _load_public_key(dev["public_key"]).verify(base64.b64decode(signature_b64), challenge["nonce"], ec.ECDSA(hashes.SHA256()))
        except (InvalidSignature, ValueError, TypeError):
            return False
        dev["last_used"] = int(time.time())
        qc.write_json(_devices_path(), devices, indent=2)
        return True


def list_devices() -> list[dict]:
    return [{"device_id": k, **{f: v.get(f) for f in ("name", "created", "last_used")}} for k, v in _devices().items()]


def revoke_devices(device_id: str = "") -> int:
    with _PAIR_LOCK:
        devices = _devices()
        before = len(devices)
        devices = {k: v for k, v in devices.items() if device_id and k != device_id}
        qc.private_dir(config.data_dir())
        qc.write_json(_devices_path(), devices, indent=2)
        return before - len(devices)


def audit(ip: str, event: str, detail: str = "", exit_code: int = 0) -> None:
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] ip={ip} exit={exit_code} {event} {detail!r}\n"
    fd = os.open(qc.data_path("shell-audit.log"), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as fh:
        fh.write(line)


# ---------------------------------------------------------------------------
# TLS (self-signed EC P-256, pinned by the app on first use)
# ---------------------------------------------------------------------------
def ensure_tls() -> tuple[Path, Path, str]:
    """Returns (cert, key, SHA-256 fingerprint of the DER certificate)."""
    tls_dir = _tls_dir()
    cert, key = tls_dir / "cert.pem", tls_dir / "key.pem"
    if not cert.exists() or not key.exists():
        qc.private_dir(tls_dir)
        subprocess.run(
            [
                "openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                "-nodes", "-days", "3650", "-subj", f"/CN=hyprlink-{socket.gethostname()}",
                "-keyout", str(key), "-out", str(cert),
            ],
            check=True,
            capture_output=True,
            timeout=20,
        )
        os.chmod(key, 0o600)
    der = ssl.PEM_cert_to_DER_cert(cert.read_text())
    digest = hashlib.sha256(der).hexdigest().upper()
    return cert, key, ":".join(digest[i:i + 2] for i in range(0, len(digest), 2))


def tls_context() -> ssl.SSLContext:
    cert, key, _ = ensure_tls()
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(str(cert), str(key))
    return ctx
