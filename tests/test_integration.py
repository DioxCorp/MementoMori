"""The integration inside a real (test) Home Assistant with a recorder."""

from datetime import UTC, datetime, timedelta

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.components.recorder import get_instance  # noqa: E402
from homeassistant.components.recorder.statistics import (  # noqa: E402
    async_import_statistics,
    statistics_during_period,
)
from homeassistant.data_entry_flow import FlowResultType  # noqa: E402
from pytest_homeassistant_custom_component.common import MockConfigEntry  # noqa: E402
from pytest_homeassistant_custom_component.components.recorder.common import (  # noqa: E402
    async_wait_recording_done,
)

DOMAIN = "mementomori"
START = datetime(2026, 11, 1, tzinfo=UTC)
HOURS = 72


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(recorder_mock, enable_custom_integrations):
    """The recorder must start before Home Assistant."""
    return


@pytest.fixture
def folders(tmp_path, monkeypatch):
    from custom_components.mementomori import config_flow, manager

    local = tmp_path / "config" / "mementomori"
    # hass.config.path() keeps an absolute path as it is.
    monkeypatch.setattr(manager, "LOCAL_FOLDER", str(local))
    monkeypatch.setattr(config_flow, "LOCAL_FOLDER", str(local))
    usb = tmp_path / "usb"
    usb.mkdir()
    return local, usb


def energy_meta(sid="sensor.grid_in"):
    return {"statistic_id": sid, "source": "recorder", "name": None, "has_sum": True, "mean_type": 0,
            "unit_of_measurement": "kWh", "unit_class": "energy"}


def energy_rows(hours=HOURS, start=START, start_sum=0.0, start_state=1000.0):
    return [{"start": start + timedelta(hours=h), "state": start_state + h * 0.5, "sum": start_sum + h * 0.5}
            for h in range(hours)]


async def import_history(hass):
    async_import_statistics(hass, energy_meta(), energy_rows())
    temp = {"statistic_id": "sensor.temp", "source": "recorder", "name": None, "has_sum": False,
            "mean_type": 1, "unit_of_measurement": "°C", "unit_class": "temperature"}
    async_import_statistics(hass, temp, [{"start": START + timedelta(hours=h), "mean": 20.0, "min": 19.0,
                                          "max": 21.0} for h in range(HOURS)])
    await async_wait_recording_done(hass)


async def read(hass, sid):
    result = await get_instance(hass).async_add_executor_job(
        statistics_during_period, hass, START - timedelta(days=30), None, {sid}, "hour", None,
        {"sum", "state", "mean"})
    return result.get(sid, [])


async def setup(hass, usb):
    entry = MockConfigEntry(domain=DOMAIN, options={"time": "03:30:00", "destinations": [str(usb)]})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def call(hass, service, data=None):
    return await hass.services.async_call(DOMAIN, service, data or {}, blocking=True, return_response=True)


async def test_config_flow_checks_folders(hass, folders):
    local, usb = folders
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] is FlowResultType.FORM
    for bad, error in (("relative/folder", "not_absolute"), ("/no/such/folder", "not_writable"),
                       (str(local), "is_local")):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"time": "03:30:00", "destinations": [bad]})
        assert result["errors"] == {"destinations": error}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"time": "04:15:00", "destinations": [str(usb) + "/", str(usb)]})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"] == {"time": "04:15:00", "destinations": [str(usb)], "locations": []}


