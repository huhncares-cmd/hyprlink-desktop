"""XDG paths, user configuration (~/.config/hyprlink/config.json), and optional hook settings.

Standalone users need zero configuration: defaults use standard XDG directories
(~/.local/share/hyprlink, $XDG_RUNTIME_DIR/hyprlink) and disable optional external
hooks (AI assistant, calendar, custom desktop shell actions).

Custom setups (such as personal Quickshell dotfiles) can point `data_dir` at an
existing data directory to preserve TLS certificates and paired devices, and wire
optional hooks cleanly in `~/.config/hyprlink/config.json`.
"""

from __future__ import annotations

import ipaddress
import json
import os
import secrets
import sys
import threading
from pathlib import Path

HOME = Path.home()
XDG_CONFIG_HOME = Path(os.environ.get("XDG_CONFIG_HOME") or (HOME / ".config"))
XDG_DATA_HOME = Path(os.environ.get("XDG_DATA_HOME") or (HOME / ".local" / "share"))
XDG_RUNTIME_BASE = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")

DEFAULT_CONFIG_PATH = XDG_CONFIG_HOME / "hyprlink" / "config.json"

DEFAULT_PALETTE = {
    "mode": "default",
    "bgBase": "#101216",
    "bgSurface": "#191d24",
    "bgElevated": "#222731",
    "bgHover": "#2b3240",
    "bgActive": "#343c4d",
    "borderSubtle": "#2b3240",
    "borderFocus": "#414b5f",
    "textPrimary": "#f2f4f8",
    "textSecondary": "#c4cad6",
    "textMuted": "#858e9e",
    "accent": "#7aa2f7",
    "accentSoft": "#233252",
    "accentCyan": "#7dcfff",
    "success": "#73daca",
    "warning": "#e0af68",
    "danger": "#f7768e",
}

_LOCK = threading.Lock()


def config_file_path() -> Path:
    override = os.environ.get("HYPRLINK_CONFIG", "").strip()
    if override:
        return Path(override).expanduser()
    return DEFAULT_CONFIG_PATH


def _expand_path(raw: str | None) -> Path | None:
    if not raw or not str(raw).strip():
        return None
    expanded = os.path.expandvars(str(raw).strip())
    return Path(expanded).expanduser()


def load_user_config() -> dict:
    path = config_file_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json_atomic(path: Path, data: dict) -> None:
    target = path
    if path.is_symlink():
        try:
            resolved = path.resolve()
            if resolved.exists() and resolved.stat().st_uid == os.getuid():
                target = resolved
        except OSError:
            pass
    target.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    tmp = target.with_name(f".{target.name}.{os.getpid()}.{secrets.token_hex(6)}.tmp")
    fd = os.open(tmp, flags, 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, target)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def save_user_config(patch: dict) -> dict:
    """Merges `patch` into ~/.config/hyprlink/config.json atomically."""
    path = config_file_path()
    if str(path) == "/dev/null":
        return {**load_user_config(), **patch}
    with _LOCK:
        cfg = load_user_config()
        cfg.update(patch)
        _write_json_atomic(path, cfg)
        return cfg


def data_dir() -> Path:
    env_override = _expand_path(os.environ.get("HYPRLINK_DATA_DIR"))
    if env_override:
        return env_override
    cfg_dir = _expand_path(load_user_config().get("data_dir"))
    if cfg_dir:
        return cfg_dir
    return XDG_DATA_HOME / "hyprlink"


def runtime_dir() -> Path:
    env_override = _expand_path(os.environ.get("HYPRLINK_RUNTIME_DIR"))
    if env_override:
        return env_override
    cfg_dir = _expand_path(load_user_config().get("runtime_dir"))
    if cfg_dir:
        return cfg_dir
    return XDG_RUNTIME_BASE / "hyprlink"


def shared_dir() -> Path:
    cfg_dir = _expand_path(load_user_config().get("shared_dir"))
    return cfg_dir or (HOME / "Downloads" / "HyprLink")


def ai_agent_cmd() -> list[str] | None:
    cfg = load_user_config()
    cmd = cfg.get("ai_agent_cmd")
    if isinstance(cmd, list) and cmd:
        return [os.path.expandvars(str(x)) for x in cmd]
    agent = _expand_path(cfg.get("ai_agent"))
    if agent and agent.is_file():
        return ["python3", str(agent)]
    return [sys.executable, "-m", "hyprlink_desktop.ai_agent"]


