"""Pairing never stores session tokens on disk; TLS key material is private from creation."""

from __future__ import annotations

import os
import ssl
import stat
import time
import unittest
from unittest import mock

from hyprlink_desktop import common as qc
from hyprlink_desktop import security as sec
from hyprlink_desktop import sessions

from _base import IsolatedEnvTestCase
from test_security import _gen_keypair


class PairingTokenStorageTests(IsolatedEnvTestCase):
    def _request(self) -> dict:
        _, dev_pub = _gen_keypair()
        _, vlt_pub = _gen_keypair()
        ps = sec.create_pairing_session()
        return sec.submit_qr_pairing(ps["pair_token"], "Phone", dev_pub, vlt_pub, "10.0.0.5")

    def _requests_file(self) -> str:
        path = qc.runtime_path(sec.PAIR_REQUESTS_NAME)
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def test_approval_writes_no_token_and_first_poll_mints_it_once(self):
        req = self._request()
        self.assertTrue(sec.decide_pair_request(req["request_id"], approve=True)["ok"])
        self.assertNotIn("hl_dev_", self._requests_file())
        self.assertNotIn("issued_token", self._requests_file())

        first = sec.poll_pair_status(req["request_id"], req["poll_secret"])
        self.assertEqual(first["status"], "approved")
        self.assertTrue(first["token"].startswith("hl_dev_"))
        self.assertIsNotNone(sessions.verify_device_session(first["token"]))
        self.assertNotIn(first["token"], self._requests_file())

        second = sec.poll_pair_status(req["request_id"], req["poll_secret"])
        self.assertEqual(second["status"], "approved")
        self.assertNotIn("token", second)

    def test_wrong_secret_never_mints_a_token(self):
        req = self._request()
        sec.decide_pair_request(req["request_id"], approve=True)
        self.assertEqual(sec.poll_pair_status(req["request_id"], "nope")["status"], "unauthorized")
        ok = sec.poll_pair_status(req["request_id"], req["poll_secret"])
        self.assertIn("token", ok)

    def test_device_revoked_before_first_poll_gets_no_token(self):
        req = self._request()
        dec = sec.decide_pair_request(req["request_id"], approve=True)
        sec.revoke_devices(dec["device_id"])
        res = sec.poll_pair_status(req["request_id"], req["poll_secret"])
        self.assertNotIn("token", res)
        self.assertEqual(res["status"], "denied")

    def test_legacy_plaintext_token_is_handed_over_once_and_removed(self):
        req = self._request()
        dec = sec.decide_pair_request(req["request_id"], approve=True)
        legacy, _ = sessions.create_device_session(dec["device_id"])
        data = qc.read_json(qc.runtime_path(sec.PAIR_REQUESTS_NAME), {})
        data[req["request_id"]].pop("token_issued", None)
        data[req["request_id"]]["issued_token"] = legacy
        qc.write_json(qc.runtime_path(sec.PAIR_REQUESTS_NAME), data)

        res = sec.poll_pair_status(req["request_id"], req["poll_secret"])
        self.assertEqual(res["token"], legacy)
        self.assertNotIn(legacy, self._requests_file())
        self.assertNotIn("token", sec.poll_pair_status(req["request_id"], req["poll_secret"]))

    def test_expired_requests_are_pruned_from_disk(self):
        req = self._request()
        data = qc.read_json(qc.runtime_path(sec.PAIR_REQUESTS_NAME), {})
        data["stale"] = {"created": time.time() - sec.PAIR_TTL - 5, "status": "approved", "issued_token": "hl_dev_old"}
        qc.write_json(qc.runtime_path(sec.PAIR_REQUESTS_NAME), data)
        sec.poll_pair_status(req["request_id"], req["poll_secret"])
        content = self._requests_file()
        self.assertNotIn("stale", content)
        self.assertNotIn("hl_dev_old", content)


class TlsKeyGenerationTests(IsolatedEnvTestCase):
    def test_key_is_0600_even_with_permissive_umask(self):
        old = os.umask(0)
        try:
            cert, key, fp = sec.ensure_tls()
        finally:
            os.umask(old)
        self.assertEqual(stat.S_IMODE(key.stat().st_mode), 0o600)
        self.assertEqual(len(fp.split(":")), 32)
        self.assertEqual(list(key.parent.glob(".*.tmp")), [], "temporary key/cert files left behind")

    def test_key_file_is_never_created_with_a_wider_mode(self):
        modes: list[int] = []
        real_open = os.open

        def spy(path, flags, mode=0o777, *a, **kw):
            if str(path).endswith(".tmp") and "key.pem" in str(path):
                modes.append(mode)
            return real_open(path, flags, mode, *a, **kw)

        with mock.patch.object(sec.os, "open", side_effect=spy):
            sec.ensure_tls()
        self.assertEqual(modes, [0o600])

    def test_generated_pair_loads_and_fingerprint_is_stable(self):
        cert, key, fp1 = sec.ensure_tls()
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(str(cert), str(key))  # raises if cert and key do not match
        _, _, fp2 = sec.ensure_tls()
        self.assertEqual(fp1, fp2)

    def test_missing_key_regenerates_both_files(self):
        cert, key, fp1 = sec.ensure_tls()
        key.unlink()
        cert2, key2, fp2 = sec.ensure_tls()
        self.assertNotEqual(fp1, fp2)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(str(cert2), str(key2))


if __name__ == "__main__":
    unittest.main()
