"""R0, the fixed reference rule: a value outside its nominal range raises an alert."""

from collections.abc import Mapping, Sequence

import numpy as np


def range_alerts(
    values: np.ndarray,
    ranges: Mapping[str | None, np.ndarray],
    states: Sequence[str] | None = None,
) -> np.ndarray:
    """Return one flag per row of values (n_times, n_sensors): any sensor outside its range.

    ranges maps a state to an array (n_sensors, 2) of low and high. Both bounds are still normal.
    Without states the only key is None.
    """
    if not np.isfinite(values).all():
        raise ValueError("values must be finite")
    row_states = np.array([None] * len(values) if states is None else states, dtype=object)
    if len(row_states) != len(values):
        raise ValueError(f"{len(values)} rows but {len(row_states)} states")
    alerts = np.zeros(len(values), dtype=bool)
    for state in set(row_states):
        bounds = ranges.get(state)
        if bounds is None or bounds.shape != (values.shape[1], 2) or not np.isfinite(bounds).all():
            raise ValueError(f"state {state}: every sensor needs a low and a high bound")
        rows = row_states == state
        outside = (values[rows] < bounds[:, 0]) | (values[rows] > bounds[:, 1])
        alerts[rows] = outside.any(axis=1)
    return alerts


def range_excess(values: np.ndarray, bounds: np.ndarray) -> np.ndarray:
    """How far each value lies outside its range, in range widths: (n_times, n_sensors).

    bounds is (n_sensors, 2) of low and high. 0 inside; inf outside a range of zero width.
    """
    if not np.isfinite(values).all() or not np.isfinite(bounds).all():
        raise ValueError("values and bounds must be finite")
    if bounds.shape != (values.shape[1], 2) or (bounds[:, 1] < bounds[:, 0]).any():
        raise ValueError("every sensor needs a low bound no higher than its high bound")
    excess = np.maximum(np.maximum(bounds[:, 0] - values, values - bounds[:, 1]), 0.0)
    width = bounds[:, 1] - bounds[:, 0]
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(excess > 0, excess / width, 0.0)
