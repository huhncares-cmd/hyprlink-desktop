"""Live 3-tier desktop theme resolver for the Qt6/QML HyprLink desktop app.

Resolution priority:
  1. Quickshell / wallpaper dynamic palette (`config.palette_path()` or `~/.config/quickshell/palette.json`)
  2. Popular Linux rice generators: `pywal` (`~/.cache/wal/colors.json`), `matugen`, or KDE `kdeglobals`
  3. XDG Desktop Portal (`org.freedesktop.portal.Settings`: `color-scheme` + `accent-color`)
  4. HyprLink's own colours

Only one colour (the seed) is taken from the system. `material.py` computes all others from it,
the same way the phone app does, so both always match.
"""

from __future__ import annotations

import colorsys
import configparser
import json
import re
import subprocess

from . import config, material

_HEX_RE = re.compile(r"^#?[0-9a-fA-F]{6}$")


def _norm_hex(raw: str | None) -> str | None:
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip()
    if _HEX_RE.match(s):
        return s if s.startswith("#") else f"#{s}"
    return None


def _hex_to_hls(hex_col: str) -> tuple[float, float, float]:
    h = hex_col.lstrip("#")
    r, g, b = int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0
    return colorsys.rgb_to_hls(r, g, b)


def _derive_palette(accent_hex: str, *, dark: bool = True, source: str = "system") -> dict:
    return {
        "mode": "dark" if dark else "light",
        "isDark": dark,
        "source": source,
        **material.palette(accent_hex.lower(), dark=dark),
    }


def _try_quickshell_palette() -> dict | None:
    candidates = []
    cfg_p = config.palette_path()
    if cfg_p:
        candidates.append(cfg_p)
    default_qs = config.XDG_CONFIG_HOME / "quickshell" / "palette.json"
    if default_qs not in candidates:
        candidates.append(default_qs)
    for path in candidates:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        seed = _norm_hex(data.get("seed")) or _norm_hex(data.get("accent"))
        if not seed:
            continue
        background = _norm_hex(data.get("surface")) or _norm_hex(data.get("bgBase"))
        dark = background is None or _hex_to_hls(background)[1] < 0.5
        pal = _derive_palette(seed, dark=dark, source="Quickshell")
        # Colours the shell wrote itself win, so both look the same even if it uses its own maths.
        pal.update({role: col for role in pal if (col := _norm_hex(data.get(role)))})
        pal["mode"] = str(data.get("mode") or pal["mode"])
        return pal
    return None


def _try_pywal_palette() -> dict | None:
    wal = config.HOME / ".cache" / "wal" / "colors.json"
    if not wal.is_file():
        return None
    try:
        data = json.loads(wal.read_text(encoding="utf-8"))
        special = data.get("special") or {}
        colors = data.get("colors") or {}
        bg = _norm_hex(special.get("background"))
        accent = _norm_hex(colors.get("color4")) or _norm_hex(colors.get("color2"))
        if not (bg and accent):
            return None
        _, bg_l, _ = _hex_to_hls(bg)
        return _derive_palette(accent, dark=bg_l < 0.5, source="pywal")
    except (OSError, ValueError):
        return None


def _try_kdeglobals_palette() -> dict | None:
    kde = config.XDG_CONFIG_HOME / "kdeglobals"
    if not kde.is_file():
        return None
    cp = configparser.ConfigParser(interpolation=None)
    try:
        cp.read(kde, encoding="utf-8")
    except Exception:
        return None

    def _rgb_to_hex(raw: str | None) -> str | None:
        if not raw:
            return None
        parts = [p.strip() for p in raw.split(",")]
        if len(parts) >= 3 and all(p.isdigit() for p in parts[:3]):
            r, g, b = (max(0, min(255, int(p))) for p in parts[:3])
            return f"#{r:02x}{g:02x}{b:02x}"
        return None

    accent = _rgb_to_hex(cp.get("General", "AccentColor", fallback="")) or _rgb_to_hex(
        cp.get("Colors:Selection", "BackgroundNormal", fallback="")
    )
    bg = _rgb_to_hex(cp.get("Colors:Window", "BackgroundNormal", fallback=""))
    if not accent:
        return None
    dark = True
    if bg:
        _, bg_l, _ = _hex_to_hls(bg)
        dark = bg_l < 0.5
    return _derive_palette(accent, dark=dark, source="KDE")


def _try_xdg_portal_palette() -> dict | None:
    """Queries org.freedesktop.portal.Settings for color-scheme and accent-color."""
    try:
        proc = subprocess.run(
            [
                "gdbus",
                "call",
                "--session",
                "--dest",
                "org.freedesktop.portal.Desktop",
                "--object-path",
                "/org/freedesktop/portal/desktop",
                "--method",
                "org.freedesktop.portal.Settings.ReadAll",
                "['org.freedesktop.appearance']",
            ],
            capture_output=True,
            text=True,
            timeout=1.5,
        )
        if proc.returncode != 0 or not proc.stdout:
            return None
        out = proc.stdout
        dark = True
        m_scheme = re.search(r"'color-scheme':\s*<uint32\s+(\d+)>", out)
        if m_scheme:
            # 1 = prefer dark, 2 = prefer light, 0 = no preference
            dark = int(m_scheme.group(1)) != 2
        accent = material.DEFAULT_SEED
        m_acc = re.search(r"'accent-color':\s*<\(([\d.]+),\s*([\d.]+),\s*([\d.]+)\)>", out)
        if m_acc:
            r, g, b = (max(0, min(255, int(round(float(m_acc.group(i)) * 255)))) for i in (1, 2, 3))
            accent = f"#{r:02x}{g:02x}{b:02x}"
        return _derive_palette(accent, dark=dark, source="System settings")
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def resolve_theme() -> dict:
    """Returns the resolved live UI theme dictionary."""
    if not config.theme_sync_enabled():
        pal = {
            **config.DEFAULT_PALETTE,
            "isDark": True,
            "mode": "default",
            "source": "HyprLink colours",
        }
    else:
        pal = (
            _try_quickshell_palette()
            or _try_pywal_palette()
            or _try_kdeglobals_palette()
            or _try_xdg_portal_palette()
            or {**config.DEFAULT_PALETTE, "isDark": True, "source": "HyprLink colours"}
        )
    return pal
