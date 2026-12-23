"""Threshold sweep and selection (criteria section 4) on hand-computed synthetic scores.

Grid: interval 15 minutes, times t(0)..t(95), split 1 day, so false alarms per day equals the
number of false alarms. Incidents A = [t(20), t(24)) and B = [t(60), t(64)), so 88 timestamps are
quiet (22 h). Every expected value is a literal written by hand.
"""

import math
from datetime import datetime, timedelta, timezone

import pytest

from plantmon.evaluation.thresholds import (
    OperatingPoint,
    Selection,
    select_threshold,
    share_cap,
    sweep_thresholds,
)
from plantmon.sim.schedule import Incident

STEP = timedelta(minutes=15)
T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
TIMES = [T0 + k * STEP for k in range(96)]
INCIDENTS = [
    Incident("c1", "fault", "validation", TIMES[20], TIMES[24]),
    Incident("c1", "fault", "validation", TIMES[60], TIMES[64]),
]

# threshold, recall, false alarms per day, detected incidents, false alarms, quiet alert share.
# Threshold 3.0 gives the same (recall, false alarms) as 4.0, so the log keeps only 4.0.
# Quiet alerts: t(40) from k = 2.0 down, t(80) at k = 0.0.
LOG = [
    OperatingPoint(5.0, 0.0, 0.0, 0, 0, 0.0),
    OperatingPoint(4.0, 0.5, 0.0, 1, 0, 0.0),
    OperatingPoint(2.0, 0.5, 1.0, 1, 1, 1 / 88),
    OperatingPoint(1.0, 1.0, 1.0, 2, 1, 1 / 88),
    OperatingPoint(0.0, 1.0, 2.0, 2, 2, 2 / 88),
]


def scores(by_k: dict[int, float]) -> list[float]:
    """NaN at t(0)..t(3) (window not full), 0.0 elsewhere, except the given values."""
    return [by_k.get(k, math.nan if k < 4 else 0.0) for k in range(96)]


def sweep(values):
    return sweep_thresholds(TIMES, values, INCIDENTS, ["c1"], STEP, timedelta(days=1))


def test_t1_sweep_logs_the_distinct_operating_points():
    assert sweep(scores({21: 5.0, 22: 4.0, 40: 3.0, 61: 2.0, 80: 1.0})) == LOG


@pytest.mark.parametrize(
    ("case", "budget", "expected"),
    [
        ("T2 budget 1", 1.0, LOG[3]),
        ("T3 budget 0.5", 0.5, LOG[1]),
        ("T3 budget 0.25", 0.25, LOG[1]),
        ("T4 budget 2, tie goes to the larger threshold", 2.0, LOG[3]),
    ],
)
def test_selection_from_the_log(case, budget, expected):
    assert select_threshold(LOG, budget) == Selection(expected, True), case


def test_t3_tie_between_uncollapsed_points_goes_to_the_larger_threshold():
    low, high = OperatingPoint(3.0, 0.5, 0.0, 1, 0), OperatingPoint(4.0, 0.5, 0.0, 1, 0)
    assert select_threshold([low, high], 0.5) == Selection(high, True)


def test_t5_fallback_takes_lowest_false_alarms_then_highest_recall():
    # Hand-written points: a sweep always holds a zero-alert point, so it never gets here.
    points = [
        OperatingPoint(3.0, 0.5, 1.5, 1, 3),
        OperatingPoint(2.0, 1.0, 1.5, 2, 3),
        OperatingPoint(1.0, 1.0, 2.5, 2, 5),
    ]
    assert select_threshold(points, 1.0) == Selection(points[1], False)


def test_t6_best_feasible_recall_zero_returns_the_largest_threshold():
    points = sweep(scores({40: 3.0}))
    assert points == [
        OperatingPoint(3.0, 0.0, 0.0, 0, 0, 0.0),
        OperatingPoint(0.0, 0.0, 1.0, 0, 1, 1 / 88),
    ]
    assert select_threshold(points, 0.5) == Selection(points[0], True)


@pytest.mark.parametrize(
    ("case", "values"),
    [
        ("T7 all scores undefined", [math.nan] * 96),
        ("T7 infinite score", scores({40: math.inf})),
        ("T7 negative infinite score", scores({40: -math.inf})),
    ],
)
def test_t7_unusable_scores_are_refused(case, values):
    with pytest.raises(ValueError):
        sweep(values)


def test_no_incidents_or_no_points_are_refused():
    with pytest.raises(ValueError):
        sweep_thresholds(TIMES, scores({}), [], ["c1"], STEP, timedelta(days=1))
    with pytest.raises(ValueError):
        select_threshold([], 1.0)


