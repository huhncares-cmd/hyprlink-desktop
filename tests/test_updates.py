"""Update check: parsing, privacy toggle, ignore/snooze rules and app compatibility."""

from __future__ import annotations

import json
import time
import urllib.error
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


def _not_found(url: str) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(url, 404, "Not Found", None, None)


def _fake_get(tag: str, version_py: str, shell_tag: str = ""):
    """GitHub with one release per repository; '' is a repository without any."""
    releases = {updates.LATEST_URL.format(repo=updates.REPO): tag, updates.LATEST_URL.format(repo=updates.SHELL_REPO): shell_tag}

    def _get(url: str) -> bytes:
        if url in releases:
            if not releases[url]:
                raise _not_found(url)
            return json.dumps({"tag_name": releases[url], "draft": False, "prerelease": False}).encode()
        assert url.startswith("https://raw.githubusercontent.com/huhncares-cmd/hyprlink-desktop/v"), url
        return version_py.encode()

    return _get


class UpdateParsingTests(IsolatedEnvTestCase):
    def test_only_published_stable_releases_count(self) -> None:
        def tag(**release) -> str:
            return updates.release_tag(json.dumps(release).encode())

        self.assertEqual(tag(tag_name="v2.10.0", draft=False, prerelease=False), "v2.10.0")
        for bad in ({"tag_name": "v3.0.0-rc.1"}, {"tag_name": "latest"}, {"tag_name": "v3.0.0", "draft": True}, {"tag_name": "v3.0.0", "prerelease": True}, {}):
            self.assertEqual(tag(**bad), "", bad)
        self.assertEqual(updates.release_tag(b'[{"name": "v9.0.0"}]'), "")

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
    def setUp(self) -> None:
        super().setUp()
        patcher = mock.patch.object(config, "XDG_CONFIG_HOME", self.tmp / "config")
        patcher.start()
        self.addCleanup(patcher.stop)

    def _check(self, tag: str, version_py: str, shell_tag: str = "") -> dict:
        with mock.patch.object(updates, "_get", _fake_get(tag, version_py, shell_tag)):
            updates.check_now()
        return updates.status()

    def test_normal_update_shows_and_can_be_ignored(self) -> None:
        st = self._check(f"v{NEWER}", f'VERSION = "{NEWER}"\nAUTH_PROTOCOL = {AUTH_PROTOCOL}\nMIN_APP_VERSION = "{MIN_APP_VERSION}"\n')
        self.assertTrue(st["show_banner"])
        self.assertFalse(st["important"])
        self.assertEqual(st["url"], f"https://github.com/huhncares-cmd/hyprlink-desktop/releases/tag/v{NEWER}")
        self.assertTrue(updates.ignore()["ok"])
        self.assertFalse(updates.status()["show_banner"])
        # A newer release brings the banner back.
        newest = _bump(NEWER)
        st = self._check(f"v{newest}", f'VERSION = "{newest}"\n')
        self.assertTrue(st["show_banner"])

    def test_protocol_change_is_important_and_not_ignorable(self) -> None:
        st = self._check(f"v{NEWER}", f'AUTH_PROTOCOL = {AUTH_PROTOCOL + 1}\n')
        self.assertTrue(st["important"])
        self.assertFalse(st["ignorable"])
        self.assertFalse(updates.ignore()["ok"])
        self.assertTrue(updates.status()["show_banner"])
        updates.snooze()
        self.assertFalse(updates.status()["show_banner"])

    def test_higher_min_app_version_is_important(self) -> None:
        st = self._check(f"v{NEWER}", f'MIN_APP_VERSION = "{_bump(MIN_APP_VERSION)}"\n')
        self.assertTrue(st["important"])

    def test_same_or_older_version_shows_nothing(self) -> None:
        self.assertFalse(self._check(f"v{VERSION}", "")["show_banner"])

    def test_offline_is_silent_and_keeps_last_result(self) -> None:
        self._check(f"v{NEWER}", "")
        with mock.patch.object(updates, "_get", side_effect=OSError("offline")):
            cache = updates.check_now()
        self.assertTrue(updates.status()["available"])
        self.assertEqual(cache["error"], "OSError")
        # Retried after a few hours, not on every GUI refresh.
        self.assertLess(time.time() - cache["checked_at"], updates.CHECK_INTERVAL)
        self.assertGreater(time.time() - cache["checked_at"], 0)

    def test_disabled_check_asks_nothing_by_itself(self) -> None:
        updates.set_enabled(False)
        with mock.patch.object(updates, "_get", side_effect=AssertionError("network")):
            self.assertFalse(updates.maybe_check_async())
        self.assertFalse(updates.status()["show_banner"])
        self.assertFalse(config.load_user_config()["update_check"])

    def test_check_now_works_with_the_daily_check_off(self) -> None:
        updates.set_enabled(False)
        with mock.patch.object(updates, "_get", _fake_get(f"v{NEWER}", "")):
            self.assertTrue(updates.maybe_check_async(force=True))
            with updates._CHECK_LOCK:  # held by the check until it is done
                pass
        st = updates.status()
        self.assertEqual(st["latest"], NEWER)
        self.assertFalse(st["show_banner"])

    def test_without_a_release_there_is_no_update(self) -> None:
        st = self._check("", "")
        self.assertFalse(st["available"])
        self.assertEqual(st["error"], "")
        self.assertGreater(st["checked_at"], time.time() - 60)

    def test_fresh_cache_skips_the_check(self) -> None:
        self._check(f"v{VERSION}", "")
        with mock.patch.object(updates, "_get", side_effect=AssertionError("network")):
            self.assertFalse(updates.maybe_check_async())


