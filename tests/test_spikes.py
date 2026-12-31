"""Phantom spike detection and fixes (the EV charger case of 25-12-2026, made up figures)."""

from datetime import UTC, datetime, timedelta

from core.spikes import HOUR, SLOT, Spike, find_spikes, find_twin, propose, reference

T0 = datetime(2026, 12, 20, tzinfo=UTC)
SPIKE_AT = datetime(2026, 12, 25, 12, tzinfo=UTC)


def charging_hours():
    """Ten days of a charger: two hours of 1-2 kWh every afternoon, nothing else."""
    hours = {}
    for h in range(24 * 10):
        start = T0 + HOUR * h
        hours[start] = 0.0
        if start.hour == 15:
            hours[start] = 1500.0 + 10 * (h % 7)
        if start.hour == 16:
            hours[start] = 900.0 + 5 * (h % 5)
    # more history so the series can be judged
    for d in range(60):
        hours[T0 - timedelta(days=d + 1) + timedelta(hours=15)] = 1600.0 + d
    hours[SPIKE_AT] = 1388.0
    hours[SPIKE_AT + HOUR] = 476.0
    return dict(sorted(hours.items()))


def test_no_judgement_without_enough_history():
    assert reference([0.0, 5.0, 7.0]) is None
    assert find_spikes("s", [(T0, 0.0), (T0 + HOUR, 1e9)]) == []


def test_finds_the_impossible_hour_only():
    meter = charging_hours()
    session = dict(meter)
    session[SPIKE_AT] = 266721.0  # the lifetime meter reading booked as session energy
    spikes = find_spikes("session", list(session.items()))
    assert [s.start for s in spikes] == [SPIKE_AT]
    assert find_spikes("meter", list(meter.items())) == []
    # a catch-up hour after a short outage (twice the normal) is not a spike
    session2 = dict(meter)
    session2[SPIKE_AT] = 3500.0
    assert find_spikes("session", list(session2.items())) == []


def test_twin_gives_the_precise_value():
    meter = charging_hours()
    session = dict(meter)
    session[SPIKE_AT] = 266721.0
    spike = find_spikes("session", list(session.items()))[0]
    solar = {k: (2000.0 if k.hour == 11 else 0.0) for k in meter}  # moves at other times
    refs = {"meter": reference(list(meter.values())), "solar": reference(list(solar.values()))}
    twin = find_twin(spike, session, {"meter": meter, "solar": solar, "session": session}, refs)
    assert twin == "meter"
    p = propose(spike, session, twin, meter)
    assert p.precise == 1388.0 and p.adjust_from == SPIKE_AT
    assert p.adjustment("precise") == 1388.0 - 266721.0
    # without 5-minute data the estimate is the mean of the hours around it
    assert p.estimated == (0.0 + 476.0) / 2


def test_twin_must_be_normal_at_the_spike():
    meter = charging_hours()
    session = dict(meter)
    session[SPIKE_AT] = 266721.0
    copy = dict(session)  # another sensor that repeated the same wrong value
    spike = find_spikes("session", list(session.items()))[0]
    refs = {"copy": reference(list(copy.values()))}
    assert find_twin(spike, session, {"copy": copy}, refs) is None


def test_five_minute_slots_replace_only_the_bad_five_minutes():
    slot_values = [12.0, 0.0, 265477.0, 165.0, 163.0, 167.0, 147.0, 134.0, 136.0, 113.0, 106.0, 101.0]
    twin_values = [16.0, 0.0, 140.0, 165.0, 163.0, 167.0, 147.0, 134.0, 136.0, 113.0, 106.0, 101.0]
    slots = [(SPIKE_AT + SLOT * i, v) for i, v in enumerate(slot_values)]
    twin_slots = {SPIKE_AT + SLOT * i: v for i, v in enumerate(twin_values)}
    spike = Spike("session", SPIKE_AT, sum(slot_values), 2000.0)
    p = propose(spike, {}, "meter", {SPIKE_AT: sum(twin_values)}, slots, twin_slots)
    assert p.adjust_from == SPIKE_AT + SLOT * 2
    assert p.precise == sum(slot_values) - 265477.0 + 140.0  # 1384 Wh
    assert p.estimated == sum(slot_values) - 265477.0 + (0.0 + 165.0) / 2
    # no twin: only the estimate
    q = propose(spike, {}, None, None, slots, None)
    assert q.precise is None and q.estimated == p.estimated
    try:
        q.adjustment("precise")
    except ValueError:
        pass
    else:
        raise AssertionError("a precise fix without a precise value must fail")
