"""Shared routing registry, request wrapper, and AI/network helpers for HyprLink HTTP endpoints."""

from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path

from .. import common as qc
from .. import config
from .. import security as sec

PKG_DIR = Path(__file__).resolve().parent.parent
WEB_INDEX = PKG_DIR / "web" / "index.html"
LIMITER = sec.RateLimiter()

CHAT_LOCK = threading.Lock()
_CHAT_BUSY = False

REMOTE_CONFIG_KEYS = ("provider", "model", "provider_models", "screen_context", "attach_screenshot", "system_actions")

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
    auth: bool = True,
    vault: bool = False,
    module: str | None = None,
    strict_vault: bool = False,
):
    def deco(fn):
        ROUTES[(method, path)] = (fn, auth, vault, module, strict_vault)
        return fn
    return deco


class Request:
    def __init__(self, handler, query: dict, body: dict):
        self.h, self.query, self.body = handler, query, body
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


def run_agent(args: list[str], timeout: int = 180) -> dict:
    cmd = config.ai_agent_cmd()
    if not cmd or not config.ai_enabled():
        return {"ok": False, "ai_disabled": True, "error": "AI assistant is disabled."}
    try:
        out = subprocess.run([*cmd, *args], capture_output=True, text=True, timeout=timeout, env=qc.wayland_env()).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "error": f"AI agent error: {exc}"}
    try:
        return json.loads(out)
    except ValueError:
        return {"ok": False, "error": "AI agent returned no data"}


def public_ai_state(state: dict) -> dict:
    cfg = state.get("config")
    if isinstance(cfg, dict):
        keys = cfg.get("api_keys") or {}
        state["config"] = {k: v for k, v in cfg.items() if k not in ("api_key", "api_keys")}
        state["config"]["api_keys_set"] = {k: bool(v) for k, v in keys.items()}
    state["busy"] = _CHAT_BUSY
    return state


def ai_disabled_response():
    return 503, {"ok": False, "ai_disabled": True, "error": "AI assistant is disabled on the desktop."}


def register_all() -> None:
    from . import ai, auth, bridge, control  # noqa: F401
