"""Connection slots, header-only tokens, audit log size, certificate and redirect hardening."""

from __future__ import annotations

import threading
import unittest
from unittest import mock


from hyprlink_desktop import policy as pol
from hyprlink_desktop import security as sec
from hyprlink_desktop import server as srv
from hyprlink_desktop.system import phone as phone_mod

from _base import IsolatedEnvTestCase
from test_security import pair_test_device


class HeaderOnlyTokenTests(IsolatedEnvTestCase):
    def test_tokens_in_the_url_are_ignored(self):
        self.server = srv.BridgeServer(("127.0.0.1", 0), sec.tls_context())
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        import http.client
        import ssl

        token = pair_test_device("Phone A", "10.0.0.31")["token"]
        for path, headers, expected in (
            (f"/api/v1/auth/me?token={token}", {}, 401),
            ("/api/v1/auth/me", {"Authorization": f"Bearer {token}"}, 200),
        ):
            conn = http.client.HTTPSConnection("127.0.0.1", self.server.server_address[1], timeout=5, context=ssl._create_unverified_context())
            conn.request("GET", path, headers=headers)
            self.assertEqual(conn.getresponse().status, expected)
            conn.close()
        self.assertEqual(pol.extract_vault_token({"X-Vault-Token": "v"}), "v")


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
