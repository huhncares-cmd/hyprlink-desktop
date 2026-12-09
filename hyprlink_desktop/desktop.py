"""Desktop control, media, brightness, uinput, live screen/audio streaming, ADB/scrcpy, and phone bridge."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import secrets
import shlex
import shutil
import socket
import struct
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from . import clipboard as clip
from . import common as qc
from . import config
from . import security as sec

ASSETS_DIR = Path(__file__).resolve().parent / "assets"

# Re-export clipboard API for callers importing desktop
read_clipboard_item = clip.read_clipboard_item
read_clipboard = clip.read_clipboard
write_clipboard = clip.write_clipboard
clipboard_history = clip.clipboard_history
clipboard_action = clip.clipboard_action
clipboard_media_file = clip.clipboard_media_file
clipboard_live_state = clip.clipboard_live_state


def write_clipboard_media(data: bytes, mime: str, filename: str = "", *, source: str = "phone") -> dict:
    return clip.write_clipboard_media(data, mime, filename, source=source, save_file_cb=save_incoming_file)


# ---------------------------------------------------------------------------
# Media (MPRIS via playerctl, PipeWire volume via wpctl)
# ---------------------------------------------------------------------------
_MEDIA_SIG_KEYS = ("player", "status", "title", "artist", "album", "art_url", "length_sec", "volume", "muted")
_IMAGE_MAGIC = (b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"RIFF")
_ART_MAX = 6 * 1024 * 1024
_ART_CACHE: dict = {"url": "", "data": b"", "mime": ""}


def media_state() -> dict:
    vol, muted = 0, False
    res = qc.run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], timeout=1.5)
    if res and res.returncode == 0:
        muted = "MUTED" in res.stdout
        m = re.search(r"(\d+\.\d+)", res.stdout)
        vol = round(float(m.group(1)) * 100) if m else 0
    fields = ["playerName", "status", "title", "artist", "album", "mpris:artUrl", "position", "mpris:length"]
    res = qc.run(["playerctl", "metadata", "--format", "\t".join("{{%s}}" % f for f in fields)], timeout=1.5)
    parts = res.stdout.rstrip("\n").split("\t") if res and res.returncode == 0 else []
    parts += [""] * (len(fields) - len(parts))

    def secs(raw: str) -> int:
        try:
            return int(float(raw or 0) // 1_000_000)
        except ValueError:
            return 0

    status = parts[1] or "Stopped"
    state = {
        "ok": True,
        "volume": vol,
        "muted": muted,
        "player": parts[0],
        "status": status,
        "playing": status == "Playing",
        "title": parts[2],
        "artist": parts[3],
        "album": parts[4],
        "art_url": parts[5],
        "position_sec": secs(parts[6]),
        "length_sec": secs(parts[7]),
    }
    state["sig"] = hashlib.sha1("|".join(str(state[k]) for k in _MEDIA_SIG_KEYS).encode()).hexdigest()[:16]
    return state


def wait_for_media_change(since: str, timeout: float, clip_seq: int = -1) -> dict:
    deadline = time.time() + max(1.0, min(timeout, 30.0))
    state = media_state()
    while state["sig"] == since and time.time() < deadline:
        if clip_seq >= 0 and clip.clipboard_seq() > clip_seq:
            break
        time.sleep(0.6)
        state = media_state()
    state["clipboard"] = clip.clipboard_live_state()
    return state


def media_control(action: str = "", volume: int | None = None, position: float | None = None) -> dict:
    if position is not None:
        qc.run(["playerctl", "position", f"{max(0.0, float(position)):.1f}"])
    if volume is not None:
        vol = max(0, min(150, int(volume)))
        qc.run(["wpctl", "set-volume", "-l", "1.5", "@DEFAULT_AUDIO_SINK@", f"{vol}%"])
        if vol > 0:
            qc.run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0"])
    commands = {
        "play_pause": ["playerctl", "play-pause"],
        "play": ["playerctl", "play"],
        "pause": ["playerctl", "pause"],
        "next": ["playerctl", "next"],
        "prev": ["playerctl", "previous"],
        "previous": ["playerctl", "previous"],
        "mute": ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"],
        "volume_up": ["wpctl", "set-volume", "-l", "1.5", "@DEFAULT_AUDIO_SINK@", "5%+"],
        "volume_down": ["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "5%-"],
    }
    if action in commands:
        qc.run(commands[action])
    return media_state()


def media_art() -> tuple[bytes, str] | None:
    url = media_state().get("art_url", "")
    if not url:
        return None
    if _ART_CACHE["url"] == url:
        return (_ART_CACHE["data"], _ART_CACHE["mime"]) if _ART_CACHE["data"] else None
    data = b""
    try:
        if url.startswith("file://"):
            path = Path(urllib.parse.unquote(url[7:])).resolve()
            if path.is_file() and path.stat().st_size <= _ART_MAX:
                data = path.read_bytes()
        elif url.startswith(("https://", "http://")):
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "HyprLink"}), timeout=5) as resp:
                data = resp.read(_ART_MAX + 1)
    except (OSError, ValueError):
        data = b""
    valid = data and len(data) <= _ART_MAX and data.startswith(_IMAGE_MAGIC) and (not data.startswith(b"RIFF") or data[8:12] == b"WEBP")
    mime = {b"\x89P": "image/png", b"GI": "image/gif", b"RI": "image/webp"}.get(data[:2], "image/jpeg") if valid else ""
    _ART_CACHE.update(url=url, data=data if valid else b"", mime=mime)
    return (data, mime) if valid else None


# ---------------------------------------------------------------------------
# Windows, macros, processes, system info, built-in brightness
# ---------------------------------------------------------------------------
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
        "label": str(item.get("label") or "Makro").strip()[:28],
        "profile": str(item.get("profile") or "all").strip()[:20],
        "kind": str(item.get("kind") or "keys").strip()[:16],
        "key": str(item.get("key") or "").strip()[:32],
        "mods": [str(m).strip().lower() for m in (item.get("mods") or []) if str(m).strip()][:4],
        "action": str(item.get("action") or "").strip()[:40],
        "text": str(item.get("text") or "").strip()[:120],
    }
    macros = [m for m in list_macros() if m.get("id") != macro_id]
    macros.append(entry)
    qc.private_dir(config.data_dir())
    qc.write_json(_macros_path(), macros[:30], indent=2)
    return macros[:30]


def delete_macro(macro_id: str) -> list[dict]:
    macros = [m for m in list_macros() if m.get("id") != macro_id.strip()]
    qc.private_dir(config.data_dir())
    qc.write_json(_macros_path(), macros, indent=2)
    return macros


def top_processes(limit: int = 12) -> list[dict]:
    res = qc.run(["ps", "-u", str(os.getuid()), "-o", "pid=,pcpu=,pmem=,rss=,comm=,args=", "--sort=-pcpu"])
    procs = []
    for line in (res.stdout.splitlines() if res else []):
        parts = line.split(None, 5)
        if len(parts) < 5 or int(parts[0]) == os.getpid() or parts[4] == "ps":
            continue
        procs.append({
            "pid": int(parts[0]),
            "cpu": float(parts[1]),
            "mem": float(parts[2]),
            "rss_mb": round(int(parts[3]) / 1024, 1),
            "name": parts[4],
            "cmd": (parts[5] if len(parts) > 5 else parts[4])[:120],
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


def system_info() -> dict:
    info = {
        "hostname": socket.gethostname(),
        "kernel": os.uname().release,
        "windows": hypr_windows(),
        "processes": top_processes(),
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


def start_desktop_audio_stream(rate: int = 48000, channels: int = 2) -> subprocess.Popen | None:
    rate = max(16000, min(48000, int(rate)))
    channels = 1 if int(channels) == 1 else 2
    sink_res = qc.run(["pactl", "get-default-sink"], timeout=1.5)
    sink = sink_res.stdout.strip() if sink_res and sink_res.returncode == 0 else ""
    device = f"{sink}.monitor" if sink else "@DEFAULT_MONITOR@"
    if shutil.which("parecord"):
        cmd = [
            "parecord",
            "--device", device,
            f"--rate={rate}",
            f"--channels={channels}",
            "--format=s16le",
            "--raw",
            "--latency-msec=30",
        ]
    elif shutil.which("pw-record"):
        cmd = [
            "pw-record",
            "--target", "@DEFAULT_AUDIO_SINK@",
            "-P", "stream.capture.sink=true",
            "--rate", str(rate),
            "--channels", str(channels),
            "--format", "s16",
            "-",
        ]
    else:
        return None
    try:
        return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        return None


# ---------------------------------------------------------------------------
# /dev/uinput virtual mouse + keyboard
# ---------------------------------------------------------------------------
class UInput:
    UI_SET_EVBIT, UI_SET_KEYBIT, UI_SET_RELBIT, UI_DEV_CREATE = 0x40045564, 0x40045565, 0x40045566, 0x5501
    EV_SYN, EV_KEY, EV_REL = 0, 1, 2
    REL_X, REL_Y, REL_HWHEEL, REL_WHEEL = 0, 1, 6, 8
    BUTTONS = {"left": 0x110, "right": 0x111, "middle": 0x112}
    KEYS = {
        "esc": 1, "escape": 1, "-": 12, "minus": 12, "=": 13, "equal": 13, "backspace": 14, "bs": 14, "tab": 15,
        "[": 26, "]": 27, "enter": 28, "return": 28, "ctrl": 29, "lctrl": 29, ";": 39, "'": 40, "`": 41,
        "shift": 42, "lshift": 42, "\\": 43, ",": 51, ".": 52, "/": 53, "alt": 56, "lalt": 56, "space": 57, " ": 57,
        "capslock": 58, "f11": 87, "f12": 88, "home": 102, "up": 103, "pageup": 104, "pgup": 104, "left": 105,
        "right": 106, "end": 107, "down": 108, "pagedown": 109, "pgdn": 109, "insert": 110, "delete": 111, "del": 111,
        "mute": 113, "volumedown": 114, "volumeup": 115, "super": 125, "meta": 125, "win": 125,
        **{str(d): 2 + i for i, d in enumerate("1234567890")},
        **{c: code for row, start in (("qwertyuiop", 16), ("asdfghjkl", 30), ("zxcvbnm", 44)) for code, c in enumerate(row, start)},
        **{f"f{i}": 58 + i for i in range(1, 11)},
    }
    SHIFTED = dict(zip('!@#$%^&*()_+{}|:"<>?~', "1234567890-=[]\\;',./`"))

    def __init__(self) -> None:
        self._fd: int | None = None
        self._lock = threading.Lock()
        self._rem = [0.0, 0.0, 0.0, 0.0]

    def _open(self) -> int | None:
        if self._fd is not None:
            return self._fd
        try:
            fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
            for ev in (self.EV_SYN, self.EV_KEY, self.EV_REL):
                fcntl.ioctl(fd, self.UI_SET_EVBIT, ev)
            for code in list(self.BUTTONS.values()) + list(range(1, 248)):
                fcntl.ioctl(fd, self.UI_SET_KEYBIT, code)
            for rel in (self.REL_X, self.REL_Y, self.REL_WHEEL, self.REL_HWHEEL):
                fcntl.ioctl(fd, self.UI_SET_RELBIT, rel)
            os.write(fd, struct.pack("80sHHHHI", b"HyprLink Remote Input", 0x03, 0x1234, 0x5678, 1, 0) + b"\0" * 1024)
            fcntl.ioctl(fd, self.UI_DEV_CREATE)
            time.sleep(0.2)
            self._fd = fd
        except OSError:
            self._fd = None
        return self._fd

    def _emit(self, events: list[tuple[int, int, int]]) -> bool:
        fd = self._open()
        if fd is None:
            return False
        try:
            now = time.time()
            for ev_type, code, value in events + [(self.EV_SYN, 0, 0)]:
                os.write(fd, struct.pack("llHHi", int(now), int(now % 1 * 1e6), ev_type, code, int(value)))
            return True
        except OSError:
            self._fd = None
            return False

    def warm_up(self) -> None:
        with self._lock:
            self._open()

    def move(self, dx: float, dy: float) -> bool:
        return self._relative(0, 1, dx, dy, self.REL_X, self.REL_Y)

    def scroll(self, sy: float, sx: float = 0.0) -> bool:
        return self._relative(2, 3, sy, sx, self.REL_WHEEL, self.REL_HWHEEL)

    def _relative(self, ia: int, ib: int, a: float, b: float, code_a: int, code_b: int) -> bool:
        with self._lock:
            self._rem[ia] += a
            self._rem[ib] += b
            ia_int, ib_int = int(self._rem[ia]), int(self._rem[ib])
            self._rem[ia] -= ia_int
            self._rem[ib] -= ib_int
            events = [(self.EV_REL, code_a, ia_int)] if ia_int else []
            events += [(self.EV_REL, code_b, ib_int)] if ib_int else []
            return self._emit(events) if events else True

    def click(self, button: str = "left", action: str = "click") -> bool:
        code = self.BUTTONS.get(button, self.BUTTONS["left"])
        with self._lock:
            if action in ("down", "up"):
                return self._emit([(self.EV_KEY, code, 1 if action == "down" else 0)])
            ok = True
            for _ in range(2 if action in ("double", "double_click", "doubleclick") else 1):
                ok = self._emit([(self.EV_KEY, code, 1)]) and ok
                time.sleep(0.012)
                ok = self._emit([(self.EV_KEY, code, 0)]) and ok
                time.sleep(0.03)
            return ok

    def key(self, key: str, modifiers: list[str] | None = None) -> bool:
        mods = [m.strip().lower() for m in modifiers or [] if m.strip()]
        name = key.strip().lower() if len(key.strip()) > 1 else key.lower()
        if key in self.SHIFTED:
            name = self.SHIFTED[key]
            mods.append("shift")
        elif len(key) == 1 and key.isupper():
            mods.append("shift")
        code = self.KEYS.get(name)
        if code is None:
            return False
        mod_codes = [self.KEYS[m] for m in dict.fromkeys(mods) if m in self.KEYS]
        with self._lock:
            ok = self._emit([(self.EV_KEY, m, 1) for m in mod_codes]) if mod_codes else True
            ok = self._emit([(self.EV_KEY, code, 1)]) and ok
            time.sleep(0.01)
            ok = self._emit([(self.EV_KEY, code, 0)]) and ok
            if mod_codes:
                ok = self._emit([(self.EV_KEY, m, 0) for m in reversed(mod_codes)]) and ok
            return ok

    def type_text(self, text: str) -> bool:
        ok = True
        for ch in text:
            ok = self.key({"\n": "enter", "\t": "tab"}.get(ch, ch)) and ok
            time.sleep(0.005)
        return ok


UINPUT = UInput()


# ---------------------------------------------------------------------------
# Optional KDE Connect fallback
# ---------------------------------------------------------------------------
def kde_devices() -> list[dict]:
    res = qc.run(["kdeconnect-cli", "-a"], timeout=1.5)
    devices = []
    for line in (res.stdout.splitlines() if res else []):
        m = re.match(r"^- (.+?): (\S+) \((.*)\)$", line.strip())
        if m:
            status = m.group(3).lower()
            devices.append({"id": m.group(2), "name": m.group(1), "paired": "paired" in status, "reachable": "reachable" in status, "status": m.group(3)})
    return devices


def kde_push(device_id: str = "", text: str = "", url: str = "", ping: str = "") -> dict:
    if not shutil.which("kdeconnect-cli"):
        return {"ok": False, "error": "kdeconnect-cli not installed"}
    dev = device_id or next((d["id"] for d in kde_devices() if d["reachable"]), "")
    if not dev:
        return {"ok": False, "error": "No reachable KDE Connect device"}
    errors = []
    for flag, value in (("--share", url), ("--share-text", text), ("--ping-msg", ping)):
        if value:
            res = qc.run(["kdeconnect-cli", "-d", dev, flag, value], timeout=6)
            if not res or res.returncode != 0:
                errors.append((res.stderr.strip() if res else "") or f"{flag} failed")
    return {"ok": not errors, "device_id": dev, "errors": errors}


# ---------------------------------------------------------------------------
# Phone presence, pushes, Wireless ADB & Pairing Announcement
# ---------------------------------------------------------------------------
_PHONE_LOCK = threading.Lock()
_ADB_CONNECT_LOCK = threading.Lock()
_ADB_CONNECT_LAST = 0.0


def _phone_path() -> Path:
    return qc.runtime_path("phone-state.json")


def _phone_state() -> dict:
    data = qc.read_json(_phone_path(), {})
    return data if isinstance(data, dict) else {}


def update_phone(ip: str = "", name: str = "", battery: int | None = None, charging: bool | None = None) -> None:
    with _PHONE_LOCK:
        st = _phone_state()
        if ip and not ip.startswith("127."):
            st["ip"] = ip
        if name:
            st["name"] = name[:60]
        if battery is not None and 0 <= battery <= 100:
            st["battery"] = battery
        if charging is not None:
            st["charging"] = charging
        st["last_seen"] = int(time.time())
        qc.write_json(_phone_path(), st)


def _queue_push(key: str, value) -> None:
    with _PHONE_LOCK:
        st = _phone_state()
        st[key] = value
        qc.write_json(_phone_path(), st)


def take_pending_pushes() -> dict:
    with _PHONE_LOCK:
        st = _phone_state()
        pushes = {
            k: st.pop(k)
            for k in ("pending_clipboard", "pending_ping", "pending_file", "pending_reply", "pending_notif_action", "pending_dismiss")
            if st.get(k)
        }
        if pushes:
            qc.write_json(_phone_path(), st)
        return pushes


def pushed_file(file_id: str) -> Path | None:
    shares = _phone_state().get("shared_files", {})
    entry = shares.get(file_id) if isinstance(shares, dict) else None
    if not entry or entry.get("expires", 0) < time.time():
        return None
    path = Path(entry["path"])
    return path if path.is_file() else None


def _adb_cache_path() -> Path:
    return qc.runtime_path("adb-battery.json")


def _adb_ports_path() -> Path:
    return qc.runtime_path("adb-ports.json")


def _remember_adb_endpoint(ip: str, port: str) -> None:
    if not ip or not port:
        return
    ports = qc.read_json(_adb_ports_path(), {})
    if not isinstance(ports, dict):
        ports = {}
    if ports.get(ip) != port:
        ports[ip] = port
        qc.write_json(_adb_ports_path(), ports)


def _adb_device(include_battery: bool = True) -> dict:
    res = qc.run(["adb", "devices", "-l"], timeout=1.2)
    for line in (res.stdout.splitlines()[1:] if res else []):
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            model = next((p.split(":", 1)[1].replace("_", " ") for p in parts[2:] if p.startswith("model:")), "")
            info = {"serial": parts[0], "name": model or "Android"}
            if re.match(r"^\d+\.\d+\.\d+\.\d+:\d+$", parts[0]):
                ip, port = parts[0].split(":", 1)
                info["ip"] = ip
                _remember_adb_endpoint(ip, port)
            if include_battery:
                cached = qc.read_json(_adb_cache_path(), {})
                if isinstance(cached, dict) and cached.get("serial") == parts[0] and time.time() - float(cached.get("ts") or 0) < 20:
                    info["battery"] = cached.get("battery")
                    info["charging"] = cached.get("charging")
                else:
                    bat = qc.run(["adb", "-s", parts[0], "shell", "dumpsys", "battery"], timeout=2.0)
                    if bat and bat.returncode == 0:
                        level = re.search(r"level:\s*(\d+)", bat.stdout)
                        info["battery"] = int(level.group(1)) if level else None
                        info["charging"] = bool(re.search(r"(AC|USB|Wireless) powered: true", bat.stdout))
                        qc.write_json(_adb_cache_path(), {
                            "serial": parts[0], "battery": info["battery"], "charging": info["charging"], "ts": time.time(),
                        })
            return info
    return {}


def _connect_wireless_adb_sync(phone_ip: str = "") -> str:
    if not shutil.which("adb"):
        return ""
    dev_res = qc.run(["adb", "devices"], timeout=1.5)
    for line in (dev_res.stdout.splitlines()[1:] if dev_res else []):
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "offline" and ":" in parts[0]:
            qc.run(["adb", "disconnect", parts[0]], timeout=1.5)
    existing = _adb_device(include_battery=False)
    if existing.get("serial"):
        return existing["serial"]

    qc.run(["adb", "start-server"], timeout=3.0)
    mdns = qc.run(["adb", "mdns", "services"], timeout=2.0)
    candidates: list[str] = []
    if mdns and mdns.returncode == 0:
        ip_tls, ip_tcp, other_tls, other_tcp = [], [], [], []
        for line in mdns.stdout.splitlines():
            m = re.search(r"(\d+\.\d+\.\d+\.\d+:\d+)", line)
            if not m:
                continue
            addr = m.group(1)
            is_tls = "_adb-tls-connect._tcp" in line
            matches_ip = bool(phone_ip and addr.startswith(phone_ip + ":"))
            if matches_ip and is_tls:
                ip_tls.append(addr)
            elif matches_ip:
                ip_tcp.append(addr)
            elif is_tls:
                other_tls.append(addr)
            else:
                other_tcp.append(addr)
        candidates.extend(ip_tls + ip_tcp + other_tls + other_tcp)

    if phone_ip:
        saved = qc.read_json(_adb_ports_path(), {})
        if isinstance(saved, dict) and saved.get(phone_ip):
            candidates.append(f"{phone_ip}:{saved[phone_ip]}")
        candidates.append(f"{phone_ip}:5555")

    seen: set[str] = set()
    for addr in candidates:
        if addr in seen:
            continue
        seen.add(addr)
        qc.run(["adb", "connect", addr], timeout=2.5)
        adb = _adb_device(include_battery=False)
        if adb.get("serial"):
            return adb["serial"]
    return ""


def maybe_autoconnect_adb(phone_ip: str = "", *, trusted: bool = False) -> None:
    global _ADB_CONNECT_LAST
    if not trusted or not shutil.which("adb"):
        return
    now = time.monotonic()
    with _ADB_CONNECT_LOCK:
        if now - _ADB_CONNECT_LAST < 25.0:
            return
        _ADB_CONNECT_LAST = now

    def _work() -> None:
        try:
            _connect_wireless_adb_sync(phone_ip)
        except Exception:
            pass

    threading.Thread(target=_work, daemon=True).start()


def announce_pair_request(name: str, code: str, request_id: str = "") -> None:
    """Shows an interactive pairing notification (works standalone) and opens custom pair UI if configured."""
    def work() -> None:
        ui_cmd = config.pair_ui_cmd()
        if ui_cmd:
            qc.run(ui_cmd, timeout=5)
        if not shutil.which("notify-send"):
            return
        if request_id:
            cmd = [
                "notify-send", "-a", "HyprLink", "-i", "phone", "-u", "critical",
                "--wait",
                "--action=approve=Approve",
                "--action=deny=Deny",
                f"{name} wants to pair",
                f"Code {code} — approve only if the same code is shown in the app.",
            ]
            try:
                proc = subprocess.run(cmd, env=qc.wayland_env(), capture_output=True, text=True, timeout=180)
                chosen = proc.stdout.strip()
            except (OSError, subprocess.SubprocessError):
                return
            if chosen == "approve":
                res = sec.decide_pair_request(request_id, approve=True)
                if res.get("ok"):
                    sec.audit("desktop-notif", "PAIR_APPROVED", request_id)
                    qc.notify("Device paired", f"{name} is now paired.")
            elif chosen == "deny":
                res = sec.decide_pair_request(request_id, approve=False)
                if res.get("ok"):
                    sec.audit("desktop-notif", "PAIR_DENIED", request_id)
        else:
            qc.run([
                "notify-send", "-a", "HyprLink", "-i", "phone", "-u", "critical",
                f"{name} wants to pair",
                f"Code {code} — approve with `hyprlink pair approve`.",
            ], timeout=5)

    threading.Thread(target=work, daemon=True).start()


UINPUT_UDEV_RULE = 'KERNEL=="uinput", SUBSYSTEM=="misc", OPTIONS+="static_node=uinput", TAG+="uaccess"'
UINPUT_SETUP_CMD = (
    f"printf '%s\\n' '{UINPUT_UDEV_RULE}' | sudo tee /etc/udev/rules.d/70-hyprlink-uinput.rules >/dev/null && "
    "printf 'uinput\\n' | sudo tee /etc/modules-load.d/hyprlink-uinput.conf >/dev/null && "
    "sudo modprobe uinput && "
    "sudo udevadm control --reload-rules && "
    "sudo udevadm trigger --sysname-match=uinput"
)

_POLKIT_AGENTS = (
    "hyprpolkitagent",
    "polkit-gnome-au",
    "polkit-kde-auth",
    "lxpolkit",
    "lxqt-policykit-",
    "mate-polkit",
    "xfce-polkit",
    "pantheon-agent-",
    "soteria",
    "gnome-shell",
    "plasmashell",
    "cinnamon",
    "cosmic-osd",
)


def _has_graphical_polkit_agent() -> bool:
    try:
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit():
                continue
            try:
                comm = (entry / "comm").read_text(encoding="utf-8", errors="ignore").strip().lower()
            except OSError:
                continue
            if any(comm.startswith(a) for a in _POLKIT_AGENTS):
                return True
    except OSError:
        pass
    return False


def uinput_status() -> dict:
    p = Path("/dev/uinput")
    exists = p.exists()
    writable = exists and os.access(p, os.W_OK)
    return {
        "ready": bool(writable),
        "exists": bool(exists),
        "writable": bool(writable),
        "command": UINPUT_SETUP_CMD,
    }


def setup_uinput_permission() -> dict:
    """Installs a systemd uaccess rule for /dev/uinput (uses graphical polkit if running, else opens a terminal showing the exact command)."""
    if uinput_status()["ready"]:
        return {"ok": True, "uinput_ready": True, "message": "Virtual input (/dev/uinput) is already enabled"}

    root_script = (
        f"printf '%s\\n' '{UINPUT_UDEV_RULE}' > /etc/udev/rules.d/70-hyprlink-uinput.rules && "
        "printf 'uinput\\n' > /etc/modules-load.d/hyprlink-uinput.conf && "
        "modprobe uinput 2>/dev/null || true; "
        "udevadm control --reload-rules && "
        "udevadm trigger --sysname-match=uinput"
    )

    use_pkexec = bool(shutil.which("pkexec")) and _has_graphical_polkit_agent()
    if use_pkexec:
        try:
            proc = subprocess.run(
                ["pkexec", "sh", "-c", root_script],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=120,
                start_new_session=True,
                env=qc.wayland_env(),
            )
            if proc.returncode == 0:
                time.sleep(0.25)
                ready = uinput_status()["ready"]
                return {
                    "ok": ready,
                    "uinput_ready": ready,
                    "message": "Virtual mouse & keyboard enabled!" if ready else "Rule installed, waiting for udev",
                }
            if proc.returncode == 126:
                return {"ok": False, "uinput_ready": uinput_status()["ready"], "message": "Authentication cancelled"}
        except (OSError, subprocess.SubprocessError):
            pass

    # Open a terminal showing the exact command clearly before running sudo
    banner = (
        'printf "\\nHyprLink · Enable Virtual Mouse & Keyboard (/dev/uinput)\\n'
        '--------------------------------------------------------\\n'
        'Command to run:\\n\\n  %s\\n\\n" '
        + shlex.quote(UINPUT_SETUP_CMD)
        + "; "
        + UINPUT_SETUP_CMD
        + ' && { printf "\\nDone! /dev/uinput is now enabled.\\n"; sleep 1.2; }'
        + ' || { printf "\\nFailed or cancelled. Press Enter to close…"; read -r _; exit 1; }'
    )
    term_cmd = None
    for term, args in (
        ("kitty", ["--title", "HyprLink · Enable Virtual Input", "sh", "-c", banner]),
        ("foot", ["-T", "HyprLink · Enable Virtual Input", "sh", "-c", banner]),
        ("alacritty", ["-t", "HyprLink · Enable Virtual Input", "-e", "sh", "-c", banner]),
        ("wezterm", ["start", "--", "sh", "-c", banner]),
        ("ghostty", ["-e", "sh", "-c", banner]),
        ("xterm", ["-T", "HyprLink · Enable Virtual Input", "-e", "sh", "-c", banner]),
    ):
        if shutil.which(term):
            term_cmd = [term, *args]
            break
    if not term_cmd:
        return {
            "ok": False,
            "uinput_ready": False,
            "message": "No Polkit agent or terminal found — copy the command and run it in your shell",
        }
    try:
        subprocess.run(term_cmd, timeout=180, env=qc.wayland_env())
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "uinput_ready": uinput_status()["ready"], "message": f"Terminal setup failed: {exc}"}
    time.sleep(0.3)
    ready = uinput_status()["ready"]
    if ready:
        return {"ok": True, "uinput_ready": True, "message": "Virtual mouse & keyboard enabled!"}
    return {"ok": False, "uinput_ready": False, "message": "Permission not granted"}


def adb_pairing_services() -> list[dict]:
    """Discovers Android Wireless Debugging pairing endpoints via `adb mdns services`."""
    if not shutil.which("adb"):
        return []
    qc.run(["adb", "start-server"], timeout=3.0)
    mdns = qc.run(["adb", "mdns", "services"], timeout=2.5)
    if not mdns or mdns.returncode != 0:
        return []
    found: list[dict] = []
    seen: set[str] = set()
    for line in mdns.stdout.splitlines():
        if "_adb-tls-pairing._tcp" not in line:
            continue
        m = re.search(r"(\d+\.\d+\.\d+\.\d+:\d+)", line)
        if not m:
            continue
        addr = m.group(1)
        if addr in seen:
            continue
        seen.add(addr)
        name = line.split()[0] if line.split() else "Android"
        found.append({"address": addr, "name": name})
    return found


def pair_wireless_adb(host_port: str, code: str) -> dict:
    """Pairs an Android phone over Wireless ADB (`adb pair <ip:port> <code>`) and connects immediately."""
    if not shutil.which("adb"):
        return {"ok": False, "error": "adb is not installed (install android-tools)", "action_message": "adb is not installed"}
    addr = (host_port or "").strip()
    pin = re.sub(r"\s+", "", str(code or ""))
    if not re.match(r"^\d+\.\d+\.\d+\.\d+:\d+$", addr):
        return {"ok": False, "error": "Enter IP:Port (e.g. 192.168.1.42:37123)", "action_message": "Invalid IP:Port"}
    if not re.match(r"^\d{6}$", pin):
        return {"ok": False, "error": "Enter the 6-digit pairing code shown on your phone", "action_message": "Invalid 6-digit code"}
    qc.run(["adb", "start-server"], timeout=3.0)
    res = qc.run(["adb", "pair", addr, pin], timeout=12.0)
    out = ((res.stdout or "") + " " + (res.stderr or "")).strip() if res else ""
    if not res or res.returncode != 0 or "successfully paired" not in out.lower():
        msg = out[:160] or "ADB pairing failed — check code and IP:Port"
        return {"ok": False, "error": msg, "action_message": msg}
    ip_only = addr.split(":", 1)[0]
    serial = _connect_wireless_adb_sync(ip_only)
    if serial:
        return {**phone_status("Wireless ADB paired & connected!"), "ok": True, "adb_paired": True}
    return {**phone_status("Wireless ADB paired! Make sure Wireless Debugging stays on."), "ok": True, "adb_paired": True}


def phone_status(message: str = "") -> dict:
    st = _phone_state()
    app_recent = time.time() - st.get("last_seen", 0) < 45
    has_app_bat = app_recent and st.get("battery") is not None and int(st.get("battery", -1)) >= 0
    adb = _adb_device(include_battery=not has_app_bat)
    kde = next((d for d in kde_devices() if d["reachable"]), None)
    modes = [m for m, on in (("HyprLink", app_recent), ("ADB", bool(adb)), ("KDE Connect", bool(kde))) if on]
    battery = st.get("battery", -1) if has_app_bat else (adb.get("battery") if adb.get("battery") is not None else st.get("battery", -1))
    charging = bool(st.get("charging", False) if has_app_bat else adb.get("charging", st.get("charging", False)))
    if not has_app_bat and adb.get("battery") is not None:
        with _PHONE_LOCK:
            cur = _phone_state()
            if cur.get("battery") != adb["battery"] or bool(cur.get("charging", False)) != charging:
                cur["battery"] = adb["battery"]
                cur["charging"] = charging
                qc.write_json(_phone_path(), cur)
    return {
        "ok": True,
        "connected": bool(modes),
        "name": st.get("name") or adb.get("name") or (kde["name"] if kde else "") or "Smartphone",
        "ip": st.get("ip") or adb.get("ip", ""),
        "battery": battery if battery is not None else -1,
        "charging": charging,
        "connection_type": " · ".join(modes) or "Disconnected",
        "last_seen": st.get("last_seen", 0),
        "action_message": message,
        "ai_available": config.ai_available(),
        "ai_enabled": config.ai_enabled(),
        "adb_installed": bool(shutil.which("adb")),
        "scrcpy_installed": bool(shutil.which("scrcpy")),
        "adb_connected": bool(adb),
        "adb_serial": adb.get("serial", ""),
        "uinput_ready": uinput_status()["ready"],
        "uinput_command": UINPUT_SETUP_CMD,
    }


def phone_send_clipboard() -> dict:
    clip_text = read_clipboard()
    if not clip_text.strip():
        return phone_status("Clipboard is empty")
    _queue_push("pending_clipboard", clip_text)
    kde_push(text=clip_text)
    return phone_status("Clipboard sent")


def phone_share_file(path: str = "") -> dict:
    chosen = path.strip()
    if not chosen:
        for picker in (["zenity", "--file-selection", "--title=Send file to phone"], ["kdialog", "--getopenfilename", str(qc.HOME)]):
            if shutil.which(picker[0]):
                res = qc.run(picker, timeout=300)
                chosen = res.stdout.strip() if res and res.returncode == 0 else ""
                break
    src = Path(chosen).expanduser().resolve() if chosen else None
    if not src or not src.is_file():
        return phone_status("No file selected")
    file_id = secrets.token_urlsafe(12)
    with _PHONE_LOCK:
        st = _phone_state()
        shares = {k: v for k, v in st.get("shared_files", {}).items() if v.get("expires", 0) > time.time()}
        shares[file_id] = {"path": str(src), "expires": time.time() + 900}
        st["shared_files"] = shares
        st["pending_file"] = {"id": file_id, "name": src.name, "size": src.stat().st_size}
        qc.write_json(_phone_path(), st)
    adb = _adb_device()
    if adb.get("serial"):
        qc.run(["adb", "-s", adb["serial"], "push", str(src), f"/sdcard/Download/HyprLink/{src.name}"], timeout=60)
    return phone_status(f"Sending \"{src.name}\"")


def phone_ping() -> dict:
    _queue_push("pending_ping", int(time.time()))
    kde_push(ping="Find My Phone — ping from desktop")
    adb = _adb_device()
    if adb.get("serial"):
        qc.run(["adb", "-s", adb["serial"], "shell", "input", "keyevent", "KEYCODE_WAKEUP"])
        qc.run(["adb", "-s", adb["serial"], "shell", "cmd", "notification", "post", "-S", "bigtext", "-t", "HyprLink", "hyprlink_ping", "Ping from desktop"])
    return phone_status("Ping sent")


# ---------------------------------------------------------------------------
# Phone Notifications (Android -> Desktop), 2FA OTP & scrcpy App Launch
# ---------------------------------------------------------------------------
_NOTIF_LOCK = threading.Lock()
_NOTIF_RECENT: dict[str, float] = {}
_NOTIF_PROCS: dict[str, subprocess.Popen] = {}
_OTP_CONTEXT_RE = re.compile(
    r"(?:code|otp|tan|pin|passcode|token|verifizier|bestätig|sicherheit|login|anmeld|einmal|2fa|auth)",
    re.IGNORECASE,
)
_OTP_DIGITS_RE = re.compile(r"\b(\d{4,8}|\d{3}[-\s]\d{3})\b")


def _notifs_path() -> Path:
    return qc.runtime_path("phone-notifs.json")


def phone_notifications() -> list[dict]:
    items = qc.read_json(_notifs_path(), [])
    return items if isinstance(items, list) else []


def clear_phone_notifications() -> None:
    with _NOTIF_LOCK:
        qc.write_json(_notifs_path(), [])


def extract_otp(title: str, text: str) -> str:
    combined = f"{title} {text}".strip()
    if not _OTP_CONTEXT_RE.search(combined):
        return ""
    m = _OTP_DIGITS_RE.search(combined)
    return re.sub(r"[-\s]", "", m.group(1)) if m else ""


def _ensure_adb_serial() -> str:
    st = _phone_state()
    return _connect_wireless_adb_sync(str(st.get("ip") or ""))


def launch_scrcpy(package: str = "", app_name: str = "", *, open_via_phone: bool = False) -> dict:
    if not shutil.which("scrcpy"):
        qc.notify("scrcpy not installed", "Install scrcpy to mirror your phone screen.")
        return {"ok": False, "error": "scrcpy is not installed"}

    serial = _ensure_adb_serial()
    if not serial:
        qc.notify("ADB not connected", "Enable Wireless Debugging or pair Wireless ADB in HyprLink.")
        return {
            "ok": False,
            "adb_missing": True,
            "error": "ADB not connected — pair Wireless ADB or authorize once via USB",
            "action_message": "ADB not connected — pair Wireless ADB or authorize via USB",
        }

    pkg = (package or "").strip()
    label = (app_name or pkg or "Phone").strip()
    title = f"HyprLink · {label}"
    env = qc.wayland_env()

    if pkg and not open_via_phone:
        open_app_script = (
            'adb -s "$1" shell input keyevent KEYCODE_WAKEUP >/dev/null 2>&1; '
            'scrcpy -s "$1" --window-title="$2" --start-app="$3" --stay-awake && exit 0; '
            'adb -s "$1" shell monkey -p "$3" -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1; '
            'exec scrcpy -s "$1" --window-title="$2" --stay-awake'
        )
        subprocess.Popen(
            ["sh", "-c", open_app_script, "_", serial, title, pkg],
            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    elif open_via_phone:
        wake_mirror = (
            'adb -s "$1" shell input keyevent KEYCODE_WAKEUP >/dev/null 2>&1; '
            'exec scrcpy -s "$1" --window-title="$2" --stay-awake'
        )
        subprocess.Popen(
            ["sh", "-c", wake_mirror, "_", serial, title],
            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    else:
        subprocess.Popen(
            ["scrcpy", "-s", serial, f"--window-title={title}", "--stay-awake"],
            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )

    return phone_status(f"Opening {label} via scrcpy")


_ACTION_COND = threading.Condition()
_PHONE_ACTION_QUEUE: list[dict] = []
_ACTION_WAITERS = 0


def _enqueue_phone_command(cmd: dict, fallback_key: str = "", fallback_val=None) -> None:
    with _ACTION_COND:
        has_waiter = _ACTION_WAITERS > 0
        if has_waiter:
            _PHONE_ACTION_QUEUE.append(cmd)
            if len(_PHONE_ACTION_QUEUE) > 32:
                del _PHONE_ACTION_QUEUE[:-32]
            _ACTION_COND.notify_all()
    if fallback_key and not has_waiter:
        _queue_push(fallback_key, fallback_val)


def wait_phone_commands(timeout: float = 25.0) -> list[dict]:
    global _ACTION_WAITERS
    wait_s = max(1.0, min(30.0, float(timeout)))
    with _ACTION_COND:
        _ACTION_WAITERS += 1
        try:
            if not _PHONE_ACTION_QUEUE:
                _ACTION_COND.wait(timeout=wait_s)
            cmds = list(_PHONE_ACTION_QUEUE)
            _PHONE_ACTION_QUEUE.clear()
            return cmds
        finally:
            _ACTION_WAITERS = max(0, _ACTION_WAITERS - 1)


def queue_phone_open(key: str, package: str = "") -> bool:
    with _ACTION_COND:
        has_listener = _ACTION_WAITERS > 0
    if not key.strip() or not has_listener:
        return False
    _enqueue_phone_command({"type": "open", "key": key.strip(), "package": package.strip()})
    return True


def queue_phone_reply(key: str, text: str) -> dict:
    if not key.strip() or not text.strip():
        return {"ok": False, "error": "key and text are required"}
    payload = {"key": key.strip(), "text": text.strip()}
    _enqueue_phone_command({"type": "reply", **payload}, "pending_reply", payload)
    return {"ok": True}


def queue_phone_action(key: str, index: int) -> dict:
    if not key.strip() or index < 0:
        return {"ok": False, "error": "key and valid index are required"}
    payload = {"key": key.strip(), "index": int(index)}
    _enqueue_phone_command({"type": "action", **payload}, "pending_notif_action", payload)
    return {"ok": True}


def queue_phone_dismiss(key: str) -> dict:
    if not key.strip():
        return {"ok": False, "error": "key is required"}
    _enqueue_phone_command({"type": "dismiss", "key": key.strip()}, "pending_dismiss", key.strip())
    return {"ok": True}


def _prompt_reply_text(app_name: str, header: str) -> str:
    qml_bin = shutil.which("qml6") or shutil.which("qml")
    qml_dir = Path(__file__).resolve().parent / "qml"
    reply_qml = qml_dir / "ReplyPopup.qml"
    if qml_bin and reply_qml.is_file():
        from . import theme as theme_mod

        env = qc.wayland_env()
        env["QT_QUICK_CONTROLS_STYLE"] = "Basic"
        cmd = [
            qml_bin,
            "-I", str(qml_dir),
            "--qwindowtitle", f"Reply ({app_name})",
            str(reply_qml),
            "--",
            f"--app={app_name}",
            f"--header={header}",
            f"--theme={json.dumps(theme_mod.resolve_theme(), separators=(',', ':'))}",
        ]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=120, env=env)
            combined = f"{res.stdout}\n{res.stderr}"
            for line in combined.splitlines():
                idx = line.find("HYPRLINK_REPLY:")
                if idx >= 0:
                    return urllib.parse.unquote(line[idx + len("HYPRLINK_REPLY:"):]).strip()
            return ""
        except (OSError, subprocess.SubprocessError):
            pass
    if shutil.which("rofi"):
        res = qc.run(["rofi", "-dmenu", "-p", f"Reply ({app_name})", "-lines", "0"], input="", timeout=120)
        return res.stdout.strip() if res and res.returncode == 0 else ""
    if shutil.which("kdialog"):
        res = qc.run(["kdialog", "--inputbox", header, "--title", f"Reply ({app_name})"], timeout=120)
        return res.stdout.strip() if res and res.returncode == 0 else ""
    if shutil.which("zenity"):
        res = qc.run(["zenity", "--entry", f"--title=Reply ({app_name})", f"--text={header}"], timeout=120)
        return res.stdout.strip() if res and res.returncode == 0 else ""
    return ""


def handle_phone_notification(payload: dict) -> dict:
    key = str(payload.get("key") or secrets.token_hex(6)).strip()
    pkg = str(payload.get("package") or "").strip()
    app_name = str(payload.get("app_name") or pkg or "Smartphone").strip()[:60]
    title = str(payload.get("title") or "").strip()[:160]
    text = str(payload.get("text") or "").strip()[:600]
    can_reply = bool(payload.get("can_reply", False))
    reply_title = str(payload.get("reply_title") or "Reply").strip()[:40]
    otp = str(payload.get("otp") or "").strip() or extract_otp(title, text)
    raw_actions = payload.get("actions") if isinstance(payload.get("actions"), list) else []
    actions: list[dict] = []
    for item in raw_actions:
        if isinstance(item, dict) and str(item.get("title") or "").strip():
            try:
                idx = int(item.get("index", -1))
            except (TypeError, ValueError):
                continue
            if idx >= 0:
                actions.append({"index": idx, "title": str(item["title"]).strip()[:48]})
    actions = actions[:5]
    if not title and not text:
        return {"ok": True, "ignored": True}

    sig = f"{pkg}|{title}|{text}"
    now = time.monotonic()
    with _NOTIF_LOCK:
        # Prune old dedup entries
        stale = [k for k, ts in _NOTIF_RECENT.items() if now - ts > 15.0]
        for k in stale:
            _NOTIF_RECENT.pop(k, None)
        prev_ts = _NOTIF_RECENT.get(sig)
        if prev_ts is not None and now - prev_ts < 5.0:
            return {"ok": True, "deduplicated": True, "otp": otp}
        _NOTIF_RECENT[sig] = now

        entry = {
            "key": key,
            "package": pkg,
            "app_name": app_name,
            "title": title,
            "text": text,
            "otp": otp,
            "can_reply": can_reply,
            "actions": actions,
            "time": time.strftime("%H:%M"),
            "ts": time.time(),
        }
        items = [x for x in phone_notifications() if x.get("key") != key]
        items.insert(0, entry)
        qc.write_json(_notifs_path(), items[:20])

    def _show_interactive() -> None:
        if not shutil.which("notify-send"):
            return
        header = f"{app_name}: {title}" if title and title.lower() != app_name.lower() else (title or app_name)
        body = text or title
        if otp:
            body = f"{body}\n2FA Code: {otp}"

        cmd = [
            "notify-send", "-a", "HyprLink", "-i", "phone", "--wait",
            "-h", f"string:x-hyprlink-key:{key}",
            "--action=default=Open on PC",
        ]
        if can_reply:
            clean_reply = reply_title.lstrip("↩↪ ").strip() or "Reply"
            cmd += [
                "-h", f"string:x-hyprlink-reply-key:{key}",
                "-h", f"string:x-hyprlink-reply-app:{app_name}",
                f"--action=reply={clean_reply}",
            ]
        for act in actions:
            cmd += [f"--action=act_{act['index']}={act['title']}"]
        if otp:
            cmd += [f"--action=copy=Copy code {otp}"]
        cmd += ["--action=dismiss=Dismiss on phone"]
        cmd += ["--", header[:120], body[:460]]
        proc: subprocess.Popen | None = None
        try:
            with _NOTIF_LOCK:
                old = _NOTIF_PROCS.pop(key, None)
            if old is not None and old.poll() is None:
                try:
                    old.terminate()
                except OSError:
                    pass
            proc = subprocess.Popen(
                cmd, env=qc.wayland_env(),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            with _NOTIF_LOCK:
                _NOTIF_PROCS[key] = proc
            stdout, _ = proc.communicate(timeout=90)
            chosen = (stdout or "").strip()
        except (OSError, subprocess.SubprocessError):
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                except OSError:
                    pass
            return
        finally:
            with _NOTIF_LOCK:
                if proc is not None and _NOTIF_PROCS.get(key) is proc:
                    _NOTIF_PROCS.pop(key, None)

        if chosen in ("default", "open"):
            opened_exact = queue_phone_open(key, pkg)
            launch_scrcpy(pkg, app_name, open_via_phone=opened_exact)
        elif chosen == "copy" and otp:
            write_clipboard(otp)
            qc.notify("2FA code copied", f"Code {otp} copied to clipboard.")
        elif chosen == "reply" and can_reply:
            reply_text = _prompt_reply_text(app_name, header)
            if reply_text:
                queue_phone_reply(key, reply_text)
                qc.notify("Reply sent", f"To {app_name}: {reply_text[:120]}")
        elif chosen.startswith("act_"):
            try:
                idx = int(chosen[4:])
            except ValueError:
                return
            label = next((a["title"] for a in actions if a["index"] == idx), "Action")
            queue_phone_action(key, idx)
            qc.notify(app_name, f"Triggered: {label}")
        elif chosen == "dismiss":
            queue_phone_dismiss(key)

    if not config.phone_notifications_enabled():
        return {"ok": True, "muted": True, "otp": otp}

    threading.Thread(target=_show_interactive, daemon=True).start()
    return {"ok": True, "otp": otp}


# ---------------------------------------------------------------------------
# Remote file access (vault protected)
# ---------------------------------------------------------------------------
_BLOCKED_PARTS = {
    ".ssh", ".gnupg", ".password-store", ".codex", ".aws", ".kube", ".docker", ".pki", "keyrings",
    "quickshell-ai", "hyprlink", ".git-credentials", ".netrc", "google-chrome", "chromium", "BraveSoftware", ".mozilla",
}


def safe_user_path(raw: str) -> Path | None:
    try:
        path = Path(raw).expanduser().resolve()
    except (OSError, ValueError):
        return None
    if not path.is_relative_to(qc.HOME.resolve()):
        return None
    if any(part in _BLOCKED_PARTS for part in path.relative_to(qc.HOME.resolve()).parts):
        return None
    return path


def list_directory(raw_dir: str = "") -> dict:
    shared = config.shared_dir()
    shared.mkdir(parents=True, exist_ok=True)
    target = safe_user_path(raw_dir) if raw_dir else shared
    if not target or not target.is_dir():
        target = shared
    entries = []
    for p in sorted(target.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))[:300]:
        if p.name.startswith("."):
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        entries.append({"name": p.name, "path": str(p), "is_dir": p.is_dir(), "size": st.st_size if p.is_file() else 0, "mtime": int(st.st_mtime)})
    parent = target.parent if target != qc.HOME else qc.HOME
    return {
        "ok": True,
        "dir": str(target),
        "parent": str(parent),
        "shared_dir": str(shared),
        "directories": [e for e in entries if e["is_dir"]],
        "files": [e for e in entries if not e["is_dir"]],
    }


def save_incoming_file(filename: str, data: bytes) -> Path:
    shared = config.shared_dir()
    shared.mkdir(parents=True, exist_ok=True)
    name = qc.sanitize_filename(filename, f"upload_{int(time.time())}.bin")
    dest = shared / name
    if dest.exists():
        dest = shared / f"{dest.stem}_{int(time.time())}{dest.suffix}"
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    return dest


def xdg_open(target: str) -> None:
    subprocess.Popen(["xdg-open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=qc.wayland_env(), start_new_session=True)


def theme_palette() -> dict:
    from . import theme as theme_mod
    return theme_mod.resolve_theme()


def json_dumps(data) -> bytes:
    return json.dumps(data, ensure_ascii=False).encode("utf-8")
