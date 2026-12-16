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
        fake_proc = mock.Mock()
        fake_proc.communicate.return_value = ("", "")
        fake_proc.poll.return_value = 0
        with mock.patch.object(nmod.shutil, "which", return_value="/usr/bin/notify-send"), \
                mock.patch.object(nmod.threading, "Thread", _SyncThread), \
                mock.patch.object(nmod.subprocess, "Popen", return_value=fake_proc) as popen:
            res = nmod.handle_phone_notification(
                {"key": "k1", "package": "com.chat", "app_name": "Chat", "title": "Alice", "text": "hi", "actions": actions}
            )
        return res, popen

    def test_nul_and_control_chars_are_removed_before_popen(self):
        res, popen = self._post([{"index": 0, "title": "Mark\x00 as\x1b[31m read\nnow"}, {"index": 1, "title": "\x00\x01"}])
        self.assertTrue(res["ok"])
        argv = popen.call_args.args[0]
        self.assertFalse(any("\x00" in a or "\x1b" in a for a in argv))
        self.assertIn("--action=act_0=Mark as[31m read now", argv)
        self.assertFalse(any(a.startswith("--action=act_1") for a in argv), "control-only title must be dropped")
        stored = nmod.phone_notifications()[0]["actions"]
        self.assertEqual(stored, [{"index": 0, "title": "Mark as[31m read now"}])

    def test_titles_are_bounded_and_invalid_entries_skipped(self):
        _, popen = self._post([{"index": 2, "title": "x" * 200}, {"index": "bad", "title": "Reply"}, "junk", {"index": -1, "title": "Neg"}])
        argv = popen.call_args.args[0]
        acts = [a for a in argv if a.startswith("--action=act_")]
        self.assertEqual(acts, ["--action=act_2=" + "x" * 48])


if __name__ == "__main__":
    unittest.main()
