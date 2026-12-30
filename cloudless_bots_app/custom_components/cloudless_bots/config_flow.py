"""Config flow for Cloudless Bots."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResult

from .api import CloudlessBotsApi
from .const import CONF_HOST, CONF_PORT, DEFAULT_HOST, DEFAULT_PORT, DOMAIN


class CloudlessBotsConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            api = CloudlessBotsApi(user_input[CONF_HOST], user_input[CONF_PORT])
            try:
                await self.hass.async_add_executor_job(api.status)
            except Exception:
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id("cloudless-bots")
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title="Cloudless Bots", data=user_input)

        schema = vol.Schema(
            {
                vol.Required(CONF_HOST, default=DEFAULT_HOST): str,
                vol.Required(CONF_PORT, default=DEFAULT_PORT): int,
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)
