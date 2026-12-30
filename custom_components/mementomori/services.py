"""Services: copy now, check copies, restore, performance report."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN, SERVICE_BACKUP, SERVICE_REPORT, SERVICE_RESTORE, SERVICE_VERIFY


def _manager(hass: HomeAssistant):
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise HomeAssistantError("MementoMori is not set up")
    return entries[0].runtime_data


def async_register_services(hass: HomeAssistant) -> None:
    async def backup(call: ServiceCall) -> ServiceResponse:
        run = await _manager(hass).async_backup(force_full=call.data["full"])
        return {k: run.get(k) for k in ("ok", "kind", "name", "series", "rows", "size_mb", "durations", "error",
                                         "destinations", "locations") if k in run}

    async def verify(call: ServiceCall) -> ServiceResponse:
        result = await _manager(hass).async_verify()
        return {k: result[k] for k in ("copies", "repaired", "problems", "details", "duration")}

    async def restore(call: ServiceCall) -> ServiceResponse:
        return await _manager(hass).async_restore(call.data["copy"], call.data["apply"], call.data.get("only"))

    async def report(call: ServiceCall) -> ServiceResponse:
        manager = _manager(hass)
        if not manager.is_beta:
            raise HomeAssistantError("The performance report is only available in beta versions")
        return await manager.async_report()

    hass.services.async_register(
        DOMAIN, SERVICE_BACKUP, backup,
        schema=vol.Schema({vol.Optional("full", default=False): cv.boolean}),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(DOMAIN, SERVICE_VERIFY, verify, supports_response=SupportsResponse.OPTIONAL)
    hass.services.async_register(
        DOMAIN, SERVICE_RESTORE, restore,
        schema=vol.Schema({
            vol.Required("copy"): cv.string,
            vol.Optional("apply", default=False): cv.boolean,
            vol.Optional("only"): vol.All(cv.ensure_list, [cv.string]),
        }),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(DOMAIN, SERVICE_REPORT, report, supports_response=SupportsResponse.OPTIONAL)
