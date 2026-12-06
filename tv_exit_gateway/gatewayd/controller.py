"""Reconcile loop: make reality match the desired state.

Fail-open by design: whenever the gateway cannot deliver traffic through a
working exit node, the TV is pointed back at the normal router so it keeps
working, and the state says why.
"""

from __future__ import annotations

import asyncio
import contextlib
import enum
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from .policy import AUTO, choose_exit_node
from .probe import Egress, ProbeError
from .state import DesiredState, StateStore
from .tailscale import Peer, Status
from .tv import TvAuthError, TvError, TvRoute

_LOG = logging.getLogger(__name__)

PROBE_FAILURES_BEFORE_QUARANTINE = 2
QUARANTINE_SECONDS = 300.0


class GatewayState(enum.StrEnum):
    STARTING = "starting"
    DISABLED = "disabled"
    ACTIVE = "active"
    DEGRADED = "degraded"
    NEEDS_LOGIN = "needs_login"
    ERROR = "error"


class TailscaleApi(Protocol):
    async def status(self) -> Status: ...
    async def up(self) -> None: ...
    async def set_exit_node(self, ip: str | None) -> None: ...


class TvApi(Protocol):
    async def apply(self, target_gateway: str, dns_server: str | None) -> TvRoute: ...
    async def install_key(self, password: str, public_key: str) -> None: ...


@dataclass
class TvSnapshot:
    reachable: bool | None = None
    routed: bool = False
    auth_failed: bool = False
    error: str | None = None


@dataclass
class Snapshot:
    state: GatewayState = GatewayState.STARTING
    message: str | None = None
    active_node: Peer | None = None
    egress: Egress | None = None
    tv: TvSnapshot = field(default_factory=TvSnapshot)
    updated_at: float = 0.0


class InvalidRequest(ValueError):
    pass


