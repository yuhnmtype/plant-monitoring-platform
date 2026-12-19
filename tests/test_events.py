"""Event metrics (criteria sections 5 and 6) on hand-computed synthetic alerts.

Every expected value is a literal computed by hand (M3b slice 1 design note), never by the code
under test. Grid: interval 15 minutes, t(k) = T0 + k intervals, times t(0)..t(191), split 2 days.
"""

from datetime import datetime, timedelta, timezone

import pytest

from plantmon.evaluation.events import (
    Alarm,
    evaluate_events,
    merge_alerts,
    multi_match_count,
    overlaps,
)
from plantmon.sim.schedule import Incident

STEP = timedelta(minutes=15)
T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
TIMES = [T0 + k * STEP for k in range(192)]
DAYS2 = timedelta(days=2)
MIN = timedelta(minutes=1)


def t(k: int) -> datetime:
    return T0 + k * STEP


def flags(alert_ks, times=TIMES) -> list[bool]:
    on = {t(k) for k in alert_ks}
    return [ts in on for ts in times]


def incident(class_id: str, start_k: int, end_k: int) -> Incident:
    return Incident(class_id, "fault", "validation", t(start_k), t(end_k))


# --- merge_alerts ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("case", "alert_ks", "expected"),
    [
        ("M1 no alerts", [], []),
        ("M2 single alert", [10], [(10, 11)]),
        ("M3 gap of exactly 3 intervals merges", [10, 13], [(10, 14)]),
        ("M4 gap of 4 intervals splits", [10, 14], [(10, 11), (14, 15)]),
        ("M5 chained merges", [10, 13, 16], [(10, 17)]),
        ("M6 consecutive run", [20, 21, 22, 23, 24, 25], [(20, 26)]),
    ],
)
def test_merge_alerts(case, alert_ks, expected):
    alarms = merge_alerts(TIMES, flags(alert_ks), STEP)
    assert alarms == [Alarm(t(a), t(b)) for a, b in expected], case


def test_m7_gap_is_measured_on_timestamps_not_indices():
    times = [ts for ts in TIMES if ts not in (t(11), t(12))]  # rows 11 and 12 missing
    alarms = merge_alerts(times, flags([10, 14], times), STEP)
    assert alarms == [Alarm(t(10), t(11)), Alarm(t(14), t(15))]


def test_m8_length_mismatch_is_refused():
    with pytest.raises(ValueError):
        merge_alerts(TIMES, [False] * 191, STEP)


def test_m8_times_not_strictly_increasing_are_refused():
    with pytest.raises(ValueError):
        merge_alerts([t(0), t(2), t(1)], [False, False, False], STEP)
    with pytest.raises(ValueError):
        merge_alerts([t(0), t(0)], [True, True], STEP)


# --- matching and delay, incident I = [t40, t64), class c1 ----------------------------------


@pytest.mark.parametrize(
    ("case", "alert_ks", "detected", "delay", "n_false", "precision"),
    [
        ("X1 alert just before start", [39], False, None, 1, 0.0),
        ("X2 alert at start", [40], True, timedelta(0), 0, 1.0),
        ("X3 alert at last incident sample", [63], True, 345 * MIN, 0, 1.0),
        ("X4 alert at exclusive end", [64], False, None, 1, 0.0),
        ("X5 merged alarm starting before start", [37, 40], True, timedelta(0), 0, 1.0),
        ("X6 unmerged alarm before start", [36, 40], True, timedelta(0), 1, 0.5),
        ("X7 two alarms inside count once", [45, 50], True, 75 * MIN, 0, 1.0),
        ("X8 alarm running past the end", list(range(60, 71)), True, 300 * MIN, 0, 1.0),
    ],
)
def test_matching_and_delay(case, alert_ks, detected, delay, n_false, precision):
    m = evaluate_events(TIMES, flags(alert_ks), [incident("c1", 40, 64)], ["c1"], STEP, DAYS2)
    assert m.n_detected == (1 if detected else 0), case
    assert m.delays == [delay], case
    assert m.n_false_alarms == n_false, case
    assert m.event_precision == precision, case


