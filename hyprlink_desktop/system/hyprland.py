"""Hyprland windows, custom macros, system stats, brightness, and Wayland screenshots."""

from __future__ import annotations

import os
import re
import secrets
import shutil
import socket
import subprocess
from pathlib import Path

from .. import common as qc
from .. import config


def hypr_windows() -> list[dict]:
    windows = []
    for c in qc.hypr_json("clients") or []:
        ws = c.get("workspace") or {}
        if not c.get("mapped", True) or int(ws.get("id", 1) or 1) < 0:
            continue
        windows.append({
            "address": str(c.get("address") or ""),
            "title": str(c.get("title") or c.get("class") or "Window"),
            "class": str(c.get("class") or ""),
            "workspace": int(ws.get("id", 1) or 1),
            "pid": int(c.get("pid") or 0),
            "floating": bool(c.get("floating")),
            "focusHistoryID": int(c.get("focusHistoryID", 99)),
        })
    return sorted(windows, key=lambda w: (w["workspace"], w["focusHistoryID"]))


def active_window_brief() -> dict:
    win = qc.hypr_json("activewindow") or {}
    return {
        "class": str(win.get("class") or "")[:60],
        "title": str(win.get("title") or "")[:120],
        "workspace": int((win.get("workspace") or {}).get("id", 0) or 0),
    }


def _macros_path() -> Path:
    return config.data_dir() / "macros.json"


def list_macros() -> list[dict]:
    data = qc.read_json(_macros_path(), [])
    return [m for m in data if isinstance(m, dict) and m.get("id")] if isinstance(data, list) else []


def save_macro(item: dict) -> list[dict]:
    macro_id = str(item.get("id") or secrets.token_hex(4)).strip()[:24]
    entry = {
        "id": macro_id,
        "label": str(item.get("label") or "Macro").strip()[:28],
        "profile": str(item.get("profile") or "all").strip()[:20],
        "kind": str(item.get("kind") or "keys").strip()[:16],
        "key": str(item.get("key") or "").strip()[:32],
        "mods": [str(m).strip().lower() for m in (item.get("mods") or []) if str(m).strip()][:4],
        "action": str(item.get("action") or "").strip()[:40],
        "text": str(item.get("text") or "").strip()[:120],
    }
    macros = [m for m in list_macros() if m.get("id") != macro_id]
    macros.append(entry)
    trimmed = macros[-30:]
    qc.private_dir(config.data_dir())
    qc.write_json(_macros_path(), trimmed, indent=2)
    return trimmed


def delete_macro(macro_id: str) -> list[dict]:
    macros = [m for m in list_macros() if m.get("id") != macro_id.strip()]
    qc.private_dir(config.data_dir())
    qc.write_json(_macros_path(), macros, indent=2)
    return macros


def top_processes(limit: int = 12, *, include_args: bool = False) -> list[dict]:
    cols = "pid=,pcpu=,pmem=,rss=,comm=,args=" if include_args else "pid=,pcpu=,pmem=,rss=,comm="
    res = qc.run(["ps", "-u", str(os.getuid()), "-o", cols, "--sort=-pcpu"])
    procs = []
    for line in (res.stdout.splitlines() if res else []):
        parts = line.split(None, 5 if include_args else 4)
        if len(parts) < 5 or int(parts[0]) == os.getpid() or parts[4] == "ps":
            continue
        procs.append({
            "pid": int(parts[0]),
            "cpu": float(parts[1]),
            "mem": float(parts[2]),
            "rss_mb": round(int(parts[3]) / 1024, 1),
            "name": parts[4],
            "cmd": (parts[5] if include_args and len(parts) > 5 else parts[4])[:120],
        })
        if len(procs) >= limit:
            break
    return procs


def window_action(action: str, address: str = "", workspace: int = 1) -> bool:
    if not re.fullmatch(r"0x[0-9a-fA-F]+", address):
        return False
    action_map = {
        "focus": "focus_window",
        "close": "close_address",
        "floating": "float_address",
        "fullscreen": "fullscreen_address",
        "move_workspace": "move_workspace",
    }
    mapped = action_map.get(action)
    if not mapped:
        return False
    return qc.hypr_action(mapped, address=address, workspace=workspace)


def _monitors(output: str | None = None) -> list[dict]:
    mons = qc.hypr_json("monitors") or []
    if output == "focused":
        return [m for m in mons if m.get("focused")][:1] or mons
    if output:
        return [m for m in mons if m.get("name") == output] or mons
    return mons


def move_cursor_normalized(nx: float, ny: float, output: str | None = None) -> list[int] | None:
    mons = _monitors(output)
    if not mons:
        return None
    x1 = min(int(m["x"]) for m in mons)
    y1 = min(int(m["y"]) for m in mons)
    x2 = max(int(m["x"]) + round(int(m["width"]) / float(m.get("scale") or 1)) for m in mons)
    y2 = max(int(m["y"]) + round(int(m["height"]) / float(m.get("scale") or 1)) for m in mons)
    tx = round(x1 + max(0.0, min(1.0, nx)) * (x2 - x1))
    ty = round(y1 + max(0.0, min(1.0, ny)) * (y2 - y1))
    return [tx, ty] if qc.hypr_action("move_cursor", x=tx, y=ty) else None


