"""Switch: route the TV through the gateway."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import GatewayConfigEntry
from .api import GatewayError
from .entity import GatewayEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: GatewayConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        [RouteSwitch(coordinator, "route_tv"), AutoUpdateSwitch(coordinator, "auto_update")]
    )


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


class AutoUpdateSwitch(GatewayEntity, SwitchEntity):
    """Let the add-on install new Tailscale releases on its daily check."""

    _attr_entity_category = EntityCategory.CONFIG

    @property
    def is_on(self) -> bool:
        return bool(self.coordinator.data.get("auto_update", True))

    async def _set(self, enabled: bool) -> None:
        try:
            await self.coordinator.client.set_auto_update(enabled)
        except GatewayError as err:
            raise HomeAssistantError(f"Could not change auto-update: {err}") from err
        await self.coordinator.async_request_refresh()

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(False)
