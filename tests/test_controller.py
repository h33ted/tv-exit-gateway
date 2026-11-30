from __future__ import annotations

import pytest

from gatewayd.controller import (
    PROBE_FAILURES_BEFORE_QUARANTINE,
    QUARANTINE_SECONDS,
    Controller,
    GatewayState,
    InvalidRequest,
)
from gatewayd.policy import AUTO
from gatewayd.state import StateStore

from .conftest import Clock, FakeProber, FakeTailscale, FakeTv, peer

GW = "192.168.8.250"
ROUTER = "192.168.8.1"


def make(
    store: StateStore, peers: list[str] | None = None
) -> tuple[Controller, FakeTailscale, FakeTv, FakeProber, Clock]:
    ts = FakeTailscale(peers={p: peer(p) for p in (peers or ["a", "b"])})
    tv = FakeTv()
    prober = FakeProber(tailscale=ts)
    clock = Clock()
    ctrl = Controller(ts, tv, prober, store, GW, ROUTER, probe_interval=60, clock=clock)
    return ctrl, ts, tv, prober, clock


async def enable(ctrl: Controller, candidates: list[str]) -> None:
    await ctrl.set_candidates(candidates)
    await ctrl.set_enabled(True)


async def test_disabled_keeps_tv_direct(store: StateStore) -> None:
    ctrl, ts, tv, _, _ = make(store)
    await ctrl.reconcile()
    assert ctrl.snapshot.state is GatewayState.DISABLED
    assert tv.applied[-1] == (ROUTER, None)
    assert ts.set_calls == []


async def test_enable_routes_tv_through_first_candidate(store: StateStore) -> None:
    ctrl, ts, tv, _, _ = make(store)
    await enable(ctrl, ["a", "b"])
    await ctrl.reconcile()
    assert ctrl.snapshot.state is GatewayState.ACTIVE
    assert ctrl.snapshot.active_node is not None and ctrl.snapshot.active_node.id == "a"
    assert ts.set_calls == [ts.peers["a"].ip]
    assert tv.applied[-1] == (GW, GW)
    assert ctrl.snapshot.tv.routed


async def test_failover_when_current_goes_offline(store: StateStore) -> None:
    ctrl, ts, tv, _, _ = make(store)
    await enable(ctrl, ["a", "b"])
    await ctrl.reconcile()
    p = ts.peers["a"]
    ts.peers["a"] = type(p)(p.id, p.name, p.ip, False, True, p.is_exit_node)
    await ctrl.reconcile()
    assert ctrl.snapshot.active_node is not None and ctrl.snapshot.active_node.id == "b"
    assert tv.applied[-1] == (GW, GW)


async def test_probe_failures_quarantine_then_failover(store: StateStore) -> None:
    ctrl, _, tv, prober, clock = make(store)
    prober.failing = {"a"}
    await enable(ctrl, ["a", "b"])
    for _ in range(PROBE_FAILURES_BEFORE_QUARANTINE):
        await ctrl.reconcile()
        assert ctrl.snapshot.state is GatewayState.DEGRADED
        assert tv.applied[-1] == (ROUTER, None)  # fail open
        clock.now += 61
    await ctrl.reconcile()
    assert ctrl.snapshot.state is GatewayState.ACTIVE
    assert ctrl.snapshot.active_node is not None and ctrl.snapshot.active_node.id == "b"

    # After the quarantine expires, auto mode stays on the working node (sticky).
    prober.failing = set()
    clock.now += QUARANTINE_SECONDS + 1
    await ctrl.reconcile()
    assert ctrl.snapshot.active_node is not None and ctrl.snapshot.active_node.id == "b"


async def test_probe_not_repeated_within_interval(store: StateStore) -> None:
    ctrl, _, _, prober, clock = make(store)
    await enable(ctrl, ["a"])
    await ctrl.reconcile()
    await ctrl.reconcile()
    assert prober.calls == 1
    clock.now += 60
    await ctrl.reconcile()
    assert prober.calls == 2


