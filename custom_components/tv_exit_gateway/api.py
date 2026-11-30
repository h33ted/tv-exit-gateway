"""Client for the add-on's local API."""

from __future__ import annotations

import asyncio
from typing import Any

import aiohttp


class GatewayError(Exception):
    """Base error."""


class GatewayConnectionError(GatewayError):
    """The add-on could not be reached."""


class GatewayApiError(GatewayError):
    """The add-on rejected the request."""


class GatewayClient:
    def __init__(self, session: aiohttp.ClientSession, host: str, port: int) -> None:
        self._session = session
        self._base = f"http://{host}:{port}/api"

    async def _request(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        try:
            async with self._session.request(
                method,
                f"{self._base}{path}",
                json=payload,
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                data = await resp.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
            raise GatewayConnectionError(str(err) or type(err).__name__) from err
        if resp.status >= 400:
            message = data.get("error") if isinstance(data, dict) else None
            raise GatewayApiError(message or f"HTTP {resp.status}")
        if not isinstance(data, dict):
            raise GatewayApiError("unexpected response")
        return data

    async def status(self) -> dict[str, Any]:
        return await self._request("GET", "/status")

    async def exit_nodes(self) -> list[dict[str, Any]]:
        data = await self._request("GET", "/exit-nodes")
        return list(data.get("exit_nodes") or [])

    async def set_enabled(self, enabled: bool) -> None:
        await self._request("POST", "/enable" if enabled else "/disable")

    async def set_mode(self, mode: str) -> None:
        await self._request("PUT", "/selection", {"mode": mode})

    async def set_candidates(self, node_ids: list[str]) -> None:
        await self._request("PUT", "/candidates", {"candidates": node_ids})
