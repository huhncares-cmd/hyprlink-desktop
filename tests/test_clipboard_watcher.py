"""The daemon's clipboard watcher must not read or persist anything while the module is off."""

from __future__ import annotations

import unittest
from unittest import mock

from hyprlink_desktop import config
from hyprlink_desktop import server

from _base import IsolatedEnvTestCase


class ClipboardWatcherTests(IsolatedEnvTestCase):
    def test_disabled_module_skips_clipboard_read(self):
        config.set_module_enabled("clipboard", False)
        with mock.patch.object(server.desk, "read_clipboard_item") as read:
            self.assertFalse(server._clipboard_watch_tick())
        read.assert_not_called()

    def test_enabled_module_polls_clipboard(self):
        config.set_module_enabled("clipboard", True)
        with mock.patch.object(server.desk, "read_clipboard_item", return_value={"kind": "text", "text": ""}) as read:
            self.assertTrue(server._clipboard_watch_tick())
        read.assert_called_once_with()

    def test_toggle_takes_effect_without_restart(self):
        with mock.patch.object(server.desk, "read_clipboard_item") as read:
            config.set_module_enabled("clipboard", True)
            server._clipboard_watch_tick()
            config.set_module_enabled("clipboard", False)
            server._clipboard_watch_tick()
        self.assertEqual(read.call_count, 1)

    def test_disabled_module_writes_no_history_files(self):
        config.set_module_enabled("clipboard", False)
        with mock.patch("hyprlink_desktop.clipboard.subprocess.run") as run:
            server._clipboard_watch_tick()
        run.assert_not_called()
        for base in (self.tmp / "data", self.tmp / "runtime"):
            self.assertFalse((base / "clipboard.json").exists())
            self.assertFalse((base / "clip-media").exists())

    def test_reader_errors_are_swallowed(self):
        config.set_module_enabled("clipboard", True)
        with mock.patch.object(server.desk, "read_clipboard_item", side_effect=OSError("wl-paste missing")):
            self.assertFalse(server._clipboard_watch_tick())


if __name__ == "__main__":
    unittest.main()
