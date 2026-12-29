"""Unit tests for QR cryptographic pairing, two-key EC P-256 auth, per-device sessions, rate limiting, and TLS."""

from __future__ import annotations

import base64
import time
from unittest import mock

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from hyprlink_desktop import config, qr, sessions
from hyprlink_desktop import security as sec

from _base import IsolatedEnvTestCase


def _gen_keypair():
    priv = ec.generate_private_key(ec.SECP256R1())
    pub_der = priv.public_key().public_bytes(
        serialization.Encoding.DER,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return priv, base64.b64encode(pub_der).decode()


def _sign(priv, nonce_b64: str) -> str:
    sig = priv.sign(base64.b64decode(nonce_b64), ec.ECDSA(hashes.SHA256()))
    return base64.b64encode(sig).decode()


def pair_test_device(name: str = "Test Phone", ip: str = "10.0.0.9"):
    dev_priv, dev_pub = _gen_keypair()
    vlt_priv, vlt_pub = _gen_keypair()
    ps = sec.create_pairing_session()
    req = sec.submit_qr_pairing(
        ps["pair_token"],
        name,
        dev_pub,
        vlt_pub,
        ip,
        device_key_hw="trusted_environment",
        vault_key_hw="strongbox",
    )
    dec = sec.decide_pair_request(req["request_id"], approve=True)
    assert dec["ok"]
    st = sec.poll_pair_status(req["request_id"], req["poll_secret"])
    assert st["status"] == "approved"
    return {
        "device_id": st["device_id"],
        "token": st["token"],
        "dev_priv": dev_priv,
        "vlt_priv": vlt_priv,
        "dev_pub": dev_pub,
        "vlt_pub": vlt_pub,
        "pair_token": ps["pair_token"],
        "code": req["code"],
        "request_id": req["request_id"],
        "poll_secret": req["poll_secret"],
    }


class SecurityTests(IsolatedEnvTestCase):
    def test_qr_encoder_produces_svg_data_uri_and_ascii(self) -> None:
        import shutil
        import subprocess

        uri = "hyprlink://pair?v=2&t=abc123token45678901234567890&fp=0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef&h=test-desktop&u=https%3A%2F%2F192.168.1.20%3A8765"
        svg = qr.to_svg(uri)
        self.assertTrue(svg.startswith("<svg"))
        self.assertIn("</svg>", svg)
        self.assertTrue(qr.to_data_uri(uri).startswith("data:image/svg+xml;base64,"))
        self.assertGreater(len(qr.to_ascii(uri).splitlines()), 10)
        if shutil.which("zbarimg"):
            mat = qr.encode_matrix(uri)
            sz, scale, border = len(mat), 5, 4
            w = (sz + 2 * border) * scale
            rows = [f"P1\n{w} {w}\n"]
            for y in range(-border, sz + border):
                line = "".join(("1" if (0 <= y < sz and 0 <= x < sz and mat[y][x]) else "0") * scale for x in range(-border, sz + border))
                rows.extend([line + "\n"] * scale)
            pbm = self.tmp / "qr-test.pbm"
            pbm.write_text("".join(rows), encoding="ascii")
            res = subprocess.run(["zbarimg", "-q", "--raw", str(pbm)], capture_output=True, text=True, timeout=5)
            self.assertEqual(res.stdout.strip(), uri)

    def test_qr_pairing_two_key_challenge_replay_and_revoke(self) -> None:
        paired = pair_test_device("Test Phone")
        self.assertEqual(len(paired["code"].replace(" ", "")), 6)
        self.assertTrue(paired["token"].startswith("hl_dev_"))

        # Second poll must NOT re-expose the one-time initial session token
        st2 = sec.poll_pair_status(paired["request_id"], paired["poll_secret"])
        self.assertEqual(st2["status"], "approved")
        self.assertNotIn("token", st2)

        # Wrong poll secret must be rejected
        st_bad = sec.poll_pair_status(paired["request_id"], "wrong-secret")
        self.assertEqual(st_bad["status"], "unauthorized")

        # Device Key authenticates purpose='device' only
        dch = sec.new_challenge(paired["device_id"], purpose="device")
        assert dch is not None
        self.assertFalse(sec.verify_challenge(paired["device_id"], dch["challenge_id"], _sign(paired["vlt_priv"], dch["nonce"]), purpose="device"))

        dch2 = sec.new_challenge(paired["device_id"], purpose="device")
        assert dch2 is not None
        dsig = _sign(paired["dev_priv"], dch2["nonce"])
        self.assertTrue(sec.verify_challenge(paired["device_id"], dch2["challenge_id"], dsig, purpose="device"))
        # Replay must fail
        self.assertFalse(sec.verify_challenge(paired["device_id"], dch2["challenge_id"], dsig, purpose="device"))

        # Vault Key authenticates purpose='vault' only; Device Key cannot unlock Vault
        vch = sec.new_challenge(paired["device_id"], purpose="vault")
        assert vch is not None
        self.assertFalse(sec.verify_challenge(paired["device_id"], vch["challenge_id"], _sign(paired["dev_priv"], vch["nonce"]), purpose="vault"))

        vch2 = sec.new_challenge(paired["device_id"], purpose="vault")
        assert vch2 is not None
        self.assertTrue(sec.verify_challenge(paired["device_id"], vch2["challenge_id"], _sign(paired["vlt_priv"], vch2["nonce"]), purpose="vault"))

        # Revoking immediately kills device + all sessions + challenges
        vtok, _ = sessions.create_vault_session(paired["device_id"])
        self.assertIsNotNone(sessions.verify_device_session(paired["token"]))
        self.assertIsNotNone(sessions.verify_vault_session(vtok, device_id=paired["device_id"]))

        self.assertEqual(sec.revoke_devices(paired["device_id"]), 1)
        self.assertIsNone(sec.new_challenge(paired["device_id"], purpose="device"))
        self.assertIsNone(sessions.verify_device_session(paired["token"]))
        self.assertIsNone(sessions.verify_vault_session(vtok, device_id=paired["device_id"]))

    def test_qr_pairing_rejects_replay_and_same_keys(self) -> None:
        ps = sec.create_pairing_session()
        _, pub1 = _gen_keypair()
        _, pub2 = _gen_keypair()

        # Same key for Device and Vault must be rejected (without consuming token before validation)
        with self.assertRaises(ValueError):
            sec.submit_qr_pairing(ps["pair_token"], "BadPhone", pub1, pub1, "10.0.0.2")

        # First valid submission consumes the single-use token
        req = sec.submit_qr_pairing(ps["pair_token"], "GoodPhone", pub1, pub2, "10.0.0.2")
        self.assertTrue(req["request_id"])

        # Replaying the exact same QR token must fail with PermissionError
        _, pub3 = _gen_keypair()
        _, pub4 = _gen_keypair()
        with self.assertRaises(PermissionError):
            sec.submit_qr_pairing(ps["pair_token"], "ReplayPhone", pub3, pub4, "10.0.0.3")

    def test_individual_device_revocation_preserves_other_devices(self) -> None:
        dev_a = pair_test_device("Phone A", "10.0.0.10")
        dev_b = pair_test_device("Phone B", "10.0.0.11")
        vlt_a, _ = sessions.create_vault_session(dev_a["device_id"])
        vlt_b, _ = sessions.create_vault_session(dev_b["device_id"])

        # Cross-device Vault token binding: Vault A cannot be used by Device B
        self.assertIsNone(sessions.verify_vault_session(vlt_a, device_id=dev_b["device_id"]))

        # Revoke Device A only
        self.assertEqual(sec.revoke_devices(dev_a["device_id"]), 1)
        self.assertIsNone(sessions.verify_device_session(dev_a["token"]))
        self.assertIsNone(sessions.verify_vault_session(vlt_a, device_id=dev_a["device_id"]))

        # Device B stays completely functional
        self.assertIsNotNone(sessions.verify_device_session(dev_b["token"]))
        self.assertIsNotNone(sessions.verify_vault_session(vlt_b, device_id=dev_b["device_id"]))

    def test_vault_policy_tightening_invalidates_existing_vault_session(self) -> None:
        dev = pair_test_device("Phone Epoch")
        vtok, _ = sessions.create_vault_session(dev["device_id"])
        self.assertIsNotNone(sessions.verify_vault_session(vtok, device_id=dev["device_id"]))

        # Tightening policy bumps policy_epoch -> old Vault session immediately invalidated
        config.set_module_vault("clipboard", True)
        self.assertIsNone(sessions.verify_vault_session(vtok, device_id=dev["device_id"]))

    def test_vault_stays_open_for_exactly_the_chosen_time(self) -> None:
        # The settings promise this time, so nothing may lock earlier, also when nobody uses it.
        dev = pair_test_device("Phone Idle")
        for minutes in (15, 30, 60):
            config.set_vault_session_ttl(minutes * 60)
            vtok, _ = sessions.create_vault_session(dev["device_id"])
            now = time.time()
            with mock.patch.object(sessions.time, "time", return_value=now + minutes * 60 - 5):
                self.assertIsNotNone(sessions.verify_vault_session(vtok, device_id=dev["device_id"]), minutes)
            with mock.patch.object(sessions.time, "time", return_value=now + minutes * 60 + 5):
                self.assertIsNone(sessions.verify_vault_session(vtok, device_id=dev["device_id"]), minutes)

    def test_last_used_is_the_last_contact_and_not_the_last_login(self) -> None:
        dev = pair_test_device()
        start = time.time()

        def last_used() -> int:
            return next(d["last_used"] for d in sec.list_devices() if d["device_id"] == dev["device_id"])

        with mock.patch.object(sessions.time, "time", return_value=start + 3 * 86400):
            self.assertIsNotNone(sessions.verify_device_session(dev["token"]))
        # Also after the login itself has run out
        for days in (3, 30):
            with mock.patch.object(sessions.time, "time", return_value=start + days * 86400):
                self.assertEqual(last_used(), int(start + 3 * 86400))
        sec.revoke_devices(dev["device_id"])
        sec.list_devices()
        self.assertNotIn(dev["device_id"], sessions._sessions_path().read_text())

    def test_rate_limiter_has_no_global_dos_lockout(self) -> None:
        rl = sec.RateLimiter(limits={"device_auth": (2, 60.0)})
        rl.fail("device_auth", ip="10.0.0.5")
        rl.fail("device_auth", ip="10.0.0.5")
        self.assertTrue(rl.blocked("device_auth", ip="10.0.0.5"))

        # Attacking from 20 other IPs must NEVER lock out legitimate IP 10.0.0.99
        for i in range(20):
            rl.fail("device_auth", ip=f"198.51.100.{i}")
            rl.fail("device_auth", ip=f"198.51.100.{i}")
        self.assertFalse(rl.blocked("device_auth", ip="10.0.0.99"))

    def test_tls_certificate_generation_and_fingerprint(self) -> None:
        cert, key, fp = sec.ensure_tls()
        self.assertTrue(cert.is_file())
        self.assertTrue(key.is_file())
        self.assertEqual(len(fp.split(":")), 32)
