"""Shared runtime helpers: private files, Wayland env, dual Hyprland dispatcher, notifications."""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import config

HOME = config.HOME

_UNSAFE_FILENAME_RE = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|]+')


def sanitize_filename(raw: str | None, fallback: str = "file.bin") -> str:
    """Preserves valid Unicode characters (umlauts, accents, spaces) while stripping unsafe path/FS chars."""
    base = Path(str(raw or "").replace("\\", "/")).name
    cleaned = _UNSAFE_FILENAME_RE.sub("_", base).strip().lstrip(".")
    return cleaned[:200] or fallback


def content_disposition(kind: str, filename: str) -> str:
    """Builds an RFC 5987 Content-Disposition header safe for both ASCII and UTF-8 filenames."""
    clean = sanitize_filename(filename, "download.bin")
    ascii_fb = clean.encode("ascii", "ignore").decode("ascii").replace('"', "_").strip() or "download.bin"
    utf8_q = urllib.parse.quote(clean, safe="")
    return f'{kind}; filename="{ascii_fb}"; filename*=UTF-8\'\'{utf8_q}'


def private_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def data_path(name: str) -> Path:
    return private_dir(config.data_dir()) / name


def runtime_path(name: str) -> Path:
    return private_dir(config.runtime_dir()) / name


@contextlib.contextmanager
def file_lock(path: Path):
    """Cross-process exclusive advisory lock paired with an atomic JSON store."""
    lock_path = path.with_name(f".{path.name}.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(lock_path, flags, 0o600)
    try:
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _atomic_tmp(path: Path, mode: int) -> tuple[Path, int]:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    for _ in range(16):
        tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(6)}.tmp")
        try:
            fd = os.open(tmp, flags, mode)
            os.fchmod(fd, mode)
            return tmp, fd
        except FileExistsError:
            continue
    raise OSError(f"Could not create unique temp file next to {path}")


