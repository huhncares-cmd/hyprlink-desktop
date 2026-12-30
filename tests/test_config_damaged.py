"""A damaged settings file must never switch protection off or cost the old settings."""

from __future__ import annotations

import json
import os
import unittest
from unittest import mock

from _base import IsolatedEnvTestCase

from hyprlink_desktop import config

STRICT = {"strict_vault": True, "modules": {"terminal": False}, "language": "de"}


class DamagedConfigTests(IsolatedEnvTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.path = config.config_file_path()
        self.reports: list[tuple[str, bool]] = []
        config.on_damaged = lambda path, locked: self.reports.append((path.name, locked))
        self.addCleanup(setattr, config, "on_damaged", None)

    def _forget(self) -> None:
        """What a restart of the daemon does."""
        config._READ.clear()

    def test_last_readable_settings_stay_active(self):
        config.save_user_config(STRICT)
        config.load_user_config()
        for restart in (False, True):
            for content in ("", "{", '["a list"]', '{"strict_vault": fal'):
                self.path.write_text(content, encoding="utf-8")
                if restart:
                    self._forget()
                self.assertTrue(config.strict_vault_enabled(), content)
                self.assertFalse(config.module_enabled("terminal"), content)
        self.assertEqual(self.reports[0], ("config.json", False))

    def test_reported_once_and_works_again_after_a_repair(self):
        config.save_user_config(STRICT)
        config.load_user_config()
        self.path.write_text("{", encoding="utf-8")
        for _ in range(5):
            config.load_user_config()
        self.assertEqual(self.reports, [("config.json", False)])
        self.path.write_text('{"language": "en"}', encoding="utf-8")
        self.assertEqual(config.load_user_config(), {"language": "en"})
        self.assertFalse(config.strict_vault_enabled())

    def test_everything_is_locked_without_a_readable_state(self):
        self.path.write_text("not json", encoding="utf-8")
        self.assertTrue(config.strict_vault_enabled())
        self.assertFalse(any(config.modules().values()))
        self.assertEqual(self.reports, [("config.json", True)])
        config.save_user_config({"language": "de"})  # a change of something else must not unlock it
        self._forget()
        self.assertTrue(config.strict_vault_enabled())

    def test_writing_keeps_the_old_settings_and_the_damaged_file(self):
        config.save_user_config(STRICT)
        config.load_user_config()
        self.path.write_text('{"strict_vault": true, "notes": "mine"', encoding="utf-8")
        config.save_user_config({"discovery": False})
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), {**STRICT, "discovery": False})
        kept = [p.read_text(encoding="utf-8") for p in self.tmp.glob("config.json.broken-*")]
        self.assertEqual(kept, ['{"strict_vault": true, "notes": "mine"'])

    @unittest.skipIf(os.geteuid() == 0, "root reads everything")
    def test_file_without_read_permission_counts_as_damaged(self):
        config.save_user_config(STRICT)
        self._forget()
        config.load_user_config()
        self.path.chmod(0)
        self._forget()
        self.assertTrue(config.strict_vault_enabled())

    def test_deleted_file_means_defaults(self):
        config.save_user_config(STRICT)
        config.load_user_config()
        self.path.unlink()
        self.assertFalse(config.strict_vault_enabled())
        self.assertEqual(self.reports, [])

    def test_unchanged_file_is_parsed_once(self):
        config.save_user_config(STRICT)
        config.load_user_config()
        with mock.patch.object(config, "_parse_dict") as parse:
            for _ in range(3):
                config.load_user_config()
        parse.assert_not_called()


if __name__ == "__main__":
    unittest.main()
