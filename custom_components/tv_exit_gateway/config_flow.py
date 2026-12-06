"""Config flow: find the add-on, pick exit nodes, optionally authorise it on the TV."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    GatewayAuthError,
    GatewayClient,
    GatewayConnectionError,
    GatewayError,
)
from .const import CONF_EXIT_NODES, DEFAULT_HOST, DEFAULT_PORT, DOMAIN

PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


def _client(hass: HomeAssistant, host: str, port: int) -> GatewayClient:
    return GatewayClient(async_get_clientsession(hass), host, port)


def _label(node: dict[str, Any]) -> str:
    suffix = "" if node.get("online") else ", offline"
    return f"{node.get('name')} ({node.get('ip')}{suffix})"


async def _fetch_nodes(client: GatewayClient) -> dict[str, str]:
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


async def _install_key(client: GatewayClient, password: str) -> str | None:
    """Return an error key for the form, or None on success."""
    try:
        await client.install_tv_key(password)
    except GatewayAuthError:
        return "invalid_auth"
    except GatewayConnectionError:
        return "cannot_connect"
    except GatewayError:
        return "tv_unreachable"
    return None


async def _key_placeholder(client: GatewayClient) -> dict[str, str]:
    try:
        key = await client.ssh_public_key()
    except GatewayError:
        key = "(see the add-on log)"
    return {"public_key": key}


class TvExitGatewayConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._host = DEFAULT_HOST
        self._port = DEFAULT_PORT
        self._choices: dict[str, str] = {}
        self._nodes: list[str] = []

    @property
    def _api(self) -> GatewayClient:
        return _client(self.hass, self._host, self._port)

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            self._host = user_input[CONF_HOST]
            self._port = user_input[CONF_PORT]
            await self.async_set_unique_id(f"{self._host}:{self._port}")
            self._abort_if_unique_id_configured()
            try:
                self._choices = await _fetch_nodes(self._api)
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
                self._nodes = list(user_input[CONF_EXIT_NODES])
                return await self.async_step_tv_access()
        return self.async_show_form(
            step_id="nodes", data_schema=_nodes_schema(self._choices, []), errors=errors
        )

    async def async_step_tv_access(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Optional: authorise the add-on's key on the TV with its root password."""
        errors: dict[str, str] = {}
        if user_input is not None:
            password = user_input.get(CONF_PASSWORD) or ""
            if password and (error := await _install_key(self._api, password)):
                errors["base"] = error
            else:
                try:
                    await self._api.set_candidates(self._nodes)
                except GatewayError:
                    errors["base"] = "cannot_connect"
            if not errors:
                return self.async_create_entry(
                    title="TV Exit Gateway",
                    data={CONF_HOST: self._host, CONF_PORT: self._port},
                    options={CONF_EXIT_NODES: self._nodes},
                )
        return self.async_show_form(
            step_id="tv_access",
            data_schema=vol.Schema({vol.Optional(CONF_PASSWORD): PASSWORD_SELECTOR}),
            errors=errors,
            description_placeholders=await _key_placeholder(self._api),
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return TvExitGatewayOptionsFlow()


class TvExitGatewayOptionsFlow(OptionsFlow):
    @property
    def _api(self) -> GatewayClient:
        data = self.config_entry.data
        return _client(self.hass, data[CONF_HOST], data[CONF_PORT])

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="init", menu_options=["nodes", "tv_access"])

    async def async_step_nodes(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            nodes = list(user_input[CONF_EXIT_NODES])
            if not nodes:
                errors["base"] = "select_one"
            else:
                try:
                    await self._api.set_candidates(nodes)
                except GatewayError:
                    errors["base"] = "cannot_connect"
                else:
                    return self.async_create_entry(data={CONF_EXIT_NODES: nodes})
        try:
            choices = await _fetch_nodes(self._api)
            # The add-on is the source of truth; the page may have changed it.
            status = await self._api.status()
        except GatewayError:
            return self.async_abort(reason="cannot_connect")
        current = [str(c["id"]) for c in status.get("candidates") or [] if c.get("id")]
        # Keep already-selected nodes visible even if they vanished from the tailnet.
        for node_id in current:
            choices.setdefault(node_id, f"{node_id} (not in tailnet)")
        return self.async_show_form(
            step_id="nodes", data_schema=_nodes_schema(choices, current), errors=errors
        )

    async def async_step_tv_access(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if error := await _install_key(self._api, user_input[CONF_PASSWORD]):
                errors["base"] = error
            else:
                # Nothing to store: the password is used once and forgotten.
                return self.async_create_entry(data=dict(self.config_entry.options))
        return self.async_show_form(
            step_id="tv_access",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR}),
            errors=errors,
            description_placeholders=await _key_placeholder(self._api),
        )