# --- stop at the first budget crossing (docs/specs/m3.md, row 22) ---------------------------


def test_the_lowest_threshold_is_one_alarm_over_everything_and_is_not_selected():
    # Distinct scores: only incident A stands out. The background alternates between a low and a
    # high level every 4 samples, so the thresholds in between give many separate alarms.
    values = [math.nan] * 4 + [(1.0 if (k // 4) % 2 else 2.0) + k / 1000 for k in range(4, 96)]
    values[21] = 9.0
    points = sweep(values)
    assert (points[-1].n_detected, points[-1].n_false_alarms) == (2, 0)  # the degenerate point
    old = select_threshold(points, 1.0, first_crossing=False).point
    new = select_threshold(points, 1.0).point
    assert old.n_detected == 2 and old.threshold < 2.0
    assert (new.n_detected, new.n_false_alarms) == (1, 0)


def test_selection_stops_at_the_first_point_over_the_budget():
    # False alarms per day 0, 1, 3, 1, 0 while recall keeps rising.
    points = [
        OperatingPoint(5.0, 0.0, 0.0, 0, 0),
        OperatingPoint(4.0, 0.25, 1.0, 1, 1),
        OperatingPoint(3.0, 0.5, 3.0, 2, 3),
        OperatingPoint(2.0, 0.75, 1.0, 3, 1),
        OperatingPoint(1.0, 1.0, 0.0, 4, 0),
    ]
    for given in (points, points[::-1]):  # the order of the points must not matter
        assert select_threshold(given, 1.0) == Selection(points[1], True)
        assert select_threshold(given, 0.5) == Selection(points[0], True)
        assert select_threshold(given, 1.0, first_crossing=False) == Selection(points[4], True)


# --- rule v2: cap on the quiet alert share (docs/specs/m4.md) -------------------------------


def test_share_cap_by_hand():
    # 2 incidents x W / 22 quiet hours, plus the base of 5%.
    assert share_cap(TIMES, INCIDENTS, STEP, timedelta(hours=2)) == pytest.approx(0.05 + 4 / 22)
    assert share_cap(TIMES, INCIDENTS, STEP, timedelta(hours=8)) == pytest.approx(0.05 + 16 / 22)
    assert share_cap(TIMES, INCIDENTS, STEP, timedelta(hours=2), base=0.0) == pytest.approx(4 / 22)
    with pytest.raises(ValueError):
        share_cap(TIMES[20:24], INCIDENTS[:1], STEP, timedelta(hours=2))


def test_v2_cap_rejects_a_long_alarm_that_the_m3_rule_selects():
    # t(21) inside A; t(36)..t(63) one long alarm that reaches B. Of it, t(36)..t(59) are quiet.
    values = scores({21: 5.0, **dict.fromkeys(range(36, 64), 1.0)})
    points = sweep(values)
    assert points == [
        OperatingPoint(5.0, 0.0, 0.0, 0, 0, 0.0),
        OperatingPoint(1.0, 0.5, 0.0, 1, 0, 0.0),
        OperatingPoint(0.0, 1.0, 0.0, 2, 0, 24 / 88),
    ]
    q2 = share_cap(TIMES, INCIDENTS, STEP, timedelta(hours=2))  # 0.2318 < 24 / 88 = 0.2727
    q8 = share_cap(TIMES, INCIDENTS, STEP, timedelta(hours=8))
    assert select_threshold(points, 1.0) == Selection(points[2], True)  # M3 rule, unchanged
    assert select_threshold(points, 1.0, cap=q2) == Selection(points[1], True)
    assert select_threshold(points, 1.0, cap=24 / 88) == Selection(points[2], True)  # inclusive
    assert select_threshold(points, 1.0, cap=q8) == Selection(points[2], True)


def test_v2_cap_keeps_the_stop_at_the_first_budget_crossing():
    points = [
        OperatingPoint(5.0, 0.0, 0.0, 0, 0, 0.0),
        OperatingPoint(4.0, 0.25, 1.0, 1, 1, 0.01),
        OperatingPoint(3.0, 0.5, 3.0, 2, 3, 0.02),
        OperatingPoint(1.0, 1.0, 0.0, 4, 0, 0.03),
    ]
    assert select_threshold(points, 1.0, cap=0.5) == Selection(points[1], True)
    assert select_threshold(points, 1.0, cap=0.005) == Selection(points[0], True)


def test_v2_cap_needs_the_share_of_every_point():
    with pytest.raises(ValueError):
        select_threshold(LOG[:2] + [OperatingPoint(2.0, 0.5, 1.0, 1, 1)], 1.0, cap=0.1)
