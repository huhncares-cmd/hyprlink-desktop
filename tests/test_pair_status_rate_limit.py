"""The public pairing status poll is rate limited per IP."""

from __future__ import annotations

import unittest
from unittest import mock

from hyprlink_desktop import security as sec
from hyprlink_desktop.routes import LIMITER
from hyprlink_desktop.routes import auth as auth_routes

from _base import IsolatedEnvTestCase


class _Req:
    def __init__(self, ip: str):
        self.ip = ip
        self.h = mock.Mock()
        self.h.headers = {}

    def q(self, key, default=""):
        return {"id": "req1", "secret": "s"}.get(key, default)


class PairStatusRateLimitTests(IsolatedEnvTestCase):
    def test_polls_beyond_the_limit_get_429_without_touching_disk(self):
        limit, _window = LIMITER.limits["pair_status"]
        with mock.patch.object(sec, "poll_pair_status", return_value={"status": "pending"}) as poll:
            for _ in range(limit):
                res = auth_routes.pair_status(_Req("10.0.0.9"))
                self.assertIsInstance(res, dict)
            code, body = auth_routes.pair_status(_Req("10.0.0.9"))
        self.assertEqual(code, 429)
        self.assertFalse(body["ok"])
        self.assertEqual(poll.call_count, limit)

    def test_limit_is_per_ip_and_covers_normal_app_polling(self):
        limit, window = LIMITER.limits["pair_status"]
        self.assertGreaterEqual(limit / window * 60, 60 / 1.4 * 1.5, "must tolerate the app's 1.4 s poll interval")
        with mock.patch.object(sec, "poll_pair_status", return_value={"status": "pending"}):
            for _ in range(limit + 1):
                auth_routes.pair_status(_Req("10.0.0.9"))
            res = auth_routes.pair_status(_Req("10.0.0.10"))
        self.assertIsInstance(res, dict)
        self.assertTrue(res["ok"])


if __name__ == "__main__":
    unittest.main()
