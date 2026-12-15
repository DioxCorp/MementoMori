"""Buttons: copy now, check copies now and (beta versions only) performance report."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError

from . import texts

from .entity import MementoMoriEntity


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    manager = entry.runtime_data
    buttons = [ActionButton(manager, "backup_now"), ActionButton(manager, "verify_now"),
               ActionButton(manager, "download")]
    if manager.is_beta:
        buttons.append(ActionButton(manager, "performance_report"))
    async_add_entities(buttons)


class ActionButton(MementoMoriEntity, ButtonEntity):
    def __init__(self, manager, key: str) -> None:
        super().__init__(manager, key)
        self.key = key
        if key == "performance_report":
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    async def async_press(self) -> None:
        if self.key == "performance_report":
            await self.manager.async_report()
            return
        if self.key == "download":
            await self.manager.async_prepare_download()
            return
        if self.manager.running:
            raise HomeAssistantError(texts.text("busy", self.manager.language_es))
        job = self.manager.async_backup() if self.key == "backup_now" else self.manager.async_verify()
        # Long jobs run in the background; the status sensor shows progress.
        self.hass.async_create_background_task(job, f"mementomori_{self.key}")
