"""Text from the phone arrives as written, whatever keyboard layout the desktop uses."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

from hyprlink_desktop.system import keymap, uinput

SHIFT, ALT_GR, CTRL = 42, 100, 29


def _has_layouts() -> bool:
    return bool(keymap.build("de"))


class StrokeTests(unittest.TestCase):
    """With a fixed table, so that it runs without libxkbcommon."""

    TABLE = {"z": [(21, ())], "Z": [(21, (SHIFT,))], "ä": [(40, ())], "?": [(12, (SHIFT,))], "é": [(13, ()), (18, ())], "1": [(2, (SHIFT,))]}

    def setUp(self) -> None:
        self.ui = uinput.UInput()
        self.events: list[tuple[int, int]] = []
        patches = (
            mock.patch.object(self.ui, "_emit", side_effect=lambda events: (self.events.extend((c, v) for t, c, v in events if t == 1), True)[1]),
            mock.patch.object(keymap, "table", return_value=self.TABLE),
            mock.patch.object(uinput.time, "sleep"),
        )
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def _keys(self) -> list[tuple[int, ...]]:
        """The keys held down together, once for each key that is not a modifier."""
        held: list[int] = []
        strokes = []
        for code, value in self.events:
            if value:
                held.append(code)
                if code not in (SHIFT, ALT_GR, CTRL, 125):
                    strokes.append(tuple(held))
            else:
                held.remove(code)
        self.assertEqual(held, [])
        return strokes

    def test_text_uses_the_keys_of_the_layout(self) -> None:
        self.assertTrue(self.ui.type_text("zZä?é"))
        self.assertEqual(self._keys(), [(21,), (SHIFT, 21), (40,), (SHIFT, 12), (13,), (18,)])

    def test_shortcuts_use_the_layout_too(self) -> None:
        self.assertTrue(self.ui.key("z", ["ctrl"]))
        self.assertTrue(self.ui.key("z", ["ctrl", "shift"]))
        self.assertTrue(self.ui.key("1", ["super"]))  # the key in the number row, without Shift
        self.assertEqual(self._keys(), [(CTRL, 21), (CTRL, SHIFT, 21), (125, 2)])

    def test_unknown_layout_falls_back_to_us_positions(self) -> None:
        with mock.patch.object(keymap, "table", return_value={}):
            self.assertTrue(self.ui.type_text("zA"))
        self.assertEqual(self._keys(), [(44,), (SHIFT, 30)])

    def test_characters_without_a_key_go_to_wtype_in_one_piece(self) -> None:
        with mock.patch.object(uinput.qc, "run", return_value=SimpleNamespace(returncode=0)) as run:
            self.assertTrue(self.ui.type_text("z😀🎉z"))
        run.assert_called_once_with(["wtype", "-"], input="😀🎉", timeout=5)
        self.assertEqual(self._keys(), [(21,), (21,)])

    def test_a_character_that_cannot_be_typed_is_reported(self) -> None:
        with mock.patch.object(uinput.qc, "run", return_value=None):
            self.assertFalse(self.ui.type_text("z😀z"))
        self.assertEqual(self._keys(), [(21,), (21,)])


@unittest.skipUnless(_has_layouts(), "needs libxkbcommon and the keyboard layouts")
class LayoutTests(unittest.TestCase):
    def test_german(self) -> None:
        table = keymap.build("de")
        self.assertEqual((table["z"], table["y"]), ([(21, ())], [(44, ())]))
        self.assertEqual([table[c] for c in "äöüß"], [[(40, ())], [(39, ())], [(26, ())], [(12, ())]])
        self.assertEqual((table["Ä"], table["/"], table["@"]), ([(40, (SHIFT,))], [(8, (SHIFT,))], [(16, (ALT_GR,))]))
        self.assertEqual(table["^"], [(41, ()), (57, ())])
        self.assertEqual(table["é"], [(13, ()), (18, ())])

    def test_other_layouts(self) -> None:
        self.assertEqual(keymap.build("us")["z"], [(44, ())])
        self.assertEqual(keymap.build("de,us", group=1)["z"], [(44, ())])
        self.assertEqual(keymap.build("fr")["1"], [(2, (SHIFT,))])
        self.assertIn("ж", keymap.build("ru"))

    def test_every_printable_ascii_character_can_be_typed(self) -> None:
        for layout in ("us", "de", "gb", "fr", "es", "it", "ch", "pl"):
            table = keymap.build(layout)
            self.assertEqual([c for c in map(chr, range(32, 127)) if c not in table], [], layout)


class DesktopLayoutTests(unittest.TestCase):
    def test_the_layout_of_our_own_keyboard_counts(self) -> None:
        devices = {"keyboards": [
            {"name": "laptop", "main": True, "layout": "us"},
            {"name": keymap.DEVICE, "main": False, "layout": "de,us", "variant": "nodeadkeys,", "active_layout_index": 1},
        ]}
        with mock.patch.object(keymap.qc, "hypr_json", return_value=devices):
            self.assertEqual(keymap._desktop_layout(), ("de,us", "nodeadkeys,", "", "", "", 1))

    def test_other_desktops_use_the_layout_of_the_system(self) -> None:
        status = SimpleNamespace(returncode=0, stdout="   VC Keymap: de\n  X11 Layout: ch\n X11 Variant: fr\n")
        with mock.patch.object(keymap.qc, "hypr_json", return_value=None), \
                mock.patch.dict(keymap.os.environ, {"XKB_DEFAULT_LAYOUT": ""}), \
                mock.patch.object(keymap.qc, "run", return_value=status):
            self.assertEqual(keymap._desktop_layout(), ("ch", "fr", "", "", "", 0))


if __name__ == "__main__":
    unittest.main()
