"""Exit-node selection. Pure functions, no I/O."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass

from .tailscale import Peer

AUTO = "auto"


@dataclass(frozen=True)
class Choice:
    node: Peer | None
    reason: str


def choose_exit_node(
    peers: Iterable[Peer],
    candidates: Sequence[str],
    mode: str,
    current_id: str | None,
    quarantined: Collection[str] = (),
) -> Choice:
    """Pick the exit node to use.

    * Pinned mode uses exactly that node or nothing; quarantine is ignored
      because the user asked for it explicitly.
    * Auto mode keeps the current node while it stays usable (no flapping),
      otherwise takes the first usable candidate in the configured order.
    """
    by_id = {p.id: p for p in peers}

    def usable(node_id: str, honour_quarantine: bool) -> bool:
        p = by_id.get(node_id)
        if p is None or not p.online or not p.exit_node_option:
            return False
        return not (honour_quarantine and node_id in quarantined)

    if mode != AUTO:
        if usable(mode, honour_quarantine=False):
            return Choice(by_id[mode], "pinned")
        name = by_id[mode].name if mode in by_id else mode
        return Choice(None, f"pinned exit node {name} is unavailable")

    if current_id is not None and current_id in candidates and usable(current_id, True):
        return Choice(by_id[current_id], "keeping current node")

    for node_id in candidates:
        if usable(node_id, True):
            return Choice(by_id[node_id], "first available candidate")

    if not candidates:
        return Choice(None, "no exit nodes selected in the integration")
    return Choice(None, "none of the selected exit nodes is available")
