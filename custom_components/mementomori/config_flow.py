"""Config flow: the daily copy time and extra destination folders."""

from __future__ import annotations

import os
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector

from .const import CONF_DESTINATIONS, CONF_TIME, DEFAULT_TIME, DOMAIN, LOCAL_FOLDER, NAME


def _schema(time: str, destinations: list[str]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_TIME, default=time): selector.TimeSelector(),
            vol.Optional(CONF_DESTINATIONS, default=destinations): selector.TextSelector(
                selector.TextSelectorConfig(multiple=True)
            ),
        }
    )


def _check(hass: HomeAssistant, user_input: dict[str, Any]) -> tuple[dict, dict[str, str]]:
    """Clean the folder list; folders must exist and be writable, and not be the local one."""
    local = os.path.realpath(hass.config.path(LOCAL_FOLDER))
    folders: list[str] = []
    for raw in user_input.get(CONF_DESTINATIONS) or []:
        folder = (raw or "").strip().rstrip("/")
        if not folder or folder in folders:
            continue
        if not os.path.isabs(folder):
            return user_input, {CONF_DESTINATIONS: "not_absolute"}
        real = os.path.realpath(folder)
        if real == local or real.startswith(local + os.sep):
            return user_input, {CONF_DESTINATIONS: "is_local"}
        if not os.path.isdir(folder) or not os.access(folder, os.W_OK):
            return user_input, {CONF_DESTINATIONS: "not_writable"}
        folders.append(folder)
    return {CONF_TIME: user_input[CONF_TIME], CONF_DESTINATIONS: folders}, {}


class MementoMoriConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            data, errors = await self.hass.async_add_executor_job(_check, self.hass, user_input)
            if not errors:
                return self.async_create_entry(title=NAME, data={}, options=data)
        current = user_input or {}
        return self.async_show_form(
            step_id="user",
            data_schema=_schema(current.get(CONF_TIME, DEFAULT_TIME), current.get(CONF_DESTINATIONS, [])),
            errors=errors,
            description_placeholders={"local": self.hass.config.path(LOCAL_FOLDER)},
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return MementoMoriOptionsFlow()


class MementoMoriOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            data, errors = await self.hass.async_add_executor_job(_check, self.hass, user_input)
            if not errors:
                return self.async_create_entry(data=data)
        current = user_input or self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=_schema(current.get(CONF_TIME, DEFAULT_TIME), current.get(CONF_DESTINATIONS, [])),
            errors=errors,
            description_placeholders={"local": self.hass.config.path(LOCAL_FOLDER)},
        )
