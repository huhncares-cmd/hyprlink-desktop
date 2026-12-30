"""XDG paths, user configuration (~/.config/hyprlink/config.json), and optional hook settings.

Standalone users need zero configuration: defaults use standard XDG directories
(~/.local/share/hyprlink, $XDG_RUNTIME_DIR/hyprlink) and disable optional external
hooks (AI assistant, calendar, custom desktop shell actions).

Custom setups (such as personal Quickshell dotfiles) can point `data_dir` at an
existing data directory to preserve TLS certificates and paired devices, and wire
optional hooks cleanly in `~/.config/hyprlink/config.json`.

If `config.json` is a symlink (e.g. stowed from a dotfiles repo) it is treated as read-only:
changes made from the GUI, tray, CLI or phone go to `config.local.json` next to it, which
overrides the linked base file key by key. This keeps runtime security state (Vault policy,
module toggles, policy epoch) out of version-controlled dotfiles.

A settings file that cannot be read (damaged, wrong permissions) never counts as "no settings": that
would switch the strict Vault off and disabled modules back on. The last readable state stays in use,
kept in `<name>.bak`; without one everything is locked. The damaged file is never overwritten, a write
keeps it as `<name>.broken-<time>`.
"""

from __future__ import annotations

import contextlib
import fcntl
import ipaddress
import json
import os
import secrets
import shutil
import stat
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from . import material
from .version import AUTH_PROTOCOL

HOME = Path.home()
XDG_CONFIG_HOME = Path(os.environ.get("XDG_CONFIG_HOME") or (HOME / ".config"))
XDG_DATA_HOME = Path(os.environ.get("XDG_DATA_HOME") or (HOME / ".local" / "share"))
XDG_RUNTIME_BASE = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")

DEFAULT_CONFIG_PATH = XDG_CONFIG_HOME / "hyprlink" / "config.json"

DEFAULT_PALETTE = {"mode": "default", **material.palette()}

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


def config_overlay_path() -> Path:
    """Local, never-symlinked overlay that receives writes when config.json is managed elsewhere."""
    path = config_file_path()
    return path.with_name(f"{path.stem}.local{path.suffix or '.json'}")