def ai_available() -> bool:
    return ai_agent_cmd() is not None


def _runtime_overrides_path() -> Path:
    return data_dir() / "hyprlink-state.json"


def _load_state_overrides() -> dict:
    try:
        data = json.loads(_runtime_overrides_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def ai_enabled() -> bool:
    """Returns True when the AI assistant is enabled (off by default on fresh standalone installs)."""
    if not ai_available():
        return False
    overrides = _load_state_overrides()
    if "ai_enabled" in overrides:
        return bool(overrides["ai_enabled"])
    cfg = load_user_config()
    if "ai_enabled" in cfg:
        return bool(cfg["ai_enabled"])
    # Backwards compat: if an external dotfiles ai_agent was explicitly wired, keep it enabled.
    if cfg.get("ai_agent") or cfg.get("ai_agent_cmd"):
        return True
    return False


def set_ai_enabled(enabled: bool) -> dict:
    path = _runtime_overrides_path()
    with _LOCK:
        st = _load_state_overrides()
        st["ai_enabled"] = bool(enabled)
        _write_json_atomic(path, st)
    return {"ai_available": ai_available(), "ai_enabled": ai_enabled()}


def calendar_agent_cmd() -> list[str] | None:
    cfg = load_user_config()
    cmd = cfg.get("calendar_agent_cmd")
    if isinstance(cmd, list) and cmd:
        return [os.path.expandvars(str(x)) for x in cmd]
    agent = _expand_path(cfg.get("calendar_agent"))
    if agent and agent.is_file():
        return ["python3", str(agent)]
    return None


def palette_path() -> Path | None:
    p = _expand_path(load_user_config().get("palette_path"))
    return p if (p and p.is_file()) else None


def pair_ui_cmd() -> list[str] | None:
    cmd = load_user_config().get("pair_ui_cmd")
    if isinstance(cmd, list) and cmd:
        return [os.path.expandvars(str(x)) for x in cmd]
    return None


def clipboard_get_hook() -> list[str] | None:
    cmd = load_user_config().get("clipboard_get_cmd")
    if isinstance(cmd, list) and cmd:
        return [os.path.expandvars(str(x)) for x in cmd]
    return None


def clipboard_set_hook() -> list[str] | None:
    cmd = load_user_config().get("clipboard_set_cmd")
    if isinstance(cmd, list) and cmd:
        return [os.path.expandvars(str(x)) for x in cmd]
    return None


def theme_toggle_cmd() -> list[str] | None:
    cmd = load_user_config().get("theme_toggle")
    if isinstance(cmd, list) and cmd:
        return [os.path.expandvars(str(x)) for x in cmd]
    return None


def desktop_actions_map() -> dict[str, list[str]]:
    """Built-in safe desktop actions merged with optional user-configured shell actions."""
    actions: dict[str, list[str]] = {
        "lock_screen": [
            "sh",
            "-c",
            "if command -v hyprlock >/dev/null 2>&1; then pidof hyprlock >/dev/null || setsid -f hyprlock >/dev/null 2>&1; else loginctl lock-session; fi",
        ],
    }
    cfg = load_user_config()
    custom = cfg.get("desktop_actions")
    if isinstance(custom, dict):
        for name, cmd in custom.items():
            if isinstance(name, str) and isinstance(cmd, list) and cmd:
                actions[name.strip()] = [os.path.expandvars(str(x)) for x in cmd]
    tt = theme_toggle_cmd()
    if tt:
        actions["toggle_theme"] = tt
    return actions


def hyprland_mode() -> str:
    """Returns 'lua', 'classic', or 'auto' (default)."""
    mode = str(load_user_config().get("hyprland_mode") or "auto").strip().lower()
    return mode if mode in ("lua", "classic", "auto") else "auto"


def tray_icon_enabled() -> bool:
    """System-tray StatusNotifierItem icon (enabled by default in standalone mode)."""
    env = os.environ.get("HYPRLINK_TRAY", "").strip().lower()
    if env in ("0", "false", "no", "off"):
        return False
    if env in ("1", "true", "yes", "on"):
        return True
    cfg = load_user_config()
    if "tray_icon" in cfg:
        return bool(cfg["tray_icon"])
    return True


def theme_sync_enabled() -> bool:
    """Automatic desktop/phone palette sync (enabled by default; can be disabled in Settings)."""
    cfg = load_user_config()
    if "theme_sync" in cfg:
        return bool(cfg["theme_sync"])
    return True


DEFAULT_MODULES: dict[str, bool] = {
    "trackpad": True,
    "keyboard": True,
    "macropad": True,
    "workspaces": True,
    "media": True,
    "clipboard": True,
    "files": True,
    "terminal": True,
    "quick_actions": True,
    "screen": True,
    "windows": True,
    "scrcpy": True,
    "notifications": True,
    "ai": False,
}

DEFAULT_VAULT_MODULES: dict[str, bool] = {
    "trackpad": False,
    "keyboard": False,
    "macropad": False,
    "workspaces": False,
    "media": False,
    "clipboard": False,
    "files": True,
    "terminal": True,
    "quick_actions": False,
    "screen": True,
    "windows": False,
    "scrcpy": False,
    "notifications": False,
    "ai": True,
}

DEFAULT_VAULT_TTL = 1800
DEFAULT_VAULT_IDLE_TIMEOUT = 900


def phone_notifications_enabled() -> bool:
    """Desktop popups for incoming Android notifications (enabled by default; can be muted in Settings)."""
    cfg = load_user_config()
    mods = cfg.get("modules")
    if isinstance(mods, dict) and "notifications" in mods:
        return bool(mods["notifications"])
    if "phone_notifications" in cfg:
        return bool(cfg["phone_notifications"])
    return True


def modules() -> dict[str, bool]:
    """Returns effective enabled/disabled state for every modular HyprLink feature/tile."""
    cfg = load_user_config()
    raw = cfg.get("modules") if isinstance(cfg.get("modules"), dict) else {}
    out: dict[str, bool] = {}
    for key, default in DEFAULT_MODULES.items():
        if key == "ai":
            out[key] = ai_enabled()
        elif key == "notifications":
            out[key] = phone_notifications_enabled()
        elif key in raw:
            out[key] = bool(raw[key])
        else:
            out[key] = default
    return out


def module_enabled(name: str) -> bool:
    if name not in DEFAULT_MODULES:
        return False
    return modules().get(name, DEFAULT_MODULES[name])


def set_module_enabled(name: str, enabled: bool) -> dict[str, bool]:
    if name not in DEFAULT_MODULES:
        return modules()
    val = bool(enabled)
    if name == "ai":
        set_ai_enabled(val)
        return modules()
    cfg = load_user_config()
    mods = dict(cfg.get("modules")) if isinstance(cfg.get("modules"), dict) else {}
    mods[name] = val
    patch: dict = {"modules": mods}
    if name == "notifications":
        patch["phone_notifications"] = val
    save_user_config(patch)
    return modules()


def reset_modules() -> dict[str, bool]:
    """Restores all modules to their clean defaults (everything on except opt-in AI)."""
    set_ai_enabled(False)
    save_user_config({"modules": {k: v for k, v in DEFAULT_MODULES.items() if k != "ai"}, "phone_notifications": True})
    return modules()


def policy_epoch() -> int:
    """Monotonic counter bumped whenever Vault security policy is tightened."""
    try:
        return max(1, int(load_user_config().get("policy_epoch") or 1))
    except (TypeError, ValueError):
        return 1


def bump_policy_epoch() -> int:
    next_epoch = policy_epoch() + 1
    save_user_config({"policy_epoch": next_epoch})
    return next_epoch


def vault_modules() -> dict[str, bool]:
    """Returns per-module Vault requirement map (desktop-authoritative)."""
    cfg = load_user_config()
    raw = cfg.get("vault_modules") if isinstance(cfg.get("vault_modules"), dict) else {}
    return {key: bool(raw[key]) if key in raw else default for key, default in DEFAULT_VAULT_MODULES.items()}


def module_requires_vault(name: str) -> bool:
    if name not in DEFAULT_VAULT_MODULES:
        return True
    return vault_modules().get(name, DEFAULT_VAULT_MODULES[name])


def set_module_vault(name: str, required: bool) -> dict[str, bool]:
    if name not in DEFAULT_VAULT_MODULES:
        return vault_modules()
    val = bool(required)
    cfg = load_user_config()
    vmods = dict(cfg.get("vault_modules")) if isinstance(cfg.get("vault_modules"), dict) else {}
    prev = bool(vmods.get(name, DEFAULT_VAULT_MODULES[name]))
    vmods[name] = val
    patch: dict = {"vault_modules": vmods}
    if val and not prev:
        patch["policy_epoch"] = policy_epoch() + 1
    save_user_config(patch)
    return vault_modules()


def reset_vault_modules() -> dict[str, bool]:
    save_user_config({"vault_modules": dict(DEFAULT_VAULT_MODULES), "policy_epoch": policy_epoch() + 1})
    return vault_modules()


def strict_vault_enabled() -> bool:
    """Global 'Lock Everything' mode overriding all granular Vault permissions."""
    cfg = load_user_config()
    if "strict_vault" in cfg:
        return bool(cfg["strict_vault"])
    return False


def set_strict_vault(enabled: bool) -> bool:
    val = bool(enabled)
    patch: dict = {"strict_vault": val}
    if val and not strict_vault_enabled():
        patch["policy_epoch"] = policy_epoch() + 1
    save_user_config(patch)
    return val


def vault_session_ttl() -> int:
    """Maximum Vault session lifetime in seconds (default: 30 min, range: 5 min – 2 h)."""
    try:
        raw = int(load_user_config().get("vault_ttl", DEFAULT_VAULT_TTL))
    except (TypeError, ValueError):
        raw = DEFAULT_VAULT_TTL
    return max(300, min(7200, raw))


def set_vault_session_ttl(seconds: int) -> int:
    clamped = max(300, min(7200, int(seconds)))
    prev = vault_session_ttl()
    patch: dict = {"vault_ttl": clamped}
    if clamped < prev:
        patch["policy_epoch"] = policy_epoch() + 1
    save_user_config(patch)
    return clamped


def vault_idle_timeout() -> int:
    """Automatic Vault lock after inactivity in seconds (default: 15 min, range: 1 min – 1 h)."""
    try:
        raw = int(load_user_config().get("vault_idle_timeout", DEFAULT_VAULT_IDLE_TIMEOUT))
    except (TypeError, ValueError):
        raw = DEFAULT_VAULT_IDLE_TIMEOUT
    return max(60, min(3600, raw))


def set_vault_idle_timeout(seconds: int) -> int:
    clamped = max(60, min(3600, int(seconds)))
    prev = vault_idle_timeout()
    patch: dict = {"vault_idle_timeout": clamped}
    if clamped < prev:
        patch["policy_epoch"] = policy_epoch() + 1
    save_user_config(patch)
    return clamped


def discovery_enabled() -> bool:
    """UDP LAN auto-discovery (enabled by default)."""
    cfg = load_user_config()
    if "discovery" in cfg:
        return bool(cfg["discovery"])
    return True


def set_discovery_enabled(enabled: bool) -> bool:
    val = bool(enabled)
    save_user_config({"discovery": val})
    return val


def bind_host() -> str:
    """Configured listen address for the HTTPS server (default: 0.0.0.0)."""
    host = str(load_user_config().get("host") or "").strip()
    return host or "0.0.0.0"


def set_bind_host(host: str) -> tuple[bool, str]:
    clean = (host or "").strip() or "0.0.0.0"
    try:
        ipaddress.ip_address(clean)
    except ValueError:
        return False, "Enter a valid IPv4 or IPv6 address (e.g. 0.0.0.0, 127.0.0.1, or a Tailscale IP)"
    save_user_config({"host": clean})
    return True, clean


def allow_local_only_notifications() -> bool:
    """Whether Android should forward FLAG_LOCAL_ONLY notifications (blocked by default)."""
    cfg = load_user_config()
    if "allow_local_only_notifications" in cfg:
        return bool(cfg["allow_local_only_notifications"])
    return False


def set_allow_local_only_notifications(enabled: bool) -> bool:
    val = bool(enabled)
    save_user_config({"allow_local_only_notifications": val})
    return val


def capabilities() -> dict:
    mods = modules()
    vmods = vault_modules()
    strict = strict_vault_enabled()
    return {
        **mods,
        "ai": ai_enabled(),
        "ai_available": ai_available(),
        "calendar": calendar_agent_cmd() is not None,
        "has_theme_toggle": theme_toggle_cmd() is not None,
        "allow_local_only_notifications": allow_local_only_notifications(),
        "theme_sync": theme_sync_enabled(),
        "strict_vault": strict,
        "vault_modules": vmods,
        "effective_vault_modules": {k: (True if strict else v) for k, v in vmods.items()},
        "vault_ttl": vault_session_ttl(),
        "vault_idle_timeout": vault_idle_timeout(),
        "policy_epoch": policy_epoch(),
        "auth_protocol": 2,
        "discovery": discovery_enabled(),
        "modules": mods,
    }
