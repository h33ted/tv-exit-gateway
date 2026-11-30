from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from gatewayd.probe import Egress, ProbeError
from gatewayd.state import StateStore
from gatewayd.tailscale import Peer, Status
from gatewayd.tv import TvAuthError, TvError, TvRoute


def peer(node_id: str, online: bool = True, exit_opt: bool = True, active: bool = False) -> Peer:
    return Peer(
        id=node_id,
        name=node_id,
        ip=f"100.64.0.{sum(map(ord, node_id)) % 250 + 1}",
        online=online,
        exit_node_option=exit_opt,
        is_exit_node=active,
    )


@dataclass
class FakeTailscale:
    backend: str = "Running"
    peers: dict[str, Peer] = field(default_factory=dict)
    auth_url: str | None = None
    set_calls: list[str | None] = field(default_factory=list)
    up_calls: int = 0

    async def status(self) -> Status:
        return Status(self.backend, self.auth_url, "100.64.0.99", tuple(self.peers.values()))

    async def up(self) -> None:
        self.up_calls += 1

    async def set_exit_node(self, ip: str | None) -> None:
        self.set_calls.append(ip)
        for key, p in self.peers.items():
            self.peers[key] = Peer(p.id, p.name, p.ip, p.online, p.exit_node_option, p.ip == ip)


@dataclass
class FakeTv:
    reachable: bool = True
    key_installed: bool = True
    password: str = "secret"
    applied: list[tuple[str, str | None]] = field(default_factory=list)

    async def apply(self, target_gateway: str, dns_server: str | None) -> TvRoute:
        if not self.reachable:
            raise TvError("connection refused")
        if not self.key_installed:
            raise TvAuthError("the TV rejected the gateway's SSH key")
        self.applied.append((target_gateway, dns_server))
        return TvRoute(previous_gateway=None, device="wlan0")

    async def install_key(self, password: str, public_key: str) -> None:
        if password != self.password:
            raise TvAuthError("the TV rejected that password")
        self.key_installed = True


@dataclass
class FakeProber:
    failing: set[str] = field(default_factory=set)
    tailscale: FakeTailscale | None = None
    calls: int = 0

    async def __call__(self) -> Egress:
        self.calls += 1
        assert self.tailscale is not None
        current = next((p for p in self.tailscale.peers.values() if p.is_exit_node), None)
        if current is None or current.id in self.failing:
            raise ProbeError("timeout")
        return Egress(ip=f"203.0.113.{len(current.id)}", country="XX", checked_at=0.0)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def store(tmp_path):  # type: ignore[no-untyped-def]
    return StateStore(tmp_path / "state.json")
