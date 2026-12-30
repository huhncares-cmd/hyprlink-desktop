"""Which keys type a character with the keyboard layout of the desktop.

/dev/uinput only knows key positions. What a position means is decided by the layout: the key that is
Z on an American keyboard is Y on a German one, and ä does not exist on the former at all. libxkbcommon,
the library every Wayland desktop uses for this, is asked through ctypes.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import re
import threading
import time
import unicodedata

from .. import common as qc

DEVICE = "hyprlink-remote-input"  # name of our virtual keyboard in Hyprland
LEFT_SHIFT = 42
_EVDEV_OFFSET = 8  # XKB counts evdev key codes from 8
_LEVEL3_SHIFT = 0xFE03  # keysym of AltGr
_ALT_GR = 100
# The number pad has symbols of its own: Ctrl with its "/" is not the shortcut Ctrl+/.
_NUMBER_PAD = frozenset({55, *range(71, 84), 96, 98, 117, 118, 121})
# Dead keys wait for the next letter: keysym -> the accent it adds.
_DEAD = {
    0xFE50: "\u0300", 0xFE51: "\u0301", 0xFE52: "\u0302", 0xFE53: "\u0303", 0xFE54: "\u0304", 0xFE55: "\u0306",
    0xFE56: "\u0307", 0xFE57: "\u0308", 0xFE58: "\u030a", 0xFE59: "\u030b", 0xFE5A: "\u030c", 0xFE5B: "\u0327",
    0xFE5C: "\u0328",
}
# Pressed together with the space bar a dead key types the accent alone.
_ACCENTS = {"`": "\u0300", "´": "\u0301", "^": "\u0302", "~": "\u0303", "¨": "\u0308", "°": "\u030a"}

Stroke = tuple[int, tuple[int, ...]]  # (key code, codes of the modifiers held down)


class _Names(ctypes.Structure):
    _fields_ = [(name, ctypes.c_char_p) for name in ("rules", "model", "layout", "variant", "options")]


def _library():
    path = ctypes.util.find_library("xkbcommon") or "libxkbcommon.so.0"
    lib = ctypes.CDLL(path)
    ptr, u32 = ctypes.c_void_p, ctypes.c_uint32
    for name, result, args in (
        ("xkb_context_new", ptr, [ctypes.c_int]),
        ("xkb_context_unref", None, [ptr]),
        ("xkb_keymap_new_from_names", ptr, [ptr, ctypes.POINTER(_Names), ctypes.c_int]),
        ("xkb_keymap_unref", None, [ptr]),
        ("xkb_keymap_num_layouts", u32, [ptr]),
        ("xkb_keymap_min_keycode", u32, [ptr]),
        ("xkb_keymap_max_keycode", u32, [ptr]),
        ("xkb_keymap_mod_get_index", u32, [ptr, ctypes.c_char_p]),
        ("xkb_keymap_num_levels_for_key", u32, [ptr, u32, u32]),
        ("xkb_keymap_key_get_syms_by_level", ctypes.c_int, [ptr, u32, u32, u32, ctypes.POINTER(ctypes.POINTER(u32))]),
        ("xkb_keymap_key_get_mods_for_level", ctypes.c_size_t, [ptr, u32, u32, u32, ctypes.POINTER(u32), ctypes.c_size_t]),
        ("xkb_keysym_to_utf32", u32, [u32]),
    ):
        fn = getattr(lib, name)
        fn.restype, fn.argtypes = result, args
    return lib


def _read_keymap(lib, keymap, group: int) -> dict[str, list[Stroke]]:
    first, last = lib.xkb_keymap_min_keycode(keymap), min(lib.xkb_keymap_max_keycode(keymap), 255)
    group = group if 0 <= group < lib.xkb_keymap_num_layouts(keymap) else 0
    shift, level3 = (1 << lib.xkb_keymap_mod_get_index(keymap, name) for name in (b"Shift", b"Mod5"))

    def symbols(key: int, level: int) -> int:
        found = ctypes.POINTER(ctypes.c_uint32)()
        return found[0] if lib.xkb_keymap_key_get_syms_by_level(keymap, key, group, level, ctypes.byref(found)) == 1 else 0

    altgr = next((k - _EVDEV_OFFSET for k in (_ALT_GR + _EVDEV_OFFSET, *range(first, last + 1)) if symbols(k, 0) == _LEVEL3_SHIFT), 0)
    held = {0: (), shift: (LEFT_SHIFT,)}
    if altgr:
        held |= {level3: (altgr,), shift | level3: (LEFT_SHIFT, altgr)}
    chars: dict[str, Stroke] = {}
    dead: dict[str, Stroke] = {}
    for key in range(first, last + 1):
        if key - _EVDEV_OFFSET in _NUMBER_PAD:
            continue
        for level in range(lib.xkb_keymap_num_levels_for_key(keymap, key, group)):
            symbol = symbols(key, level)
            if not symbol:
                continue
            masks = (ctypes.c_uint32 * 8)()
            count = lib.xkb_keymap_key_get_mods_for_level(keymap, key, group, level, masks, 8)
            usable = [held[m] for m in masks[:count] if m in held]
            if not usable:
                continue
            stroke = (key - _EVDEV_OFFSET, min(usable, key=len))
            code = lib.xkb_keysym_to_utf32(symbol)
            known, name = (dead, _DEAD[symbol]) if symbol in _DEAD else (chars, chr(code) if code >= 32 and code != 127 else "")
            # Several keys can type the same character: the one with the fewest modifiers wins.
            if name and (name not in known or len(known[name][1]) > len(stroke[1])):
                known[name] = stroke
    table = {char: [stroke] for char, stroke in chars.items()}
    for char, accent in _ACCENTS.items():
        if char not in table and accent in dead and " " in chars:
            table[char] = [dead[accent], chars[" "]]
    for accent, stroke in dead.items():
        for letter in [c for c in chars if c.isalpha()]:
            composed = unicodedata.normalize("NFC", letter + accent)
            if len(composed) == 1 and composed not in table:
                table[composed] = [stroke, chars[letter]]
    return table


def build(layout: str, variant: str = "", options: str = "", model: str = "", rules: str = "", group: int = 0) -> dict[str, list[Stroke]]:
    """character -> key strokes for an XKB layout. Empty without libxkbcommon or with an unknown layout."""
    try:
        lib = _library()
    except (OSError, AttributeError):
        return {}
    context = lib.xkb_context_new(0)
    if not context:
        return {}
    try:
        names = _Names(*(v.encode() for v in (rules or "evdev", model or "pc105", layout or "us", variant, options)))
        keymap = lib.xkb_keymap_new_from_names(context, ctypes.byref(names), 0)
        if not keymap:
            return {}
        try:
            return _read_keymap(lib, keymap, group)
        finally:
            lib.xkb_keymap_unref(keymap)
    finally:
        lib.xkb_context_unref(context)


def _desktop_layout() -> tuple:
    """(layout, variant, options, model, rules, group) as the desktop uses it for our virtual keyboard."""
    keyboards = (qc.hypr_json("devices") or {}).get("keyboards") or []
    ours = next((k for k in keyboards if k.get("name") == DEVICE), None) or next((k for k in keyboards if k.get("main")), None)
    if ours:
        return (*(str(ours.get(key) or "") for key in ("layout", "variant", "options", "model", "rules")), int(ours.get("active_layout_index") or 0))
    if os.environ.get("XKB_DEFAULT_LAYOUT"):
        return (*(os.environ.get(f"XKB_DEFAULT_{key}", "") for key in ("LAYOUT", "VARIANT", "OPTIONS", "MODEL", "RULES")), 0)
    res = qc.run(["localectl", "status"])
    found = dict(re.findall(r"X11 (Layout|Variant|Options|Model): (\S+)", res.stdout)) if res and res.returncode == 0 else {}
    return (*(found.get(key, "") for key in ("Layout", "Variant", "Options", "Model")), "", 0)


_LOCK = threading.Lock()
_CHECK_EVERY_S = 3.0  # the layout can be switched at any time
_checked = 0.0
_layout: tuple | None = None
_table: dict[str, list[Stroke]] = {}


def table() -> dict[str, list[Stroke]]:
    """character -> key strokes for the layout in use right now."""
    global _checked, _layout, _table
    with _LOCK:
        now = time.monotonic()
        if _layout is None or now - _checked > _CHECK_EVERY_S:
            _checked = now
            layout = _desktop_layout()
            if layout != _layout:
                _layout, _table = layout, build(*layout)
        return _table
