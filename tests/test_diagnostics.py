"""Pre-validation diagnostics on hand-written schedules and scores."""

from datetime import datetime, timedelta, timezone
from fractions import Fraction

import numpy as np
import pytest

from plantmon.detect.autoencoder import L1Config
from plantmon.evaluation.diagnostics import (
    ChartCheck,
    GateOutcome,
    best_b1,
    check_scores,
    clean_threshold,
    count_alarms,
    crossing_conditions,
    d4_incidents,
    d4_rules,
    d4_seed,
    flatness_conditions,
    gate_outcome,
    grid_points,
    risky_pairs,
    training_check,
    training_incidents,
)
from plantmon.evaluation.events import merge_alerts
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


# --- D-4 (docs/specs/m4.md) -----------------------------------------------------------------


def test_count_alarms_equals_merge_alerts_on_a_regular_grid():
    times = [T0 + k * QUARTER for k in range(500)]
    rng = np.random.default_rng(3)
    for share in (0.0, 0.02, 0.2, 0.6, 1.0):
        alerts = rng.random(500) < share
        assert count_alarms(alerts) == len(merge_alerts(times, alerts, QUARTER))


def test_clean_threshold_stops_before_the_first_crossing():
    # Hourly rows over one day, row 0 undefined. Single alerts at rows 2, 10 and 20.
    scores = np.zeros(24)
    scores[0] = np.nan
    scores[[2, 10, 20]] = [9.0, 8.0, 7.0]
    day = 24 * HOUR
    assert clean_threshold(scores, day, 1.0) == 8.0  # k = 7 gives 2 alarms
    assert clean_threshold(scores, day, 2.0) == 7.0  # k = 0 gives 3 alarms
    assert clean_threshold(scores, day, 0.5) == 9.0  # the largest score raises no alert
    # Rows 2 and 4 merge (gap of 2 intervals), so k = 0 gives one alarm and is allowed.
    merged = np.array([np.nan, 0, 3.0, 0, 2.0, 0])
    assert clean_threshold(merged, day, 1.0) == 0.0


def test_gate_outcome_on_hand_written_scores():
    # Hourly rows 0..47, incident a = rows 10-11, b = rows 30-31; W = 2 h.
    times = [T0 + k * HOUR for k in range(48)]
    incidents = [incident("a", 10, 12), incident("b", 30, 32)]
    clean = np.zeros(48)
    clean[40] = 5.0  # one clean alarm at k < 5: 0.5 per day over 2 days
    injected = clean.copy()
    injected[11], injected[25] = 6.0, 6.0  # a found; row 25 is quiet
    o = gate_outcome(times, clean, injected, incidents, ["a", "b"], HOUR, 2 * HOUR, 0.5)
    assert o.threshold == 0.0
    assert o.detected == (True, False) and o.control == (False, False)
    assert o.quiet_share == pytest.approx(2 / 44)  # rows 25 and 40 of 44 quiet rows
    assert o.cap == pytest.approx(0.05 + 2 * 2 / 44)
    with pytest.raises(ValueError):  # a missing row
        gate_outcome(times[:20] + times[21:], clean[1:], injected[1:], incidents, ["a", "b"],
                     HOUR, 2 * HOUR, 0.5)


def test_best_b1_prefers_detections_then_larger_k_then_shorter_window():
    def outcome(k, hits):
        return GateOutcome(k, tuple([True] * hits + [False]), (), 0.0, 0.1)

    assert best_b1({2: outcome(4.0, 3), 8: outcome(3.0, 4)})[0] == 8
    assert best_b1({2: outcome(3.0, 3), 8: outcome(4.0, 3)})[0] == 8
    assert best_b1({8: outcome(4.0, 3), 2: outcome(4.0, 3)})[0] == 2


def flags(n_true, n):
    return [True] * n_true + [False] * (n - n_true)


