"""One seed colour gives the whole palette, on the PC and on the phone alike."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

from _base import IsolatedEnvTestCase

from hyprlink_desktop import config, material
from hyprlink_desktop import theme as theme_mod

HEX = re.compile(r"^#[0-9a-f]{6}$")


def _luminance(color: str) -> float:
    parts = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in parts)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


class MaterialTests(unittest.TestCase):
    def test_same_colours_as_flutter(self):
        # ColorScheme.fromSeed(seedColor: 0xFF8686DF, brightness: dark) in Flutter 3.41
        dark = material.scheme("#8686df")
        expected = {"surface": "#131318", "primary": "#c2c1ff", "onPrimary": "#2a2a60", "primaryContainer": "#414178"}
        for role, value in expected.items():
            for i in (1, 3, 5):
                self.assertAlmostEqual(int(dark[role][i : i + 2], 16), int(value[i : i + 2], 16), delta=2, msg=role)

    def test_text_stays_readable_for_any_seed(self):
        pairs = [("onSurface", "surface"), ("onSurfaceVariant", "surfaceContainer"), ("onPrimary", "primary"),
                 ("onPrimaryContainer", "primaryContainer"), ("onSecondaryContainer", "secondaryContainer"),
                 ("onErrorContainer", "errorContainer")]
        for seed in ("#8686df", "#000000", "#ffffff", "#ffe100", "#00ff00", "#d0543a"):
            for dark in (True, False):
                roles = material.scheme(seed, dark=dark)
                for ink, ground in pairs:
                    with self.subTest(seed=seed, dark=dark, pair=ink):
                        self.assertGreaterEqual(contrast(roles[ink], roles[ground]), 4.5)


class ThemeSourceTests(IsolatedEnvTestCase):
    def _shell_palette(self, data: dict) -> dict:
        path = Path(self.enterContext(__import__("tempfile").TemporaryDirectory())) / "palette.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        config.save_user_config({"palette_path": str(path), "theme_sync": True})
        return theme_mod.resolve_theme()

    def test_default_has_every_colour(self):
        for name, value in config.DEFAULT_PALETTE.items():
            if name != "mode":
                self.assertRegex(value, HEX, name)

    def test_shell_seed_wins(self):
        pal = self._shell_palette({"seed": "#d0543a", "mode": "dynamic", "accent": "#112233"})
        self.assertEqual(pal["primary"], material.scheme("#d0543a")["primary"])
        self.assertEqual((pal["source"], pal["mode"]), ("Quickshell", "dynamic"))

    def test_palette_of_an_older_shell_still_works(self):
        pal = self._shell_palette({"accent": "#7aa2f7", "bgBase": "#f5f6fa"})
        self.assertFalse(pal["isDark"])
        self.assertEqual(pal["onSurface"], material.scheme("#7aa2f7", dark=False)["onSurface"])

    def test_colours_that_are_no_colours_are_ignored(self):
        pal = self._shell_palette({"seed": "#8686df", "primary": "url(http://x)", "surface": 5})
        self.assertRegex(pal["primary"], HEX)
        self.assertRegex(pal["surface"], HEX)


if __name__ == "__main__":
    unittest.main()
