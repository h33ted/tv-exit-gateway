"""Desired state, persisted so the gateway keeps working when HA is down."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .policy import AUTO

_LOG = logging.getLogger(__name__)


@dataclass
class DesiredState:
    enabled: bool = False
    mode: str = AUTO
    candidates: list[str] = field(default_factory=list)
    auto_update: bool = True


class StateStore:
    def __init__(self, path: Path) -> None:
        self._path = path

    def load(self) -> DesiredState:
        try:
            raw = json.loads(self._path.read_text())
            return DesiredState(
                enabled=bool(raw.get("enabled", False)),
                mode=str(raw.get("mode") or AUTO),
                candidates=[str(c) for c in raw.get("candidates") or []],
                auto_update=bool(raw.get("auto_update", True)),
            )
        except FileNotFoundError:
            return DesiredState()
        except (OSError, ValueError, AttributeError) as err:
            _LOG.warning("Ignoring unreadable state file %s: %s", self._path, err)
            return DesiredState()

    def save(self, state: DesiredState) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(state), indent=2))
        os.replace(tmp, self._path)
