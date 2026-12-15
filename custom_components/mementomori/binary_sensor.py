"""Problem sensor: on when the last copy failed, a destination failed or copies are damaged."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity

from .entity import MementoMoriEntity


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    async_add_entities([ProblemSensor(entry.runtime_data)])


class ProblemSensor(MementoMoriEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, manager) -> None:
        super().__init__(manager, "problem")

    @property
    def is_on(self) -> bool:
        run = self.manager.status.get("last_run") or {}
        check = self.manager.status.get("verification") or {}
        unavailable = [p for p, item in self.manager.space.items() if not item.get("ok")]
        return bool((run and not run.get("ok")) or check.get("problems") or unavailable)

    @property
    def extra_state_attributes(self):
        unavailable = [p for p, item in self.manager.space.items() if not item.get("ok")]
        return {"unavailable_destinations": unavailable} if unavailable else {}
