"""Sensors: gateway state, active exit node, public IP and country."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import GatewayConfigEntry
from .const import GATEWAY_STATES
from .entity import GatewayEntity

Data = dict[str, Any]


def _nested(data: Data, *keys: str) -> Any:
    value: Any = data
    for key in keys:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


@dataclass(frozen=True, kw_only=True)
class GatewaySensorDescription(SensorEntityDescription):
    value: Callable[[Data], Any]
    attributes: Callable[[Data], dict[str, Any]] | None = None


SENSORS: tuple[GatewaySensorDescription, ...] = (
    GatewaySensorDescription(
        key="state",
        device_class=SensorDeviceClass.ENUM,
        options=GATEWAY_STATES,
        value=lambda d: d.get("state"),
        attributes=lambda d: {
            "message": d.get("message"),
            "auth_url": _nested(d, "tailscale", "auth_url"),
            "tailscale_ip": _nested(d, "tailscale", "self_ip"),
            "gateway_ip": d.get("gateway_ip"),
        },
    ),
    GatewaySensorDescription(
        key="active_exit_node",
        value=lambda d: _nested(d, "active_node", "name"),
        attributes=lambda d: {"tailscale_ip": _nested(d, "active_node", "ip")},
    ),
    GatewaySensorDescription(
        key="public_ip",
        value=lambda d: _nested(d, "egress", "ip"),
    ),
    GatewaySensorDescription(
        key="public_country",
        value=lambda d: _nested(d, "egress", "country"),
    ),
    GatewaySensorDescription(
        key="tv_error",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=lambda d: _nested(d, "tv", "error"),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: GatewayConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities(GatewaySensor(entry.runtime_data, desc) for desc in SENSORS)


class GatewaySensor(GatewayEntity, SensorEntity):
    entity_description: GatewaySensorDescription

    def __init__(self, coordinator: Any, description: GatewaySensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        return self.entity_description.value(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        attrs = self.entity_description.attributes
        return attrs(self.coordinator.data) if attrs else None
