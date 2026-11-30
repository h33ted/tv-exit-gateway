import pytest

from gatewayd.tv import CHAIN, TvError, build_script, install_key_script, parse_result


def test_script_via_gateway_redirects_dns() -> None:
    script = build_script("192.168.8.250", "192.168.8.250")
    assert "GW=192.168.8.250" in script
    assert 'ip route replace default via $GW dev "$DEV"' in script
    assert script.count("--to-destination 192.168.8.250:53") == 2
    assert "! -d 127.0.0.0/8" in script
    assert f"iptables -t nat -F {CHAIN}" in script


def test_script_direct_flushes_dns_redirect() -> None:
    script = build_script("192.168.8.1", None)
    assert "DNAT" not in script
    assert f"iptables -t nat -F {CHAIN}" in script


@pytest.mark.parametrize("bad", ["192.168.8.1; rm -rf /", "$(id)", "router.lan"])
def test_script_rejects_non_ip(bad: str) -> None:
    with pytest.raises(ValueError):
        build_script(bad, None)


def test_parse_result() -> None:
    route = parse_result("noise\nOK 192.168.8.1 wlan0\n")
    assert route.previous_gateway == "192.168.8.1"
    assert route.device == "wlan0"
    assert parse_result("OK - wlan0").previous_gateway is None
    with pytest.raises(TvError):
        parse_result("permission denied")


def test_install_key_script_is_idempotent_and_quoted() -> None:
    key = "ssh-ed25519 AAAAC3Nz tv-exit-gateway"
    script = install_key_script(key)
    assert f"grep -qxF '{key}'" in script
    assert 'chmod 600 "$F"' in script
    with pytest.raises(ValueError):
        install_key_script("ssh-ed25519 AAAA\nrm -rf /")
    with pytest.raises(ValueError):
        install_key_script("not a key")