@pytest.mark.parametrize(
    ("case", "b1_gain", "gain", "expected_a"),
    [
        ("8 misses: not measurable", flags(22, 30), flags(30, 30), "not measurable"),
        ("9 misses, 3 found: one third", flags(21, 30), flags(24, 30), "pass"),
        ("9 misses, 2 found", flags(21, 30), flags(23, 30), "FAIL"),
    ],
)
def test_d4_rule_a(case, b1_gain, gain, expected_a):
    classes = ["c1"] * 30
    harm = flags(30, 30)
    result = d4_rules(classes, b1_gain, harm, gain, harm, flags(0, 30), True)
    assert result == (expected_a, True, True), case


@pytest.mark.parametrize(
    ("case", "harm", "shares_ok", "expected_b"),
    [
        ("9 fewer in all, 5 fewer in c1", flags(10, 15) + flags(11, 15), True, True),
        ("10 fewer in all, 5 in each class", flags(10, 15) + flags(10, 15), True, False),
        ("6 fewer in c1 only", flags(9, 15) + flags(15, 15), True, False),
        ("a share over q", flags(15, 15) + flags(15, 15), False, False),
    ],
)
def test_d4_rule_b(case, harm, shares_ok, expected_b):
    # B1 detects everything; c1 = the first 15 incidents, c2 = the last 15.
    classes = ["c1"] * 15 + ["c2"] * 15
    every = flags(30, 30)
    result = d4_rules(classes, every, every, every, harm, flags(0, 30), shares_ok)
    assert result == ("not measurable", expected_b, True), case


def test_d4_rule_c():
    classes = ["c1"] * 30
    every = flags(30, 30)
    assert d4_rules(classes, every, every, every, every, flags(20, 30), True)[2] is True
    assert d4_rules(classes, every, every, every, every, flags(21, 30), True)[2] is False


def test_d4_incidents_lie_in_the_gate_block_by_the_schedule_rules(profile):
    gate = timedelta(days=20)
    incidents = d4_incidents(profile, 42, gate)
    high = split_bounds(profile)["train"][1]
    assert sorted(i.class_id for i in incidents) == ["c1", "c1", "c2", "c2"]
    assert all(high - gate + 24 * HOUR <= i.start and i.end <= high - 24 * HOUR for i in incidents)
    assert incidents == d4_incidents(profile, 42, gate)
    assert incidents != training_incidents(profile, 42)


def test_d4_seed_reads_training_rows_only():
    # 15-minute rows over 16 days; training = days 2-12, gate block = its last 3 days.
    times = [T0 + k * QUARTER for k in range(16 * 96)]
    rng = np.random.default_rng(0)
    hours = np.arange(len(times)) / 4
    first = 10 + np.sin(2 * np.pi * hours / 24) + rng.normal(0, 0.3, len(times))
    clean = np.column_stack([first, 2 + first + rng.normal(0, 0.1, len(times))])
    bounds = (times[2 * 96], times[12 * 96])
    incidents = [incident("a", 9 * 24 + 6, 9 * 24 + 9), incident("b", 10 * 24 + 6, 10 * 24 + 8)]
    injected = clean.copy()
    for i in incidents:
        rows = [k for k, t in enumerate(times) if i.start <= t < i.end]
        injected[rows, 0] += 5.0
    args = (["a", "b"], bounds, QUARTER, [L1Config("t", 2, Fraction(1, 2))], (0,),
            timedelta(days=3), timedelta(days=2), 2)

    def run(c, v):
        outcomes, fits = d4_seed(times, c, v, incidents, *args)
        return outcomes, {s: (f.epochs, f.best_epoch, f.sha256) for s, f in fits.items()}

    reference = run(clean, injected)
    assert set(reference[0]) == {"B1 2 h", "B1 8 h", "t rs 0"}
    poisoned_clean, poisoned = clean.copy(), injected.copy()
    for array in (poisoned_clean, poisoned):
        array[: 2 * 96] = np.nan  # a detector refuses NaN, so reading one such row would raise
        array[12 * 96 :] = np.nan
    assert run(poisoned_clean, poisoned) == reference
    for row in (2 * 96, 12 * 96 - 1):  # the first and the last training row are read
        inside = clean.copy()
        inside[row] = np.nan
        with pytest.raises(ValueError):
            run(inside, injected)
    with pytest.raises(ValueError):  # an incident before the gate block
        d4_seed(times, clean, injected, [incident("a", 5 * 24, 5 * 24 + 2)], *args)
