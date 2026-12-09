"""Security unit tests: PAM fallback, HMAC tokens, vault rotation, rate limiting, EC P-256 pairing, TLS."""

from __future__ import annotations

import base64
from unittest import mock

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from hyprlink_desktop import security as sec

from _base import IsolatedEnvTestCase


class SecurityTests(IsolatedEnvTestCase):
    def test_session_and_shell_token_separation(self) -> None:
        cfg = sec.load_config()
        sess = sec.create_session_token(cfg)
        self.assertTrue(sec.verify_session_token(sess, cfg))
        self.assertFalse(sec.verify_shell_token(sess, cfg))

        shell = sec.create_shell_token(cfg)
        self.assertTrue(sec.verify_shell_token(shell, cfg))
        self.assertFalse(sec.verify_session_token(shell, cfg))

    def test_rotate_vault_secret_only_revokes_shell_tokens(self) -> None:
        cfg = sec.load_config()
        sess = sec.create_session_token(cfg)
        shell = sec.create_shell_token(cfg)

        sec.rotate_vault_secret()
        cfg2 = sec.load_config()
        self.assertTrue(sec.verify_session_token(sess, cfg2))
        self.assertFalse(sec.verify_shell_token(shell, cfg2))

    def test_rotate_secret_revokes_both_tokens(self) -> None:
        cfg = sec.load_config()
        sess = sec.create_session_token(cfg)
        shell = sec.create_shell_token(cfg)

        sec.rotate_secret()
        cfg2 = sec.load_config()
        self.assertFalse(sec.verify_session_token(sess, cfg2))
        self.assertFalse(sec.verify_shell_token(shell, cfg2))

    def test_rate_limiter_per_ip_and_global_cap(self) -> None:
        rl = sec.RateLimiter(limit=2, window=60, global_limit=5)
        self.assertFalse(rl.blocked("10.0.0.5"))
        rl.fail("10.0.0.5")
        rl.fail("10.0.0.5")
        self.assertTrue(rl.blocked("10.0.0.5"))
        self.assertFalse(rl.blocked("10.0.0.6"))

        for ip in ("10.0.0.7", "10.0.0.8", "10.0.0.9"):
            rl.fail(ip)
        self.assertTrue(rl.blocked("10.0.0.99"))

    def test_ec_p256_pairing_challenge_replay_and_revoke(self) -> None:
        priv = ec.generate_private_key(ec.SECP256R1())
        pub_der = priv.public_key().public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        pub_b64 = base64.b64encode(pub_der).decode()

        req = sec.create_pair_request("Pixel Test", pub_b64, "10.0.0.9")
        self.assertEqual(len(req["code"].replace(" ", "")), 6)
        self.assertEqual(len(sec.pending_pair_requests()), 1)

        decision = sec.decide_pair_request(req["request_id"], approve=True)
        self.assertTrue(decision["ok"])
        st = sec.pair_status(req["request_id"])
        self.assertEqual(st["status"], "approved")
        dev_id = st["device_id"]

        chal = sec.new_challenge(dev_id)
        assert chal is not None
        nonce = base64.b64decode(chal["nonce"])
        sig = priv.sign(nonce, ec.ECDSA(hashes.SHA256()))
        sig_b64 = base64.b64encode(sig).decode()
        self.assertTrue(sec.verify_challenge(dev_id, chal["challenge_id"], sig_b64))
        # Replay must fail
        self.assertFalse(sec.verify_challenge(dev_id, chal["challenge_id"], sig_b64))

        self.assertEqual(sec.revoke_devices(dev_id), 1)
        self.assertIsNone(sec.new_challenge(dev_id))

    def test_pam_rejection_does_not_fallback_to_unix_chkpwd(self) -> None:
        cfg = sec.load_config()
        with mock.patch.object(sec, "_pam_authenticate", return_value=False), \
             mock.patch.object(sec, "_unix_chkpwd", return_value=True) as mock_chkpwd:
            self.assertFalse(sec.verify_password(sec.CURRENT_USER, "secret", cfg))
            mock_chkpwd.assert_not_called()

    def test_pam_unavailable_falls_back_to_unix_chkpwd(self) -> None:
        cfg = sec.load_config()
        with mock.patch.object(sec, "_pam_authenticate", return_value=None), \
             mock.patch.object(sec, "_unix_chkpwd", return_value=True) as mock_chkpwd:
            self.assertTrue(sec.verify_password(sec.CURRENT_USER, "secret", cfg))
            mock_chkpwd.assert_called_once()

    def test_tls_certificate_generation_and_fingerprint(self) -> None:
        cert, key, fp = sec.ensure_tls()
        self.assertTrue(cert.is_file())
        self.assertTrue(key.is_file())
        self.assertEqual(len(fp.split(":")), 32)
