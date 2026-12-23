"""Phone notification action titles are sanitized like every other notification field."""

from __future__ import annotations

import unittest
from unittest import mock

from hyprlink_desktop.system import notifications as nmod

from _base import IsolatedEnvTestCase


class _SyncThread:
    def __init__(self, target=None, daemon=None, **_kw):
        self._target = target

    def start(self):
        self._target()


class NotificationActionTitleTests(IsolatedEnvTestCase):
    def setUp(self) -> None:
        super().setUp()
        nmod.clear_phone_notifications()
        nmod._NOTIF_RECENT.clear()
        nmod._NOTIF_SEEN_EVENTS.clear()

    def _post(self, actions):
        with mock.patch.object(nmod.threading, "Thread", _SyncThread), mock.patch.object(nmod, "Toast") as toast:
            toast.return_value.wait.return_value = ""
            res = nmod.handle_phone_notification(
                {"key": "k1", "package": "com.chat", "app_name": "Chat", "title": "Alice", "text": "hi", "actions": actions}
            )
        return res, [b for b in toast.call_args.kwargs["actions"] if b[0].startswith("act_")]

    def test_nul_and_control_chars_are_removed(self):
        res, buttons = self._post([{"index": 0, "title": "Mark\x00 as\x1b[31m read\nnow"}, {"index": 1, "title": "\x00\x01"}])
        self.assertTrue(res["ok"])
        self.assertEqual(buttons, [("act_0", "Mark as[31m read now")], "control-only title must be dropped")
        stored = nmod.phone_notifications()[0]["actions"]
        self.assertEqual(stored, [{"index": 0, "title": "Mark as[31m read now"}])

    def test_titles_are_bounded_and_invalid_entries_skipped(self):
        _, buttons = self._post([{"index": 2, "title": "x" * 200}, {"index": "bad", "title": "Reply"}, "junk", {"index": -1, "title": "Neg"}])
        self.assertEqual(buttons, [("act_2", "x" * 48)])


if __name__ == "__main__":
    unittest.main()
