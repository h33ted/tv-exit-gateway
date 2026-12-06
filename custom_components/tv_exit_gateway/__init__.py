"""TV Exit Gateway integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import GatewayClient, GatewayError
from .const import CONF_EXIT_NODES
from .coordinator import GatewayCoordinator

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.UPDATE,
]

type GatewayConfigEntry = ConfigEntry[GatewayCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: GatewayConfigEntry) -> bool:
    client = GatewayClient(
        async_get_clientsession(hass), entry.data[CONF_HOST], entry.data[CONF_PORT]
    )
    # The add-on owns the exit-node selection (the Ingress page edits it too). Only
    # seed it from this entry when the add-on has none, e.g. after its data was wiped.
    try:
        status = await client.status()
        if not status.get("candidates") and entry.options.get(CONF_EXIT_NODES):
            await client.set_candidates(list(entry.options[CONF_EXIT_NODES]))
    except GatewayError as err:
        raise ConfigEntryNotReady(f"TV Exit Gateway add-on unreachable: {err}") from err

    coordinator = GatewayCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: GatewayConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: GatewayConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
