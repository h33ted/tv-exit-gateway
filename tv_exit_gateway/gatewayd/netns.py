"""The gateway's own network namespace, with a macvlan leg on the LAN.

Running tailscaled in a separate namespace keeps the exit node away from the
Home Assistant host (and any other Tailscale instance on it), and gives LAN
clients a dedicated IP to use as their default gateway.
"""

from __future__ import annotations

import ipaddress
import logging
import re
from pathlib import Path

from .runner import Runner

_LOG = logging.getLogger(__name__)

NS_NAME = "tvgw"
MACVLAN = "tvgw0"
TUN_NAME = "tailscale0"

_DEFAULT_ROUTE = re.compile(r"^default via (\S+) dev (\S+)", re.MULTILINE)


def parse_default_route(output: str) -> tuple[str, str] | None:
    """Return (gateway, device) from `ip -4 route show default` output."""
    match = _DEFAULT_ROUTE.search(output)
    return (match.group(1), match.group(2)) if match else None


class Namespace:
    def __init__(self, runner: Runner, name: str = NS_NAME, etc_root: Path = Path("/etc")) -> None:
        self._run = runner.run
        self.name = name
        self._resolv = etc_root / "netns" / name / "resolv.conf"

    def exec_args(self, *argv: str) -> tuple[str, ...]:
        return ("ip", "netns", "exec", self.name, *argv)

    async def detect_default_route(self) -> tuple[str, str]:
        res = await self._run("ip", "-4", "route", "show", "default")
        route = parse_default_route(res.stdout)
        if route is None:
            raise RuntimeError("host has no IPv4 default route; set lan_gateway/parent_interface")
        return route

    async def setup(self, parent: str, iface: ipaddress.IPv4Interface, lan_gateway: str) -> None:
        await self.teardown()
        x = self.exec_args
        _LOG.info(
            "Creating namespace %s with %s on %s via %s", self.name, iface, parent, lan_gateway
        )
        await self._run("ip", "netns", "add", self.name)
        await self._run(
            "ip", "link", "add", MACVLAN, "link", parent, "type", "macvlan", "mode", "bridge"
        )
        await self._run("ip", "link", "set", MACVLAN, "netns", self.name)
        await self._run(*x("ip", "link", "set", "lo", "up"))
        await self._run(*x("ip", "addr", "add", str(iface), "dev", MACVLAN))
        await self._run(*x("ip", "link", "set", MACVLAN, "up"))
        await self._run(*x("ip", "route", "add", "default", "via", lan_gateway))
        # Docker mounts /proc/sys read-only. `ip netns exec` runs in a private mount
        # namespace, so a fresh proc mount there is writable and affects only this
        # namespace's sysctls. IPv6 is switched off so it cannot bypass the tunnel.
        await self._run(
            *x(
                "sh",
                "-c",
                "mount -t proc proc /proc"
                " && sysctl -qw net.ipv4.ip_forward=1"
                " && { sysctl -qw net.ipv6.conf.all.disable_ipv6=1 || true; }",
            )
        )
        # LAN clients leave through the tunnel under the gateway's tailnet address.
        await self._run(
            *x("iptables", "-t", "nat", "-A", "POSTROUTING", "-o", TUN_NAME, "-j", "MASQUERADE")
        )
        # Tunnel MTU is 1280; clamp MSS so streaming TCP sessions don't stall on PMTU.
        await self._run(
            *x(
                "iptables",
                "-t",
                "mangle",
                "-A",
                "FORWARD",
                "-o",
                TUN_NAME,
                "-p",
                "tcp",
                "--tcp-flags",
                "SYN,RST",
                "SYN",
                "-j",
                "TCPMSS",
                "--clamp-mss-to-pmtu",
            )
        )
        # `ip netns exec` bind-mounts this over /etc/resolv.conf for processes in the
        # namespace, so tailscaled and curl resolve through our own dnsmasq.
        self._resolv.parent.mkdir(parents=True, exist_ok=True)
        self._resolv.write_text("nameserver 127.0.0.1\n")

    async def teardown(self) -> None:
        # Deleting the namespace also destroys the macvlan that lives in it.
        await self._run("ip", "netns", "del", self.name, check=False)
        await self._run("ip", "link", "del", MACVLAN, check=False)
