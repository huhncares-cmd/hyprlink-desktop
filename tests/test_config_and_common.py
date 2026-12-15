"""Tests for config toggles, Hyprland dispatchers, filename sanitization, CLI translation, and versioning."""

from __future__ import annotations

import tomllib
from pathlib import Path

from hyprlink_desktop import cli
from hyprlink_desktop import common as qc
from hyprlink_desktop import config
from hyprlink_desktop import theme as theme_mod
from hyprlink_desktop.version import VERSION

from _base import IsolatedEnvTestCase


class ConfigAndCommonTests(IsolatedEnvTestCase):
    def test_hyprland_lua_and_classic_dispatchers(self) -> None:
        config.save_user_config({"hyprland_mode": "lua"})
        self.assertEqual(
            qc.build_hypr_command("workspace", workspace=3),
            [["hyprctl", "dispatch", "hl.dsp.focus({ workspace = 3 })"]],
        )
        self.assertEqual(
            qc.build_hypr_command("close_address", address="0x1234"),
            [["hyprctl", "dispatch", 'hl.dsp.window.close({ window = "address:0x1234" })']],
        )

        config.save_user_config({"hyprland_mode": "classic"})
        self.assertEqual(qc.build_hypr_command("workspace", workspace=3), [["hyprctl", "dispatch", "workspace", "3"]])
        self.assertEqual(
            qc.build_hypr_command("close_address", address="0x1234"),
            [["hyprctl", "dispatch", "closewindow", "address:0x1234"]],
        )
        self.assertEqual(qc.build_hypr_command("move_cursor", x=500, y=300), [["hyprctl", "dispatch", "movecursor", "500", "300"]])

    def test_ai_toggle_and_capabilities(self) -> None:
        caps = config.capabilities()
        self.assertTrue(caps["ai_available"])
        self.assertFalse(caps["ai"])

        res = config.set_ai_enabled(True)
        self.assertTrue(res["ai_enabled"])
        self.assertTrue(config.capabilities()["ai"])

        res = config.set_ai_enabled(False)
        self.assertFalse(res["ai_enabled"])
        self.assertFalse(config.capabilities()["ai"])

    def test_module_toggles_and_reset(self) -> None:
        self.assertTrue(config.module_enabled("trackpad"))
        self.assertTrue(config.module_enabled("notifications"))
        config.set_module_enabled("trackpad", False)
        config.set_module_enabled("notifications", False)
        self.assertFalse(config.module_enabled("trackpad"))
        self.assertFalse(config.phone_notifications_enabled())

        config.reset_modules()
        self.assertTrue(config.module_enabled("trackpad"))
        self.assertTrue(config.phone_notifications_enabled())
        self.assertFalse(config.module_enabled("ai"))

    def test_strict_vault_and_discovery_toggles(self) -> None:
        self.assertFalse(config.strict_vault_enabled())
        self.assertTrue(config.discovery_enabled())

        config.set_strict_vault(True)
        config.set_discovery_enabled(False)
        caps = config.capabilities()
        self.assertTrue(caps["strict_vault"])
        self.assertFalse(caps["discovery"])

        config.set_strict_vault(False)
        config.set_discovery_enabled(True)
        self.assertFalse(config.strict_vault_enabled())
        self.assertTrue(config.discovery_enabled())

    def test_bind_host_validation(self) -> None:
        ok, host = config.set_bind_host("127.0.0.1")
        self.assertTrue(ok)
        self.assertEqual(host, "127.0.0.1")
        self.assertEqual(config.bind_host(), "127.0.0.1")

        ok_v6, host_v6 = config.set_bind_host("::1")
        self.assertTrue(ok_v6)
        self.assertEqual(host_v6, "::1")

        bad_ok, msg = config.set_bind_host("not-an-ip")
        self.assertFalse(bad_ok)
        self.assertIn("valid", msg.lower())

    def test_theme_sync_fallback(self) -> None:
        pal = theme_mod.resolve_theme()
        self.assertIn("bgBase", pal)
        self.assertIn("accent", pal)

        config.save_user_config({"theme_sync": False})
        self.assertFalse(config.theme_sync_enabled())
        off_pal = theme_mod.resolve_theme()
        self.assertEqual(off_pal["bgBase"], config.DEFAULT_PALETTE["bgBase"])
        self.assertIn("off", off_pal["source"].lower())

    def test_unicode_filename_sanitization_and_content_disposition(self) -> None:
        self.assertEqual(qc.sanitize_filename("Café Notes (Final) — Résumé.pdf"), "Café Notes (Final) — Résumé.pdf")
        self.assertEqual(qc.sanitize_filename("../../etc/passwd"), "passwd")
        self.assertEqual(qc.sanitize_filename("a:b*c?d<e>.txt"), "a_b_c_d_e_.txt")
        hdr = qc.content_disposition("attachment", "Résumé.pdf")
        self.assertIn("filename*=UTF-8''R%C3%A9sum%C3%A9.pdf", hdr)

    def test_cli_subcommand_translation(self) -> None:
        self.assertEqual(cli._translate_subcommand(["start"]), ["--daemon"])
        self.assertEqual(cli._translate_subcommand(["ai", "on"]), ["--ai-enable"])
        self.assertEqual(cli._translate_subcommand(["pair", "approve", "req123"]), ["--pair-approve", "req123"])
        self.assertEqual(cli._translate_subcommand(["adb", "pair", "10.0.0.2:37000", "123456"]), ["--adb-pair", "10.0.0.2:37000", "123456"])
        self.assertEqual(cli._translate_subcommand(["clipboard", "pin", "abc"]), ["--clipboard-pin", "abc"])
        self.assertEqual(cli._translate_subcommand(["devices", "revoke-all"]), ["--vault-revoke-all"])

    def test_version_single_source_of_truth(self) -> None:
        pyproject = Path(__file__).resolve().parent.parent / "pyproject.toml"
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        self.assertIn("version", data["project"].get("dynamic", []))
        self.assertEqual(data["tool"]["setuptools"]["dynamic"]["version"]["attr"], "hyprlink_desktop.version.VERSION")
        self.assertRegex(VERSION, r"^\d+\.\d+\.\d+")
