"""Packaged clipboard helpers are only trusted when root owns them and nobody else can write."""

from __future__ import annotations

import os
import stat
import unittest
from pathlib import Path
from unittest import mock

from hyprlink_desktop import clipboard

from _base import IsolatedEnvTestCase


def _st(uid: int, mode: int):
    return os.stat_result((stat.S_IFREG | mode, 0, 0, 1, uid, 0, 1, 0, 0, 0))


class SystemHelperTrustTests(IsolatedEnvTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.path = Path("/usr/lib/hyprlink-desktop/wl-clip-read2-abc")

    def _trusted(self, st, executable=True) -> bool:
        with mock.patch.object(Path, "lstat", return_value=st), \
                mock.patch.object(clipboard.os, "access", return_value=executable):
            return clipboard._trusted_system_helper(self.path)

    def test_root_owned_0755_is_trusted(self) -> None:
        self.assertTrue(self._trusted(_st(0, 0o755)))

    def test_user_owned_helper_is_refused(self) -> None:
        self.assertFalse(self._trusted(_st(1000, 0o755)))

    def test_group_or_world_writable_helper_is_refused(self) -> None:
        self.assertFalse(self._trusted(_st(0, 0o775)))
        self.assertFalse(self._trusted(_st(0, 0o757)))

    def test_symlink_is_refused(self) -> None:
        link = os.stat_result((stat.S_IFLNK | 0o777, 0, 0, 1, 0, 0, 1, 0, 0, 0))
        self.assertFalse(self._trusted(link))

    def test_missing_helper_falls_back_to_runtime_cache(self) -> None:
        name = clipboard.helper_filename("wl-clip-read2", clipboard._WLR_PASTE_SRC)
        cached = clipboard.qc.runtime_path(name)
        cached.write_bytes(b"#!/bin/sh\n")
        with mock.patch.object(clipboard, "SYSTEM_HELPER_DIR", self.tmp / "nope"):
            self.assertEqual(clipboard._clip_reader(), str(cached))

    def test_trusted_packaged_helper_wins_over_runtime_build(self) -> None:
        with mock.patch.object(clipboard, "_trusted_system_helper", return_value=True), \
                mock.patch.object(clipboard, "compile_wlr_helper") as build:
            path = clipboard._clip_reader()
        build.assert_not_called()
        self.assertTrue(path.startswith("/usr/lib/hyprlink-desktop/wl-clip-read2-"))

    def test_helper_name_changes_with_the_source(self) -> None:
        self.assertNotEqual(clipboard.helper_filename("x", "a"), clipboard.helper_filename("x", "b"))


if __name__ == "__main__":
    unittest.main()
