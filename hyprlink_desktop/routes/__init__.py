"""Shared routing registry, declarative RoutePolicy attachment, and AI/network helpers."""

from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path

from .. import common as qc
from .. import config
from .. import i18n
from ..i18n import tr
from .. import policy as pol
from .. import security as sec

PKG_DIR = Path(__file__).resolve().parent.parent
WEB_INDEX = PKG_DIR / "web" / "index.html"
LIMITER = sec.RateLimiter()

CHAT_LOCK = threading.Lock()
_CHAT_BUSY = False

# Remote devices may switch provider/model only; security-sensitive AI permissions
# (system_actions, memory_writes, screen_context, attach_screenshot) are desktop-authoritative.
REMOTE_CONFIG_KEYS = ("provider", "model", "provider_models")

MEDIA_ACTION_ALIASES = {
    "vol_up": "volume_up",
    "volume_up": "volume_up",
    "vol_down": "volume_down",
    "volume_down": "volume_down",
    "vol_mute": "mute",
    "volume_mute": "mute",
    "media_play_pause": "play_pause",
    "media_next": "next",
    "media_prev": "prev",
}

ROUTES: dict[tuple[str, str], tuple] = {}


def route(
    method: str,
    path: str,
    *,
    access: str,
    capability: str,
    module: str | None = None,
    strict_exempt: bool = False,
    max_body: int | None = None,
    raw_body: bool = False,
):
    """Registers an HTTP route with mandatory explicit security classification (fails closed)."""
    rp = pol.RoutePolicy(
        access=access,
        module=module,
        capability=capability,
        strict_exempt=strict_exempt,
        max_body=max_body,
        raw_body=raw_body,
    )

    def deco(fn):
        key = (method, path)
        if key in ROUTES:
            raise RuntimeError(f"Duplicate route registration for {key!r}")
        ROUTES[key] = (fn, rp)
        return fn

    return deco


class Request:
    def __init__(self, handler, query: dict, body: dict, auth: pol.AuthContext, route_policy: pol.RoutePolicy):
        self.h = handler
        self.query = query
        self.body = body
        self.auth = auth
        self.policy = route_policy
        self.ip = handler.client_address[0]

    def q(self, key: str, default: str = "") -> str:
        return (self.query.get(key, [default])[0] or default).strip()

    def b(self, key: str, default=""):
        return self.body.get(key, default)


def chat_busy() -> bool:
    return _CHAT_BUSY


def set_chat_busy(busy: bool) -> None:
    global _CHAT_BUSY
    _CHAT_BUSY = busy


def lan_ips() -> list[str]:
    res = qc.run(["ip", "-4", "-br", "addr"])
    return [
        a.split("/")[0]
        for line in (res.stdout.splitlines() if res else [])
        if not line.startswith("lo ")
        for a in line.split()[2:]
        if "/" in a
    ]


def run_agent(args: list[str], timeout: int = 180, *, stdin_data: str | None = None, lang: str = "") -> dict:
    cmd = config.ai_agent_cmd()
    lang = lang or i18n.language()
    if not cmd or not config.ai_enabled():
        return {"ok": False, "ai_disabled": True, "error": tr("The assistant is turned off on the PC")}
    try:
        out = subprocess.run(
            [*cmd, *args],
            input=stdin_data,
            capture_output=True,
            text=True,
            timeout=timeout,
            # Its status texts appear where the question was asked.
            env={**qc.wayland_env(), "HYPRLINK_LANGUAGE": lang},
        ).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "error": tr("The assistant failed: {error}", error=exc)}
    try:
        return json.loads(out)
    except ValueError:
        return {"ok": False, "error": tr("The assistant didn't respond")}


def public_ai_state(state: dict) -> dict:
    cfg = state.get("config")
    if isinstance(cfg, dict):
        keys = cfg.get("api_keys") or {}
        state["config"] = {k: v for k, v in cfg.items() if k not in ("api_key", "api_keys")}
        state["config"]["api_keys_set"] = {k: bool(v) for k, v in keys.items()}
    state["busy"] = _CHAT_BUSY
    return state


def ai_disabled_response():
    return 503, {"ok": False, "ai_disabled": True, "error": tr("The assistant is turned off on the PC")}


def register_all() -> None:
    from . import ai, auth, bridge, control  # noqa: F401

    pol.assert_all_routes_classified(ROUTES)
