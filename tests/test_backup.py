"""The copy format: writing a copy folder, reading it back and merging."""

import csv
import gzip
import io
import json
import stat
import zipfile
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest
from core import backup
from core.backup import (
    CopyWriter,
    Series,
    anchor_of,
    changed_series,
    iter_series,
    merged_series,
    normalize_start,
    read_header,
    rows_from,
    write_copy,
)
from core.integrity import read_manifest, verify_copy

MADRID = ZoneInfo("Europe/Madrid")
NOW = datetime(2026, 12, 14, 2, 30, tzinfo=timezone.utc)
FULL = "mementomori_2026-12-14_0330_full"
DAILY = "mementomori_2026-12-15_0330_daily"


def meta(sid, has_sum=True, unit="kWh"):
    return {
        "statistic_id": sid,
        "source": "recorder",
        "has_sum": has_sum,
        "mean_type": 0 if has_sum else 1,
        "unit_of_measurement": unit,
        "unit_class": "energy" if unit == "kWh" else None,
        "name": None,
    }


def hour(h, day=13):
    return f"2026-12-{day:02d}T{h:02d}:00:00+00:00"


def energy(sid="sensor.grid_in", hours=range(0, 4), day=13, start_sum=0.0):
    rows = [{"start": hour(h, day), "state": 100 + i, "sum": start_sum + i} for i, h in enumerate(hours)]
    return Series(meta(sid), rows)


def temperature(hours=range(0, 4)):
    rows = [{"start": hour(h), "mean": 20.5, "min": 19.0, "max": 22.25} for h in hours]
    return Series(meta("sensor.temp", has_sum=False, unit="°C"), rows)


def full_kwargs(**extra):
    return {"kind": "full", "created_at": NOW, "ha_version": "2026.12.2",
            "time_zone": "Europe/Madrid", "tz": MADRID, **extra}


def write_full(root, series=None, name=FULL, **extra):
    return write_copy(root, name, series if series is not None else [energy(), temperature()],
                      **full_kwargs(**extra))


def write_daily(root, series, base=FULL, since=hour(3), name=DAILY):
    return write_copy(root, name, series, **full_kwargs(kind="daily", base=base, since=since))


def test_normalize_start_accepts_seconds_milliseconds_and_text():
    moment = datetime(2026, 12, 13, 1, tzinfo=timezone.utc)
    assert normalize_start(moment.timestamp()) == hour(1)
    assert normalize_start(int(moment.timestamp() * 1000)) == hour(1)
    assert normalize_start("2026-12-13T02:00:00+01:00") == hour(1)
    with pytest.raises(ValueError):
        normalize_start("2026-12-13T00:00:00")


def test_write_and_read_back_a_full(tmp_path):
    seconds = datetime(2026, 12, 13, 5, tzinfo=timezone.utc).timestamp()
    unsorted = Series(meta("sensor.b"), [{"start": seconds, "sum": 2, "mean": None},
                                          {"start": hour(4), "sum": 1}])
    folder = write_full(tmp_path, [unsorted, energy(), temperature()])
    assert folder == tmp_path / FULL
    assert sorted(p.name for p in folder.iterdir()) == [
        "SUMMARY.txt", "csv.zip", "manifest.json", "statistics.jsonl.gz"]
    assert verify_copy(folder) == []
    assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in folder.iterdir())
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert not list(tmp_path.glob(".tmp_*"))

    header = read_header(folder)
    assert header["format"] == "mementomori/1" and header["kind"] == "full"
    assert header["name"] == FULL and header["until"] == hour(5)
    assert header["series_count"] == 3 and header["row_count"] == 10
    assert header["anchors"]["sensor.b"] == {"first": hour(4), "at_cutoff": {"sum": 2}}
    assert header["anchors"]["sensor.grid_in"] == {"first": hour(0), "at_cutoff": None}
    assert read_manifest(folder)["files"].keys() == {"SUMMARY.txt", "csv.zip", "statistics.jsonl.gz"}

    back = list(iter_series(folder))
    assert [s.statistic_id for s in back] == ["sensor.b", "sensor.grid_in", "sensor.temp"]
    assert back[0].rows == [{"start": hour(4), "sum": 1}, {"start": hour(5), "sum": 2}]
    assert back[1].rows == energy().rows
    with pytest.raises(FileExistsError):
        write_full(tmp_path)


def test_summary_is_readable(tmp_path):
    text = (write_full(tmp_path) / "SUMMARY.txt").read_text()
    assert "full copy mementomori_2026-12-14_0330_full" in text
    assert "2 series, 8 hourly rows" in text
    assert "sensor.temp\t°C\tmean\t4\t2026-12-13T00:00\t2026-12-13T03:00" in text


def test_csv_in_local_time_with_decimal_comma(tmp_path):
    folder = write_full(tmp_path, decimal_comma=True,
                        csv_labels={"start": "inicio_hora_local", "unit": "unidad"})
    with zipfile.ZipFile(folder / "csv.zip") as archive:
        assert sorted(archive.namelist()) == ["sensor.grid_in.csv", "sensor.temp.csv"]
        text = archive.read("sensor.temp.csv").decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text), delimiter=";"))
    assert rows[0] == ["inicio_hora_local", "state", "sum", "mean", "min", "max", "unidad"]
    assert rows[1] == ["2026-12-13 01:00", "", "", "20,5", "19,0", "22,25", "°C"]