def write_json(path: Path, data, indent: int | None = None) -> None:
    """Atomically writes JSON with mode 0600 using a unique O_EXCL|O_NOFOLLOW temp file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp, fd = _atomic_tmp(path, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=indent)
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def write_text(path: Path, text: str, mode: int = 0o644) -> None:
    write_bytes(path, text.encode(), mode)


def write_bytes(path: Path, data: bytes, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp, fd = _atomic_tmp(path, mode)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def load_palette() -> dict:
    palette = dict(config.DEFAULT_PALETTE)
    p_path = config.palette_path()
    if p_path:
        loaded = read_json(p_path, {})
        if isinstance(loaded, dict):
            palette.update({k: v.strip() for k, v in loaded.items() if isinstance(v, str) and v.strip()})
    return palette


def read_private_payload() -> str:
    """Data that must not be an argument: from HYPRLINK_PAYLOAD (only readable by the user) or stdin."""
    env_val = os.environ.pop("HYPRLINK_PAYLOAD", None)
    if env_val is not None:
        return env_val
    try:
        return sys.stdin.read()
    except OSError:
        return ""


def wayland_env() -> dict[str, str]:
    """Environment for desktop tools when started outside the session (e.g. systemd --user)."""
    env = dict(os.environ)
    runtime = env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    env.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path={runtime}/bus")
    if not env.get("WAYLAND_DISPLAY"):
        socks = sorted(p.name for p in Path(runtime).glob("wayland-*") if not p.name.endswith(".lock"))
        env["WAYLAND_DISPLAY"] = socks[0] if socks else "wayland-1"
    if not env.get("HYPRLAND_INSTANCE_SIGNATURE"):
        dirs = sorted((d for d in (Path(runtime) / "hypr").glob("*") if d.is_dir()), key=lambda d: d.stat().st_mtime)
        if dirs:
            env["HYPRLAND_INSTANCE_SIGNATURE"] = dirs[-1].name
    return env


def user_umask() -> int:
    """The umask for programs that work for the user: the terminal, commands, opened apps.

    The systemd unit keeps the files of the service private (0077). A project cloned from the phone
    should still look like one cloned at the PC, so these programs get what systemd has itself for
    this user. -1 keeps the current one, which is right if the user started the service.
    """
    if os.environ.get("SYSTEMD_EXEC_PID") != str(os.getpid()):
        return -1
    try:
        parent = Path(f"/proc/{os.getppid()}")
        if parent.stat().st_uid != os.getuid():
            return -1
        found = re.search(r"^Umask:\s*([0-7]+)$", (parent / "status").read_text(), re.MULTILINE)
    except OSError:
        return -1
    return int(found.group(1), 8) | 0o022 if found else -1


def run(cmd: list[str], timeout: float = 3.0, **kwargs) -> subprocess.CompletedProcess | None:
    """Runs a desktop command with the Wayland environment; returns None if it failed to start."""
    if not cmd or not shutil.which(cmd[0]):
        return None
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=wayland_env(), **kwargs)
    except (OSError, subprocess.SubprocessError):
        return None


# ---------------------------------------------------------------------------
# Dual Hyprland dispatcher (auto-detects Lua config vs classic hyprland.conf)
# ---------------------------------------------------------------------------
_HYPR_LUA_DETECTED: bool | None = None


def is_hyprland_lua() -> bool:
    """Returns True when Hyprland uses Lua config dispatchers (hl.dsp.*), False for classic hyprctl dispatch."""
    global _HYPR_LUA_DETECTED
    mode = config.hyprland_mode()
    if mode == "lua":
        return True
    if mode == "classic":
        return False
    if _HYPR_LUA_DETECTED is not None:
        return _HYPR_LUA_DETECTED
    hypr_dir = config.XDG_CONFIG_HOME / "hypr"
    if (hypr_dir / "hyprland.lua").exists():
        _HYPR_LUA_DETECTED = True
    elif (hypr_dir / "hyprland.conf").exists():
        _HYPR_LUA_DETECTED = False
    else:
        _HYPR_LUA_DETECTED = Path("/usr/share/hypr/stubs/hl.meta.lua").exists()
    return _HYPR_LUA_DETECTED


def build_hypr_command(action: str, **params) -> list[list[str]]:
    """Builds one or more hyprctl commands for both Lua and classic Hyprland configs."""
    use_lua = is_hyprland_lua()
    raw_addr = str(params.get("address") or "")
    addr = raw_addr if re.fullmatch(r"0x[0-9a-fA-F]+", raw_addr) else ""
    if raw_addr and not addr:
        return []
    ws = max(1, min(10, int(params.get("workspace") or 1)))

    if use_lua:
        target = f'window = "address:{addr}"' if addr else ""
        mapping: dict[str, list[str]] = {
            "monitors_on": ['hl.dsp.dpms({ action = "on" })'],
            "monitors_off": ['hl.dsp.dpms({ action = "off" })'],
            "fullscreen": ['hl.dsp.window.fullscreen({ mode = "fullscreen", action = "toggle" })'],
            "toggle_floating": ['hl.dsp.window.float({ action = "toggle" })'],
            "close_window": ["hl.dsp.window.close()"],
            "workspace": [f"hl.dsp.focus({{ workspace = {ws} }})"],
            "focus_window": [f"hl.dsp.focus({{ {target} }})"],
            "close_address": [f"hl.dsp.window.close({{ {target} }})"],
            "float_address": [f'hl.dsp.window.float({{ action = "toggle", {target} }})'],
            "fullscreen_address": [
                f"hl.dsp.focus({{ {target} }})",
                'hl.dsp.window.fullscreen({ mode = "fullscreen", action = "toggle" })',
            ],
            "move_workspace": [f"hl.dsp.window.move({{ workspace = {ws}, follow = false, {target} }})"],
            "move_cursor": [f"hl.dsp.cursor.move({{ x = {int(params.get('x', 0))}, y = {int(params.get('y', 0))} }})"],
        }
        exprs = mapping.get(action, [])
        return [["hyprctl", "dispatch", expr] for expr in exprs]

    # Classic hyprland.conf dispatchers (Hyprland <= 0.54 and non-Lua 0.55+ setups)
    classic: dict[str, list[list[str]]] = {
        "monitors_on": [["hyprctl", "dispatch", "dpms", "on"]],
        "monitors_off": [["hyprctl", "dispatch", "dpms", "off"]],
        "fullscreen": [["hyprctl", "dispatch", "fullscreen", "0"]],
        "toggle_floating": [["hyprctl", "dispatch", "togglefloating"]],
        "close_window": [["hyprctl", "dispatch", "killactive"]],
        "workspace": [["hyprctl", "dispatch", "workspace", str(ws)]],
        "focus_window": [["hyprctl", "dispatch", "focuswindow", f"address:{addr}"]],
        "close_address": [["hyprctl", "dispatch", "closewindow", f"address:{addr}"]],
        "float_address": [["hyprctl", "dispatch", "togglefloating", f"address:{addr}"]],
        "fullscreen_address": [
            ["hyprctl", "dispatch", "focuswindow", f"address:{addr}"],
            ["hyprctl", "dispatch", "fullscreen", "0"],
        ],
        "move_workspace": [["hyprctl", "dispatch", "movetoworkspacesilent", f"{ws},address:{addr}"]],
        "move_cursor": [["hyprctl", "dispatch", "movecursor", str(int(params.get("x", 0))), str(int(params.get("y", 0)))]],
    }
    return classic.get(action, [])


def hypr_action(action: str, **params) -> bool:
    cmds = build_hypr_command(action, **params)
    if not cmds:
        return False
    ok = True
    for cmd in cmds:
        res = run(cmd)
        if not (res and (res.stdout.strip() == "ok" or res.returncode == 0)):
            ok = False
    return ok


def hypr_json(what: str):
    res = run(["hyprctl", "-j", what])
    try:
        return json.loads(res.stdout) if res and res.returncode == 0 else None
    except ValueError:
        return None


def notify(title: str, body: str = "") -> None:
    """Shows a plain desktop notification without blocking the caller."""
    from .session_bus import Toast

    # Not a daemon thread: a short CLI command must still deliver it before the process ends.
    threading.Thread(target=Toast(title[:80], body[:240]).show).start()


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Requests with API keys or tokens must never follow a redirect to another host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "Redirects are disabled", headers, fp)
