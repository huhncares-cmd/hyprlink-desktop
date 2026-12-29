"""What stays in the clipboard history, and what several files or a GIF look like in it."""

from __future__ import annotations

import subprocess
import unittest
from pathlib import Path
from unittest import mock

from _base import IsolatedEnvTestCase

from hyprlink_desktop import clipboard, config


class ClipboardHistoryTests(IsolatedEnvTestCase):
    def setUp(self) -> None:
        super().setUp()
        for name in ("_clip_writer", "_stop_clip_writer"):
            patcher = mock.patch.object(clipboard, name, return_value=None)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(clipboard.shutil, "which", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _picture(self, data: bytes) -> dict:
        return clipboard.write_clipboard_media(data, "image/png", "a.png", source="desktop")["item"]

    def _restart_pc(self) -> None:
        for path in sorted(config.runtime_dir().rglob("*"), reverse=True):
            path.rmdir() if path.is_dir() else path.unlink()

    def test_a_pinned_picture_outlives_newer_ones_and_a_restart(self) -> None:
        item = self._picture(b"pinned")
        clipboard.record_clipboard("pinned text")
        for entry in clipboard.clipboard_history():
            clipboard.clipboard_action("pin", entry["id"])
        for n in range(20):
            self._picture(b"new %d" % n)
        self.assertEqual(clipboard.clipboard_media_meta(item["media_id"])[0].read_bytes(), b"pinned")
        self._restart_pc()
        self.assertEqual({e["text"] for e in clipboard.clipboard_history()}, {"pinned text", "a.png"})
        path = clipboard.clipboard_media_meta(item["media_id"])[0]
        self.assertEqual((path.read_bytes(), path.stat().st_mode & 0o777), (b"pinned", 0o600))
        self.assertTrue(clipboard.select_clipboard_entry(item["media_id"][:12]))  # and it can be copied again
        self.assertEqual(sum(e.get("media_id") == item["media_id"] for e in clipboard.clipboard_history()), 1)

    def test_unpinned_and_deleted_pictures_leave_nothing_behind(self) -> None:
        kept = config.data_dir() / "clipboard-pinned"
        for undo in ("pin", "delete"):
            item = self._picture(undo.encode())
            clipboard.clipboard_action("pin", item["media_id"][:12])
            self.assertEqual(len(list(kept.iterdir())), 1)
            clipboard.clipboard_action(undo, item["media_id"][:12])
            self.assertEqual(list(kept.iterdir()), [])
            listed = [e for e in clipboard.clipboard_history() if e["media_id"] == item["media_id"]]
            self.assertEqual([Path(e["path"]).read_bytes() for e in listed], [b"pin"] if undo == "pin" else [])

    def test_entries_without_their_file_are_not_shown(self) -> None:
        for n in range(20):
            self._picture(b"%d" % n)
        shown = clipboard.clipboard_history()
        self.assertGreaterEqual(len(shown), 15)
        self.assertTrue(all(Path(e["path"]).is_file() for e in shown))

    def test_files_of_the_user_are_never_moved_or_deleted(self) -> None:
        path = clipboard.qc.HOME / "mine.pdf"
        path.write_bytes(b"x")
        self._read([path])
        entry = clipboard.clipboard_history()[0]["id"]
        for action in ("pin", "pin", "pin", "delete"):
            clipboard.clipboard_action(action, entry)
            self.assertEqual(path.read_bytes(), b"x")

    def _read(self, paths: list[Path]) -> dict:
        offer = b"MIME:text/uri-list\n" + b"".join(b"file://" + str(p).encode() + b"\r\n" for p in paths)
        with mock.patch.object(clipboard, "_clip_reader", return_value="/fake/reader"), \
                mock.patch.object(clipboard.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, offer, b"")):
            return clipboard.read_clipboard_item()

    def test_all_copied_files_are_listed_in_their_order(self) -> None:
        paths = [clipboard.qc.HOME / name for name in ("a.pdf", "b.gif", "c.zip")]
        for path in paths:
            path.write_bytes(path.name.encode())
        seq = clipboard.clipboard_seq()
        for _ in range(2):  # the same copy is one change
            self.assertEqual(self._read(paths)["filename"], "a.pdf")
        self.assertEqual(clipboard.clipboard_seq(), seq + 1)
        self.assertEqual([e["filename"] for e in clipboard.clipboard_history()], ["a.pdf", "b.gif", "c.zip"])


if __name__ == "__main__":
    unittest.main()
