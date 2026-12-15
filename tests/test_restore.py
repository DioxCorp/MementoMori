"""Restore planning: import into an empty series, or prepend with continuity."""

import pytest
from core.backup import Series
from core.restore import chunks, import_metadata, plan_series


def hour(h, day=13):
    return f"2026-12-{day:02d}T{h:02d}:00:00+00:00"


def counter(hours, start_sum=0.0, start_state=100.0, sid="sensor.grid_in"):
    rows = [{"start": hour(h), "state": start_state + i, "sum": start_sum + i} for i, h in enumerate(hours)]
    return Series({"statistic_id": sid, "source": "recorder", "has_sum": True, "mean_type": 0,
                   "unit_of_measurement": "kWh", "unit_class": "energy", "name": None}, rows)


def test_empty_ha_imports_everything():
    plan = plan_series(counter(range(5)), None)
    assert plan.action == "import_all" and plan.writes
    assert len(plan.rows) == 5 and plan.adjust == 0.0


def test_prepend_continues_the_counter_without_a_jump():
    # The copy covers hours 0..9 (meter 100..109). HA was reinstalled and recorded
    # itself from hour 12 on: meter 112, but its own sum starts again at 0.5.
    ha_first = {"start": hour(12), "state": 112.0, "sum": 0.5}
    plan = plan_series(counter(range(10)), ha_first)
    assert plan.action == "prepend"
    assert [r["start"] for r in plan.rows] == [hour(h) for h in range(10)]
    # Last copied sum 9 + meter growth 109 -> 112 (3) = 12: HA's 0.5 must become 12.
    assert plan.adjust == pytest.approx(11.5)
    assert plan.adjust_from == hour(12)
    assert plan.describe()["shift"] == 11.5


def test_rows_ha_already_has_are_not_touched():
    plan = plan_series(counter(range(10)), {"start": hour(5), "state": 105.0, "sum": 5.0})
    assert [r["start"] for r in plan.rows] == [hour(h) for h in range(5)]
    assert plan.adjust == pytest.approx(0.0)


def test_meter_reset_never_gives_negative_growth():
    plan = plan_series(counter(range(3)), {"start": hour(4), "state": 1.0, "sum": 0.2})
    assert plan.adjust == pytest.approx(2 - 0.2)


def test_nothing_older_to_add():
    plan = plan_series(counter(range(3, 6)), {"start": hour(2), "state": 1.0, "sum": 0.0})
    assert plan.action == "complete" and not plan.writes


def test_mean_series_prepend_has_no_shift():
    rows = [{"start": hour(h), "mean": 20.0, "min": 19.0, "max": 21.0} for h in range(4)]
    series = Series({"statistic_id": "sensor.temp", "has_sum": False,
                     "statistics_unit_of_measurement": "°C", "source": "recorder"}, rows)
    plan = plan_series(series, {"start": hour(2), "mean": 22.0})
    assert plan.action == "prepend" and len(plan.rows) == 2
    assert "shift" not in plan.describe()
    assert plan.metadata["mean_type"] == 1 and plan.metadata["unit_of_measurement"] == "°C"


def test_rows_without_the_key_value_are_skipped():
    series = counter(range(3))
    del series.rows[1]["sum"]
    assert len(plan_series(series, None).rows) == 2
    empty = Series({"statistic_id": "sensor.x", "has_sum": True}, [{"start": hour(0), "state": 1}])
    assert plan_series(empty, None).action == "empty"


def test_import_metadata_for_legacy_and_external_series():
    legacy = import_metadata({"statistic_id": "sensor.a", "has_sum": False, "has_mean": True,
                              "statistics_unit_of_measurement": "W", "unit_class": "power"})
    assert legacy == {"statistic_id": "sensor.a", "source": "recorder", "name": None, "has_sum": False,
                      "mean_type": 1, "unit_of_measurement": "W", "unit_class": "power"}
    external = import_metadata({"statistic_id": "ennexos:yield", "has_sum": True})
    assert external["source"] == "ennexos" and external["mean_type"] == 0


def test_chunks():
    assert [len(c) for c in chunks(list(range(12001)))] == [5000, 5000, 2001]