class ShellUpdateTests(IsolatedEnvTestCase):
    """The dotfiles: only looked up when they are in use, and independent of the desktop."""

    def setUp(self) -> None:
        super().setUp()
        # Never the real ~/.config: these tests create links in it.
        patcher = mock.patch.object(config, "XDG_CONFIG_HOME", self.tmp / "config")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.checkout = self.tmp / "checkout" / "quickshell"
        self.asked: list[str] = []

    def _install(self, version: str = "3.0.0") -> None:
        """Linked the way stow_all.sh does it, but with the version file not linked yet."""
        self.checkout.mkdir(parents=True, exist_ok=True)
        (self.checkout / "shell.qml").write_text("")
        (self.checkout / "hyprlink-shell.version").write_text(version + "\n")
        link = config.XDG_CONFIG_HOME / "quickshell" / "shell.qml"
        link.parent.mkdir(parents=True, exist_ok=True)
        if not link.is_symlink():
            link.symlink_to(self.checkout / "shell.qml")

    def _check(self, shell_tag: str) -> dict:
        fake = _fake_get(f"v{VERSION}", "", shell_tag)

        def _get(url: str) -> bytes:
            self.asked.append(url)
            return fake(url)

        with mock.patch.object(updates, "_get", _get):
            updates.check_now()
        return updates.status()

    def test_not_installed_is_not_asked_for(self) -> None:
        shell = self._check("v9.0.0")["shell"]
        self.assertEqual((shell["current"], shell["available"]), ("", False))
        self.assertFalse([u for u in self.asked if "hyprlink-shell" in u])

    def test_a_newer_release_shows_its_own_banner(self) -> None:
        self._install()
        st = self._check("v3.1.0")
        self.assertFalse(st["show_banner"])
        self.assertTrue(st["shell"]["show_banner"])
        self.assertEqual(st["shell"]["url"], "https://github.com/huhncares-cmd/hyprlink-shell/releases/tag/v3.1.0")
        self.assertFalse(updates.snooze(shell=True)["shell"]["show_banner"])

    def test_ignoring_the_dotfiles_does_not_ignore_the_desktop(self) -> None:
        self._install()
        self._check("v3.1.0")
        self.assertTrue(updates.ignore(shell=True)["ok"])
        self.assertFalse(updates.status()["shell"]["show_banner"])
        self.assertNotIn("update_ignored_version", config.load_user_config())
        self.assertTrue(self._check("v3.2.0")["shell"]["show_banner"])

    def test_after_the_pull_the_banner_is_gone(self) -> None:
        self._install()
        self._check("v3.1.0")
        self._install("3.1.0")
        self.assertFalse(updates.status()["shell"]["available"])

    def test_a_broken_version_file_counts_as_not_installed(self) -> None:
        self._install("$(reboot)")
        self.assertEqual(updates.shell_version(), "")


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
