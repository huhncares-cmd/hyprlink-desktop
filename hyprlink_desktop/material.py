"""Material 3 colour roles from one seed colour (tonal spot scheme), without dependencies.

Android builds its colours with `ColorScheme.fromSeed`. The desktop app and Quickshell use the
same maths, so phone and PC show the same colours for the same wallpaper. The colour space is
CAM16 with the default viewing conditions of Google's material-color-utilities.
"""

from __future__ import annotations

import math
from functools import lru_cache

_WHITE = (95.047, 100.0, 108.883)
_TO_XYZ = ((0.41233895, 0.35762064, 0.18051042), (0.2126, 0.7152, 0.0722), (0.01932141, 0.11916382, 0.95034478))
_TO_RGB = (
    (3.2413774792388685, -1.5376652402851851, -0.49885366846268053),
    (-0.9691452513005321, 1.8758853451067872, 0.04156585616912061),
    (0.05562093689691305, -0.20395524564742123, 1.0571799111220335),
)
_TO_CONE = ((0.401288, 0.650173, -0.051461), (-0.250268, 1.204414, 0.045854), (-0.002079, 0.048952, 0.953127))
_FROM_CONE = (
    (1.8620678, -1.0112547, 0.14918678),
    (0.38752654, 0.62144744, -0.00897398),
    (-0.01584150, -0.03412294, 1.0499644),
)


def _mul(m, v):
    return tuple(row[0] * v[0] + row[1] * v[1] + row[2] * v[2] for row in m)


def _y_from_tone(tone: float) -> float:
    fy = (tone + 16.0) / 116.0
    return 100.0 * (fy**3 if fy**3 > 216.0 / 24389.0 else (116.0 * fy - 16.0) / (24389.0 / 27.0))


# Viewing conditions: average surround, D65, background tone 50.
_LA = (200.0 / math.pi) * _y_from_tone(50.0) / 100.0
_K = 1.0 / (5.0 * _LA + 1.0)
_FL = 0.2 * _K**4 * (5.0 * _LA) + 0.1 * (1.0 - _K**4) ** 2 * (5.0 * _LA) ** (1.0 / 3.0)
_N = _y_from_tone(50.0) / _WHITE[1]
_Z = 1.48 + math.sqrt(_N)
_NBB = 0.725 / _N**0.2
_C, _NC = 0.69, 1.0
_D = max(0.0, min(1.0, 1.0 - (1.0 / 3.6) * math.exp((-_LA - 42.0) / 92.0)))
_RGB_D = tuple(_D * (100.0 / w) + 1.0 - _D for w in _mul(_TO_CONE, _WHITE))


def _adapt(c: float) -> float:
    f = (_FL * abs(c) / 100.0) ** 0.42
    return math.copysign(400.0 * f / (f + 27.13), c)


_RGB_A = tuple(_adapt(d * w) for d, w in zip(_RGB_D, _mul(_TO_CONE, _WHITE)))
_AW = (2.0 * _RGB_A[0] + _RGB_A[1] + 0.05 * _RGB_A[2]) * _NBB


def _linear(channel: int) -> float:
    v = channel / 255.0
    return 100.0 * (v / 12.92 if v <= 0.040449936 else ((v + 0.055) / 1.055) ** 2.4)


def hue_chroma(hex_color: str) -> tuple[float, float]:
    """CAM16 hue (degrees) and chroma of a #rrggbb colour."""
    h = hex_color.lstrip("#")
    xyz = _mul(_TO_XYZ, tuple(_linear(int(h[i : i + 2], 16)) for i in (0, 2, 4)))
    ra, ga, ba = (_adapt(d * c) for d, c in zip(_RGB_D, _mul(_TO_CONE, xyz)))
    a = (11.0 * ra - 12.0 * ga + ba) / 11.0
    b = (ra + ga - 2.0 * ba) / 9.0
    u = (20.0 * ra + 20.0 * ga + 21.0 * ba) / 20.0
    p2 = (40.0 * ra + 20.0 * ga + ba) / 20.0
    hue = math.degrees(math.atan2(b, a)) % 360.0
    j = 100.0 * (p2 * _NBB / _AW) ** (_C * _Z)
    hue_prime = hue + 360.0 if hue < 20.14 else hue
    et = 0.25 * (math.cos(math.radians(hue_prime) + 2.0) + 3.8)
    t = (50000.0 / 13.0) * et * _NC * _NBB * math.hypot(a, b) / (u + 0.305)
    return hue, t**0.9 * (1.64 - 0.29**_N) ** 0.73 * math.sqrt(j / 100.0)


def _linear_rgb(hue: float, chroma: float, j: float) -> tuple[float, float, float]:
    alpha = 0.0 if chroma == 0.0 or j == 0.0 else chroma / math.sqrt(j / 100.0)
    t = (alpha / (1.64 - 0.29**_N) ** 0.73) ** (1.0 / 0.9)
    rad = math.radians(hue)
    et = 0.25 * (math.cos(rad + 2.0) + 3.8)
    p1 = et * (50000.0 / 13.0) * _NC * _NBB
    p2 = _AW * (j / 100.0) ** (1.0 / _C / _Z) / _NBB
    sin, cos = math.sin(rad), math.cos(rad)
    gamma = 23.0 * (p2 + 0.305) * t / (23.0 * p1 + 11.0 * t * cos + 108.0 * t * sin)
    a, b = gamma * cos, gamma * sin
    cone = []
    for v, d in zip(
        ((460.0 * p2 + 451.0 * a + 288.0 * b) / 1403.0,
         (460.0 * p2 - 891.0 * a - 261.0 * b) / 1403.0,
         (460.0 * p2 - 220.0 * a - 6300.0 * b) / 1403.0),
        _RGB_D,
    ):
        base = max(0.0, 27.13 * abs(v) / (400.0 - abs(v)))
        cone.append(math.copysign((100.0 / _FL) * base ** (1.0 / 0.42), v) / d)
    return _mul(_TO_RGB, _mul(_FROM_CONE, cone))


