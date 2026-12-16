"""B1 on hand-computed examples, then leakage and look-back tests.

Hand examples: interval 6 hours (4 slots per day), window 4 samples, every std with ddof 1.

Training values 9 21 32 22 | 11 19 28 18 (two days) have the slot means 10 20 30 20, so the
residuals are -1 1 2 2 | 1 -1 -2 -2. The five training windows:
    residuals        level   sum of squares   dispersion
    -1  1  2  2      1       6                sqrt(6/3)  = sqrt(2)
     1  2  2  1      1.5     1                sqrt(1/3)
     2  2  1 -1      1       6                sqrt(2)
     2  1 -1 -2      0       10               sqrt(10/3)
     1 -1 -2 -2     -1       6                sqrt(2)
    level: mean 2.5/5 = 0.5, std sqrt((0.25 + 1 + 0.25 + 0.25 + 2.25) / 4) = 1
    dispersion: mean (3 sqrt(2) + sqrt(1/3) + sqrt(10/3)) / 5 = 1.329147, std 0.456485
"""

from datetime import datetime, timedelta, timezone
from math import sqrt
from pathlib import Path

import numpy as np
import pytest

from plantmon.core.profile import load_profile
from plantmon.detect.control_chart import (
    B1_WINDOW_HOURS,
    complete_windows,
    fit_control_chart,
    score_control_chart,
    time_slots,
    window_samples,
)

STEP = timedelta(hours=6)
QUARTER = timedelta(minutes=15)
T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
NAN = float("nan")
TRAIN = [9, 21, 32, 22, 11, 19, 28, 18]


def grid(n, start=T0, step=STEP):
    return [start + k * step for k in range(n)]


def column(values):
    return np.array(values, dtype=float).reshape(-1, 1)


def fit(values, flatness=False):
    return fit_control_chart(grid(len(values)), column(values), 4, STEP, flatness)


def score(chart, values):
    """Score values as a later split, from midnight one day after the training days."""
    times = grid(len(values), T0 + timedelta(days=3))
    return score_control_chart(chart, times, column(values), ["test"] * len(values))


# --- hand-computed values ---------------------------------------------------------------------


def test_fit_learns_the_hand_computed_constants():
    chart = fit(TRAIN)
    assert chart.slot_means.ravel().tolist() == [10, 20, 30, 20]
    assert chart.chart_means.ravel() == pytest.approx(
        [0.5, (3 * sqrt(2) + sqrt(1 / 3) + sqrt(10 / 3)) / 5]
    )
    assert chart.chart_stds.ravel() == pytest.approx([1.0, 0.456485], abs=1e-6)


def test_b1_level_then_b2_dispersion_set_the_score():
    # Residuals 3 1 3 1 | 7. First window 3 1 3 1: level 2, z = (2 - 0.5) / 1 = 1.5;
    # dispersion sqrt(4/3), z = -0.382. Second window 1 3 1 7: level 3, z = 2.5;
    # dispersion sqrt(24/3) = sqrt(8), z = (2.828427 - 1.329147) / 0.456485 = 3.284404.
    scores = score(fit(TRAIN), [13, 21, 33, 21, 17])
    assert scores == pytest.approx([NAN, NAN, NAN, 1.5, 3.284404], abs=1e-6, nan_ok=True)


def test_b4_a_held_value_under_a_daily_profile_raises_the_dispersion():
    # Held at 20: residuals 10 0 -10 0, dispersion sqrt(200/3) = 8.164966, z = 14.974909.
    assert score(fit(TRAIN), [20] * 4)[-1] == pytest.approx(14.974909, abs=1e-6)


def test_b3_a_held_value_under_a_flat_profile_lowers_the_dispersion_to_zero():
    # Slot means 20 20 20 20, so a value held at 20.5 has the residuals 0.5 0.5 0.5 0.5:
    # level z = 0, dispersion 0, z = -1.329147 / 0.456485 = -2.911699.
    scores = score(fit([19, 21, 22, 22, 21, 19, 18, 18]), [20.5] * 4)
    assert scores[-1] == pytest.approx(2.911699, abs=1e-6)


