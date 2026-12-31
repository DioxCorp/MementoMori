"""Sensors: status, last copy, copies kept, free space per destination, last check."""

from __future__ import annotations

import hashlib
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import EntityCategory, UnitOfInformation, UnitOfTime
from homeassistant.util import dt as dt_util

from .entity import MementoMoriEntity

STATUS_OPTIONS = ["never", "ok", "error", "backup", "verify", "restore", "repair"]


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    manager = entry.runtime_data
    entities: list[SensorEntity] = [
        StatusSensor(manager),
        LastCopySensor(manager),
        LastDurationSensor(manager),
        CopiesSensor(manager),
        HistoryRowsSensor(manager),
        LastCheckSensor(manager),
    ]
    entities += [FreeSpaceSensor(manager, str(root)) for root in manager.all_roots]
    async_add_entities(entities)


class StatusSensor(MementoMoriEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = STATUS_OPTIONS

    def __init__(self, manager) -> None:
        super().__init__(manager, "status")

    @property
    def native_value(self) -> str:
        if self.manager.running:
            return self.manager.running
        run = self.manager.status.get("last_run")
        if not run:
            return "never"
        return "ok" if run.get("ok") else "error"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        run = self.manager.status.get("last_run") or {}
        attrs = {k: run[k] for k in ("error", "reason", "shrank_from") if k in run}
        failed = [d["path"] for d in run.get("destinations", []) if not d.get("ok")]
        if failed:
            attrs["failed_destinations"] = failed
        return attrs


class LastCopySensor(MementoMoriEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, manager) -> None:
        super().__init__(manager, "last_copy")

    @property
    def native_value(self):
        run = self.manager.status.get("last_success")
        return dt_util.parse_datetime(run["finished"]) if run else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        run = self.manager.status.get("last_success") or {}
        attrs = {k: run[k] for k in ("kind", "name", "series", "rows", "size_mb", "durations") if k in run}
        if "destinations" in run:
            attrs["destinations"] = len(run["destinations"])
        return attrs


class LastDurationSensor(MementoMoriEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_suggested_display_precision = 1

    def __init__(self, manager) -> None:
        super().__init__(manager, "last_duration")

    @property
    def native_value(self):
        run = self.manager.status.get("last_run") or {}
        return (run.get("durations") or {}).get("total")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        run = self.manager.status.get("last_run") or {}
        return {"kind": run.get("kind"), **(run.get("durations") or {})}


class CopiesSensor(MementoMoriEntity, SensorEntity):
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, manager) -> None:
        super().__init__(manager, "copies")

    @property
    def native_value(self):
        return self.manager.space.get(str(self.manager.local_root), {}).get("copies")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        item = self.manager.space.get(str(self.manager.local_root), {})
        return {"folder": str(self.manager.local_root), "used_mb": item.get("used_mb"),
                "names": item.get("names", [])}


class HistoryRowsSensor(MementoMoriEntity, SensorEntity):
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, manager) -> None:
        super().__init__(manager, "history_rows")

    @property
    def native_value(self):
        for run in reversed(self.manager.status.get("runs", [])):
            if run.get("ok") and run.get("kind") == "full":
                return run.get("rows")
        return None


class LastCheckSensor(MementoMoriEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, manager) -> None:
        super().__init__(manager, "last_check")

    @property
    def native_value(self):
        result = self.manager.status.get("verification")
        return dt_util.parse_datetime(result["finished"]) if result else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        result = self.manager.status.get("verification") or {}
        return {k: result[k] for k in ("copies", "repaired", "problems", "details", "duration") if k in result}


class FreeSpaceSensor(MementoMoriEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.DATA_SIZE
    _attr_native_unit_of_measurement = UnitOfInformation.GIGABYTES
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 2

    def __init__(self, manager, path: str) -> None:
        local = path == str(manager.local_root)
        key = "free_space_local" if local else "free_space"
        super().__init__(manager, key)
        self.path = path
        if not local:
            digest = hashlib.sha1(path.encode()).hexdigest()[:10]
            self._attr_unique_id = f"{manager.entry.entry_id}_free_space_{digest}"
            self._attr_translation_placeholders = {"folder": path.rstrip("/").rsplit("/", 1)[-1] or path}

    @property
    def available(self) -> bool:
        return bool(self.manager.space.get(self.path, {}).get("ok"))

    @property
    def native_value(self):
        return self.manager.space.get(self.path, {}).get("free_gb")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        item = self.manager.space.get(self.path, {})
        return {"folder": self.path, **{k: item[k] for k in ("total_gb", "copies", "used_mb", "names") if k in item}}