def test_overlap_is_half_open_on_both_sides():
    i = incident("c1", 40, 64)
    assert not overlaps(Alarm(t(39), t(40)), i)
    assert overlaps(Alarm(t(63), t(64)), i)
    assert not overlaps(Alarm(t(64), t(65)), i)


# --- scenario S -----------------------------------------------------------------------------


def test_scenario_s():
    incidents = [incident("c1", 40, 64), incident("c1", 140, 150), incident("c2", 100, 108)]
    m = evaluate_events(
        TIMES, flags([5, 45, 46, 107, 180, 183]), incidents, ["c1", "c2", "c3"], STEP, DAYS2
    )
    assert m.n_alarms == 4
    assert m.n_incidents == 3
    assert m.n_detected == 2
    assert m.recall == pytest.approx(2 / 3)
    assert m.per_class == {"c1": (1, 2, 0.5), "c2": (1, 1, 1.0), "c3": (0, 0, None)}
    assert m.delays == [75 * MIN, None, 105 * MIN]
    assert m.median_delay == 90 * MIN
    assert m.p90_delay == 102 * MIN
    assert m.n_undetected == 1
    assert m.n_false_alarms == 2
    assert m.false_alarms_per_day == 1.0
    assert m.event_precision == 0.5


# --- edge cases -----------------------------------------------------------------------------


def test_e1_no_incidents_and_no_alerts():
    m = evaluate_events(TIMES, flags([]), [], ["c1"], STEP, DAYS2)
    assert m.n_incidents == 0
    assert m.recall is None
    assert m.per_class == {"c1": (0, 0, None)}
    assert m.delays == []
    assert m.median_delay is None
    assert m.p90_delay is None
    assert m.n_undetected == 0
    assert m.n_alarms == 0
    assert m.false_alarms_per_day == 0.0
    assert m.event_precision is None


def test_e2_incidents_but_no_alerts():
    incidents = [incident("c1", 40, 64), incident("c1", 140, 150), incident("c2", 100, 108)]
    m = evaluate_events(TIMES, flags([]), incidents, ["c1", "c2"], STEP, DAYS2)
    assert m.recall == 0.0
    assert m.per_class == {"c1": (0, 2, 0.0), "c2": (0, 1, 0.0)}
    assert m.median_delay is None
    assert m.p90_delay is None
    assert m.n_undetected == 3
    assert m.event_precision is None
    assert m.false_alarms_per_day == 0.0


def test_e3_one_detection_gives_equal_median_and_p90():
    m = evaluate_events(TIMES, flags([45]), [incident("c1", 40, 64)], ["c1"], STEP, DAYS2)
    assert m.median_delay == 75 * MIN
    assert m.p90_delay == 75 * MIN


@pytest.mark.parametrize(
    ("case", "incidents", "classes", "duration"),
    [
        ("E4 zero split duration", [], ["c1"], timedelta(0)),
        ("E4 negative split duration", [], ["c1"], -DAYS2),
        ("E4 unknown class", [incident("c9", 40, 64)], ["c1"], DAYS2),
        ("E4 incident ends after the last sample", [incident("c1", 190, 200)], ["c1"], DAYS2),
        ("E4 incident starts before the first sample", [incident("c1", -4, 4)], ["c1"], DAYS2),
    ],
)
def test_e4_invalid_input_is_refused(case, incidents, classes, duration):
    with pytest.raises(ValueError):
        evaluate_events(TIMES, flags([]), incidents, classes, STEP, duration)


# --- alarms that match more than one incident -----------------------------------------------


@pytest.mark.parametrize(
    ("case", "alarms", "expected"),
    [
        ("no alarm", [], 0),
        ("one alarm per incident", [(40, 50), (100, 101)], 0),
        ("one alarm over both", [(50, 101)], 1),
        ("ends exactly at the second start", [(50, 100)], 0),
        ("over both, inside the second, on neither", [(41, 101), (105, 106), (150, 151)], 1),
    ],
)
def test_multi_match_count(case, alarms, expected):
    incidents = [incident("c1", 40, 64), incident("c2", 100, 108)]
    assert multi_match_count([Alarm(t(a), t(b)) for a, b in alarms], incidents) == expected, case