def test_flatness_chart_catches_a_held_value_the_other_charts_miss():
    # Raw training values 10 8 8 10 | 11 11 10 11, first differences -2 0 2 1 0 -1 1.
    # Each window of 4 samples has 3 differences; F = std with ddof 1:
    #     -2 0 2   mean 0, sum of squares 8, F = sqrt(8/2) = 2
    #      0 2 1   mean 1, sum of squares 2, F = 1
    #      2 1 0   F = 1
    #      1 0 -1  F = 1
    #      0 -1 1  F = 1
    # F: mean 6/5 = 1.2, std sqrt((0.64 + 4 x 0.04) / 4) = sqrt(0.2).
    # Held at 10: differences 0 0 0, F = 0, z = -1.2 / sqrt(0.2) = -2.683282.
    # Slot means 10.5 9.5 9 10.5, residuals -0.5 0.5 1 -0.5: level z 0.131, dispersion z 0.018.
    values = [10, 8, 8, 10, 11, 11, 10, 11]
    chart = fit(values, flatness=True)
    assert chart.chart_means[2].tolist() == pytest.approx([1.2])
    assert chart.chart_stds[2].tolist() == pytest.approx([sqrt(0.2)])
    assert score(chart, [10] * 4)[-1] == pytest.approx(2.683282, abs=1e-6)
    assert score(fit(values), [10] * 4)[-1] == pytest.approx(0.131, abs=1e-3)


def test_b8_the_score_is_the_largest_over_the_sensors():
    values = np.column_stack([TRAIN, TRAIN]).astype(float)
    chart = fit_control_chart(grid(8), values, 4, STEP)
    later = np.column_stack([[13, 21, 33, 21], [20, 20, 20, 20]]).astype(float)
    scores = score_control_chart(chart, grid(4, T0 + timedelta(days=3)), later, ["test"] * 4)
    assert scores[-1] == pytest.approx(14.974909, abs=1e-6)


# --- windows, slots and refused input -----------------------------------------------------------


def test_b5_b6_windows_restart_at_a_split_with_and_without_a_gap():
    split_ids = ["train"] * 5 + ["test"] * 5
    expected = [False] * 3 + [True] * 2 + [False] * 3 + [True] * 2
    with_gap = grid(5) + grid(5, T0 + timedelta(days=9))
    assert complete_windows(with_gap, split_ids, 4, STEP).tolist() == expected
    assert complete_windows(grid(10), split_ids, 4, STEP).tolist() == expected


def test_b7_a_missing_row_leaves_the_next_windows_incomplete():
    times = grid(10)
    del times[4]
    expected = [False] * 3 + [True] + [False] * 3 + [True] * 2
    assert complete_windows(times, ["test"] * 9, 4, STEP).tolist() == expected


def test_slots_are_counted_in_utc():
    plus7 = timezone(timedelta(hours=7))
    times = [datetime(2026, 1, 1, 7, 15, tzinfo=tz) for tz in (plus7, timezone.utc)]
    assert time_slots(times, QUARTER).tolist() == [1, 29]


def test_b10_window_hours_to_samples():
    assert [window_samples(h, QUARTER) for h in B1_WINDOW_HOURS] == [8, 32, 96, 192]


def test_b9_unusable_input_is_refused():
    with pytest.raises(ValueError):  # not a whole number of intervals
        window_samples(2, timedelta(minutes=90))
    with pytest.raises(ValueError):  # one sample has no dispersion
        window_samples(2, timedelta(hours=2))
    with pytest.raises(ValueError):
        time_slots([datetime(2026, 1, 1)], STEP)
    with pytest.raises(ValueError):  # constant sensor; 173.3 does not average exactly
        fit([173.3] * 8)
    with pytest.raises(ValueError):  # a repeated daily profile without noise
        fit([0.1, 0.2, 0.7, 0.3] * 3)
    with pytest.raises(ValueError):
        fit([9, 21, NAN, 22, 11, 19, 28, 18])
    with pytest.raises(ValueError):  # slot 3 has no training sample
        fit_control_chart(grid(3) + grid(3, T0 + timedelta(days=1)), column(TRAIN[:6]), 2, STEP)
    with pytest.raises(ValueError):  # two differences are needed for their std
        fit_control_chart(grid(8), column(TRAIN), 2, STEP, flatness=True)
    with pytest.raises(ValueError):
        score(fit(TRAIN), [13, NAN, 33, 21])
    with pytest.raises(ValueError):
        score_control_chart(fit(TRAIN), grid(4), np.ones((4, 2)), ["test"] * 4)
    with pytest.raises(ValueError):
        score_control_chart(fit(TRAIN), grid(4)[::-1], column([1, 2, 3, 4]), ["test"] * 4)


