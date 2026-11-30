"""Select: Auto (failover across the selected nodes) or pin one node."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import GatewayConfigEntry
from .api import GatewayError
from .const import AUTO, AUTO_LABEL
from .entity import GatewayEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: GatewayConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([ExitNodeSelect(entry.runtime_data, "exit_node")])


class ExitNodeSelect(GatewayEntity, SelectEntity):
    def _by_label(self) -> dict[str, str]:
        """Label -> node id; labels disambiguated if two nodes share a name."""
        mapping: dict[str, str] = {AUTO_LABEL: AUTO}
        for node in self.coordinator.data.get("candidates") or []:
            label = str(node.get("name") or node["id"])
            if label in mapping:
                label = f"{label} ({node['id']})"
            mapping[label] = str(node["id"])
        return mapping

    @property
    def options(self) -> list[str]:
        return list(self._by_label())

    @property
    def current_option(self) -> str | None:
        mode = self.coordinator.data.get("mode")
        for label, node_id in self._by_label().items():
            if node_id == mode:
                return label
        return None

    async def async_select_option(self, option: str) -> None:
        node_id = self._by_label().get(option)
        if node_id is None:
            raise HomeAssistantError(f"Unknown exit node {option}")
        try:
            await self.coordinator.client.set_mode(node_id)
        except GatewayError as err:
            raise HomeAssistantError(f"Could not select exit node: {err}") from err
        await self.coordinator.async_request_refresh()
