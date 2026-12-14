"""Centralized, policy-based server-side authorization engine for HyprLink.

Every HTTP endpoint, SSE/MJPEG stream, long-poll, desktop push, and background sync passes
through this single module. New routes MUST declare an explicit `RoutePolicy` so nothing can
accidentally bypass granular Vault rules or the global Strict Vault ('Lock Everything') mode.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import config
from . import security as sec
from . import sessions

_LOOPBACK_IPS = frozenset({"127.0.0.1", "::1", "::ffff:127.0.0.1"})


@dataclass(frozen=True)
class RoutePolicy:
    """Declarative security policy attached to every registered route."""

    access: str  # "public" | "device" | "vault_always" | "module"
    module: str | None = None
    capability: str = ""
    strict_exempt: bool = False

    def __post_init__(self) -> None:
        if self.access not in ("public", "device", "vault_always", "module"):
            raise ValueError(f"Invalid RoutePolicy.access: {self.access!r}")
        if self.access == "module" and not self.module:
            raise ValueError("RoutePolicy with access='module' must specify a module name")
        if self.module and self.module not in config.DEFAULT_MODULES:
            raise ValueError(f"Unknown module in RoutePolicy: {self.module!r}")


@dataclass
class AuthContext:
    authenticated: bool = False
    device_id: str = ""
    session_id: str = ""
    session_token: str = ""
    vault_unlocked: bool = False
    vault_token: str = ""
    is_local: bool = False


def extract_bearer_token(headers, query: dict) -> str:
    auth_hdr = (headers.get("Authorization") or "").strip()
    if auth_hdr.lower().startswith("bearer "):
        return auth_hdr[7:].strip()
    return (query.get("token") or [""])[0].strip()


def extract_vault_token(headers, query: dict, body: dict | None = None) -> str:
    for hdr in ("X-Vault-Token", "X-Shell-Token"):
        val = (headers.get(hdr) or "").strip()
        if val:
            return val
    for qk in ("vault_token", "shell_token"):
        val = (query.get(qk) or [""])[0].strip()
        if val:
            return val
    if isinstance(body, dict):
        for bk in ("vault_token", "shell_token"):
            val = str(body.get(bk) or "").strip()
            if val:
                return val
    return ""


def requires_vault(policy: RoutePolicy, *, dynamic_module: str | None = None) -> bool:
    """Evaluates whether an operation requires an unlocked Vault under current desktop policy."""
    if policy.access == "public":
        return False
    if policy.access == "vault_always":
        return True
    if not policy.strict_exempt and config.strict_vault_enabled():
        return True
    mod = dynamic_module or policy.module
    if mod:
        return config.module_requires_vault(mod)
    return False


def feature_allowed(auth: AuthContext, module: str) -> bool:
    """Checks whether a specific feature/field may be exposed to `auth` inside composite endpoints."""
    if not auth.authenticated:
        return False
    if not config.module_enabled(module):
        return False
    if auth.is_local:
        return True
    if config.strict_vault_enabled() or config.module_requires_vault(module):
        return auth.vault_unlocked
    return True


def authenticate_request(headers, query: dict, ip: str, *, limiter: sec.RateLimiter | None = None) -> tuple[AuthContext | None, tuple[int, dict] | None]:
    """Authenticates the calling device (or local daemon IPC on loopback)."""
    tok = extract_bearer_token(headers, query)
    if ip in _LOOPBACK_IPS and tok and sec.verify_local_token(tok):
        return AuthContext(authenticated=True, device_id="__local__", session_id="local", session_token=tok, vault_unlocked=True, is_local=True), None

    if tok:
        sess = sessions.verify_device_session(tok)
        if sess is not None:
            return AuthContext(
                authenticated=True,
                device_id=str(sess["device_id"]),
                session_id=str(sess["session_id"]),
                session_token=tok,
            ), None

    if limiter is not None:
        if limiter.blocked("invalid_token", ip=ip):
            return None, (429, {"ok": False, "error": "Too many failed attempts — please try again later."})
        limiter.fail("invalid_token", ip=ip)
    return None, (401, {"ok": False, "error": "Not signed in or device revoked."})


def resolve_vault_state(auth: AuthContext, headers, query: dict, body: dict | None = None) -> bool:
    """Populates `auth.vault_unlocked` from the device-bound Vault session token."""
    if auth.is_local:
        auth.vault_unlocked = True
        return True
    if not auth.authenticated or not auth.device_id:
        auth.vault_unlocked = False
        return False
    vtok = extract_vault_token(headers, query, body)
    auth.vault_token = vtok
    if not vtok:
        auth.vault_unlocked = False
        return False
    rec = sessions.verify_vault_session(vtok, device_id=auth.device_id, touch=True)
    auth.vault_unlocked = rec is not None
    return auth.vault_unlocked


def check_module_and_vault(
    auth: AuthContext,
    policy: RoutePolicy,
    headers,
    query: dict,
    body: dict | None = None,
    *,
    dynamic_module: str | None = None,
) -> tuple[int, dict] | None:
    """Enforces module enabled state, granular Vault policy, and Strict Vault override."""
    if policy.access == "public":
        return None
    target_mod = dynamic_module or policy.module
    if target_mod and not config.module_enabled(target_mod):
        return 403, {
            "ok": False,
            "feature_disabled": True,
            "module": target_mod,
            "error": f"Module '{target_mod}' is disabled on desktop.",
        }
    resolve_vault_state(auth, headers, query, body)
    if requires_vault(policy, dynamic_module=dynamic_module) and not auth.vault_unlocked:
        return 403, {
            "ok": False,
            "requires_2fa": True,
            "requires_vault": True,
            "shell_locked": True,
            "strict_vault": config.strict_vault_enabled(),
            "module": target_mod or "",
            "error": "Vault is locked (Strict Vault)." if config.strict_vault_enabled() else "Vault is locked.",
        }
    return None


def is_stream_authorized(auth: AuthContext, policy: RoutePolicy) -> bool:
    """Live re-check for long-running SSE, MJPEG, and audio streams."""
    if auth.is_local:
        return True
    if not auth.session_token or sessions.verify_device_session(auth.session_token) is None:
        return False
    if policy.module and not config.module_enabled(policy.module):
        return False
    if requires_vault(policy):
        if not auth.vault_token:
            return False
        return sessions.verify_vault_session(auth.vault_token, device_id=auth.device_id, touch=True) is not None
    return True


def assert_all_routes_classified(routes: dict) -> None:
    """Startup safety check: fails fast if any route lacks a valid RoutePolicy."""
    for key, entry in routes.items():
        if not isinstance(entry, tuple) or len(entry) != 2 or not isinstance(entry[1], RoutePolicy):
            raise RuntimeError(f"Route {key!r} is missing a valid RoutePolicy descriptor")