# --- leakage ------------------------------------------------------------------------------------

WINDOW = 8
N_TRAIN, N_TEST = 400, 200


def run(gap_days=7):
    """Two noisy sensors over a training and a test split, 15-minute samples."""
    first = grid(N_TRAIN, T0, QUARTER)
    second = grid(N_TEST, first[-1] + QUARTER + timedelta(days=gap_days), QUARTER)
    values = np.random.default_rng(0).normal(size=(N_TRAIN + N_TEST, 2)) + [5.0, 50.0]
    return first + second, values, ["train"] * N_TRAIN + ["test"] * N_TEST


def fit_run(times, values, flatness):
    return fit_control_chart(times[:N_TRAIN], values[:N_TRAIN], WINDOW, QUARTER, flatness)


@pytest.mark.parametrize("flatness", [False, True])
def test_no_look_ahead(flatness):
    times, values, split_ids = run()
    chart = fit_run(times, values, flatness)
    before = score_control_chart(chart, times, values, split_ids)
    for t in (N_TRAIN + 20, N_TRAIN + 100):
        changed = values.copy()
        changed[t + 1 :] += 1000 * np.arange(1, len(values) - t)[:, None]
        after = score_control_chart(chart, times, changed, split_ids)
        assert np.array_equal(before[: t + 1], after[: t + 1], equal_nan=True)
        assert (before[t + 1 :] != after[t + 1 :]).all()  # so the test is not empty


@pytest.mark.parametrize("flatness", [False, True])
def test_a_score_looks_back_exactly_one_window(flatness):
    times, values, split_ids = run()
    chart = fit_run(times, values, flatness)
    before = score_control_chart(chart, times, values, split_ids)
    changed = values.copy()
    t = N_TRAIN + 50
    changed[t] += 1000
    after = score_control_chart(chart, times, changed, split_ids)
    differs = np.flatnonzero(~((before == after) | (np.isnan(before) & np.isnan(after))))
    assert differs.tolist() == list(range(t, t + WINDOW))


@pytest.mark.parametrize("flatness", [False, True])
@pytest.mark.parametrize("gap_days", [0, 7])
def test_no_window_crosses_a_split_boundary(gap_days, flatness):
    times, values, split_ids = run(gap_days)
    chart = fit_run(times, values, flatness)
    before = score_control_chart(chart, times, values, split_ids)
    assert np.isnan(before[N_TRAIN : N_TRAIN + WINDOW - 1]).all()
    assert not np.isnan(before[N_TRAIN + WINDOW - 1 :]).any()
    changed = values.copy()
    changed[:N_TRAIN] += 1000 * np.arange(N_TRAIN)[:, None]
    after = score_control_chart(chart, times, changed, split_ids)
    assert np.array_equal(before[N_TRAIN:], after[N_TRAIN:], equal_nan=True)


@pytest.mark.parametrize("flatness", [False, True])
def test_fit_and_score_are_deterministic_and_leave_the_input_alone(flatness):
    times, values, split_ids = run()
    original = values.copy()
    charts = [fit_run(times, values, flatness) for _ in range(2)]
    scores = [score_control_chart(c, times, values, split_ids) for c in charts]
    assert np.array_equal(scores[0], scores[1], equal_nan=True)
    assert np.array_equal(values, original)


def test_the_largest_look_back_fits_the_boundary_margin_of_every_profile():
    paths = sorted(Path("profiles").glob("*/profile.yaml"))
    assert paths, "no profile found: the look-back test would check nothing"
    for path in paths:
        profile = load_profile(path)
        assert max(B1_WINDOW_HOURS) <= profile["incident_schedule"]["boundary_margin_hours"], path
        interval = timedelta(minutes=profile["sampling"]["interval_minutes"])
        for hours in B1_WINDOW_HOURS:
            assert window_samples(hours, interval) >= 3, path  # the flatness chart needs 3
