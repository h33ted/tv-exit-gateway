"""Add-on options: parsing and validation."""

from __future__ import annotations

import ipaddress
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

OPTIONS_PATH = Path("/data/options.json")
LOG_LEVELS = ("debug", "info", "warning", "error")


class ConfigError(ValueError):
    """Raised when the add-on options are unusable."""


@dataclass(frozen=True)
class Config:
    gateway_iface: ipaddress.IPv4Interface
    tv_host: str
    tv_ssh_user: str
    tv_ssh_port: int
    parent_interface: str | None
    lan_gateway: ipaddress.IPv4Address | None
    tailscale_hostname: str
    tailscale_auth_key: str | None
    dns_upstreams: tuple[str, ...]
    api_bind: str
    api_port: int
    reconcile_interval: int
    probe_interval: int
    log_level: str
    data_dir: Path = Path("/data")

    @property
    def gateway_ip(self) -> str:
        return str(self.gateway_iface.ip)


def _str(raw: dict[str, Any], key: str) -> str:
    value = raw.get(key)
    return value.strip() if isinstance(value, str) else ""


def _int(raw: dict[str, Any], key: str, default: int, lo: int, hi: int) -> int:
    value = raw.get(key, default)
    if not isinstance(value, int) or isinstance(value, bool) or not lo <= value <= hi:
        raise ConfigError(f"{key} must be an integer between {lo} and {hi}")
    return value


def parse(raw: dict[str, Any], data_dir: Path = Path("/data")) -> Config:
    gw = _str(raw, "gateway_ip")
    if not gw:
        raise ConfigError("gateway_ip is required, for example 192.168.8.250/24")
    if "/" not in gw:
        gw += "/24"
    try:
        iface = ipaddress.IPv4Interface(gw)
    except ValueError as err:
        raise ConfigError(f"gateway_ip {gw!r} is not a valid IPv4 address/prefix") from err
    if iface.ip in (iface.network.network_address, iface.network.broadcast_address):
        raise ConfigError("gateway_ip cannot be the network or broadcast address")

    tv_host = _str(raw, "tv_host")
    if not tv_host:
        raise ConfigError("tv_host is required (the TV's LAN IP or hostname)")

    lan_gateway: ipaddress.IPv4Address | None = None
    if lan := _str(raw, "lan_gateway"):
        try:
            lan_gateway = ipaddress.IPv4Address(lan)
        except ValueError as err:
            raise ConfigError(f"lan_gateway {lan!r} is not a valid IPv4 address") from err
        if lan_gateway not in iface.network:
            raise ConfigError("lan_gateway must be inside the gateway_ip subnet")
        if lan_gateway == iface.ip:
            raise ConfigError("lan_gateway and gateway_ip must differ")

    upstreams_raw = raw.get("dns_upstreams") or ["1.1.1.1", "9.9.9.9"]
    try:
        upstreams = tuple(str(ipaddress.ip_address(str(u).strip())) for u in upstreams_raw)
    except ValueError as err:
        raise ConfigError(f"dns_upstreams must be IP addresses: {err}") from err

    hostname = _str(raw, "tailscale_hostname") or "tv-exit-gateway"
    log_level = _str(raw, "log_level") or "info"
    if log_level not in LOG_LEVELS:
        raise ConfigError(f"log_level must be one of {', '.join(LOG_LEVELS)}")

    return Config(
        gateway_iface=iface,
        tv_host=tv_host,
        tv_ssh_user=_str(raw, "tv_ssh_user") or "root",
        tv_ssh_port=_int(raw, "tv_ssh_port", 22, 1, 65535),
        parent_interface=_str(raw, "parent_interface") or None,
        lan_gateway=lan_gateway,
        tailscale_hostname=hostname,
        tailscale_auth_key=_str(raw, "tailscale_auth_key") or None,
        dns_upstreams=upstreams,
        api_bind=_str(raw, "api_bind") or "127.0.0.1",
        api_port=_int(raw, "api_port", 8765, 1, 65535),
        reconcile_interval=_int(raw, "reconcile_interval", 15, 5, 300),
        probe_interval=_int(raw, "probe_interval", 60, 15, 3600),
        log_level=log_level,
        data_dir=data_dir,
    )


def load(path: Path = OPTIONS_PATH) -> Config:
    return parse(json.loads(path.read_text()), data_dir=path.parent)
