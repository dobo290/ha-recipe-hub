"""Config flow for Recipe Hub."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import (
    CONF_MEALIE_TOKEN,
    CONF_MEALIE_URL,
    CONF_TANDOOR_TOKEN,
    CONF_TANDOOR_URL,
    DOMAIN,
)


_PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


def _schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Optional(
                CONF_MEALIE_URL, default=defaults.get(CONF_MEALIE_URL, "")
            ): str,
            vol.Optional(
                CONF_MEALIE_TOKEN, default=defaults.get(CONF_MEALIE_TOKEN, "")
            ): _PASSWORD_SELECTOR,
            vol.Optional(
                CONF_TANDOOR_URL, default=defaults.get(CONF_TANDOOR_URL, "")
            ): str,
            vol.Optional(
                CONF_TANDOOR_TOKEN, default=defaults.get(CONF_TANDOOR_TOKEN, "")
            ): _PASSWORD_SELECTOR,
        }
    )


class RecipeHubConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle config flow for Recipe Hub."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="already_configured")
        if user_input is not None:
            return self.async_create_entry(title="Recipe Hub", data=user_input)
        return self.async_show_form(step_id="user", data_schema=_schema({}))

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> RecipeHubOptionsFlow:
        return RecipeHubOptionsFlow()


class RecipeHubOptionsFlow(config_entries.OptionsFlow):
    """Handle options flow for Recipe Hub."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        merged = {**self.config_entry.data, **self.config_entry.options}
        return self.async_show_form(step_id="init", data_schema=_schema(merged))