class Controller:
    def __init__(
        self,
        tailscale: TailscaleApi,
        tv: TvApi,
        prober: Callable[[], Awaitable[Egress]],
        store: StateStore,
        gateway_ip: str,
        router_ip: str,
        probe_interval: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ts = tailscale
        self._tv = tv
        self._probe = prober
        self._store = store
        self._gateway_ip = gateway_ip
        self._router_ip = router_ip
        self._probe_interval = probe_interval
        self._clock = clock
        self.desired: DesiredState = store.load()
        self.snapshot = Snapshot()
        self.last_status: Status | None = None
        self._lock = asyncio.Lock()
        self._wake = asyncio.Event()
        self._last_probe: float | None = None
        self._probed_node: str | None = None
        self._failures: dict[str, int] = {}
        self._quarantine: dict[str, float] = {}

    # ---- requests from the API -------------------------------------------------

    def _commit(self) -> None:
        self._store.save(self.desired)
        self._wake.set()

    async def set_enabled(self, enabled: bool) -> None:
        self.desired.enabled = enabled
        self._commit()

    async def set_mode(self, mode: str) -> None:
        if mode != AUTO and mode not in self.desired.candidates:
            raise InvalidRequest(f"{mode!r} is not one of the selected exit nodes")
        self.desired.mode = mode
        self._quarantine.pop(mode, None)
        self._commit()

    @property
    def lock(self) -> asyncio.Lock:
        """Held while reconciling; the updater takes it while tailscaled restarts."""
        return self._lock

    async def set_auto_update(self, enabled: bool) -> None:
        self.desired.auto_update = enabled
        self._commit()

    async def set_candidates(self, candidates: list[str]) -> None:
        unique = list(dict.fromkeys(c for c in candidates if c))
        self.desired.candidates = unique
        if self.desired.mode != AUTO and self.desired.mode not in unique:
            self.desired.mode = AUTO
        self._commit()

    async def install_tv_key(self, password: str, public_key: str) -> None:
        await self._tv.install_key(password, public_key)
        self._wake.set()

    # ---- loop ------------------------------------------------------------------

    async def run(self, interval: float) -> None:
        while True:
            # Clear before reconciling so a kick raised during this pass is kept.
            self._wake.clear()
            try:
                await self.reconcile()
            except Exception as err:  # keep the loop alive whatever happens
                _LOG.exception("Reconcile failed")
                self._set(GatewayState.ERROR, f"{type(err).__name__}: {err}")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), interval)

    def _set(self, state: GatewayState, message: str | None = None) -> None:
        if state != self.snapshot.state or message != self.snapshot.message:
            _LOG.info("State %s%s", state.value, f": {message}" if message else "")
        self.snapshot.state = state
        self.snapshot.message = message
        self.snapshot.updated_at = time.time()

    async def _steer_tv(self, via_gateway: bool) -> None:
        target = self._gateway_ip if via_gateway else self._router_ip
        dns = self._gateway_ip if via_gateway else None
        tv = self.snapshot.tv
        try:
            await self._tv.apply(target, dns)
        except TvError as err:
            # A TV that is switched off is normal; it is re-steered when it returns.
            if str(err) != tv.error:
                _LOG.warning("Cannot steer the TV: %s", err)
            tv.reachable, tv.error = False, str(err)
            tv.auth_failed = isinstance(err, TvAuthError)
            tv.routed = False
            return
        if tv.error is not None:
            _LOG.info("TV reachable again")
        tv.reachable, tv.error, tv.routed = True, None, via_gateway
        tv.auth_failed = False

    async def _go_direct(self, state: GatewayState, message: str | None) -> None:
        self.snapshot.active_node = None
        await self._steer_tv(via_gateway=False)
        self._set(state, message)

    async def reconcile(self) -> None:
        async with self._lock:
            await self._reconcile()

    async def _reconcile(self) -> None:
        status = await self._ts.status()
        self.last_status = status
        backend = status.backend_state

        if backend == "NeedsLogin":
            await self._go_direct(GatewayState.NEEDS_LOGIN, status.auth_url)
            return
        if backend == "Stopped":
            await self._ts.up()
        if backend != "Running":
            await self._go_direct(GatewayState.STARTING, f"tailscale is {backend}")
            return

        if not self.desired.enabled:
            if status.current_exit is not None:
                await self._ts.set_exit_node(None)
            self.snapshot.egress = None
            await self._go_direct(GatewayState.DISABLED, None)
            return

        now = self._clock()
        self._quarantine = {k: v for k, v in self._quarantine.items() if v > now}
        current = status.current_exit
        choice = choose_exit_node(
            status.peers,
            self.desired.candidates,
            self.desired.mode,
            current.id if current else None,
            self._quarantine,
        )
        node = choice.node
        if node is None or node.ip is None:
            if current is not None:
                await self._ts.set_exit_node(None)
            self.snapshot.egress = None
            await self._go_direct(GatewayState.DEGRADED, choice.reason)
            return

        if current is None or current.id != node.id:
            _LOG.info("Using exit node %s (%s): %s", node.name, node.ip, choice.reason)
            await self._ts.set_exit_node(node.ip)
            self._probed_node = None

        due = (
            self._probed_node != node.id
            or self._last_probe is None
            or now - self._last_probe >= self._probe_interval
        )
        if due:
            self._last_probe = now
            try:
                egress = await self._probe()
            except ProbeError as err:
                await self._probe_failed(node, str(err))
                return
            self.snapshot.egress = egress
            self._probed_node = node.id
            self._failures.pop(node.id, None)

        self.snapshot.active_node = node
        await self._steer_tv(via_gateway=True)
        self._set(GatewayState.ACTIVE, None)

    async def _probe_failed(self, node: Peer, error: str) -> None:
        failures = self._failures.get(node.id, 0) + 1
        self._failures[node.id] = failures
        self._probed_node = None
        self.snapshot.egress = None
        msg = f"no internet through {node.name}: {error}"
        if self.desired.mode == AUTO and failures >= PROBE_FAILURES_BEFORE_QUARANTINE:
            self._quarantine[node.id] = self._clock() + QUARANTINE_SECONDS
            self._failures.pop(node.id, None)
            msg += f" (skipping it for {QUARANTINE_SECONDS / 60:.0f} min)"
            self._wake.set()  # try the next candidate straight away
        await self._go_direct(GatewayState.DEGRADED, msg)

    async def shutdown(self) -> None:
        """Leave the TV on its normal route when the add-on stops."""
        async with self._lock:
            await self._steer_tv(via_gateway=False)

    # ---- views -----------------------------------------------------------------

    def exit_nodes(self) -> list[dict[str, Any]]:
        if self.last_status is None:
            return []
        return [p.to_dict() for p in self.last_status.exit_nodes]

    def status_dict(self) -> dict[str, Any]:
        status = self.last_status
        candidates = []
        for node_id in self.desired.candidates:
            peer = status.peer(node_id) if status else None
            candidates.append(
                peer.to_dict()
                if peer
                else {"id": node_id, "name": node_id, "ip": None, "online": False}
            )
        snap = self.snapshot
        return {
            "state": snap.state.value,
            "message": snap.message,
            "enabled": self.desired.enabled,
            "mode": self.desired.mode,
            "auto_update": self.desired.auto_update,
            "candidates": candidates,
            "active_node": snap.active_node.to_dict() if snap.active_node else None,
            "egress": snap.egress.to_dict() if snap.egress else None,
            "gateway_ip": self._gateway_ip,
            "tailscale": {
                "backend_state": status.backend_state if status else None,
                "auth_url": status.auth_url if status else None,
                "self_ip": status.self_ip if status else None,
            },
            "tv": {
                "reachable": snap.tv.reachable,
                "routed": snap.tv.routed,
                "auth_failed": snap.tv.auth_failed,
                "error": snap.tv.error,
            },
            "updated_at": snap.updated_at,
        }
