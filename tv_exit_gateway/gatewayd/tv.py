"""Steering the TV: switch its default route (and DNS) between router and gateway.

The TV only needs `ip` and `iptables -t nat` with DNAT, which is all a stripped
webOS kernel offers. Every call is idempotent, so the reconcile loop can simply
reapply it to undo whatever DHCP renewals or reboots did in between.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import asyncssh

_LOG = logging.getLogger(__name__)

CHAIN = "TVEXITGW"
_IPV4 = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")


class TvError(RuntimeError):
    pass


class TvAuthError(TvError):
    """The TV refused our credentials (key not installed, or wrong password)."""


@dataclass(frozen=True)
class TvRoute:
    previous_gateway: str | None
    device: str | None


def build_script(target_gateway: str, dns_server: str | None) -> str:
    """Shell script (busybox sh) that points the TV's default route at target_gateway.

    dns_server: when set, outgoing DNS (except to loopback resolvers) is DNATed
    to it; when None, the redirect chain is emptied.
    """
    if not _IPV4.match(target_gateway) or (dns_server and not _IPV4.match(dns_server)):
        raise ValueError("addresses must be plain IPv4")
    lines = [
        "set -e",
        f"GW={target_gateway}",
        "DEV=$(ip route get $GW | sed -n 's/.* dev \\([^ ]*\\).*/\\1/p' | head -n1)",
        '[ -n "$DEV" ] || { echo "no route to $GW" >&2; exit 2; }',
        "CUR=$(ip route show default | sed -n 's/^default via \\([^ ]*\\).*/\\1/p' | head -n1)",
        '[ "$CUR" = "$GW" ] || ip route replace default via $GW dev "$DEV"',
        f"iptables -t nat -N {CHAIN} 2>/dev/null || true",
        f"iptables -t nat -F {CHAIN}",
    ]
    if dns_server:
        for proto in ("udp", "tcp"):
            lines.append(
                f"iptables -t nat -A {CHAIN} -p {proto} --dport 53 ! -d 127.0.0.0/8 "
                f"-j DNAT --to-destination {dns_server}:53"
            )
    lines += [
        f"iptables -t nat -C OUTPUT -j {CHAIN} 2>/dev/null || iptables -t nat -I OUTPUT -j {CHAIN}",
        'echo "OK ${CUR:--} $DEV"',
    ]
    return "\n".join(lines) + "\n"


def parse_result(stdout: str) -> TvRoute:
    for line in stdout.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[0] == "OK":
            prev = None if parts[1] == "-" else parts[1]
            return TvRoute(previous_gateway=prev, device=parts[2])
    raise TvError(f"unexpected output from TV: {stdout.strip()[:200]!r}")


def install_key_script(public_key: str) -> str:
    """Idempotently append public_key to the login user's authorized_keys."""
    if "\n" in public_key or not public_key.startswith("ssh-"):
        raise ValueError("not an OpenSSH public key line")
    key = shlex.quote(public_key)
    return (
        "set -e\n"
        'D="$HOME/.ssh"; F="$D/authorized_keys"\n'
        'mkdir -p "$D"; touch "$F"\n'
        f'grep -qxF {key} "$F" || echo {key} >> "$F"\n'
        'chmod 700 "$D"; chmod 600 "$F"\n'
        "echo INSTALLED\n"
    )


def ensure_keypair(directory: Path) -> str:
    """Create the gateway's SSH identity on first run; return the public key line."""
    directory.mkdir(parents=True, exist_ok=True)
    private = directory / "id_ed25519"
    public = directory / "id_ed25519.pub"
    if not private.exists():
        key = asyncssh.generate_private_key("ssh-ed25519", comment="tv-exit-gateway")
        key.write_private_key(str(private))
        private.chmod(0o600)
        key.write_public_key(str(public))
    return public.read_text().strip()


class TvController:
    def __init__(
        self,
        host: str,
        port: int,
        user: str,
        ssh_dir: Path,
        connect_timeout: float = 8,
        command_timeout: float = 20,
    ) -> None:
        self._host = host
        self._port = port
        self._user = user
        self._key = ssh_dir / "id_ed25519"
        self._known_hosts = ssh_dir / "known_hosts"
        self._connect_timeout = connect_timeout
        self._command_timeout = command_timeout
        self._conn: asyncssh.SSHClientConnection | None = None

    def _host_entry(self) -> str:
        return self._host if self._port == 22 else f"[{self._host}]:{self._port}"

    async def _open(self, **auth: Any) -> asyncssh.SSHClientConnection:
        first_contact = not self._known_hosts.exists()
        conn = await asyncio.wait_for(
            asyncssh.connect(
                self._host,
                port=self._port,
                username=self._user,
                known_hosts=None if first_contact else str(self._known_hosts),
                agent_path=None,
                keepalive_interval=30,
                **auth,
            ),
            self._connect_timeout,
        )
        if first_contact:
            # Trust on first use, pinned from then on.
            host_key = conn.get_server_host_key()
            if host_key is not None:
                line = host_key.export_public_key().decode().strip()
                self._known_hosts.write_text(f"{self._host_entry()} {line}\n")
                _LOG.info("Pinned TV host key for %s", self._host_entry())
        return conn

    async def _connection(self) -> asyncssh.SSHClientConnection:
        if self._conn is None or self._conn.is_closed():
            self._conn = await self._open(client_keys=[str(self._key)])
        return self._conn

    def _drop(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    async def apply(self, target_gateway: str, dns_server: str | None) -> TvRoute:
        script = build_script(target_gateway, dns_server)
        try:
            conn = await self._connection()
            res = await asyncio.wait_for(conn.run(script, check=False), self._command_timeout)
        except asyncssh.PermissionDenied as err:
            self._drop()
            raise TvAuthError("the TV rejected the gateway's SSH key") from err
        except (OSError, asyncssh.Error, TimeoutError) as err:
            self._drop()
            raise TvError(f"{type(err).__name__}: {err}") from err
        if res.exit_status != 0:
            raise TvError(str(res.stderr or res.stdout).strip()[:200] or f"exit {res.exit_status}")
        route = parse_result(str(res.stdout))
        if route.previous_gateway != target_gateway:
            _LOG.info(
                "TV default route %s -> %s (%s)",
                route.previous_gateway,
                target_gateway,
                route.device,
            )
        return route

    async def install_key(self, password: str, public_key: str) -> None:
        """Log in once with the password and authorise the gateway's key."""
        script = install_key_script(public_key)
        try:
            conn = await self._open(client_keys=[], password=password)
        except asyncssh.PermissionDenied as err:
            raise TvAuthError("the TV rejected that password") from err
        except (OSError, asyncssh.Error, TimeoutError) as err:
            raise TvError(f"{type(err).__name__}: {err}") from err
        try:
            res = await asyncio.wait_for(conn.run(script, check=False), self._command_timeout)
        except (OSError, asyncssh.Error, TimeoutError) as err:
            raise TvError(f"{type(err).__name__}: {err}") from err
        finally:
            conn.close()
        if res.exit_status != 0 or "INSTALLED" not in str(res.stdout):
            raise TvError(str(res.stderr or res.stdout).strip()[:200] or "key install failed")
        self._drop()  # reconnect with the key from now on
        _LOG.info("Installed the gateway's SSH key on the TV")

    async def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            with contextlib.suppress(Exception):
                await self._conn.wait_closed()
            self._conn = None
