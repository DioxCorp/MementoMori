"""Config flow: the daily copy time and extra destination folders."""

from __future__ import annotations

import os
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector

from . import locations
from .const import CONF_DESTINATIONS, CONF_LOCATIONS, CONF_TIME, DEFAULT_TIME, DOMAIN, LOCAL_FOLDER, NAME


def _schema(hass: HomeAssistant, current: dict[str, Any]) -> vol.Schema:
    fields: dict[Any, Any] = {
        vol.Required(CONF_TIME, default=current.get(CONF_TIME, DEFAULT_TIME)): selector.TimeSelector(),
        vol.Optional(CONF_DESTINATIONS, default=current.get(CONF_DESTINATIONS, [])): selector.TextSelector(
            selector.TextSelectorConfig(multiple=True)
        ),
    }
    options = [
        selector.SelectOptionDict(value=agent_id, label=locations.label(agent, hass))
        for agent_id, agent in sorted(locations.available(hass).items())
    ]
    chosen = list(current.get(CONF_LOCATIONS, []))
    # A chosen location whose integration is not loaded right now stays in the list.
    options += [selector.SelectOptionDict(value=a, label=a) for a in chosen if a not in {o["value"] for o in options}]
    if options:
        fields[vol.Optional(CONF_LOCATIONS, default=chosen)] = selector.SelectSelector(
            selector.SelectSelectorConfig(options=options, multiple=True, mode=selector.SelectSelectorMode.LIST)
        )
    return vol.Schema(fields)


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
    return {
        CONF_TIME: user_input[CONF_TIME],
        CONF_DESTINATIONS: folders,
        CONF_LOCATIONS: list(dict.fromkeys(user_input.get(CONF_LOCATIONS) or [])),
    }, {}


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
            data_schema=_schema(self.hass, current),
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
            data_schema=_schema(self.hass, current),
            errors=errors,
            description_placeholders={"local": self.hass.config.path(LOCAL_FOLDER)},
        )
