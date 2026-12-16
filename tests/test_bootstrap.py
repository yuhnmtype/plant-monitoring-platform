"""Bootstrap intervals and the "beats" rule (criteria section 7) on hand-written flags.

BS1-BS3 are the same for every resample. The bounds of BS4-BS6 were checked by exact enumeration
of all resamples, so they do not rest on one random stream. No literal random output is pinned.
"""

import numpy as np
import pytest

from plantmon.evaluation.bootstrap import (
    Interval,
    beats,
    paired_difference,
    recall_interval,
    resample_indices,
)

T, F = True, False


def assert_interval(interval, estimate, low, high):
    assert interval.estimate == pytest.approx(estimate)
    assert interval.low == pytest.approx(low)
    assert interval.high == pytest.approx(high)


@pytest.mark.parametrize(
    ("case", "detected", "expected"),
    [
        ("BS1 all detected", [T, T, T, T, T], (1.0, 1.0, 1.0)),
        ("BS4 one of two", [T, F], (0.5, 0.0, 1.0)),
        ("BS5 three of five", [T, T, T, F, F], (0.6, 0.2, 1.0)),
    ],
)
def test_recall_interval(case, detected, expected):
    assert_interval(recall_interval(detected, resample_indices(len(detected))), *expected)


@pytest.mark.parametrize(
    ("case", "x", "y", "expected"),
    [
        ("BS2 all against none", [T, T, T, T, T], [F, F, F, F, F], (1.0, 1.0, 1.0)),
        ("BS3 identical flags", [T, F, T, F, T], [T, F, T, F, T], (0.0, 0.0, 0.0)),
        ("BS6 three against one", [T, T, T, F, F], [T, F, F, F, F], (0.4, 0.0, 0.8)),
    ],
)
def test_paired_difference(case, x, y, expected):
    assert_interval(paired_difference(x, y, resample_indices(5)), *expected)


def test_bs6_a_lower_bound_of_exactly_zero_is_no_evidence():
    difference = paired_difference([T, T, T, F, F], [T, F, F, F, F], resample_indices(5))
    assert difference.low == 0.0  # exact: the strict rule depends on it
    assert beats(difference, 0.9, 0.5, 1.0) == "no evidence of a difference"


def test_bs7_indices_are_deterministic_with_the_documented_defaults():
    indices = resample_indices(5)
    assert indices.shape == (10_000, 5)
    assert indices.min() >= 0 and indices.max() <= 4
    assert np.array_equal(indices, resample_indices(5))
    assert np.array_equal(indices, resample_indices(5, 10_000, 20261214))
    assert not np.array_equal(indices, resample_indices(5, seed=1))


def test_indices_come_from_the_documented_generator_call():
    expected = np.random.default_rng(7).integers(0, 4, size=(50, 4))
    assert np.array_equal(resample_indices(4, 50, 7), expected)


def test_bs8_no_incidents_or_unequal_lengths_are_refused():
    with pytest.raises(ValueError):
        resample_indices(0)
    with pytest.raises(ValueError):
        recall_interval([], np.zeros((10, 0), dtype=int))
    with pytest.raises(ValueError):
        paired_difference([T, F], [T], np.zeros((10, 2), dtype=int))
    with pytest.raises(ValueError):  # indices drawn for another number of incidents
        recall_interval([T, F, T], np.zeros((10, 2), dtype=int))


@pytest.mark.parametrize(
    ("case", "difference", "false_alarms_x", "false_alarms_y", "expected"),
    [
        ("K1", (0.2, 0.03, 0.37), 0.9, 0.5, "beats"),
        ("K2 exactly at the limit", (0.2, 0.03, 0.37), 1.0, 0.5, "beats"),
        ("K3 above the limit", (0.2, 0.03, 0.37), 1.4, 0.5, "trade-off"),
        ("K4 limit set by Y", (0.2, 0.03, 0.37), 1.4, 1.6, "beats"),
        ("K5 interval holds 0", (0.2, -0.05, 0.40), 0.9, 0.5, "no evidence of a difference"),
        ("K6 bound exactly 0", (0.2, 0.0, 0.30), 0.9, 0.5, "no evidence of a difference"),
        ("K7 Y is better", (-0.2, -0.37, -0.03), 0.9, 0.5, "no evidence of a difference"),
        ("K5 above the limit", (0.2, -0.05, 0.40), 1.4, 0.5, "no evidence of a difference"),
    ],
)
def test_beats(case, difference, false_alarms_x, false_alarms_y, expected):
    assert beats(Interval(*difference), false_alarms_x, false_alarms_y, 1.0) == expected, case