def system_info(*, include_args: bool = False) -> dict:
    info = {
        "hostname": socket.gethostname(),
        "kernel": os.uname().release,
        "windows": hypr_windows(),
        "processes": top_processes(include_args=include_args),
        "active_window": qc.hypr_json("activewindow") or {},
        "monitors": qc.hypr_json("monitors") or [],
        "load_avg": [round(x, 2) for x in os.getloadavg()],
    }
    try:
        mem = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines() if ":" in line)
        total = int(mem["MemTotal"].split()[0]) // 1024
        avail = int(mem["MemAvailable"].split()[0]) // 1024
        info["memory"] = f"{total - avail} / {total} MB ({round((total - avail) / total * 100, 1)}%)"
    except (OSError, KeyError, ValueError):
        pass
    st = os.statvfs("/")
    total_gb = st.f_blocks * st.f_frsize / 1024**3
    info["disk_root"] = f"{total_gb - st.f_bavail * st.f_frsize / 1024**3:.1f} / {total_gb:.1f} GB"
    up = float(Path("/proc/uptime").read_text().split()[0])
    info["uptime"] = f"{int(up // 3600)}h {int(up % 3600 // 60)}m"
    return info


def brightness(set_pct: int | None = None) -> int:
    """Built-in laptop backlight control via sysfs + systemd-logind (with brightnessctl fallback)."""
    backlight_root = Path("/sys/class/backlight")
    dev = next((d for d in sorted(backlight_root.glob("*")) if (d / "max_brightness").is_file()), None) if backlight_root.is_dir() else None
    if dev is not None:
        try:
            max_val = int((dev / "max_brightness").read_text().strip())
            cur_val = int((dev / "brightness").read_text().strip())
        except (OSError, ValueError):
            max_val, cur_val = 0, 0
        if max_val > 0:
            if set_pct is None:
                return round((cur_val * 100) / max_val)
            target = max(1, min(100, int(set_pct)))
            raw_target = max(1, round(target * max_val / 100))
            res = qc.run([
                "busctl", "call", "org.freedesktop.login1", "/org/freedesktop/login1/session/auto",
                "org.freedesktop.login1.Session", "SetBrightness", "ssu", "backlight", dev.name, str(raw_target),
            ], timeout=2.5)
            if res and res.returncode == 0:
                return target
    if shutil.which("brightnessctl"):
        if set_pct is not None:
            target = max(1, min(100, int(set_pct)))
            res = qc.run(["brightnessctl", "set", f"{target}%"], timeout=2.0)
            if res and res.returncode == 0:
                return target
        res = qc.run(["brightnessctl", "-m"], timeout=2.0)
        if res and res.returncode == 0:
            m = re.search(r",(\d+)%", res.stdout)
            if m:
                return int(m.group(1))
    return -1


def _fast_grim_scale(mon: dict | None, requested_scale: float) -> float:
    if requested_scale >= 0.99:
        return 1.0
    if not mon:
        return 1.0 if requested_scale > 0.7 else 0.5
    mon_scale = float(mon.get("scale") or 1.0)
    if mon_scale > 1.1:
        half = round(mon_scale / 2.0, 2)
        return half if 0.4 <= half < 1.0 else 1.0
    return 0.5 if requested_scale <= 0.65 else 1.0


def screenshot_jpeg(
    scale: float = 1.0,
    quality: int = 75,
    output: str | None = None,
    *,
    env: dict[str, str] | None = None,
    resolved_output: str | None = None,
    snap_scale: bool = False,
) -> bytes | None:
    scale = min(1.0, max(0.25, scale))
    quality = min(90, max(30, quality))
    mon = None
    out_name = resolved_output
    if out_name is None and output:
        mons = _monitors(output)
        if len(mons) == 1:
            mon = mons[0]
            out_name = str(mon["name"])
    if snap_scale:
        if mon is None and out_name:
            mons = _monitors(out_name)
            mon = mons[0] if len(mons) == 1 else None
        scale = _fast_grim_scale(mon, scale)
    cmd = ["grim", "-t", "jpeg", "-q", str(quality)]
    if scale < 0.99:
        cmd += ["-s", f"{scale:.2f}"]
    if out_name:
        cmd += ["-o", out_name]
    try:
        res = subprocess.run(cmd + ["-"], capture_output=True, timeout=4, env=env or qc.wayland_env())
    except (OSError, subprocess.SubprocessError):
        return None
    return res.stdout if res.returncode == 0 and res.stdout else None


def resolve_monitor(output: str | None) -> dict | None:
    if not output:
        return None
    mons = _monitors(output)
    return mons[0] if len(mons) == 1 else None
