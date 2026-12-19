"""Pre-validation diagnostics on hand-written schedules and scores."""

from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from plantmon.evaluation.diagnostics import (
    ChartCheck,
    check_scores,
    crossing_conditions,
    flatness_conditions,
    grid_points,
    risky_pairs,
    training_check,
    training_incidents,
)
from plantmon.evaluation.thresholds import OperatingPoint
from plantmon.sim.schedule import Incident
from plantmon.sim.signals import split_bounds

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)
QUARTER = timedelta(minutes=15)


def incident(class_id, start, end):
    return Incident(class_id, "fault", "train", T0 + start * HOUR, T0 + end * HOUR)


def test_risky_pairs_uses_a_strict_limit_of_the_window_plus_four_intervals():
    # Gaps 24.75 h, 25 h and 49 h. With 15-minute samples the limit is W + 1 h.
    ends = [(0, 2), (26.75, 28), (53, 55), (104, 106)]
    pairs = [incident("c1", *e) for e in ends]
    counts = [risky_pairs(pairs[::-1], h * HOUR, QUARTER) for h in (2, 8, 24, 48)]
    assert counts == [0, 0, 1, 2]
    assert risky_pairs(pairs[:1], 48 * HOUR, QUARTER) == 0


def test_check_scores_on_hand_written_scores():
    # Hourly rows 0..110, W = 2 h. Incident a spans rows 2-3, so 2-5 with the window after it;
    # b spans row 7, so 7-9. The quiet rows are 1, 6 and 10-110, which is 103 rows, row 0
    # being undefined. Their scores are 0 except one 5, so p99 sits at rank 0.99 x 102 = 100.98
    # of the sorted values, where both neighbours are 0.
    scores = np.zeros(111)
    scores[0] = np.nan
    scores[5] = 1.0  # last row that still counts for a
    scores[10] = 5.0  # first row after b's window: quiet, so it is no hit for b
    times = [T0 + k * HOUR for k in range(111)]
    incidents = [incident("a", 2, 4), incident("b", 7, 8)]
    check = check_scores(times, scores, incidents, 2 * HOUR)
    assert check == ChartCheck(0.0, {"a": (1, 1), "b": (0, 1)})


def test_training_check_reads_training_rows_only():
    times = [T0 + k * QUARTER for k in range(1200)]
    values = np.random.default_rng(0).normal(size=(1200, 2))
    bounds = (times[200], times[1000])
    incidents = [incident("a", 100, 102), incident("b", 150, 153)]
    poisoned = values.copy()
    poisoned[:200] = np.nan  # a detector refuses NaN, so reading one such row would raise
    poisoned[1000:] = np.nan
    for flatness in (False, True):
        args = (incidents, bounds, 2, QUARTER, flatness)
        clean = training_check(times, values, values, *args)
        assert training_check(times, poisoned, poisoned, *args) == clean
        with pytest.raises(ValueError):  # one poisoned row inside the bounds is noticed
            inside = values.copy()
            inside[999] = np.nan
            training_check(times, values, inside, *args)


def test_training_check_refuses_an_incident_outside_the_training_split():
    times = [T0 + k * QUARTER for k in range(400)]
    values = np.random.default_rng(0).normal(size=(400, 1))
    with pytest.raises(ValueError):
        training_check(
            times, values, values, [incident("a", 49, 51)], (T0, T0 + 50 * HOUR), 2, QUARTER, False
        )


WITHOUT = ChartCheck(2.0, {"h": (1, 5), "a": (5, 5), "b": (3, 5)})


@pytest.mark.parametrize(
    ("case", "p99", "above", "expected"),
    [
        ("all hold, at the limits", 2.2, (4, 4, 2), (True, True, True)),
        ("too few held incidents", 2.0, (3, 5, 3), (False, True, True)),
        ("p99 rises too much", 2.21, (5, 5, 3), (True, False, True)),
        ("another class loses two", 2.0, (5, 3, 3), (True, True, False)),
        ("losses of one in two classes", 2.0, (5, 4, 2), (True, True, True)),
    ],
)
def test_flatness_conditions(case, p99, above, expected):
    with_flatness = ChartCheck(p99, {c: (n, 5) for c, n in zip("hab", above)})
    assert flatness_conditions(WITHOUT, with_flatness, "h") == expected, case


def test_training_incidents_follow_the_schedule_rules_inside_the_training_split(profile):
    incidents = training_incidents(profile, 42)
    low, high = split_bounds(profile)["train"]
    assert sorted(i.class_id for i in incidents) == ["c1", "c1", "c2", "c2"]  # min_per_class 2
    assert all(low + 24 * HOUR <= i.start and i.end <= high - 24 * HOUR for i in incidents)
    assert all(b.start - a.end >= 12 * HOUR for a, b in zip(incidents, incidents[1:]))
    assert incidents == training_incidents(profile, 42)


def test_grid_points_on_hand_written_scores():
    # Hourly rows 0..24, row 0 undefined, then scores 1..24. Incidents a = row 5, b = rows 20-21.
    # A grid of 3 quantiles is 24, 12.5 and 1: no alert, rows 13-24 and rows 2-24.
    times = [T0 + k * HOUR for k in range(25)]
    scores = np.array([np.nan, *range(1, 25)])
    day = 24 * HOUR
    incidents = [incident("a", 5, 6), incident("b", 20, 22)]
    assert grid_points(times, scores, incidents, HOUR, day, size=3) == [
        (OperatingPoint(24.0, 0.0, 0.0, 0, 0), 0),
        (OperatingPoint(12.5, 0.5, 0.0, 1, 0), 0),
        (OperatingPoint(1.0, 1.0, 0.0, 2, 0), 1),
    ]
    assert grid_points(times, scores, [], HOUR, day, size=3) == [
        (OperatingPoint(24.0, 0.0, 0.0, 0, 0), 0),
        (OperatingPoint(12.5, 0.0, 1.0, 0, 1), 0),
        (OperatingPoint(1.0, 0.0, 1.0, 0, 1), 0),
    ]


def test_crossing_conditions():
    # threshold, recall, false alarms per day, detected, false alarms; then multi-match alarms.
    top = (OperatingPoint(5.0, 0.1, 0.5, 1, 1), 0)
    over = (OperatingPoint(4.0, 0.2, 3.0, 2, 6), 0)
    merged = (OperatingPoint(1.0, 1.0, 0.0, 10, 0), 1)

    def dip(detected):
        return (OperatingPoint(3.0, detected / 10, 0.9, detected, 2), 0)

    assert crossing_conditions([top, over, dip(2), merged], 1.0)[:2] == (True, True)
    assert crossing_conditions([top, over, dip(3), merged], 1.0)[:2] == (True, False)
    assert crossing_conditions([(top[0], 1), over, dip(2)], 1.0)[:2] == (False, True)
