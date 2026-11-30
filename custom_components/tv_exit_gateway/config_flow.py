"""Config flow: find the add-on, then pick the exit nodes the TV may use."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import GatewayClient, GatewayConnectionError, GatewayError
from .const import CONF_EXIT_NODES, DEFAULT_HOST, DEFAULT_PORT, DOMAIN


def _label(node: dict[str, Any]) -> str:
    suffix = "" if node.get("online") else ", offline"
    return f"{node.get('name')} ({node.get('ip')}{suffix})"


async def _fetch_nodes(hass: HomeAssistant, host: str, port: int) -> dict[str, str]:
    client = GatewayClient(async_get_clientsession(hass), host, port)
    nodes = await client.exit_nodes()
    return {str(n["id"]): _label(n) for n in nodes if n.get("id")}


def _nodes_schema(choices: dict[str, str], default: list[str]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(
                CONF_EXIT_NODES, default=[d for d in default if d in choices]
            ): cv.multi_select(choices),
        }
    )


class TvExitGatewayConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._host = DEFAULT_HOST
        self._port = DEFAULT_PORT
        self._choices: dict[str, str] = {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            self._host = user_input[CONF_HOST]
            self._port = user_input[CONF_PORT]
            await self.async_set_unique_id(f"{self._host}:{self._port}")
            self._abort_if_unique_id_configured()
            try:
                self._choices = await _fetch_nodes(self.hass, self._host, self._port)
            except GatewayConnectionError:
                errors["base"] = "cannot_connect"
            except GatewayError:
                errors["base"] = "unknown"
            else:
                if not self._choices:
                    errors["base"] = "no_exit_nodes"
                else:
                    return await self.async_step_nodes()

        schema = vol.Schema(
            {
                vol.Required(CONF_HOST, default=self._host): str,
                vol.Required(CONF_PORT, default=self._port): cv.port,
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_nodes(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if not user_input[CONF_EXIT_NODES]:
                errors["base"] = "select_one"
            else:
                return self.async_create_entry(
                    title="TV Exit Gateway",
                    data={CONF_HOST: self._host, CONF_PORT: self._port},
                    options={CONF_EXIT_NODES: list(user_input[CONF_EXIT_NODES])},
                )
        return self.async_show_form(
            step_id="nodes", data_schema=_nodes_schema(self._choices, []), errors=errors
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return TvExitGatewayOptionsFlow()


class TvExitGatewayOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        current = list(self.config_entry.options.get(CONF_EXIT_NODES, []))
        if user_input is not None:
            if not user_input[CONF_EXIT_NODES]:
                errors["base"] = "select_one"
            else:
                return self.async_create_entry(
                    data={CONF_EXIT_NODES: list(user_input[CONF_EXIT_NODES])}
                )
        try:
            choices = await _fetch_nodes(
                self.hass, self.config_entry.data[CONF_HOST], self.config_entry.data[CONF_PORT]
            )
        except GatewayError:
            return self.async_abort(reason="cannot_connect")
        # Keep already-selected nodes visible even if they vanished from the tailnet.
        for node_id in current:
            choices.setdefault(node_id, f"{node_id} (not in tailnet)")
        return self.async_show_form(
            step_id="init", data_schema=_nodes_schema(choices, current), errors=errors
        )
