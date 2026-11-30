import ipaddress

import pytest

from gatewayd.config import ConfigError, parse
from gatewayd.netns import parse_default_route
from gatewayd.probe import ProbeError, parse_probe
from gatewayd.tailscale import parse_status

STATUS = {
    "BackendState": "Running",
    "AuthURL": "",
    "Self": {"TailscaleIPs": ["100.64.0.10", "fd7a::10"]},
    "Peer": {
        "k1": {
            "ID": "nB",
            "HostName": "box-b",
            "DNSName": "beta.tail.ts.net.",
            "TailscaleIPs": ["fd7a::2", "100.64.0.2"],
            "Online": True,
            "ExitNodeOption": True,
            "ExitNode": True,
        },
        "k2": {"ID": "nA", "HostName": "alpha", "TailscaleIPs": ["100.64.0.1"], "Online": False},
    },
}


def test_parse_status() -> None:
    st = parse_status(STATUS)
    assert st.backend_state == "Running"
    assert st.auth_url is None
    assert st.self_ip == "100.64.0.10"
    assert [p.name for p in st.peers] == ["alpha", "beta"]
    assert st.current_exit is not None and st.current_exit.ip == "100.64.0.2"
    assert [p.id for p in st.exit_nodes] == ["nB"]
    assert st.peer("nA") is not None and not st.peer("nA").online  # type: ignore[union-attr]


def test_parse_status_empty_peers() -> None:
    st = parse_status({"BackendState": "NeedsLogin", "AuthURL": "https://login", "Peer": None})
    assert st.peers == ()
    assert st.auth_url == "https://login"


def test_parse_default_route() -> None:
    out = "default via 192.168.8.1 dev enp0s18 proto dhcp src 192.168.8.186 metric 100\n"
    assert parse_default_route(out) == ("192.168.8.1", "enp0s18")
    assert parse_default_route("") is None


def test_parse_probe() -> None:
    eg = parse_probe('{"ip": "198.51.100.7", "country": "AT"}', now=5.0)
    assert (eg.ip, eg.country, eg.checked_at) == ("198.51.100.7", "AT", 5.0)
    with pytest.raises(ProbeError):
        parse_probe("<html>", now=0)


BASE = {"gateway_ip": "192.168.8.250/24", "tv_host": "192.168.8.126"}


def test_config_defaults() -> None:
    cfg = parse(BASE)
    assert cfg.gateway_ip == "192.168.8.250"
    assert cfg.gateway_iface.network == ipaddress.IPv4Network("192.168.8.0/24")
    assert cfg.dns_upstreams == ("1.1.1.1", "9.9.9.9")
    assert cfg.api_bind == "127.0.0.1"


def test_config_bare_ip_gets_24() -> None:
    assert str(parse({**BASE, "gateway_ip": "10.0.0.5"}).gateway_iface) == "10.0.0.5/24"


@pytest.mark.parametrize(
    "override",
    [
        {"gateway_ip": ""},
        {"gateway_ip": "nonsense"},
        {"gateway_ip": "192.168.8.255/24"},
        {"tv_host": ""},
        {"lan_gateway": "10.0.0.1"},
        {"lan_gateway": "192.168.8.250"},
        {"dns_upstreams": ["dns.example"]},
        {"reconcile_interval": 1},
        {"log_level": "verbose"},
    ],
)
def test_config_rejects(override: dict[str, object]) -> None:
    with pytest.raises(ConfigError):
        parse({**BASE, **override})