def read_json_dict(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


_READ_LOCK = threading.Lock()
_READ: dict[Path, tuple[tuple[int, int, int], dict, bool]] = {}  # file -> (identity, settings, damaged)
# Set by the daemon: tells the user once that a file is damaged (path, whether everything is locked).
on_damaged: Callable[[Path, bool], None] | None = None


def _parse_dict(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def _backup_path(path: Path) -> Path:
    return path.with_name(f"{path.name}.bak")


def _locked_config() -> dict:
    return {"strict_vault": True, "modules": dict.fromkeys(DEFAULT_MODULES, False), "phone_notifications": False}


def _read_settings(path: Path) -> tuple[dict, bool]:
    """(settings, damaged) of one file, see the module docstring. Read again only after a change."""
    try:
        info = path.stat()
    except FileNotFoundError:
        return {}, False
    except OSError:
        info = None
    if info is not None and not stat.S_ISREG(info.st_mode):
        return {}, False  # /dev/null
    identity = (info.st_ino, info.st_mtime_ns, info.st_size) if info else (0, 0, 0)
    locked = False
    with _READ_LOCK:
        known = _READ.get(path)
        if known and known[0] == identity:
            return dict(known[1]), known[2]
        data = _parse_dict(path)
        damaged = data is None
        if data is None:
            data = known[1] if known else _parse_dict(_backup_path(path))
        elif _parse_dict(_backup_path(path)) != data:
            with contextlib.suppress(OSError):
                _write_json_atomic(_backup_path(path), data)
        if data is None:
            data, locked = _locked_config(), True
        _READ[path] = (identity, data, damaged)
        news = damaged and not (known and known[2])
    if news and on_damaged is not None:
        on_damaged(path, locked)
    return dict(data), damaged


def load_user_config() -> dict:
    cfg, _damaged = _read_settings(config_file_path())
    overlay = config_overlay_path()
    if not overlay.is_symlink():
        cfg.update(_read_settings(overlay)[0])
    return cfg


def _write_target() -> Path:
    """Symlinked base config (dotfiles) -> overlay; an existing overlay keeps receiving writes so
    its values can never shadow a newer write to the base file."""
    path = config_file_path()
    overlay = config_overlay_path()
    if path.is_symlink() or overlay.exists() or overlay.is_symlink():
        return overlay
    return path


def _write_json_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(6)}.tmp")
    fd = os.open(tmp, flags, 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)  # replaces a planted symlink at `path` itself, never its target
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


@contextlib.contextmanager
def _config_file_lock():
    """Cross-process lock: GUI, tray, CLI and daemon all read-modify-write the same config."""
    path = config_file_path()
    if str(path) == "/dev/null":  # explicit "no config" mode: nothing shared to protect
        yield
        return
    lock_path = path.with_name(f".{path.name}.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_path, os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)  # closing releases the flock


def update_user_config(mutate) -> dict:
    """Atomically applies `mutate(current_cfg) -> patch` under thread + cross-process locks.

    Every read that decides what to write (previous values, policy_epoch) must happen inside
    `mutate`, so concurrent writers from other processes cannot be lost or interleaved.
    """
    path = config_file_path()
    if str(path) == "/dev/null":
        cfg = load_user_config()
        return {**cfg, **(mutate(dict(cfg)) or {})}
    with _LOCK, _config_file_lock():
        cfg = load_user_config()
        patch = mutate(dict(cfg)) or {}
        if not patch:
            return cfg
        target = _write_target()
        stored, damaged = _read_settings(target) if target.exists() and not target.is_symlink() else ({}, False)
        if damaged:
            shutil.copy2(target, target.with_name(f"{target.name}.broken-{time.strftime('%Y%m%d-%H%M%S')}"))
        stored.update(patch)
        _write_json_atomic(target, stored)
        cfg.update(patch)
        return cfg


def save_user_config(patch: dict) -> dict:
    """Merges `patch` into the user config atomically (see module docstring for symlinks)."""
    return update_user_config(lambda _cfg: dict(patch))


def _epoch_of(cfg: dict) -> int:
    try:
        return max(1, int(cfg.get("policy_epoch") or 1))
    except (TypeError, ValueError):
        return 1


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


def state_overrides_path() -> Path:
    return data_dir() / "hyprlink-state.json"


def _load_state_overrides() -> dict:
    try:
        data = json.loads(state_overrides_path().read_text(encoding="utf-8"))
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
    path = state_overrides_path()
    with _LOCK, _config_file_lock():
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
    """Optional command that also receives new clipboard text, on stdin like `wl-copy`."""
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

# What people see instead of the id, translated with i18n.tr().
MODULE_NAMES: dict[str, str] = {
    "trackpad": "Trackpad",
    "keyboard": "Keyboard",
    "macropad": "Macros",
    "workspaces": "Workspaces",
    "media": "Sound and display",
    "clipboard": "Clipboard",
    "files": "Files",
    "terminal": "Terminal",
    "screen": "Live view",
    "windows": "Windows and system",
    "quick_actions": "Quick actions",
    "scrcpy": "Phone screen",
    "notifications": "Notifications",
    "ai": "Assistant",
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

    def mutate(cfg: dict) -> dict:
        mods = dict(cfg.get("modules")) if isinstance(cfg.get("modules"), dict) else {}
        mods[name] = val
        patch: dict = {"modules": mods}
        if name == "notifications":
            patch["phone_notifications"] = val
        return patch

    update_user_config(mutate)
    return modules()


def reset_modules() -> dict[str, bool]:
    """Restores all modules to their clean defaults (everything on except opt-in AI)."""
    set_ai_enabled(False)
    save_user_config({"modules": {k: v for k, v in DEFAULT_MODULES.items() if k != "ai"}, "phone_notifications": True})
    return modules()


def policy_epoch() -> int:
    """Monotonic counter bumped whenever Vault security policy is tightened."""
    return _epoch_of(load_user_config())


def bump_policy_epoch() -> int:
    return _epoch_of(update_user_config(lambda cfg: {"policy_epoch": _epoch_of(cfg) + 1}))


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

    def mutate(cfg: dict) -> dict:
        vmods = dict(cfg.get("vault_modules")) if isinstance(cfg.get("vault_modules"), dict) else {}
        prev = bool(vmods.get(name, DEFAULT_VAULT_MODULES[name]))
        vmods[name] = val
        patch: dict = {"vault_modules": vmods}
        if val and not prev:
            patch["policy_epoch"] = _epoch_of(cfg) + 1
        return patch

    update_user_config(mutate)
    return vault_modules()


def reset_vault_modules() -> dict[str, bool]:
    update_user_config(lambda cfg: {"vault_modules": dict(DEFAULT_VAULT_MODULES), "policy_epoch": _epoch_of(cfg) + 1})
    return vault_modules()


def strict_vault_enabled() -> bool:
    """Global 'Lock Everything' mode overriding all granular Vault permissions."""
    cfg = load_user_config()
    if "strict_vault" in cfg:
        return bool(cfg["strict_vault"])
    return False


def set_strict_vault(enabled: bool) -> bool:
    val = bool(enabled)

    def mutate(cfg: dict) -> dict:
        patch: dict = {"strict_vault": val}
        if val and not bool(cfg.get("strict_vault", False)):
            patch["policy_epoch"] = _epoch_of(cfg) + 1
        return patch

    update_user_config(mutate)
    return val


def vault_session_ttl(cfg: dict | None = None) -> int:
    """How long the Vault stays open after unlocking, in seconds (default: 30 min, range: 5 min – 2 h)."""
    try:
        raw = int((load_user_config() if cfg is None else cfg).get("vault_ttl", DEFAULT_VAULT_TTL))
    except (TypeError, ValueError):
        raw = DEFAULT_VAULT_TTL
    return max(300, min(7200, raw))


def set_vault_session_ttl(seconds: int) -> int:
    clamped = max(300, min(7200, int(seconds)))

    def mutate(cfg: dict) -> dict:
        patch: dict = {"vault_ttl": clamped}
        if clamped < vault_session_ttl(cfg):
            patch["policy_epoch"] = _epoch_of(cfg) + 1
        return patch

    update_user_config(mutate)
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
        from .i18n import tr  # i18n reads this module

        return False, tr("Enter a valid IP address, for example 192.168.1.20")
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
        "vault_key_renewal": True,  # /vault/key
        "file_stream": True,  # /files/stream and Range downloads: files of any size, resumable
        "has_theme_toggle": theme_toggle_cmd() is not None,
        "allow_local_only_notifications": allow_local_only_notifications(),
        "theme_sync": theme_sync_enabled(),
        "strict_vault": strict,
        "vault_modules": vmods,
        "effective_vault_modules": {k: (True if strict else v) for k, v in vmods.items()},
        "vault_ttl": vault_session_ttl(),
        "policy_epoch": policy_epoch(),
        "auth_protocol": AUTH_PROTOCOL,
        "discovery": discovery_enabled(),
        "modules": mods,
    }
