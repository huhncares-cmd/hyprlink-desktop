"""Invariants for the shipped packaging files."""

from __future__ import annotations

import configparser
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _unit() -> configparser.ConfigParser:
    parser = configparser.ConfigParser(strict=False, interpolation=None)
    parser.optionxform = str  # keep systemd's case-sensitive keys
    parser.read(ROOT / "packaging" / "systemd" / "hyprlink.service", encoding="utf-8")
    return parser


class SystemdUnitTests(unittest.TestCase):
    def test_unit_does_not_isolate_tmp_or_cap_spawned_processes(self):
        service = _unit()["Service"]
        # PrivateTmp hides /tmp MPRIS art and breaks the remote terminal's view of /tmp.
        self.assertNotIn("PrivateTmp", service)
        # Terminal and AI commands live in this cgroup: hard caps OOM-kill builds and GUI apps.
        self.assertNotIn("MemoryMax", service)
        self.assertNotIn("TasksMax", service)

    def test_unit_survives_child_oom_and_keeps_private_umask(self):
        service = _unit()["Service"]
        self.assertEqual(service.get("OOMPolicy"), "continue")
        self.assertEqual(service.get("UMask"), "0077")
        self.assertEqual(service.get("ExecStart"), "/usr/bin/hyprlink serve")


class VersionDriftTests(unittest.TestCase):
    """Every hard-coded version must follow hyprlink_desktop/version.py."""

    @classmethod
    def setUpClass(cls):
        from hyprlink_desktop.version import VERSION

        cls.version = VERSION

    def test_qml_fallback_version_matches_package(self):
        import re

        api = (ROOT / "hyprlink_desktop" / "qml" / "HyprCore" / "Api.qml").read_text(encoding="utf-8")
        match = re.search(r'property string appVersion: "([^"]+)"', api)
        self.assertIsNotNone(match)
        self.assertEqual(match.group(1), self.version)
        for qml in (ROOT / "hyprlink_desktop" / "qml").rglob("*.qml"):
            self.assertNotRegex(qml.read_text(encoding="utf-8"), r'version: "\d+\.\d+\.\d+"', qml.name)

    def test_gui_passes_package_version_to_qml(self):
        src = (ROOT / "hyprlink_desktop" / "gui.py").read_text(encoding="utf-8")
        self.assertIn('f"--version={VERSION}"', src)

    def test_aur_metadata_is_consistent(self):
        import re

        pkgbuild = (ROOT / "packaging" / "aur" / "PKGBUILD").read_text(encoding="utf-8")
        srcinfo = (ROOT / "packaging" / "aur" / ".SRCINFO").read_text(encoding="utf-8")
        self.assertRegex(pkgbuild, rf"(?m)^pkgver={re.escape(self.version)}$")
        self.assertRegex(srcinfo, rf"(?m)^\s*pkgver = {re.escape(self.version)}$")
        sha_pkgbuild = re.search(r"sha256sums=\('([0-9a-f]{64})'\)", pkgbuild)
        sha_srcinfo = re.search(r"sha256sums = ([0-9a-f]{64})", srcinfo)
        self.assertIsNotNone(sha_pkgbuild)
        self.assertIsNotNone(sha_srcinfo)
        self.assertEqual(sha_pkgbuild.group(1), sha_srcinfo.group(1))


class AurHelperPackagingTests(unittest.TestCase):
    """Clipboard helpers are compiled at package build time, never on a user's machine."""

    def setUp(self):
        self.pkgbuild = (ROOT / "packaging" / "aur" / "PKGBUILD").read_text(encoding="utf-8")
        self.srcinfo = (ROOT / "packaging" / "aur" / ".SRCINFO").read_text(encoding="utf-8")

    def test_package_builds_and_installs_the_helpers(self):
        self.assertIn('python -m hyprlink_desktop.clipboard --build-helpers "$srcdir/helpers"', self.pkgbuild)
        self.assertIn('install -Dm755 -t "$pkgdir/usr/lib/hyprlink-desktop" "$srcdir"/helpers/wl-clip-*', self.pkgbuild)

    def test_install_dir_matches_runtime_lookup(self):
        from hyprlink_desktop import clipboard

        self.assertEqual(clipboard.SYSTEM_HELPER_DIR, Path("/usr/lib/hyprlink-desktop"))

    def test_native_binaries_mean_no_arch_any(self):
        self.assertNotIn("arch=('any')", self.pkgbuild)
        self.assertIn("arch = x86_64", self.srcinfo)
        self.assertIn("arch = aarch64", self.srcinfo)

    def test_srcinfo_lists_every_pkgbuild_dependency(self):
        import re

        for kind in ("depends", "makedepends", "optdepends"):
            block = re.search(rf"(?ms)^{kind}=\((.*?)^\)", self.pkgbuild)
            self.assertIsNotNone(block, kind)
            for entry in re.findall(r"'([^']+)'", block.group(1)):
                self.assertIn(f"\t{kind} = {entry}\n", self.srcinfo, f"{kind} {entry!r} missing in .SRCINFO")


if __name__ == "__main__":
    unittest.main()
