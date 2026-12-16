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


if __name__ == "__main__":
    unittest.main()
