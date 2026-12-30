"""MementoMori: keep Home Assistant's long-term energy history safe."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .download import async_cancel_downloads
from .const import DOMAIN
from .manager import MementoMoriManager
from .services import async_register_services

PLATFORMS = [Platform.BINARY_SENSOR, Platform.BUTTON, Platform.SENSOR]

type MementoMoriConfigEntry = ConfigEntry[MementoMoriManager]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    async_register_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: MementoMoriConfigEntry) -> bool:
    manager = MementoMoriManager(hass, entry)
    await manager.async_load()
    entry.runtime_data = manager
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    manager.async_start()
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: MementoMoriConfigEntry) -> bool:
    await entry.runtime_data.async_stop()
    async_cancel_downloads(hass)
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_reload(hass: HomeAssistant, entry: MementoMoriConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
