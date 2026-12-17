"""Update check: parsing, privacy toggle, ignore/snooze rules and app compatibility."""

from __future__ import annotations

import json
import time
from unittest import mock

from hyprlink_desktop import config
from hyprlink_desktop import updates
from hyprlink_desktop.system import phone
from hyprlink_desktop.version import AUTH_PROTOCOL, MIN_APP_VERSION, VERSION

from _base import IsolatedEnvTestCase


def _bump(v: str, idx: int = 1) -> str:
    parts = [int(x) for x in v.split(".")]
    parts[idx] += 1
    return ".".join(str(x) for x in parts[: idx + 1] + [0] * (2 - idx))


NEWER = _bump(VERSION)


def _fake_get(tags: list[str], version_py: str):
    def _get(url: str) -> bytes:
        if url == updates.TAGS_URL:
            return json.dumps([{"name": t} for t in tags]).encode()
        assert url.startswith("https://raw.githubusercontent.com/huhncares-cmd/hyprlink-desktop/v"), url
        return version_py.encode()

    return _get


class UpdateParsingTests(IsolatedEnvTestCase):
    def test_latest_tag_ignores_rcs_and_junk(self) -> None:
        tags = json.dumps([{"name": n} for n in ("v2.3.0", "v10.0.0-rc1", "v2.10.0", "latest", "v2.9.9", "v1.0")]).encode()
        self.assertEqual(updates.latest_stable_tag(tags), "v2.10.0")

    def test_version_file_is_parsed_not_executed(self) -> None:
        src = 'import os\nos.system("touch /tmp/pwned")\nVERSION = "9.0.0"\nAUTH_PROTOCOL = 3\nMIN_APP_VERSION = "9.0.0"\nX = __import__("os")\n'
        with mock.patch("os.system") as system:
            self.assertEqual(updates.parse_compat(src), {"version": "9.0.0", "auth_protocol": 3, "min_app_version": "9.0.0"})
            system.assert_not_called()
        self.assertEqual(updates.parse_compat('VERSION = "9.0.0; rm -rf"\nAUTH_PROTOCOL = True\n'), {})
        self.assertEqual(updates.parse_compat("not python ((("), {})

    def test_version_compare(self) -> None:
        self.assertTrue(updates.newer("2.10.0", "2.9.9"))
        self.assertFalse(updates.newer("2.3.0", "2.3.0"))
        self.assertFalse(updates.newer("garbage", "1.0.0"))

    def test_only_https_without_redirects(self) -> None:
        with self.assertRaises(ValueError):
            updates._get("http://api.github.com/")
        self.assertIsNone(updates._NoRedirect().redirect_request(None, None, 302, "", {}, "https://evil.example/"))


class UpdateStatusTests(IsolatedEnvTestCase):
    def _check(self, tags: list[str], version_py: str) -> dict:
        with mock.patch.object(updates, "_get", _fake_get(tags, version_py)):
            updates.check_now()
        return updates.status()

    def test_normal_update_shows_and_can_be_ignored(self) -> None:
        st = self._check([f"v{NEWER}", f"v{VERSION}"], f'VERSION = "{NEWER}"\nAUTH_PROTOCOL = {AUTH_PROTOCOL}\nMIN_APP_VERSION = "{MIN_APP_VERSION}"\n')
        self.assertTrue(st["show_banner"])
        self.assertFalse(st["important"])
        self.assertEqual(st["url"], f"https://github.com/huhncares-cmd/hyprlink-desktop/compare/v{VERSION}...v{NEWER}")
        self.assertTrue(updates.ignore()["ok"])
        self.assertFalse(updates.status()["show_banner"])
        # A newer release brings the banner back.
        newest = _bump(NEWER)
        st = self._check([f"v{newest}"], f'VERSION = "{newest}"\n')
        self.assertTrue(st["show_banner"])

    def test_protocol_change_is_important_and_not_ignorable(self) -> None:
        st = self._check([f"v{NEWER}"], f'AUTH_PROTOCOL = {AUTH_PROTOCOL + 1}\n')
        self.assertTrue(st["important"])
        self.assertFalse(st["ignorable"])
        self.assertFalse(updates.ignore()["ok"])
        self.assertTrue(updates.status()["show_banner"])
        updates.snooze()
        self.assertFalse(updates.status()["show_banner"])

    def test_higher_min_app_version_is_important(self) -> None:
        st = self._check([f"v{NEWER}"], f'MIN_APP_VERSION = "{_bump(MIN_APP_VERSION)}"\n')
        self.assertTrue(st["important"])

    def test_same_or_older_version_shows_nothing(self) -> None:
        self.assertFalse(self._check([f"v{VERSION}"], "")["show_banner"])

    def test_offline_is_silent_and_keeps_last_result(self) -> None:
        self._check([f"v{NEWER}"], "")
        with mock.patch.object(updates, "_get", side_effect=OSError("offline")):
            cache = updates.check_now()
        self.assertTrue(updates.status()["available"])
        self.assertEqual(cache["error"], "OSError")
        # Retried after a few hours, not on every GUI refresh.
        self.assertLess(time.time() - cache["checked_at"], updates.CHECK_INTERVAL)
        self.assertGreater(time.time() - cache["checked_at"], 0)

    def test_disabled_check_never_touches_the_network(self) -> None:
        updates.set_enabled(False)
        with mock.patch.object(updates, "_get", side_effect=AssertionError("network")):
            self.assertFalse(updates.maybe_check_async(force=True))
        self.assertFalse(updates.status()["show_banner"])
        self.assertFalse(config.load_user_config()["update_check"])

    def test_fresh_cache_skips_the_check(self) -> None:
        self._check([f"v{VERSION}"], "")
        with mock.patch.object(updates, "_get", side_effect=AssertionError("network")):
            self.assertFalse(updates.maybe_check_async())


class AppCompatTests(IsolatedEnvTestCase):
    def test_reported_versions_are_validated_and_bounded(self) -> None:
        phone.update_phone(name="P", device_id="dev-a", app_version="2.3.0")
        phone.update_phone(name="P", device_id="dev-b", app_version="2.3.0; rm -rf /")
        phone.update_phone(name="P", device_id="__local__", app_version="1.0.0")
        for i in range(12):
            phone.update_phone(device_id=f"dev-{i}", app_version="2.3.0")
        versions = phone.phone_app_versions()
        self.assertNotIn("dev-b", versions)
        self.assertNotIn("__local__", versions)
        self.assertLessEqual(len(versions), 8)

    def test_only_paired_phones_below_minimum_warn(self) -> None:
        versions = {
            "old": {"version": "0.9.0"},
            "ok": {"version": MIN_APP_VERSION},
            "unpaired": {"version": "0.1.0"},
            "unknown": {"version": ""},
        }
        names = {"old": "Pixel", "ok": "Other", "unknown": "X"}
        warns = updates.app_compat_warnings(versions, names)
        self.assertEqual([w["device_id"] for w in warns], ["old"])
        self.assertEqual(warns[0]["min_app_version"], MIN_APP_VERSION)