async def test_no_usable_node_clears_exit_and_goes_direct(store: StateStore) -> None:
    ctrl, ts, tv, _, _ = make(store, peers=["a"])
    await enable(ctrl, ["a"])
    await ctrl.reconcile()
    p = ts.peers["a"]
    ts.peers["a"] = type(p)(p.id, p.name, p.ip, False, True, p.is_exit_node)
    await ctrl.reconcile()
    assert ctrl.snapshot.state is GatewayState.DEGRADED
    assert ts.set_calls[-1] is None
    assert tv.applied[-1] == (ROUTER, None)


async def test_disable_clears_exit_node(store: StateStore) -> None:
    ctrl, ts, tv, _, _ = make(store)
    await enable(ctrl, ["a"])
    await ctrl.reconcile()
    await ctrl.set_enabled(False)
    await ctrl.reconcile()
    assert ts.set_calls[-1] is None
    assert tv.applied[-1] == (ROUTER, None)
    assert ctrl.snapshot.state is GatewayState.DISABLED


async def test_needs_login_surfaces_auth_url(store: StateStore) -> None:
    ctrl, ts, tv, _, _ = make(store)
    ts.backend, ts.auth_url = "NeedsLogin", "https://login.tailscale.com/a/xyz"
    await enable(ctrl, ["a"])
    await ctrl.reconcile()
    assert ctrl.snapshot.state is GatewayState.NEEDS_LOGIN
    assert ctrl.status_dict()["tailscale"]["auth_url"] == ts.auth_url
    assert tv.applied[-1] == (ROUTER, None)


async def test_stopped_backend_is_brought_up(store: StateStore) -> None:
    ctrl, ts, _, _, _ = make(store)
    ts.backend = "Stopped"
    await ctrl.reconcile()
    assert ts.up_calls == 1
    assert ctrl.snapshot.state is GatewayState.STARTING


async def test_unreachable_tv_does_not_break_gateway(store: StateStore) -> None:
    ctrl, _, tv, _, _ = make(store)
    tv.reachable = False
    await enable(ctrl, ["a"])
    await ctrl.reconcile()
    assert ctrl.snapshot.state is GatewayState.ACTIVE
    assert ctrl.snapshot.tv.reachable is False
    assert not ctrl.snapshot.tv.routed


async def test_pin_and_candidate_validation(store: StateStore) -> None:
    ctrl, _, _, _, _ = make(store)
    await ctrl.set_candidates(["a", "b", "a", ""])
    assert ctrl.desired.candidates == ["a", "b"]
    with pytest.raises(InvalidRequest):
        await ctrl.set_mode("zzz")
    await ctrl.set_mode("b")
    await ctrl.set_candidates(["a"])  # pinned node removed -> back to auto
    assert ctrl.desired.mode == AUTO


async def test_desired_state_persists(store: StateStore) -> None:
    ctrl, _, _, _, _ = make(store)
    await enable(ctrl, ["b", "a"])
    await ctrl.set_mode("a")
    reloaded = store.load()
    assert (reloaded.enabled, reloaded.mode, reloaded.candidates) == (True, "a", ["b", "a"])


async def test_status_dict_shape(store: StateStore) -> None:
    ctrl, _, _, _, _ = make(store)
    await enable(ctrl, ["a", "gone"])
    await ctrl.reconcile()
    data = ctrl.status_dict()
    assert data["state"] == "active"
    assert [c["id"] for c in data["candidates"]] == ["a", "gone"]
    assert data["candidates"][1]["online"] is False
    assert data["egress"]["country"] == "XX"
    assert {n["id"] for n in ctrl.exit_nodes()} == {"a", "b"}


async def test_auth_failure_flagged_then_key_install_recovers(store: StateStore) -> None:
    ctrl, _, tv, _, _ = make(store)
    tv.key_installed = False
    await enable(ctrl, ["a"])
    await ctrl.reconcile()
    assert ctrl.status_dict()["tv"]["auth_failed"] is True
    await ctrl.install_tv_key("secret", "ssh-ed25519 AAAA test")
    await ctrl.reconcile()
    assert ctrl.status_dict()["tv"]["auth_failed"] is False
    assert ctrl.snapshot.tv.routed
