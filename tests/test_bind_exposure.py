"""Listen-address exposure classification and one-click interface candidates."""

from __future__ import annotations

import json
import subprocess
import unittest
from unittest import mock

from hyprlink_desktop.system import network


def _ip_json(links):
    return subprocess.CompletedProcess([], 0, stdout=json.dumps(links), stderr="")


class BindExposureTests(unittest.TestCase):
    def test_exposure(self):
        for host in ("", "0.0.0.0", "::", "*"):
            self.assertEqual(network.bind_exposure(host), "all", host)
        self.assertEqual(network.bind_exposure("127.0.0.1"), "loopback")
        self.assertEqual(network.bind_exposure("::1"), "loopback")
        self.assertEqual(network.bind_exposure("192.168.1.20"), "interface")
        self.assertEqual(network.bind_exposure("100.101.102.103"), "interface")

    def test_candidates_sorted_and_filtered(self):
        links = [
            {"ifname": "lo", "addr_info": [{"local": "127.0.0.1"}]},
            {"ifname": "wlan0", "addr_info": [{"local": "192.168.1.20"}]},
            {"ifname": "docker0", "addr_info": [{"local": "172.17.0.1"}]},
            {"ifname": "br-1a2b", "addr_info": [{"local": "172.18.0.1"}]},
            {"ifname": "tailscale0", "addr_info": [{"local": "100.101.102.103"}]},
            {"ifname": "wg0", "addr_info": [{"local": "10.8.0.2"}]},
            {"ifname": "eth0", "addr_info": [{"local": "169.254.3.4"}, {"local": "192.168.1.20"}]},
        ]
        with mock.patch.object(network.qc, "run", return_value=_ip_json(links)):
            got = network.bind_candidates()
        self.assertEqual(
            [(c["kind"], c["iface"], c["ip"]) for c in got],
            [("tailscale", "tailscale0", "100.101.102.103"), ("vpn", "wg0", "10.8.0.2"), ("lan", "wlan0", "192.168.1.20")],
        )

    def test_candidates_survive_missing_or_broken_ip_tool(self):
        with mock.patch.object(network.qc, "run", return_value=None):
            self.assertEqual(network.bind_candidates(), [])
        bad = subprocess.CompletedProcess([], 0, stdout="not json", stderr="")
        with mock.patch.object(network.qc, "run", return_value=bad):
            self.assertEqual(network.bind_candidates(), [])
        weird = _ip_json([{"ifname": "x", "addr_info": [None, {"local": "nonsense"}]}, "str"])
        with mock.patch.object(network.qc, "run", return_value=weird):
            self.assertEqual(network.bind_candidates(), [])

    def test_cgnat_address_counts_as_tailscale_even_with_other_ifname(self):
        self.assertEqual(network.classify_interface("enp3s0", "100.64.1.1"), "tailscale")


if __name__ == "__main__":
    unittest.main()
