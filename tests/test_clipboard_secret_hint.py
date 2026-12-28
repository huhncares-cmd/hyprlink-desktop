"""The Qt clipboard fallback hook must never leak password-manager clipboard content."""

from __future__ import annotations

import subprocess
import unittest
from unittest import mock

from _base import IsolatedEnvTestCase

from hyprlink_desktop import clipboard


def _cp(cmd, rc=0, out=""):
    return subprocess.CompletedProcess(cmd, rc, stdout=out, stderr="")


class CopiedFileTests(IsolatedEnvTestCase):
    def test_pictures_copied_in_the_file_manager_have_a_preview(self):
        for name, kind in (("a.png", "image"), ("b.jpeg", "image"), ("c.webp", "image"), ("d.gif", "image"), ("e.pdf", "file")):
            path = clipboard.qc.HOME / name
            path.write_bytes(b"x")
            offer = b"MIME:text/uri-list\nfile://" + str(path).encode() + b"\r\n"
            with mock.patch.object(clipboard, "_clip_reader", return_value="/fake/reader"), \
                    mock.patch.object(clipboard.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, offer, b"")):
                self.assertEqual(clipboard.read_clipboard_item()["kind"], kind, name)
            _path, mime, filename, served = clipboard.clipboard_media_meta(clipboard.clipboard_history()[0]["media_id"])
            self.assertEqual((filename, served, mime.startswith("image/")), (name, kind, kind == "image"))


class ClipboardFallbackHookTests(IsolatedEnvTestCase):
    HOOK = ["qs", "ipc", "call", "shell", "getClipboard"]

    def _read(self, *, reader_rc=None, types=None, hook_out="secret-pw"):
        """reader_rc None = no compiled reader; types None = wl-paste missing/failing."""
        calls: list[list[str]] = []

        def fake_qc_run(cmd, timeout=3.0, **kw):
            calls.append(list(cmd))
            if cmd[:2] == ["wl-paste", "--list-types"]:
                return None if types is None else _cp(cmd, 0, "\n".join(types) + "\n")
            if cmd[:1] == ["wl-paste"]:
                return _cp(cmd, 1, "")  # nothing readable via wl-paste
            if cmd == self.HOOK:
                return _cp(cmd, 0, hook_out + "\n")
            return None

        reader = "/fake/reader" if reader_rc is not None else None
        with mock.patch.object(clipboard, "_clip_reader", return_value=reader), \
                mock.patch.object(clipboard.subprocess, "run", return_value=subprocess.CompletedProcess([], reader_rc or 0, b"", b"")), \
                mock.patch.object(clipboard.shutil, "which", side_effect=lambda n: "/usr/bin/wl-paste" if types is not None else None), \
                mock.patch.object(clipboard.qc, "run", side_effect=fake_qc_run), \
                mock.patch.object(clipboard.config, "clipboard_get_hook", return_value=list(self.HOOK)), \
                mock.patch.object(clipboard, "record_clipboard"):
            item = clipboard.read_clipboard_item()
        return item, calls

    def test_hook_runs_after_wl_paste_confirms_no_hint(self):
        item, calls = self._read(types=["text/plain", "TEXT"])
        self.assertIn(self.HOOK, calls)
        self.assertEqual(item.get("text"), "secret-pw")

    def test_password_manager_hint_blocks_everything(self):
        item, calls = self._read(types=["text/plain", "x-kde-passwordManagerHint"])
        self.assertNotIn(self.HOOK, calls)
        self.assertEqual(item.get("text"), "")

    def test_reader_secret_exit_blocks_hook(self):
        item, calls = self._read(reader_rc=4, types=["text/plain"])
        self.assertNotIn(self.HOOK, calls)
        self.assertEqual(item.get("text"), "")

    def test_hook_is_skipped_when_mime_types_cannot_be_checked(self):
        # No reader and no wl-paste: the hook cannot see MIME types -> fail closed.
        item, calls = self._read(reader_rc=None, types=None)
        self.assertNotIn(self.HOOK, calls)
        self.assertEqual(item.get("text", ""), "")

    def test_reader_clean_exit_counts_as_checked(self):
        item, calls = self._read(reader_rc=0, types=None)
        self.assertIn(self.HOOK, calls)
        self.assertEqual(item.get("text"), "secret-pw")


class ReaderSourceTests(unittest.TestCase):
    def test_secret_check_precedes_unsupported_mime_early_return(self):
        src = clipboard._WLR_PASTE_SRC
        self.assertLess(src.index("info->secret) return 4"), src.index("best_prio == 0) return 0"))


if __name__ == "__main__":
    unittest.main()
