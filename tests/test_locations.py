"""Copies sent to Home Assistant backup locations (a fake Google Drive)."""

import io
import tarfile
from datetime import timedelta

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.components.backup import AgentBackup, BackupAgent, BackupNotFound  # noqa: E402
from homeassistant.components.recorder.statistics import async_import_statistics  # noqa: E402
from pytest_homeassistant_custom_component.common import MockConfigEntry  # noqa: E402
from pytest_homeassistant_custom_component.components.recorder.common import (  # noqa: E402
    async_wait_recording_done,
)

from .test_integration import DOMAIN, HOURS, START, call, energy_meta, energy_rows, folders, import_history  # noqa: E402,F401

AGENT_ID = "fake_drive.me"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(recorder_mock, enable_custom_integrations):
    """The recorder must start before Home Assistant."""
    return


class FakeDrive(BackupAgent):
    """A backup location that keeps everything in memory, like Google Drive would."""

    domain = "fake_drive"
    name = "Fake Drive"
    unique_id = "me"

    def __init__(self) -> None:
        self.files: dict[str, tuple[AgentBackup, bytes]] = {}
        self.uploads: list[str] = []
        self.fail = False

    async def async_upload_backup(self, *, open_stream, backup, on_progress, **kwargs):
        if self.fail:
            raise OSError("no connection")
        data = b"".join([chunk async for chunk in await open_stream()])
        assert len(data) == backup.size
        self.files[backup.backup_id] = (backup, data)
        self.uploads.append(backup.backup_id)

    async def async_download_backup(self, backup_id, **kwargs):
        if backup_id not in self.files:
            raise BackupNotFound
        data = self.files[backup_id][1]

        async def stream():
            for i in range(0, len(data), 1000):
                yield data[i:i + 1000]

        return stream()

    async def async_delete_backup(self, backup_id, **kwargs):
        if backup_id not in self.files:
            raise BackupNotFound
        del self.files[backup_id]

    async def async_list_backups(self, **kwargs):
        if self.fail:
            raise OSError("no connection")
        return [backup for backup, _ in self.files.values()]

    async def async_get_backup(self, backup_id, **kwargs):
        if backup_id not in self.files:
            raise BackupNotFound
        return self.files[backup_id][0]


@pytest.fixture
def drive(monkeypatch):
    from custom_components.mementomori import locations

    agent = FakeDrive()
    # A real Home Assistant backup of the user, which MementoMori must never touch.
    agent.files["abc123"] = (AgentBackup(
        addons=[], backup_id="abc123", date="2026-12-01T00:00:00+00:00", database_included=True,
        extra_metadata={"with_automatic_settings": True}, folders=[], homeassistant_included=True,
        homeassistant_version="2026.12.2", name="Automatic backup", protected=False, size=3), b"abc")
    monkeypatch.setattr(locations, "available", lambda hass: {AGENT_ID: agent})
    return agent


async def setup(hass, usb):
    entry = MockConfigEntry(domain=DOMAIN, options={"time": "03:30:00", "destinations": [str(usb)],
                                                    "locations": [AGENT_ID]})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_copies_go_to_the_location_and_follow_the_rules(hass, folders, drive):
    local, usb = folders
    await import_history(hass)
    await setup(hass, usb)

    full = await call(hass, "backup")
    assert full["ok"] and full["kind"] == "full", full
    assert full["locations"] == [{"path": "Fake Drive (fake_drive)", "kind": "location:fake_drive", "ok": True}]
    backup, data = drive.files[full["name"]]
    assert not backup.homeassistant_included and not backup.database_included
    assert backup.name.startswith("MementoMori ") and "energy history only" in backup.name
    assert backup.extra_metadata["mementomori_kind"] == "full"
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        names = {n.split("/", 1)[1] for n in archive.getnames()}
    assert names == {p.name for p in (local / full["name"]).iterdir()}

    async_import_statistics(hass, energy_meta(), energy_rows(hours=2, start=START + timedelta(hours=HOURS),
                                                             start_sum=HOURS * 0.5, start_state=1000 + HOURS * 0.5))
    await async_wait_recording_done(hass)
    daily = await call(hass, "backup")
    assert daily["ok"] and daily["kind"] == "daily"
    assert drive.uploads == [full["name"], daily["name"]]  # the full is not sent twice
    assert drive.files[daily["name"]][0].extra_metadata["mementomori_base"] == full["name"]
    assert "abc123" in drive.files  # the user's own backup is left alone

    state = hass.states.get("sensor.mementomori_status")
    assert state.state == "ok"


async def test_old_copies_in_the_location_are_deleted_by_the_same_rules(hass, folders, drive):
    local, usb = folders
    await import_history(hass)
    await setup(hass, usb)
    first = await call(hass, "backup")
    old = "mementomori_2025-01-01_0330_daily"
    backup, data = drive.files[first["name"]]
    drive.files[old] = (AgentBackup(**{**backup.as_dict(), "backup_id": old, "addons": [], "folders": [],
                                       "extra_metadata": {**backup.extra_metadata, "mementomori_kind": "daily",
                                                          "mementomori_base": "mementomori_2025-01-01_0000_full"}}),
                        data)
    await call(hass, "backup", {"full": True})
    assert old not in drive.files
    assert first["name"] in drive.files and "abc123" in drive.files


async def test_weekly_check_repairs_a_damaged_copy_in_the_location(hass, folders, drive):
    local, usb = folders
    await import_history(hass)
    await setup(hass, usb)
    full = await call(hass, "backup")
    backup, data = drive.files[full["name"]]
    damaged = bytearray(data)
    damaged[len(damaged) // 2] ^= 0xFF
    drive.files[full["name"]] = (backup, bytes(damaged))

    result = await call(hass, "verify")
    assert result["problems"] == 0, result
    assert result["repaired"] == [f"Fake Drive (fake_drive): {full['name']}"]
    assert drive.files[full["name"]][1] == data  # sent again, identical
    assert not list(local.glob(".tmp_*"))

    # Damaged there and gone here: reported, not repaired.
    drive.files[full["name"]] = (backup, bytes(damaged))
    for path in (local / full["name"]).iterdir():
        path.unlink()
    (local / full["name"]).rmdir()
    result = await call(hass, "verify")
    assert result["problems"] == 1 and full["name"] in result["details"][0]
    assert hass.states.get("binary_sensor.mementomori_problem").state == "on"


async def test_restore_from_the_location_when_this_machine_lost_everything(hass, folders, drive):
    local, usb = folders
    await import_history(hass)
    await setup(hass, usb)
    full = await call(hass, "backup")
    import shutil

    shutil.rmtree(local / full["name"])
    shutil.rmtree(usb / full["name"])
    plan = await call(hass, "restore", {"copy": full["name"]})
    assert not plan["applied"] and plan["series"], plan
    assert (local / full["name"] / "manifest.json").is_file()  # brought back, verified


async def test_a_failing_location_is_reported_but_the_copy_is_kept(hass, folders, drive):
    local, usb = folders
    await import_history(hass)
    await setup(hass, usb)
    drive.fail = True
    run = await call(hass, "backup")
    assert not run["ok"]
    assert run["locations"][0]["ok"] is False and "no connection" in run["locations"][0]["error"]
    assert (local / run["name"]).is_dir() and (usb / run["name"]).is_dir()
    assert not list(local.glob(".tmp_*"))
    assert hass.states.get("binary_sensor.mementomori_problem").state == "on"
