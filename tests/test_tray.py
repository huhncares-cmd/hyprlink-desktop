"""Tray menu content and actions without a D-Bus session (GLib is stubbed)."""

from __future__ import annotations

import types
import unittest
from unittest import mock

from _base import IsolatedEnvTestCase

from hyprlink_desktop import tray


def _tray(standalone=True):
    t = object.__new__(tray.HyprLinkTray)
    t.GLib = types.SimpleNamespace(Variant=lambda kind, value: value)
    t._standalone = standalone
    t._bump_layout = lambda: None
    return t


def _labels(rows):
    return {mid: props.get("label") for mid, props in rows if "label" in props}


class _SyncThread:
    def __init__(self, target=None, daemon=None):
        self._t = target

    def start(self):
        self._t()


class TrayMenuTests(IsolatedEnvTestCase):
    def _rows(self, *, paired=False, pending=0, host="0.0.0.0", uinput=True):
        with mock.patch.object(tray.sec, "list_devices", return_value=[{"device_id": "d"}] if paired else []), \
                mock.patch.object(tray.sec, "pending_pair_requests", return_value=[{}] * pending), \
                mock.patch.object(tray.desk, "uinput_status", return_value={"ready": uinput}), \
                mock.patch.object(tray.desk, "phone_status", return_value={"connected": True, "name": "Pixel", "battery": 80, "charging": True}), \
                mock.patch.object(tray.config, "bind_host", return_value=host):
            return _labels(_tray()._build_menu_items())

    def test_unpaired_menu_offers_pairing_but_no_phone_actions(self):
        labels = self._rows()
        self.assertIn(24, labels)
        self.assertNotIn(12, labels)
        self.assertNotIn(25, labels)
        self.assertEqual(labels[1], "Pixel · 80% (charging)")

    def test_paired_menu_and_pending_requests(self):
        labels = self._rows(paired=True, pending=2)
        self.assertEqual(labels[2], "Approve Pairing Request (2)")
        for mid in (12, 13, 15, 25):
            self.assertIn(mid, labels)

    def test_exposure_and_uinput_hints(self):
        self.assertIn(4, self._rows(host="0.0.0.0"))
        self.assertNotIn(4, self._rows(host="192.168.1.20"))
        self.assertIn(3, self._rows(uinput=False))


class TrayActionTests(IsolatedEnvTestCase):
    def _act(self, item_id, standalone=True):
        with mock.patch.object(tray.threading, "Thread", _SyncThread):
            _tray(standalone)._on_menu_action(item_id)

    def test_lock_all_vaults_falls_back_when_daemon_unreachable(self):
        with mock.patch("hyprlink_desktop.server.local_api_post", return_value=None), \
                mock.patch.object(tray.sec, "lock_all_vaults") as lock, \
                mock.patch.object(tray.sec, "audit") as audit, \
                mock.patch.object(tray.qc, "notify"):
            self._act(25)
        lock.assert_called_once()
        audit.assert_called_once_with("tray", "VAULT_LOCKED")

    def test_lock_uses_daemon_when_reachable(self):
        with mock.patch("hyprlink_desktop.server.local_api_post", return_value={"ok": True}) as post, \
                mock.patch.object(tray.sec, "lock_all_vaults") as lock, \
                mock.patch.object(tray.sec, "audit"), mock.patch.object(tray.qc, "notify"):
            self._act(25)
        post.assert_called_once_with("/api/v1/vault/lock", {})
        lock.assert_not_called()

    def test_exposure_item_opens_settings_and_pair_opens_overview(self):
        with mock.patch.object(tray, "_launch_gui") as launch:
            self._act(4)
        launch.assert_called_once_with("--page=settings")
        with mock.patch.object(tray, "_launch_gui") as launch, \
                mock.patch.object(tray.sec, "create_pairing_session") as create:
            self._act(24)
        create.assert_called_once()
        launch.assert_called_once_with("--page=overview")

    def test_notification_toggle_flips_module(self):
        before = tray.config.phone_notifications_enabled()
        self._act(23)
        self.assertEqual(tray.config.phone_notifications_enabled(), not before)


if __name__ == "__main__":
    unittest.main()