def _at_tone(hue: float, chroma: float, y: float) -> tuple[float, float, float]:
    lo, hi = 0.0, 100.0
    for _ in range(26):
        mid = (lo + hi) / 2.0
        r, g, b = _linear_rgb(hue, chroma, mid)
        if 0.2126 * r + 0.7152 * g + 0.0722 * b < y:
            lo = mid
        else:
            hi = mid
    return _linear_rgb(hue, chroma, (lo + hi) / 2.0)


@lru_cache(maxsize=512)
def tone(hue: float, chroma: float, t: float) -> str:
    """#rrggbb with this hue and tone, and the chroma or the closest one sRGB can show."""
    if t <= 0.0:
        return "#000000"
    if t >= 100.0:
        return "#ffffff"
    y = _y_from_tone(t)

    def fits(rgb) -> bool:
        return all(-0.01 <= c <= 100.01 for c in rgb)

    rgb = _at_tone(hue, chroma, y)
    if not fits(rgb):
        lo, hi, rgb = 0.0, chroma, (y, y, y)
        for _ in range(14):
            mid = (lo + hi) / 2.0
            candidate = _at_tone(hue, mid, y)
            if fits(candidate):
                lo, rgb = mid, candidate
            else:
                hi = mid
    out = "#"
    for c in rgb:
        v = max(0.0, min(1.0, c / 100.0))
        v = 12.92 * v if v <= 0.0031308 else 1.055 * v ** (1.0 / 2.4) - 0.055
        out += f"{int(round(v * 255.0)):02x}"
    return out


# role: (palette, tone in the dark scheme, tone in the light scheme)
_ROLES = {
    "primary": ("p", 80, 40), "onPrimary": ("p", 20, 100),
    "primaryContainer": ("p", 30, 90), "onPrimaryContainer": ("p", 90, 30),
    "secondary": ("s", 80, 40), "onSecondary": ("s", 20, 100),
    "secondaryContainer": ("s", 30, 90), "onSecondaryContainer": ("s", 90, 30),
    "tertiary": ("t", 80, 40), "onTertiary": ("t", 20, 100),
    "tertiaryContainer": ("t", 30, 90), "onTertiaryContainer": ("t", 90, 30),
    "error": ("e", 80, 40), "onError": ("e", 20, 100),
    "errorContainer": ("e", 30, 90), "onErrorContainer": ("e", 90, 30),
    "surface": ("n", 6, 98), "onSurface": ("n", 90, 10), "onSurfaceVariant": ("v", 80, 30),
    "surfaceContainerLowest": ("n", 4, 100), "surfaceContainerLow": ("n", 10, 96),
    "surfaceContainer": ("n", 12, 94), "surfaceContainerHigh": ("n", 17, 92),
    "surfaceContainerHighest": ("n", 22, 90),
    "outline": ("v", 60, 50), "outlineVariant": ("v", 30, 80),
}


def scheme(seed: str, *, dark: bool = True) -> dict[str, str]:
    """All colour roles for `seed`, equal to Flutter's ColorScheme.fromSeed(seedColor: seed)."""
    hue, _ = hue_chroma(seed)
    palettes = {
        "p": (hue, 36.0), "s": (hue, 16.0), "t": ((hue + 60.0) % 360.0, 24.0),
        "n": (hue, 6.0), "v": (hue, 8.0), "e": (25.0, 84.0),
    }
    return {role: tone(*palettes[pal], float(d if dark else li)) for role, (pal, d, li) in _ROLES.items()}


DEFAULT_SEED = "#8686df"


def palette(seed: str = DEFAULT_SEED, *, dark: bool = True) -> dict[str, str]:
    """Every colour the HyprLink apps use: the Material roles plus the names used before 3.0,
    which older phone apps, the terminal page and other tools still read."""
    roles = scheme(seed, dark=dark)
    return {
        "seed": seed,
        **roles,
        "bgBase": roles["surface"],
        "bgSurface": roles["surfaceContainer"],
        "bgElevated": roles["surfaceContainerHigh"],
        "bgHover": roles["surfaceContainerHighest"],
        "bgActive": roles["secondaryContainer"],
        "borderSubtle": roles["outlineVariant"],
        "borderFocus": roles["outline"],
        "textPrimary": roles["onSurface"],
        "textSecondary": roles["onSurfaceVariant"],
        "textMuted": roles["outline"],
        "accent": roles["primary"],
        "accentSoft": roles["primaryContainer"],
        "accentCyan": roles["tertiary"],
        "success": roles["primary"],
        "warning": roles["tertiary"],
        "danger": roles["error"],
    }