def test_failed_check_leaves_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "verify_copy", lambda folder: ["SUMMARY.txt: checksum differs"])
    with pytest.raises(ValueError):
        write_full(tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_error_while_reading_leaves_nothing(tmp_path):
    def broken():
        yield energy()
        raise RuntimeError("recorder went away")

    with pytest.raises(RuntimeError):
        write_full(tmp_path, broken())
    assert list(tmp_path.iterdir()) == []


def test_series_added_twice_is_refused(tmp_path):
    with pytest.raises(ValueError):
        write_full(tmp_path, [energy(), energy()])


def test_daily_needs_base_and_since(tmp_path):
    with pytest.raises(ValueError):
        CopyWriter(tmp_path, DAILY, **full_kwargs(kind="daily"))
    with pytest.raises(ValueError):
        CopyWriter(tmp_path, DAILY, **full_kwargs(kind="weekly"))


def test_rows_from_cuts_every_series():
    cut = list(rows_from([energy(), temperature()], hour(2)))
    assert [[r["start"] for r in s.rows] for s in cut] == [[hour(2), hour(3)]] * 2


def test_merge_full_and_daily(tmp_path):
    full = write_full(tmp_path, [energy(hours=range(0, 4)), temperature()])
    daily = write_daily(tmp_path, [energy(hours=range(3, 6), start_sum=10.0),
                                   energy("sensor.new", hours=[5])])
    header = read_header(daily)
    assert header["kind"] == "daily" and header["base"] == FULL and header["since"] == hour(3)
    assert "anchors" not in header

    merged = {s.statistic_id: s for s in merged_series(full, daily)}
    grid = merged["sensor.grid_in"].rows
    assert [r["start"] for r in grid] == [hour(h) for h in range(6)]
    assert grid[3]["sum"] == 10.0  # the daily wins for the shared hour
    assert len(merged["sensor.temp"].rows) == 4  # only in the full: kept
    assert len(merged["sensor.new"].rows) == 1
    assert [s.statistic_id for s in merged_series(full)] == ["sensor.grid_in", "sensor.temp"]
    with pytest.raises(ValueError):
        list(merged_series(daily, None))
    other = write_daily(tmp_path, [energy()], base="mementomori_2026-12-04_0330_full",
                        name="mementomori_2026-12-16_0330_daily")
    with pytest.raises(ValueError):
        list(merged_series(full, other))


def test_legacy_script_copy_reads_as_full(tmp_path):
    legacy = {
        "format": "nerv-ha-stats/1",
        "exported_at": "2026-12-14T16:52:00+00:00",
        "ha_version": "2026.12.2",
        "time_zone": "Europe/Madrid",
        "series_count": 1,
        "row_count": 2,
        "series": [{"metadata": {"statistic_id": "sensor.grid_in", "has_sum": True,
                                 "statistics_unit_of_measurement": "kWh"},
                    "rows": [{"start": int(datetime(2026, 12, 13, 1, tzinfo=timezone.utc).timestamp() * 1000),
                              "sum": 2.0},
                             {"start": hour(0), "sum": 1.0}]}],
    }
    folder = tmp_path / "ha-stats_2026-12-14_1752"
    folder.mkdir()
    with gzip.open(folder / "statistics.json.gz", "wt", encoding="utf-8") as handle:
        json.dump(legacy, handle)
    header = read_header(folder)
    assert header["kind"] == "full" and header["until"] == hour(1)
    assert header["legacy_format"] == "nerv-ha-stats/1"
    assert header["anchors"]["sensor.grid_in"] == {"first": hour(0), "at_cutoff": {"sum": 2.0}}
    [series] = list(merged_series(folder))
    assert [r["start"] for r in series.rows] == [hour(0), hour(1)]
    assert backup.unit_of(series.metadata) == "kWh"


def test_unknown_format_is_refused(tmp_path):
    folder = tmp_path / "x"
    folder.mkdir()
    with gzip.open(folder / "statistics.json.gz", "wt", encoding="utf-8") as handle:
        json.dump({"format": "other/9", "series": []}, handle)
    with pytest.raises(ValueError):
        read_header(folder)


def test_anchors_detect_changes_to_old_hours():
    def anchors(series, cutoff=hour(3)):
        return {s.statistic_id: anchor_of(s, cutoff) for s in series}

    before = anchors([energy(), temperature()])
    assert before["sensor.grid_in"] == {"first": hour(0), "at_cutoff": {"state": 103, "sum": 3.0}}
    assert changed_series(before, anchors([energy(), temperature()])) == []
    # Rounding noise is not a change.
    noisy = energy()
    noisy.rows[3]["sum"] += 1e-9
    assert changed_series(before, anchors([noisy, temperature()])) == []
    # A statistics fix in HA shifts the sums: detected, also comparing only the cutoff.
    fixed = energy(start_sum=-5.0)
    assert changed_series(before, anchors([fixed, temperature()])) == ["sensor.grid_in"]
    assert changed_series(before, anchors([fixed, temperature()]), keys=["at_cutoff"]) == ["sensor.grid_in"]
    # Older rows imported before the first one: detected.
    imported = energy()
    imported.rows.insert(0, {"start": hour(23, day=12), "sum": -1.0})
    assert changed_series(before, anchors([imported, temperature()])) == ["sensor.grid_in"]
    assert changed_series(before, anchors([imported, temperature()]), keys=["at_cutoff"]) == []
    # A series deleted or a new one: detected.
    assert changed_series(before, anchors([energy()])) == ["sensor.temp"]
    assert changed_series(before, anchors([energy(), temperature(), energy("sensor.x")])) == ["sensor.x"]
