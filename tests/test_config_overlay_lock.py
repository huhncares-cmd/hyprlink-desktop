"""Config writes are cross-process safe and never go through a dotfiles symlink."""

from __future__ import annotations

import json
import multiprocessing
import os
import tempfile
import unittest
from pathlib import Path

from _base import IsolatedEnvTestCase

from hyprlink_desktop import config


def _bump_many(n: int) -> None:
    for _ in range(n):
        config.bump_policy_epoch()


class ConfigOverlayTests(IsolatedEnvTestCase):
    def setUp(self):
        super().setUp()
        self.cfg_path = config.config_file_path()
        self.repo = tempfile.TemporaryDirectory()
        self.addCleanup(self.repo.cleanup)
        self.linked = Path(self.repo.name) / "config.json"

    def _link_config(self, base: dict) -> None:
        self.linked.write_text(json.dumps(base), encoding="utf-8")
        self.cfg_path.unlink(missing_ok=True)
        self.cfg_path.symlink_to(self.linked)

    def test_symlinked_config_is_never_written(self):
        base = {"hyprland_mode": "lua", "tray_icon": False}
        self._link_config(base)
        config.set_strict_vault(True)
        config.set_module_enabled("keyboard", False)
        self.assertEqual(json.loads(self.linked.read_text(encoding="utf-8")), base)
        self.assertTrue(self.cfg_path.is_symlink())
        overlay = config.config_overlay_path()
        self.assertTrue(overlay.is_file())
        self.assertEqual(os.stat(overlay).st_mode & 0o777, 0o600)
        # Merged view: base keys + overlay overrides
        cfg = config.load_user_config()
        self.assertEqual(cfg["hyprland_mode"], "lua")
        self.assertTrue(config.strict_vault_enabled())
        self.assertFalse(config.module_enabled("keyboard"))

    def test_overlay_overrides_base_and_keeps_receiving_writes(self):
        self._link_config({"discovery": True})
        config.set_discovery_enabled(False)
        self.assertFalse(config.discovery_enabled())
        # User replaces the symlink by a regular file: overlay still wins and keeps receiving
        # writes, so a security-relevant GUI change can never silently fall back.
        self.cfg_path.unlink()
        self.cfg_path.write_text(json.dumps({"discovery": True}), encoding="utf-8")
        self.assertFalse(config.discovery_enabled())
        config.set_discovery_enabled(True)
        self.assertTrue(config.discovery_enabled())
        self.assertEqual(json.loads(self.cfg_path.read_text(encoding="utf-8")), {"discovery": True})

    def test_regular_config_without_overlay_is_written_in_place(self):
        self.cfg_path.write_text(json.dumps({"hyprland_mode": "classic"}), encoding="utf-8")
        config.set_strict_vault(True)
        self.assertFalse(config.config_overlay_path().exists())
        self.assertTrue(json.loads(self.cfg_path.read_text(encoding="utf-8"))["strict_vault"])

    def test_symlinked_overlay_is_ignored_and_replaced(self):
        evil = Path(self.repo.name) / "evil.json"
        evil.write_text(json.dumps({"strict_vault": False, "host": "0.0.0.0"}), encoding="utf-8")
        config.config_overlay_path().symlink_to(evil)
        config.set_bind_host("127.0.0.1")
        self.assertEqual(json.loads(evil.read_text(encoding="utf-8")), {"strict_vault": False, "host": "0.0.0.0"})
        self.assertFalse(config.config_overlay_path().is_symlink())
        self.assertEqual(config.bind_host(), "127.0.0.1")

    def test_tightening_bumps_epoch_once_from_the_locked_view(self):
        start = config.policy_epoch()
        config.set_vault_session_ttl(600)
        self.assertEqual(config.policy_epoch(), start + 1)
        config.set_vault_session_ttl(3600)  # loosening: no bump
        self.assertEqual(config.policy_epoch(), start + 1)
        config.set_module_vault("keyboard", True)
        config.set_module_vault("keyboard", True)  # already required: no second bump
        self.assertEqual(config.policy_epoch(), start + 2)


class ConfigCrossProcessLockTests(IsolatedEnvTestCase):
    def test_concurrent_processes_lose_no_updates(self):
        start = config.policy_epoch()
        ctx = multiprocessing.get_context("fork")
        procs = [ctx.Process(target=_bump_many, args=(25,)) for _ in range(4)]
        for p in procs:
            p.start()
        for p in procs:
            p.join(60)
            self.assertEqual(p.exitcode, 0)
        self.assertEqual(config.policy_epoch(), start + 100)


if __name__ == "__main__":
    unittest.main()
