"""Fix spikes from the options menu: found, chosen, confirmed, copied first, written, checked."""

from datetime import UTC, datetime, timedelta

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.components.recorder import get_instance  # noqa: E402
from homeassistant.components.recorder.statistics import (  # noqa: E402
    async_import_statistics,
    statistics_during_period,
)
from homeassistant.data_entry_flow import FlowResultType  # noqa: E402
from pytest_homeassistant_custom_component.components.recorder.common import (  # noqa: E402
    async_wait_recording_done,
)

from .test_integration import folders, setup  # noqa: E402,F401
from .test_options import finish_progress  # noqa: E402

T0 = datetime(2026, 11, 1, tzinfo=UTC)
DAYS = 10
SPIKE = T0 + timedelta(days=6, hours=15)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(recorder_mock, enable_custom_integrations):
    return


def meta(sid):
    return {"statistic_id": sid, "source": "recorder", "name": None, "has_sum": True, "mean_type": 0,
            "unit_of_measurement": "Wh", "unit_class": "energy"}


def changes():
    """A charger: 1-2 kWh on some afternoon hours, every day."""
    out = []
    for h in range(24 * DAYS):
        start = T0 + timedelta(hours=h)
        value = 0.0
        if start.hour in (14, 15, 16, 17, 18):
            value = 300.0 * (start.hour - 13) + (h % 7)
        out.append((start, value))
    return out


def rows(values):
    total, result = 0.0, []
    for start, value in values:
        total += value
        result.append({"start": start, "sum": total, "state": total})
    return result


async def hour_change(hass, sid, start):
    result = await get_instance(hass).async_add_executor_job(
        statistics_during_period, hass, start, start + timedelta(hours=1), {sid}, "hour", None, {"change"})
    return result[sid][0]["change"]


async def import_charger(hass):
    meter = changes()
    session = [(t, 266721.0 if t == SPIKE else v) for t, v in meter]
    async_import_statistics(hass, meta("sensor.charger_meter"), rows(meter))
    async_import_statistics(hass, meta("sensor.charger_session"), rows(session))
    await async_wait_recording_done(hass)
    return dict(meter)


async def open_spikes(hass, entry):
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "spikes"})
    return await finish_progress(hass, result["flow_id"], result)


async def test_spike_fixed_with_the_precise_value(hass, folders):
    _local, usb = folders
    meter = await import_charger(hass)
    entry = await setup(hass, usb)
    result = await open_spikes(hass, entry)
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "spikes_choose"
    field = result["data_schema"].schema["spike_1"]
    labels = {o["value"]: o["label"] for o in field.config["options"]}
    assert list(labels) == ["precise", "estimated", "skip"]
    assert "sensor.charger_meter" in labels["precise"]
    assert "charger_session" in result["description_placeholders"]["spikes"]
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"spike_1": "precise"})
    assert result["step_id"] == "spikes_confirm"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"confirm": True})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "repair_started"
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)
    assert await hour_change(hass, "sensor.charger_session", SPIKE) == pytest.approx(meter[SPIKE])
    # the following hours keep their own amounts
    later = SPIKE + timedelta(hours=1)
    assert await hour_change(hass, "sensor.charger_session", later) == pytest.approx(meter[later])
    manager = entry.runtime_data
    assert manager.status["last_repair"]["fixed"] == 1 and manager.status["last_repair"]["copy"]
    # nothing left to fix
    result = await open_spikes(hass, entry)
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "no_spikes"


async def test_leaving_every_spike_writes_nothing(hass, folders):
    _local, usb = folders
    await import_charger(hass)
    entry = await setup(hass, usb)
    result = await open_spikes(hass, entry)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"spike_1": "skip"})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "repair_cancelled"
    assert await hour_change(hass, "sensor.charger_session", SPIKE) == pytest.approx(266721.0)
