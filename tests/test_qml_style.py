"""QML mistakes that only show up as warnings, empty squares or missing pages at runtime."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "hyprlink_desktop"
QML = PACKAGE / "qml"
FILES = sorted(QML.rglob("*.qml"))


def _members(path: Path) -> set[str]:
    return set(re.findall(r"^    (?:readonly |required )?(?:property \w+(?:<\w+>)?|function|signal) (\w+)", path.read_text(), re.M))


class QmlStyleTests(unittest.TestCase):
    def test_every_name_of_the_singletons_exists(self):
        for singleton in ("Theme", "Api", "I18n"):
            known = _members(QML / "HyprCore" / f"{singleton}.qml")
            known |= {f"on{name[0].upper()}{name[1:]}" for name in known}
            for path in FILES:
                for name in re.findall(rf"\b{singleton}\.(\w+)", path.read_text()):
                    self.assertIn(name, known, f"{singleton}.{name} in {path.name}")

    def test_every_colour_role_comes_from_the_palette(self):
        from hyprlink_desktop import material

        roles = re.search(r"property var roles: \(\{(.*?)\}\)", (QML / "HyprCore" / "Theme.qml").read_text(), re.S).group(1)
        names = re.findall(r"(\w+): \"\w+\"", roles)
        self.assertGreater(len(names), 15)
        self.assertEqual(set(names) - set(material.palette()), set())

    def test_every_icon_is_in_the_bundled_font(self):
        known = set(re.findall(r"^    (\w+): 0x", (QML / "HyprUi" / "Icons.js").read_text(), re.M))
        used = set()
        for path in FILES:
            for expression in re.findall(r"\bicon: ([^;\n]+)", path.read_text()):
                used |= set(re.findall(r'"([a-z][a-z0-9_]+)"', expression.split(", title:")[0].split(", label:")[0]))
        self.assertGreater(len(used), 40)
        self.assertEqual(used - known, set())

    def test_every_component_is_registered(self):
        for module in ("HyprCore", "HyprUi", "HyprViews"):
            listed = set(re.findall(r"(\w+\.(?:qml|js))$", (QML / module / "qmldir").read_text(), re.M))
            present = {p.name for p in (QML / module).glob("*.qml")}
            self.assertEqual(present - listed, set(), module)
            self.assertEqual({name for name in listed if not (QML / module / name).is_file()}, set(), module)

    def test_text_from_phones_is_never_read_as_markup(self):
        self.assertIn("textFormat: Text.PlainText", (QML / "HyprUi" / "UiText.qml").read_text())
        for path in FILES:
            if path.name != "MessageView.qml":
                self.assertNotIn("RichText", path.read_text(), path.name)
                self.assertNotRegex(path.read_text(), r"(?m)^\s*Text \{" if path.name not in ("UiText.qml", "Icon.qml") else r"$^", path.name)

    def test_assistant_page_is_only_in_the_menu_while_it_is_switched_on(self):
        main = (QML / "Main.qml").read_text()
        self.assertIn('p.id === "assistant" ? Api.aiEnabled : true', main)
        self.assertIn('if (!Api.aiEnabled && win.currentPage === "assistant") win.show("overview")', main)

    def test_actions_the_window_triggers_exist(self):
        from hyprlink_desktop import gui

        for path in FILES:
            for name in re.findall(r'Api\.runAction\("(\w+)"', path.read_text()):
                self.assertIn(name, gui._ACTION_HANDLERS, path.name)

    def test_nothing_is_loaded_from_the_internet(self):
        allowed = ("https://github.com/huhncares-cmd/", "https://api.openai.com/v1", "http://localhost:11434/v1")
        for path in [*FILES, *QML.rglob("*.js")]:
            for url in re.findall(r"https?://[^\s\"'`)]+", path.read_text()):
                if len(url) > len("https://"):
                    self.assertTrue(url.startswith(allowed), f"{url} in {path.name}")


class FontTests(unittest.TestCase):
    FONTS = PACKAGE / "assets" / "fonts"

    def test_fonts_ship_with_their_free_licences(self):
        self.assertIn("SIL OPEN FONT LICENSE", (self.FONTS / "GoogleSansFlex-OFL.txt").read_text())
        self.assertIn("Attribution 4.0 International", (self.FONTS / "HyprLinkIcons-LICENSE.txt").read_text())
        for font in self.FONTS.glob("*.[ot]tf"):
            self.assertTrue(list(self.FONTS.glob(f"{font.stem}-*.txt")), f"{font.name} has no licence text")

    def test_fonts_are_part_of_the_package(self):
        import tomllib

        data = tomllib.loads((ROOT / "pyproject.toml").read_text())
        self.assertIn("assets/fonts/*", data["tool"]["setuptools"]["package-data"]["hyprlink_desktop"])


if __name__ == "__main__":
    unittest.main()
