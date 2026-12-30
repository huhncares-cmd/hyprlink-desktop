"""One-time codes stay out of the clipboard history, and notifications that are switched off are not stored."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

from _base import IsolatedEnvTestCase

from hyprlink_desktop import clipboard, config
from hyprlink_desktop.system import notifications as nmod


class SecretCodeTests(IsolatedEnvTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.content = ""
        self.commands: list[list[str]] = []
        self.old_wl_copy = False
        for target, name, value in (
            (clipboard, "_clip_reader", lambda: None),
            (clipboard, "_CLIP_LAST_SIG", ""),
            (clipboard, "_CLIP_ITEM", {"kind": "text", "text": ""}),
            (clipboard.config, "clipboard_set_hook", lambda: None),
            (clipboard.config, "clipboard_get_hook", lambda: None),
            (clipboard.shutil, "which", lambda name: f"/usr/bin/{name}"),
            (clipboard.qc, "run", self._run),
        ):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _run(self, cmd, **kwargs):
        self.commands.append(cmd)
        if cmd[0] == "wl-copy":
            if "--sensitive" in cmd and self.old_wl_copy:
                return SimpleNamespace(returncode=1, stdout="")
            self.content = kwargs["input"]
            return SimpleNamespace(returncode=0, stdout="")
        return SimpleNamespace(returncode=0, stdout="text/plain\n" if "--list-types" in cmd else self.content)

    def _restart(self) -> None:
        clipboard._CLIP_LAST_SIG = ""

    def test_a_code_is_never_shown_or_recorded(self) -> None:
        for self.old_wl_copy in (False, True):
            clipboard.write_clipboard("482913", record_history=False)
            self.assertEqual(self.content, "482913")
            for _ in range(2):
                self.assertEqual(clipboard.read_clipboard_item()["text"], "")
                self.assertEqual(clipboard.clipboard_history(), [])
                self.assertNotIn("482913", str(clipboard.clipboard_live_state()))
                self._restart()

    def test_everything_else_still_is(self) -> None:
        clipboard.write_clipboard("482913", record_history=False)
        self.content = "other"
        self.assertEqual(clipboard.read_clipboard_item()["text"], "other")
        self.assertEqual([e["text"] for e in clipboard.clipboard_history()], ["other"])
        # Copied like any other text, it is one.
        clipboard.write_clipboard("482913")
        self._restart()
        self.assertEqual(clipboard.read_clipboard_item()["text"], "482913")

    def test_the_code_itself_is_not_written_down(self) -> None:
        clipboard.write_clipboard("482913", record_history=False)
        self.assertNotIn("482913", clipboard._secret_path().read_text())


class MutedTests(IsolatedEnvTestCase):
    def test_switched_off_notifications_leave_nothing(self) -> None:
        with mock.patch.object(nmod.threading, "Thread"):
            nmod.handle_phone_notification({"key": "a", "title": "Bank", "text": "Balance 12"}, device_id="d")
            self.assertEqual(len(nmod.phone_notifications()), 1)
            config.set_module_enabled("notifications", False)
            self.assertEqual(nmod.phone_notifications(), [])
            self.assertFalse(nmod._notifs_path().exists())
            res = nmod.handle_phone_notification({"key": "b", "title": "Bank", "text": "Balance 13"}, device_id="d")
        self.assertTrue(res["muted"])
        self.assertFalse(nmod._notifs_path().exists())


if __name__ == "__main__":
    unittest.main()
