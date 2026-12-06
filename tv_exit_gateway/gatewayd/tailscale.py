"""tailscaled/tailscale CLI integration for the gateway namespace."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .netns import TUN_NAME, Namespace
from .runner import Runner

_LOG = logging.getLogger(__name__)


class TailscaleError(RuntimeError):
    pass


@dataclass(frozen=True)
class Peer:
    id: str
    name: str
    ip: str | None
    online: bool
    exit_node_option: bool
    is_exit_node: bool

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "ip": self.ip, "online": self.online}


@dataclass(frozen=True)
class Status:
    backend_state: str
    auth_url: str | None
    self_ip: str | None
    peers: tuple[Peer, ...]

    @property
    def current_exit(self) -> Peer | None:
        return next((p for p in self.peers if p.is_exit_node), None)

    @property
    def exit_nodes(self) -> tuple[Peer, ...]:
        return tuple(p for p in self.peers if p.exit_node_option)

    def peer(self, node_id: str) -> Peer | None:
        return next((p for p in self.peers if p.id == node_id), None)


def _ipv4(ips: list[str]) -> str | None:
    return next((ip for ip in ips if ":" not in ip), ips[0] if ips else None)


def _short_name(p: dict[str, Any]) -> str:
    dns = str(p.get("DNSName") or "").rstrip(".")
    if dns:
        return dns.split(".")[0]
    return str(p.get("HostName") or p.get("ID") or "unknown")


def parse_status(doc: dict[str, Any]) -> Status:
    peers = []
    for p in (doc.get("Peer") or {}).values():
        peers.append(
            Peer(
                id=str(p.get("ID") or ""),
                name=_short_name(p),
                ip=_ipv4(list(p.get("TailscaleIPs") or [])),
                online=bool(p.get("Online")),
                exit_node_option=bool(p.get("ExitNodeOption")),
                is_exit_node=bool(p.get("ExitNode")),
            )
        )
    peers.sort(key=lambda p: p.name.lower())
    self_ = doc.get("Self") or {}
    return Status(
        backend_state=str(doc.get("BackendState") or "Unknown"),
        auth_url=doc.get("AuthURL") or None,
        self_ip=_ipv4(list(self_.get("TailscaleIPs") or [])),
        peers=tuple(peers),
    )


class Tailscale:
    def __init__(
        self,
        runner: Runner,
        ns: Namespace,
        state_dir: Path,
        hostname: str,
        auth_key: str | None,
        bin_dir: Path = Path("/usr/local/bin"),
    ) -> None:
        self._run = runner.run
        # Swapped by the updater; every CLI call and daemon start uses it.
        self.bin_dir = bin_dir
        self._ns = ns
        self._state_dir = state_dir
        self.socket = str(state_dir / "tailscaled.sock")
        self._hostname = hostname
        self._auth_key = auth_key

    def daemon_argv(self) -> tuple[str, ...]:
        return self._ns.exec_args(
            str(self.bin_dir / "tailscaled"),
            f"--statedir={self._state_dir}",
            f"--socket={self.socket}",
            f"--tun={TUN_NAME}",
        )

    def _cli(self, *args: str) -> tuple[str, ...]:
        return (str(self.bin_dir / "tailscale"), f"--socket={self.socket}", *args)

    async def binary_version(self, bin_dir: Path) -> str:
        res = await self._run(str(bin_dir / "tailscale"), "version", timeout=15)
        return res.stdout

    async def status(self) -> Status:
        res = await self._run(*self._cli("status", "--json"), check=False, timeout=15)
        try:
            return parse_status(json.loads(res.stdout))
        except (json.JSONDecodeError, AttributeError) as err:
            msg = (res.stderr or res.stdout).strip()[:200]
            raise TailscaleError(f"tailscale status failed: {msg}") from err

    async def wait_ready(self, timeout: float = 30) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            try:
                await self.status()
                return
            except TailscaleError:
                if loop.time() >= deadline:
                    raise
                await asyncio.sleep(1)

    async def up(self) -> None:
        args = [
            "up",
            f"--hostname={self._hostname}",
            "--accept-dns=false",
            "--accept-routes=false",
            "--timeout=15s",
        ]
        if self._auth_key:
            args.append(f"--auth-key={self._auth_key}")
        res = await self._run(*self._cli(*args), check=False, timeout=30)
        if res.rc != 0:
            # Expected while the node waits for interactive login; the auth URL is
            # surfaced through status() instead.
            _LOG.info("tailscale up: %s", (res.stderr or res.stdout).strip()[:300])

    async def set_exit_node(self, ip: str | None) -> None:
        await self._run(
            *self._cli("set", f"--exit-node={ip or ''}", "--exit-node-allow-lan-access=true"),
            timeout=20,
        )