async def test_full_then_daily_then_full_when_old_hours_change(hass, folders):
    local, usb = folders
    await import_history(hass)
    await setup(hass, usb)
    assert hass.states.get("sensor.mementomori_status").state == "never"

    first = (await call(hass, "backup"))
    assert first["ok"] and first["kind"] == "full"
    assert first["rows"] >= 2 * HOURS
    assert (local / first["name"] / "manifest.json").is_file()
    assert (usb / first["name"] / "manifest.json").is_file()
    assert hass.states.get("sensor.mementomori_status").state == "ok"
    assert hass.states.get("binary_sensor.mementomori_problem").state == "off"

    async_import_statistics(hass, energy_meta(), energy_rows(hours=3, start=START + timedelta(hours=HOURS),
                                                             start_sum=HOURS * 0.5, start_state=1000 + HOURS * 0.5))
    await async_wait_recording_done(hass)
    await hass.async_block_till_done()
    daily = await call(hass, "backup")
    assert daily["ok"] and daily["kind"] == "daily"
    assert daily["rows"] < first["rows"]

    get_instance(hass).async_adjust_statistics("sensor.grid_in", START + timedelta(hours=5), 2.0, "kWh")
    await async_wait_recording_done(hass)
    again = await call(hass, "backup")
    assert again["kind"] == "full"
    assert hass.states.get("sensor.mementomori_status").attributes["reason"] == "history_changed"

    check = await call(hass, "verify")
    assert check["problems"] == 0 and check["copies"] == 6 and check["repaired"] == []

    # A damaged copy on the USB stick is copied again from the intact local one.
    damaged = usb / first["name"] / "SUMMARY.txt"
    damaged.write_text("damaged")
    check = await call(hass, "verify")
    assert check["problems"] == 0 and check["repaired"] == [str(usb / first["name"])]
    assert damaged.read_text() == (local / first["name"] / "SUMMARY.txt").read_text()

    # A damaged local copy is reported, never "repaired" from elsewhere, and its USB twin is left alone.
    (local / again["name"] / "SUMMARY.txt").write_text("damaged")
    check = await call(hass, "verify")
    assert check["problems"] == 1 and check["repaired"] == []
    assert hass.states.get("binary_sensor.mementomori_problem").state == "on"


async def test_restore_into_a_reinstalled_home_assistant(hass, folders):
    local, usb = folders
    await import_history(hass)
    await setup(hass, usb)
    copy = (await call(hass, "backup"))["name"]
    original = await read(hass, "sensor.grid_in")

    # "Reinstall": the series is gone and HA recorded only the last 10 hours, its sum starting again.
    get_instance(hass).async_clear_statistics(["sensor.grid_in"])
    await async_wait_recording_done(hass)
    own = energy_rows()[-10:]
    offset = own[0]["sum"]
    async_import_statistics(hass, energy_meta(), [{**r, "sum": r["sum"] - offset} for r in own])
    await async_wait_recording_done(hass)

    dry = await call(hass, "restore", {"copy": copy, "only": ["sensor.grid_in"]})
    [plan] = dry["series"]
    assert plan["action"] == "prepend" and plan["rows"] == HOURS - 10
    assert len(await read(hass, "sensor.grid_in")) == 10  # a dry run writes nothing

    done = await call(hass, "restore", {"copy": copy, "only": ["sensor.grid_in"], "apply": True})
    assert done["errors"] == [] and done["counts"] == {"prepend": 1}
    restored = await read(hass, "sensor.grid_in")
    assert [(r["start"], r["state"]) for r in restored] == [(r["start"], r["state"]) for r in original]
    assert [r["sum"] for r in restored] == pytest.approx([r["sum"] for r in original])

    with pytest.raises(Exception):
        await call(hass, "restore", {"copy": "../etc"})


async def test_performance_report_is_anonymous(hass, folders, monkeypatch):
    # The report button only exists in beta versions; force one whatever the manifest says.
    from custom_components.mementomori.manager import MementoMoriManager

    monkeypatch.setattr(MementoMoriManager, "is_beta", property(lambda self: True))
    _local, usb = folders
    await import_history(hass)
    await setup(hass, usb)
    await call(hass, "backup")
    report = await call(hass, "performance_report")
    text = str(report)
    assert report["integration"] == DOMAIN and report["runs"][-1]["kind"] == "full"
    for private in ("sensor.", str(usb), "mementomori_20"):
        assert private not in text
    assert hass.states.get("button.mementomori_performance_report_beta") is not None


async def test_no_performance_report_in_stable_versions(hass, folders, monkeypatch):
    from custom_components.mementomori.manager import MementoMoriManager

    monkeypatch.setattr(MementoMoriManager, "is_beta", property(lambda self: False))
    _local, usb = folders
    await setup(hass, usb)
    assert hass.states.get("button.mementomori_performance_report_beta") is None


def test_copies_end_at_the_last_finished_hour():
    from custom_components.mementomori.manager import copy_end

    assert copy_end(datetime(2026, 12, 30, 19, 54, tzinfo=UTC)) == datetime(2026, 12, 30, 19, tzinfo=UTC)
    assert copy_end(datetime(2026, 12, 30, 20, 5, tzinfo=UTC)) == datetime(2026, 12, 30, 19, tzinfo=UTC)
    assert copy_end(datetime(2026, 12, 30, 20, 15, tzinfo=UTC)) == datetime(2026, 12, 30, 20, tzinfo=UTC)
