"""Phantom spikes: one hour of a counter that is impossible for that series.

Typical cause: a device restarts and, for a moment, reports a wrong value (an EV charger
sending its lifetime meter reading as the session energy), so Home Assistant books
hundreds of kWh in one hour. This module finds such hours and works out a replacement:

- **precise**, when another series measured the same thing (a "twin": its hourly changes
  match this series around the spike) and its value for that moment is normal;
- **estimated** otherwise: the mean of the moments just before and just after.

It never decides alone: the glue shows the proposals and the user picks, per spike,
precise, estimated or leave it. Pure Python, no Home Assistant imports.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

# A spike is an hour whose change is this many times the series' normal busy hour...
SPIKE_FACTOR = 10
# ...where "normal busy hour" is the biggest non-zero hourly change once the top 2 % (at
# least 3 hours) are left out, so a few spikes cannot raise their own bar...
REFERENCE_DROP_SHARE = 0.02
REFERENCE_DROP_MIN = 3
# ...and the series needs this many non-zero hours before it can be judged at all.
MIN_ACTIVE_HOURS = 48
# Twin search: hours each side of the spike, agreement needed and tolerance.
TWIN_WINDOW_HOURS = 24 * 30  # devices such as an EV charger move only a few hours a week
TWIN_MIN_SHARED_HOURS = 3
TWIN_MIN_AGREEMENT = 0.9
TWIN_TOLERANCE = 0.02

HOUR = timedelta(hours=1)
SLOT = timedelta(minutes=5)


@dataclass(frozen=True)
class Spike:
    statistic_id: str
    start: datetime  # the hour (UTC)
    change: float
    reference: float  # the series' normal busy hour


@dataclass
class Proposal:
    """What fixing one spike would do. ``adjust_*`` go to the recorder's sum adjustment."""

    statistic_id: str
    hour: datetime
    recorded: float  # the hour's change now
    adjust_from: datetime  # the 5-minute slot (or the hour) the adjustment starts at
    precise: float | None  # the hour's change after a precise fix
    estimated: float  # the hour's change after an estimated fix
    twin: str | None = None
    unit: str | None = None  # of the statistics (what the numbers are in)

    def adjustment(self, choice: str) -> float:
        target = self.precise if choice == "precise" else self.estimated
        if target is None:
            raise ValueError("no precise value for this spike")
        return target - self.recorded


def reference(changes: list[float]) -> float | None:
    """The series' normal busy hour: its biggest non-zero hourly change without the top ones."""
    active = sorted(abs(c) for c in changes if c)
    if len(active) < MIN_ACTIVE_HOURS:
        return None
    drop = max(REFERENCE_DROP_MIN, int(len(active) * REFERENCE_DROP_SHARE))
    return active[-drop - 1]


def find_spikes(statistic_id: str, hours: list[tuple[datetime, float]]) -> list[Spike]:
    """Hours of one counter far beyond anything the series normally does (either sign)."""
    changes = [c for _, c in hours if c is not None]
    ref = reference(changes)
    if not ref:
        return []
    return [Spike(statistic_id, start, change, ref)
            for start, change in hours
            if change is not None and abs(change) > SPIKE_FACTOR * ref]


def _agree(a: float, b: float) -> bool:
    return abs(a - b) <= max(TWIN_TOLERANCE * max(abs(a), abs(b)), 1e-9)


def find_twin(spike: Spike, own: dict[datetime, float], others: dict[str, dict[datetime, float]],
              references: dict[str, float | None]) -> str | None:
    """Another series that measured the same thing around the spike and is normal at it.

    Compares hourly changes in a window around the spike (the spike hour itself left out):
    hours where either series moved must mostly agree, and there must be a few of them.
    """
    best, best_shared = None, 0
    window = [spike.start + HOUR * k for k in range(-TWIN_WINDOW_HOURS, TWIN_WINDOW_HOURS + 1) if k]
    for sid, theirs in others.items():
        if sid == spike.statistic_id or spike.start not in theirs:
            continue
        ref = references.get(sid)
        if not ref or abs(theirs[spike.start]) > SPIKE_FACTOR * ref:
            continue  # the other series is not normal at that hour either
        moved = agreed = 0
        for moment in window:
            a, b = own.get(moment) or 0.0, theirs.get(moment) or 0.0
            if not a and not b:
                continue
            moved += 1
            agreed += _agree(a, b)
        if agreed >= TWIN_MIN_SHARED_HOURS and agreed >= TWIN_MIN_AGREEMENT * moved and agreed > best_shared:
            best, best_shared = sid, agreed
    return best


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def propose(spike: Spike, own: dict[datetime, float], twin: str | None = None,
            twin_hours: dict[datetime, float] | None = None,
            slots: list[tuple[datetime, float]] | None = None,
            twin_slots: dict[datetime, float] | None = None) -> Proposal:
    """The fix for one spike.

    With the 5-minute data of that hour (kept by Home Assistant for about 10 days) only the
    bad 5 minutes are replaced; otherwise the whole hour is.
    """
    recorded = spike.change
    if slots:
        bad_index = max(range(len(slots)), key=lambda i: abs(slots[i][1] or 0.0))
        bad_start, bad_value = slots[bad_index][0], slots[bad_index][1] or 0.0
        neighbours = [slots[i][1] or 0.0 for i in (bad_index - 1, bad_index + 1) if 0 <= i < len(slots)]
        estimated = recorded - bad_value + _mean(neighbours)
        precise = None
        if twin and twin_slots is not None and bad_start in twin_slots:
            precise = recorded - bad_value + (twin_slots[bad_start] or 0.0)
        elif twin and twin_hours and spike.start in twin_hours:
            precise = twin_hours[spike.start]
        return Proposal(spike.statistic_id, spike.start, recorded, bad_start, precise, estimated, twin)
    before = own.get(spike.start - HOUR) or 0.0
    after = own.get(spike.start + HOUR) or 0.0
    precise = twin_hours.get(spike.start) if twin and twin_hours else None
    return Proposal(spike.statistic_id, spike.start, recorded, spike.start, precise, (before + after) / 2, twin)
