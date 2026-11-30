"""Switch: route the TV through the gateway."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import GatewayConfigEntry
from .api import GatewayError
from .entity import GatewayEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: GatewayConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([RouteSwitch(entry.runtime_data, "route_tv")])


class RouteSwitch(GatewayEntity, SwitchEntity):
    @property
    def is_on(self) -> bool:
        return bool(self.coordinator.data.get("enabled"))

    async def _set(self, enabled: bool) -> None:
        try:
            await self.coordinator.client.set_enabled(enabled)
        except GatewayError as err:
            raise HomeAssistantError(f"Could not change routing: {err}") from err
        await self.coordinator.async_request_refresh()

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(False)
