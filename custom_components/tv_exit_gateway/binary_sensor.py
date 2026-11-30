"""Binary sensors: is the TV reachable, and is it actually using the gateway."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import GatewayConfigEntry
from .entity import GatewayEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: GatewayConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        [
            TvRoutedSensor(coordinator, "tv_routed"),
            TvReachableSensor(coordinator, "tv_reachable"),
            TvAuthProblemSensor(coordinator, "tv_auth_failed"),
        ]
    )


class TvRoutedSensor(GatewayEntity, BinarySensorEntity):
    @property
    def is_on(self) -> bool:
        return bool((self.coordinator.data.get("tv") or {}).get("routed"))


class TvReachableSensor(GatewayEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    @property
    def is_on(self) -> bool | None:
        reachable = (self.coordinator.data.get("tv") or {}).get("reachable")
        return None if reachable is None else bool(reachable)


class TvAuthProblemSensor(GatewayEntity, BinarySensorEntity):
    """On when the TV rejects the gateway's key: re-run "TV access" in Configure."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    @property
    def is_on(self) -> bool:
        return bool((self.coordinator.data.get("tv") or {}).get("auth_failed"))
