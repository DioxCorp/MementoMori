"""Copy names, which copy to take and which to keep."""

from datetime import date, datetime, timedelta

from core.integrity import write_manifest
from core.schedule import (
    CopyRef,
    Policy,
    copy_name,
    history_shrank,
    latest_full,
    list_copies,
    monthly_names,
    next_kind,
    parse_name,
    plan_retention,
)


def ref(day: date, kind: str, rows=None, base=None):
    taken = datetime(day.year, day.month, day.day, 3, 30)
    return CopyRef(copy_name(taken, kind), kind, taken, rows, base)


def test_names_round_trip_and_foreign_folders_are_ignored():
    taken = datetime(2026, 12, 14, 3, 30)
    name = copy_name(taken, "full")
    assert name == "mementomori_2026-12-14_0330_full"
    assert parse_name(name) == CopyRef(name, "full", taken)
    for other in ("ha-stats_2026-12-14_1752", "mementomori_2026-12-14_0330_weekly",
                  ".tmp_mementomori_2026-12-14_0330_full", "mementomori_2026-12-14_full"):
        assert parse_name(other) is None


def test_list_copies_reads_manifests_and_skips_other_folders(tmp_path):
    for name in ("mementomori_2026-12-14_0330_full", "mementomori_2026-12-15_0330_daily",
                 "ha-stats_2026-12-14_1752", ".tmp_mementomori_2026-12-16_0330_daily"):
        (tmp_path / name).mkdir()
    (tmp_path / "mementomori_2026-12-17_0330_full").write_text("a file, not a copy")
    write_manifest(tmp_path / "mementomori_2026-12-14_0330_full", {"row_count": 1000})
    write_manifest(tmp_path / "mementomori_2026-12-15_0330_daily",
                   {"row_count": 50, "base": "mementomori_2026-12-14_0330_full"})
    copies = list_copies(tmp_path)
    assert [(c.name, c.row_count, c.base) for c in copies] == [
        ("mementomori_2026-12-14_0330_full", 1000, None),
        ("mementomori_2026-12-15_0330_daily", 50, "mementomori_2026-12-14_0330_full"),
    ]
    assert list_copies(tmp_path / "missing") == []


def test_next_kind():
    first = date(2026, 12, 1)
    assert next_kind([], first) == "full"
    copies = [ref(first, "full")]
    assert next_kind(copies, first + timedelta(days=1)) == "daily"
    assert next_kind(copies, first + timedelta(days=9)) == "daily"
    assert next_kind(copies, first + timedelta(days=10)) == "full"
    assert next_kind(copies, first + timedelta(days=3), history_changed=True) == "full"
    assert next_kind([ref(first, "daily")], first) == "full"


def simulate(days: int, start=date(2026, 1, 1), policy=Policy()):
    """Run the scheme once a day for ``days`` days, deleting as it goes."""
    copies: list[CopyRef] = []
    rows = 1000
    for n in range(days):
        today = start + timedelta(days=n)
        rows += 10
        kind = next_kind(copies, today, policy)
        base = None if kind == "full" else latest_full(copies).name
        copies.append(ref(today, kind, rows if kind == "full" else 10, base))
        keep, delete = plan_retention(copies, today, policy)
        copies = [c for c in copies if c.name in keep]
    return copies, today


def test_steady_state_follows_the_agreed_scheme():
    copies, today = simulate(400)
    fulls = [c for c in copies if c.kind == "full"]
    dailies = [c for c in copies if c.kind == "daily"]
    full_names = {c.name for c in fulls}
    # Dailies: only the last 20 days, and every one still has its full.
    assert dailies and all((today - c.taken.date()).days < 20 for c in dailies)
    assert all(c.base in full_names for c in dailies)
    # The 6 newest fulls (about 60 days) ...
    every_full = sorted(fulls, key=lambda c: c.taken)
    assert (today - every_full[-6].taken.date()).days < 60
    # ... plus the first full of each of the 4 newest months.
    months = sorted({(c.taken.year, c.taken.month) for c in fulls})
    assert len(months) == 4
    assert set(monthly_names(copies)[-4:]) <= full_names
    assert all(c.taken.day <= 10 for c in fulls if c.name in monthly_names(copies)[-4:])
    # Nothing else is kept.
    assert len(fulls) <= 6 + 4


def test_most_complete_full_survives_a_fresh_install():
    good = ref(date(2026, 1, 1), "full", rows=1_000_000)
    copies = [good]
    # A new, empty Home Assistant keeps making small fulls for a year.
    for n in range(1, 365, 10):
        copies.append(ref(date(2026, 1, 1) + timedelta(days=n), "full", rows=100 + n))
    keep, delete = plan_retention(copies, date(2026, 12, 31))
    assert good.name in keep
    assert len(keep) <= 6 + 4 + 1


def test_daily_without_its_full_is_deleted():
    full = ref(date(2026, 3, 1), "full", rows=10)
    daily = ref(date(2026, 3, 2), "daily", rows=1, base="mementomori_2026-02-20_0330_full")
    keep, delete = plan_retention([full, daily], date(2026, 3, 3))
    assert keep == [full.name] and delete == [daily.name]


def test_daily_without_manifest_uses_the_previous_full():
    full = ref(date(2026, 3, 1), "full")
    daily = ref(date(2026, 3, 2), "daily")
    keep, _ = plan_retention([full, daily], date(2026, 3, 3))
    assert keep == [full.name, daily.name]


def test_history_shrank():
    assert not history_shrank(None, 10)
    assert not history_shrank(1000, 1000)
    assert not history_shrank(1000, 995)
    assert history_shrank(1000, 980)
