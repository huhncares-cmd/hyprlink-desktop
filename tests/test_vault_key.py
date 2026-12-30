"""A paired phone whose Vault Key is gone gets a new one, but only if somebody at the PC allows it."""

from __future__ import annotations

import base64
import ssl
import threading
import unittest
from unittest import mock

from hyprlink_desktop import security as sec
from hyprlink_desktop import server as srv
from hyprlink_desktop import sessions
from hyprlink_desktop.routes import LIMITER
from hyprlink_desktop.routes import auth as auth_routes

from _base import IsolatedEnvTestCase
from test_security import _gen_keypair, _sign, pair_test_device
import test_security_hardening as _hardening


class VaultKeyTests(IsolatedEnvTestCase):
    _raw_call = _hardening.SecurityHardeningTests._raw_call
    _call = _hardening.SecurityHardeningTests._call

    def setUp(self) -> None:
        super().setUp()
        LIMITER.reset("pair_complete", ip="127.0.0.1")
        server = srv.BridgeServer(("127.0.0.1", 0), sec.tls_context())
        self.port, self.ssl_ctx = server.server_address[1], ssl._create_unverified_context()
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        patcher = mock.patch.object(auth_routes.desk, "announce_pair_request")
        self.announced = patcher.start()
        self.addCleanup(patcher.stop)
        self.phone, self.other = pair_test_device("Phone"), pair_test_device("Other")
        self.new_priv, self.new_pub = _gen_keypair()

    def _ask(self, key: str = "", token: str = "") -> tuple[int, dict]:
        return self._call("POST", "/api/v1/vault/key", {"vault_public_key": key or self.new_pub, "vault_key_hw": "strongbox"}, token=token or self.phone["token"])

    def _unlocks(self, phone: dict, key) -> bool:
        challenge = sec.new_challenge(phone["device_id"], "vault")
        return bool(sec.verify_challenge(phone["device_id"], challenge["challenge_id"], _sign(key, challenge["nonce"]), "vault"))

    def _status(self, req: dict) -> dict:
        return self._call("GET", f"/api/v1/pair/status?id={req['request_id']}", headers={"X-Pair-Secret": req["poll_secret"]})[1]

    def test_replaces_only_this_key_after_it_was_allowed(self) -> None:
        vault, _ = sessions.create_vault_session(self.phone["device_id"])
        code, req = self._ask()
        self.assertEqual(code, 200, req)
        der = [base64.b64decode(k) for k in (self.phone["dev_pub"], self.new_pub)]
        self.assertEqual(req["code"], sec.compute_renewal_sas(req["salt"], *der, sec.tls_cert_der()))
        self.announced.assert_called_once_with("Phone", req["code"], req["request_id"], renews=True)
        self.assertEqual([(p["name"], p["renews"]) for p in sec.pending_pair_requests()], [("Phone", True)])
        self.assertEqual(self._status(req)["status"], "pending")
        self.assertFalse(self._unlocks(self.phone, self.new_priv))

        self.assertTrue(sec.decide_pair_request(req["request_id"], approve=True)["ok"])
        res = self._status(req)
        self.assertEqual((res["status"], res["device_id"], "token" in res), ("approved", self.phone["device_id"], False))
        self.assertTrue(self._unlocks(self.phone, self.new_priv))
        self.assertFalse(self._unlocks(self.phone, self.phone["vlt_priv"]))
        self.assertIsNone(sessions.verify_vault_session(vault, device_id=self.phone["device_id"]))
        self.assertTrue(self._unlocks(self.other, self.other["vlt_priv"]))
        self.assertEqual(len(sec.list_devices()), 2)
        self.assertIsNotNone(sessions.verify_device_session(self.phone["token"]))

    def test_nothing_changes_without_permission(self) -> None:
        _, req = self._ask()
        sec.decide_pair_request(req["request_id"], approve=False)
        self.assertEqual(self._status(req)["status"], "denied")
        self.assertFalse(sec.decide_pair_request(req["request_id"], approve=True)["ok"])
        self.assertTrue(self._unlocks(self.phone, self.phone["vlt_priv"]))
        self.assertFalse(self._unlocks(self.phone, self.new_priv))

    def test_a_removed_phone_does_not_come_back(self) -> None:
        _, req = self._ask()
        sec.revoke_devices(self.phone["device_id"])
        self.assertFalse(sec.decide_pair_request(req["request_id"], approve=True)["ok"])
        self.assertEqual([d["name"] for d in sec.list_devices()], ["Other"])
        self.assertEqual(self._ask()[0], 401)

    def test_refuses_bad_keys_and_too_many_requests(self) -> None:
        for bad in ("nonsense", self.phone["dev_pub"], self.phone["vlt_pub"]):
            self.assertEqual(self._ask(bad)[0], 400, bad)
        self.assertEqual([self._ask()[0] for _ in range(3)], [200, 200, 429])
        self.assertEqual(len(sec.pending_pair_requests()), 1)  # the newest one replaces the others


if __name__ == "__main__":
    unittest.main()
