"""Signing in: the answer of the phone only fits the PC and the purpose it was made for."""

from __future__ import annotations

import base64
import hashlib
import unittest
from unittest import mock

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

from hyprlink_desktop import common as qc
from hyprlink_desktop import security as sec

from _base import IsolatedEnvTestCase
from test_security import _gen_keypair, pair_test_device


class SignatureVersionTests(IsolatedEnvTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.phone = pair_test_device()
        self.id = self.phone["device_id"]

    def _login(self, *, version: object = 2, purpose: str = "device", signed: str = "", device: str = "", cert: bytes = b"", claim: object = None) -> bool | None:
        challenge = sec.new_challenge(self.id, purpose)
        self.assertEqual(challenge["signature_version"], 2)
        with mock.patch.object(sec, "tls_cert_der", return_value=cert or sec.tls_cert_der()):
            message = sec.signed_message(signed or purpose, device or self.id, base64.b64decode(challenge["nonce"]), version)
        key = self.phone["dev_priv" if purpose == "device" else "vlt_priv"]
        signature = base64.b64encode(key.sign(message, ec.ECDSA(hashes.SHA256()))).decode()
        return sec.verify_challenge(self.id, challenge["challenge_id"], signature, purpose, version if claim is None else claim)

    def test_same_message_as_the_app(self) -> None:
        # Mirrored in the app (PureLogicTest.kt)
        with mock.patch.object(sec, "tls_cert_der", return_value=bytes([9, 10, 11, 12])):
            message = sec.signed_message("vault", "a1b2c3", bytes(range(32)))
        self.assertEqual(hashlib.sha256(message).hexdigest(), "8dff8af3c31141a31a92e8d07a0e3593c084999a98e6cb4f3756d8a14a34d5f8")

    def test_an_answer_for_something_else_is_worth_nothing(self) -> None:
        self.assertFalse(self._login(cert=b"certificate of another PC"))
        self.assertFalse(self._login(signed="vault"))
        self.assertFalse(self._login(device="another phone"))
        self.assertFalse(self._login(claim=1))
        self.assertTrue(self._login())
        self.assertTrue(self._login(purpose="vault"))

    def test_released_apps_still_sign_in_until_they_are_updated(self) -> None:
        self.assertTrue(self._login(version=1))
        self.assertTrue(self._login(version=1, purpose="vault"))
        self.assertFalse(self._login(version=1, claim=2))
        self.assertTrue(self._login(version=2))
        for purpose in ("device", "vault"):  # an attacker cannot ask for the old way any more
            self.assertFalse(self._login(version=1, purpose=purpose))
        self.assertTrue(self._login(version=2, purpose="vault"))

    def test_odd_versions_count_as_the_old_one(self) -> None:
        for odd in ("2", None, [], 3, -1):
            self.assertTrue(self._login(version=1, claim=odd if odd is not None else "none"), odd)

    def test_a_new_app_never_signs_in_the_old_way(self) -> None:
        _, dev = _gen_keypair()
        _, vault = _gen_keypair()
        for offered, stored in ((2, 2), (1, 1), ("x", 1), (99, 1)):
            session = sec.create_pairing_session()
            req = sec.submit_qr_pairing(session["pair_token"], "New", dev, vault, "10.0.0.5", signature_version=offered)
            device_id = sec.decide_pair_request(req["request_id"], approve=True)["device_id"]
            self.assertEqual(qc.read_json(sec._devices_path(), {})[device_id]["signature_version"], stored)


if __name__ == "__main__":
    unittest.main()
