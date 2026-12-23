"""Connection slots, header-only tokens, audit log size, certificate and redirect hardening."""

from __future__ import annotations

import unittest
from unittest import mock


from hyprlink_desktop.system import phone as phone_mod

from _base import IsolatedEnvTestCase


class AdbDeviceChoiceTests(IsolatedEnvTestCase):
    EMULATOR = "emulator-5554 device product:sdk model:sdk_gphone64 device:emu"
    WIFI = "10.0.0.31:40123 device product:x model:Pixel_11_Pro device:y"
    USB = "2B041FDH2 device product:x model:Pixel_11_Pro device:y"

    def test_the_paired_phone_wins_over_other_attached_devices(self):
        phone_mod.update_phone(ip="10.0.0.31", name="Pixel 11 Pro")
        self.assertEqual(phone_mod._pick_adb_device([self.EMULATOR, self.WIFI])["serial"], "10.0.0.31:40123")
        self.assertEqual(phone_mod._pick_adb_device([self.EMULATOR, self.USB])["serial"], "2B041FDH2")
        self.assertNotIn("ambiguous", phone_mod._pick_adb_device([self.EMULATOR]))
        self.assertEqual(phone_mod._pick_adb_device(["", "abc offline"]), {})

    def test_files_are_not_pushed_when_the_device_is_unclear(self):
        shared = self.tmp / "report.pdf"
        shared.write_bytes(b"x")
        listing = mock.Mock(returncode=0, stdout=f"List of devices attached\n{self.EMULATOR}\n{self.USB}\n", stderr="")
        with mock.patch.object(phone_mod.qc, "run", return_value=listing) as run, mock.patch.object(phone_mod, "kde_push"):
            phone_mod.phone_share_file(str(shared))
            phone_mod.phone_ping()
        commands = [c.args[0] for c in run.call_args_list]
        self.assertFalse([c for c in commands if "push" in c or "keyevent" in c], commands)


if __name__ == "__main__":
    unittest.main()
