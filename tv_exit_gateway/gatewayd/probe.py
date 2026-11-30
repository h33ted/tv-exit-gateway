"""Egress check: what public IP does traffic from the namespace leave with?"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any

from .netns import Namespace
from .runner import Runner

PROBE_URL = "https://ipinfo.io/json"


class ProbeError(RuntimeError):
    pass


@dataclass(frozen=True)
class Egress:
    ip: str
    country: str | None
    checked_at: float

    def to_dict(self) -> dict[str, Any]:
        return {"ip": self.ip, "country": self.country, "checked_at": self.checked_at}


def parse_probe(body: str, now: float) -> Egress:
    try:
        doc = json.loads(body)
        ip = str(doc["ip"])
    except (json.JSONDecodeError, KeyError, TypeError) as err:
        raise ProbeError(f"unexpected probe response: {body[:120]!r}") from err
    country = doc.get("country")
    return Egress(ip=ip, country=str(country) if country else None, checked_at=now)


class Prober:
    def __init__(self, runner: Runner, ns: Namespace, url: str = PROBE_URL) -> None:
        self._run = runner.run
        self._ns = ns
        self._url = url

    async def __call__(self) -> Egress:
        res = await self._run(
            *self._ns.exec_args("curl", "-fsS", "-m", "8", self._url), check=False, timeout=12
        )
        if res.rc != 0:
            raise ProbeError((res.stderr or f"curl exited {res.rc}").strip()[:200])
        return parse_probe(res.stdout, time.time())
