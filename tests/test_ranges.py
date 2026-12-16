"""R0 on hand-written values. s1 is normal in [0, 10], s2 in [5, 6]."""

import numpy as np
import pytest

from plantmon.detect.ranges import range_alerts

RANGES = {None: np.array([[0.0, 10.0], [5.0, 6.0]])}


@pytest.mark.parametrize(
    ("case", "row", "expected"),
    [
        ("R1 inside", [5.0, 5.5], False),
        ("R2 at the bounds, low and high", [0.0, 6.0], False),
        ("R2 at the bounds, high and low", [10.0, 5.0], False),
        ("R3 above", [10.1, 5.5], True),
        ("R3 below", [-0.1, 5.5], True),
        ("R4 only the second sensor", [5.0, 6.1], True),
    ],
)
def test_one_sensor_outside_its_closed_range_is_enough(case, row, expected):
    assert range_alerts(np.array([row]), RANGES).tolist() == [expected], case


def test_r5_the_range_follows_the_state():
    ranges = {"alpha": np.array([[0.0, 10.0]]), "beta": np.array([[10.0, 20.0]])}
    values = np.array([[15.0], [15.0], [5.0], [5.0]])
    alerts = range_alerts(values, ranges, ["alpha", "beta", "alpha", "beta"])
    assert alerts.tolist() == [True, False, False, True]


@pytest.mark.parametrize(
    ("case", "values", "ranges", "states"),
    [
        ("R6 state without a range", [[5.0, 5.5]], RANGES, ["alpha"]),
        ("R6 states missing", [[5.0, 5.5]], {"alpha": RANGES[None]}, None),
        ("R6 sensor without a range", [[5.0, 5.5]], {None: [[0, 10], [np.nan, np.nan]]}, None),
        ("R6 range for too few sensors", [[5.0, 5.5]], {None: [[0, 10]]}, None),
        ("R6 undefined value", [[np.nan, 5.5]], RANGES, None),
        ("R6 one state for two rows", [[5.0, 5.5]] * 2, {"alpha": RANGES[None]}, ["alpha"]),
    ],
)
def test_r6_unusable_input_is_refused(case, values, ranges, states):
    with pytest.raises(ValueError):
        range_alerts(np.array(values), {k: np.array(v) for k, v in ranges.items()}, states)
