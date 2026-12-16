"""Local interface addresses offered as one-click listen addresses in Settings."""

from __future__ import annotations

import ipaddress
import json

from .. import common as qc

_TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")
_VIRTUAL_PREFIXES = ("docker", "br-", "veth", "virbr", "vnet", "lxc", "podman", "cni", "flannel")
_VPN_PREFIXES = ("wg", "tun", "tap", "zt", "nordlynx", "proton", "mullvad")


def classify_interface(ifname: str, ip: str) -> str | None:
    """Returns 'tailscale', 'vpn' or 'lan' for addresses worth offering; None to hide."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return None
    name = (ifname or "").lower()
    if addr.is_loopback or addr.is_link_local or addr.is_multicast or addr.is_unspecified:
        return None
    if name.startswith(_VIRTUAL_PREFIXES):
        return None
    if name.startswith("tailscale") or (isinstance(addr, ipaddress.IPv4Address) and addr in _TAILSCALE_NET):
        return "tailscale"
    if name.startswith(_VPN_PREFIXES):
        return "vpn"
    return "lan"


_ORDER = {"tailscale": 0, "vpn": 1, "lan": 2}


def bind_candidates() -> list[dict]:
    """[{'ip', 'iface', 'kind'}] for active IPv4 interfaces, private networks first (Tailscale, VPN, LAN)."""
    res = qc.run(["ip", "-j", "-4", "addr", "show", "up"], timeout=2.0)
    try:
        data = json.loads(res.stdout) if res and res.returncode == 0 else []
    except ValueError:
        data = []
    out: list[dict] = []
    seen: set[str] = set()
    for link in data if isinstance(data, list) else []:
        if not isinstance(link, dict):
            continue
        ifname = str(link.get("ifname") or "")
        for info in link.get("addr_info") or []:
            ip = str((info or {}).get("local") or "")
            kind = classify_interface(ifname, ip)
            if kind and ip not in seen:
                seen.add(ip)
                out.append({"ip": ip, "iface": ifname[:32], "kind": kind})
    out.sort(key=lambda c: (_ORDER[c["kind"]], c["iface"], c["ip"]))
    return out[:8]


def bind_exposure(host: str) -> str:
    """'all' (every interface incl. public Wi-Fi), 'loopback', or 'interface' for a specific address."""
    h = (host or "").strip()
    if h in ("", "0.0.0.0", "::", "*"):
        return "all"
    try:
        return "loopback" if ipaddress.ip_address(h).is_loopback else "interface"
    except ValueError:
        return "interface"
