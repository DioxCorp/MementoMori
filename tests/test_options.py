"""The options menu: settings, download a copy, restore (analysed and confirmed first)."""

import shutil
from contextlib import contextmanager
from datetime import timedelta

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.components.recorder.statistics import async_import_statistics  # noqa: E402
from homeassistant.data_entry_flow import FlowResultType  # noqa: E402
from pytest_homeassistant_custom_component.components.recorder.common import (  # noqa: E402
    async_wait_recording_done,
)

from .test_integration import (  # noqa: E402,F401
    HOURS,
    START,
    call,
    energy_meta,
    energy_rows,
    folders,
    import_history,
    read,
    setup,
)


UPLOAD_ID = "0123456789abcdef0123456789abcdef"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(recorder_mock, enable_custom_integrations):
    return


async def finish_progress(hass, flow_id, result):
    while result["type"] is FlowResultType.SHOW_PROGRESS:
        await hass.async_block_till_done(wait_background_tasks=True)
        result = await hass.config_entries.options.async_configure(flow_id)
    return result


async def test_menu_settings_still_work(hass, folders):
    local, usb = folders
    entry = await setup(hass, usb)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["settings", "download", "restore", "spikes"]
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "settings"})
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"time": "05:00:00", "destinations": []})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["time"] == "05:00:00"


async def test_download_any_copy_from_the_menu(hass, folders):
    local, usb = folders
    await import_history(hass)
    entry = await setup(hass, usb)
    full = await call(hass, "backup")
    async_import_statistics(hass, energy_meta(), energy_rows(hours=2, start=START + timedelta(hours=HOURS),
                                                             start_sum=HOURS * 0.5, start_state=1000 + HOURS * 0.5))
    await async_wait_recording_done(hass)
    daily = await call(hass, "backup")
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "download"})
    assert result["type"] is FlowResultType.FORM
    options = result["data_schema"].schema["copy"].config["options"]
    assert [o["value"] for o in options] == [daily["name"], full["name"]]  # newest first
    assert "this machine" in options[0]["label"] and str(usb) in options[0]["label"]
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"copy": daily["name"]})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "download_ready"
    assert result["description_placeholders"]["link"].startswith("/api/mementomori/download/")


async def test_restore_is_analysed_and_needs_the_box_ticked(hass, folders):
    local, usb = folders
    await import_history(hass)
    entry = await setup(hass, usb)
    full = await call(hass, "backup")
    # Home Assistant "reinstalled": the history is gone, the copy is not.
    hass.states.async_set("sensor.grid_in", "1")  # still exists; sensor.temp does not
    from homeassistant.components.recorder import get_instance

    get_instance(hass).async_clear_statistics(["sensor.grid_in", "sensor.temp"])
    await async_wait_recording_done(hass)
    assert await read(hass, "sensor.grid_in") == []

    async def analyse():
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "restore"})
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"copy": full["name"]})
        return await finish_progress(hass, result["flow_id"], result)

    result = await analyse()
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "confirm", result
    text = result["description_placeholders"]["analysis"]
    assert "Added complete (Home Assistant has nothing): **2**" in text
    assert "`sensor.temp`" in text and "no longer exist" in text
    # Not ticked: nothing is written.
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"confirm": False})
    assert result["reason"] == "restore_cancelled"
    await hass.async_block_till_done(wait_background_tasks=True)
    assert await read(hass, "sensor.grid_in") == []

    result = await analyse()
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"confirm": True})
    assert result["reason"] == "restore_started"
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)
    assert len(await read(hass, "sensor.grid_in")) == HOURS


async def test_restore_from_an_uploaded_download(hass, folders, tmp_path, monkeypatch):
    local, usb = folders
    await import_history(hass)
    entry = await setup(hass, usb)
    full = await call(hass, "backup")
    link_zip = tmp_path / "upload.zip"
    shutil.make_archive(str(tmp_path / "upload"), "zip", root_dir=local, base_dir=full["name"])
    shutil.rmtree(local / full["name"])
    shutil.rmtree(usb / full["name"])

    @contextmanager
    def fake_upload(hass_, file_id):
        assert file_id == UPLOAD_ID
        yield link_zip

    import homeassistant.components.file_upload as file_upload

    monkeypatch.setattr(file_upload, "process_uploaded_file", fake_upload)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "restore"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"file": UPLOAD_ID})
    result = await finish_progress(hass, result["flow_id"], result)
    assert result["step_id"] == "confirm", result
    assert full["name"] in result["description_placeholders"]["analysis"]
    assert (local / full["name"] / "manifest.json").is_file()  # checked and kept here
    assert not list(local.glob(".tmp_*"))


async def test_a_foreign_upload_is_refused(hass, folders, tmp_path, monkeypatch):
    local, usb = folders
    entry = await setup(hass, usb)
    bad = tmp_path / "holiday.zip"
    import zipfile

    with zipfile.ZipFile(bad, "w") as archive:
        archive.writestr("photos/beach.jpg", b"sand")

    @contextmanager
    def fake_upload(hass_, file_id):
        yield bad

    import homeassistant.components.file_upload as file_upload

    monkeypatch.setattr(file_upload, "process_uploaded_file", fake_upload)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "restore"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"file": UPLOAD_ID})
    result = await finish_progress(hass, result["flow_id"], result)
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "analyze_failed"
    assert "not a MementoMori copy" in result["description_placeholders"]["error"]
    assert not list(local.glob(".tmp_*"))
