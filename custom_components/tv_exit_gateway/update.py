"""Update entity for the gateway's own Tailscale binaries."""

from __future__ import annotations

from typing import Any

from homeassistant.components.update import UpdateEntity, UpdateEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import GatewayConfigEntry
from .api import GatewayError
from .entity import GatewayEntity

RELEASE_NOTES_URL = "https://tailscale.com/changelog#client"


async def async_setup_entry(
    hass: HomeAssistant, entry: GatewayConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([TailscaleUpdate(entry.runtime_data, "tailscale")])


class TailscaleUpdate(GatewayEntity, UpdateEntity):
    _attr_supported_features = UpdateEntityFeature.INSTALL
    _attr_release_url = RELEASE_NOTES_URL

    @property
    def _ts(self) -> dict[str, Any]:
        return self.coordinator.data.get("tailscale") or {}

    @property
    def installed_version(self) -> str | None:
        return self._ts.get("version")

    @property
    def latest_version(self) -> str | None:
        # Until the first check, report "up to date" rather than unknown.
        return self._ts.get("latest_version") or self.installed_version

    @property
    def in_progress(self) -> bool:
        return bool(self._ts.get("update_in_progress"))

    @property
    def auto_update(self) -> bool:
        return bool(self.coordinator.data.get("auto_update", True))

    async def async_install(self, version: str | None, backup: bool, **kwargs: Any) -> None:
        try:
            await self.coordinator.client.update_tailscale()
        except GatewayError as err:
            raise HomeAssistantError(f"Could not start the Tailscale update: {err}") from err
        await self.coordinator.async_request_refresh()
