"""Virtual input (/dev/uinput) mouse, keyboard, and udev permission setup."""

from __future__ import annotations

import fcntl
import math
import os
import shlex
import shutil
import struct
import subprocess
import threading
import time
import unicodedata
from pathlib import Path

from .. import common as qc
from ..i18n import tr, tr_pc
from . import keymap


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
    MODIFIERS = frozenset({"ctrl", "lctrl", "shift", "lshift", "alt", "lalt", "super", "meta", "win"})
    SHIFTED = dict(zip('!@#$%^&*()_+{}|:"<>?~', "1234567890-=[]\\;',./`"))

    def __init__(self) -> None:
        self._fd: int | None = None
        self._lock = threading.Lock()
        self._rem = [0.0, 0.0, 0.0, 0.0]

    def _close_fd(self, fd: int | None) -> None:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass

    def _open(self) -> int | None:
        if self._fd is not None:
            return self._fd
        fd: int | None = None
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
            self._close_fd(fd)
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
            self._close_fd(self._fd)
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
        if not (math.isfinite(a) and math.isfinite(b)):
            return False
        limit = 200.0 if ia >= 2 else 2000.0
        a = max(-limit, min(limit, float(a)))
        b = max(-limit, min(limit, float(b)))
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

    def _strokes(self, key: str, *, shortcut: bool = False) -> list[keymap.Stroke]:
        """The keys that type `key` with the layout of the desktop; without one, positions of the US layout."""
        name = key.strip().lower() if len(key.strip()) > 1 else key.lower()
        char = {"minus": "-", "equal": "=", "space": " "}.get(name, key)
        # Shortcuts with a digit mean the key in the number row, also where digits need Shift (French).
        if len(char) == 1 and not (shortcut and char.isdigit()):
            found = keymap.table().get(char)
            if found:
                return found
        if key in self.SHIFTED:
            return [(self.KEYS[self.SHIFTED[key]], (keymap.LEFT_SHIFT,))]
        code = self.KEYS.get(name)
        if code is None:
            return []
        return [(code, (keymap.LEFT_SHIFT,) if len(key) == 1 and key.isupper() else ())]

    def key(self, key: str, modifiers: list[str] | None = None) -> bool:
        mods = [m.strip().lower() for m in modifiers or [] if m.strip()]
        held = [self.KEYS[m] for m in dict.fromkeys(mods) if m in self.MODIFIERS and m in self.KEYS]
        strokes = self._strokes(key, shortcut=bool(held))
        return bool(strokes) and all([self._stroke(code, [*held, *(m for m in own if m not in held)]) for code, own in strokes])

    def _stroke(self, code: int, mod_codes: list[int]) -> bool:
        with self._lock:
            ok = self._emit([(self.EV_KEY, m, 1) for m in mod_codes]) if mod_codes else True
            ok = self._emit([(self.EV_KEY, code, 1)]) and ok
            time.sleep(0.01)
            ok = self._emit([(self.EV_KEY, code, 0)]) and ok
            if mod_codes:
                ok = self._emit([(self.EV_KEY, m, 0) for m in reversed(mod_codes)]) and ok
            return ok

    MAX_TYPE_LEN = 2048

    def type_text(self, text: str) -> bool:
        text = unicodedata.normalize("NFC", text.replace("\r\n", "\n"))[: self.MAX_TYPE_LEN]
        names = {"\n": "enter", "\t": "tab"}
        ok = True
        missing = ""  # characters no key has, such as emoji
        for ch in text:
            if ch not in names and not self._strokes(ch):
                missing += ch
                continue
            ok = self._type_without_keys(missing) and ok
            missing = ""
            ok = self.key(names.get(ch, ch)) and ok
            time.sleep(0.005)
        return self._type_without_keys(missing) and ok

    @staticmethod
    def _type_without_keys(text: str) -> bool:
        """wtype brings a layout of its own that has exactly these characters."""
        if not text:
            return True
        res = qc.run(["wtype", "-"], input=text, timeout=5)
        return bool(res and res.returncode == 0)


UINPUT = UInput()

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
    uid = os.getuid()
    try:
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit():
                continue
            try:
                if entry.stat().st_uid != uid:
                    continue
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
    """Installs a systemd uaccess rule for /dev/uinput (uses graphical polkit if running, else opens a terminal)."""
    if uinput_status()["ready"]:
        return {"ok": True, "uinput_ready": True, "message": tr("Mouse and keyboard control is allowed")}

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
                    "message": tr("Mouse and keyboard control is allowed") if ready else tr("Almost done, this takes a moment"),
                }
            if proc.returncode == 126:
                return {"ok": False, "uinput_ready": uinput_status()["ready"], "message": tr("Cancelled. Nothing was changed.")}
        except (OSError, subprocess.SubprocessError):
            pass

    banner = (
        'printf "\\nHyprLink: allow mouse and keyboard control (/dev/uinput)\\n'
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
        ("kitty", ["--title", tr_pc("HyprLink: mouse and keyboard control"), "sh", "-c", banner]),
        ("foot", ["-T", tr_pc("HyprLink: mouse and keyboard control"), "sh", "-c", banner]),
        ("alacritty", ["-t", tr_pc("HyprLink: mouse and keyboard control"), "-e", "sh", "-c", banner]),
        ("wezterm", ["start", "--", "sh", "-c", banner]),
        ("ghostty", ["-e", "sh", "-c", banner]),
        ("xterm", ["-T", tr_pc("HyprLink: mouse and keyboard control"), "-e", "sh", "-c", banner]),
    ):
        if shutil.which(term):
            term_cmd = [term, *args]
            break
    if not term_cmd:
        return {
            "ok": False,
            "uinput_ready": False,
            "message": tr("Couldn't open a password prompt. Run this in a terminal: {command}", command=UINPUT_SETUP_CMD),
        }
    try:
        subprocess.run(term_cmd, timeout=180, env=qc.wayland_env())
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "uinput_ready": uinput_status()["ready"], "message": tr("Setup failed: {error}", error=exc)}
    time.sleep(0.3)
    ready = uinput_status()["ready"]
    if ready:
        return {"ok": True, "uinput_ready": True, "message": tr("Mouse and keyboard control is allowed")}
    return {"ok": False, "uinput_ready": False, "message": tr("Not allowed. Nothing was changed.")}
