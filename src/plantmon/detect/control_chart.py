"""B1, control charts per sensor over a rolling window (exact form: docs/specs/m3.md).

Level and dispersion are the mean and the standard deviation of the residual after the training
time-of-day profile. The optional flatness chart is the standard deviation of the first
differences of the raw value. Every chart is standardised with its own training mean and standard
deviation, and the score is the largest |z| over all sensors and charts.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

B1_WINDOW_HOURS = (2, 8, 24, 48)


@dataclass(frozen=True)
class ControlChart:
    window: int  # samples, including the one at t
    interval: timedelta
    flatness: bool
    slot_means: np.ndarray  # (n_slots, n_sensors)
    chart_means: np.ndarray  # (n_charts, n_sensors): level, dispersion, then flatness if active
    chart_stds: np.ndarray


def window_samples(hours: int, interval: timedelta) -> int:
    samples, rest = divmod(timedelta(hours=hours), interval)
    if rest or samples < 2:
        raise ValueError(f"{hours} h is not a window of at least 2 whole intervals of {interval}")
    return samples


def time_slots(times: Sequence[datetime], interval: timedelta) -> np.ndarray:
    """Return the time-of-day slot of each timestamp, counted from midnight UTC."""
    if any(t.tzinfo is None for t in times):
        raise ValueError("times must carry a time zone")
    utc = [t.astimezone(UTC) for t in times]
    return np.array([timedelta(hours=t.hour, minutes=t.minute) // interval for t in utc])


def complete_windows(
    times: Sequence[datetime], split_ids: Sequence[str], window: int, interval: timedelta
) -> np.ndarray:
    """Flag each end time whose window holds consecutive samples of one split only."""
    if len(times) != len(split_ids):
        raise ValueError(f"{len(times)} times but {len(split_ids)} split ids")
    steps = [b - a for a, b in zip(times, times[1:])]
    if any(step <= timedelta(0) for step in steps):
        raise ValueError("times must be strictly increasing")
    breaks = [s != interval or a != b for s, a, b in zip(steps, split_ids, split_ids[1:])]
    block = np.cumsum([False, *breaks])
    complete = np.zeros(len(times), dtype=bool)
    complete[window - 1 :] = block[window - 1 :] == block[: len(block) - window + 1]
    return complete


def rolling(values: np.ndarray, window: int, statistic) -> np.ndarray:
    """Apply statistic to the window ending at each row, per column; NaN until it is full."""
    result = np.full(values.shape, np.nan)
    if len(values) >= window:
        for j in range(values.shape[1]):  # one sensor at a time keeps the memory use low
            result[window - 1 :, j] = statistic(sliding_window_view(values[:, j], window))
    return result


def _mean(windows: np.ndarray) -> np.ndarray:
    return windows.mean(axis=-1)


def _std(windows: np.ndarray) -> np.ndarray:
    return windows.std(axis=-1, ddof=1)


def _statistics(
    values: np.ndarray, residuals: np.ndarray, window: int, flatness: bool
) -> np.ndarray:
    """Return the charts' statistics, (n_charts, n_times, n_sensors)."""
    charts = [rolling(residuals, window, _mean), rolling(residuals, window, _std)]
    if flatness:
        # A window of n samples holds n - 1 differences; the one ending at t is stored at t.
        flat = np.full(values.shape, np.nan)
        flat[1:] = rolling(np.diff(values, axis=0), window - 1, _std)
        charts.append(flat)
    return np.stack(charts)


def fit_control_chart(
    times: Sequence[datetime],
    values: np.ndarray,
    window: int,
    interval: timedelta,
    flatness: bool = False,
) -> ControlChart:
    """Learn the profile and the standardisation constants. Pass rows of the training split only."""
    _check(times, values)
    if window < (3 if flatness else 2):
        raise ValueError(f"window of {window} samples is too short for a standard deviation")
    slots = time_slots(times, interval)
    counts = np.bincount(slots, minlength=timedelta(days=1) // interval)
    if (counts == 0).any():
        raise ValueError(f"no training sample in time-of-day slots {np.flatnonzero(counts == 0)}")
    sums = [np.bincount(slots, weights=column, minlength=len(counts)) for column in values.T]
    slot_means = np.column_stack(sums) / counts[:, None]

    complete = complete_windows(times, ["training"] * len(times), window, interval)
    if complete.sum() < 2:
        raise ValueError("the training rows hold fewer than two complete windows")
    statistics = _statistics(values, values - slot_means[slots], window, flatness)[:, complete]
    stds = statistics.std(axis=1, ddof=1)
    # Rounding leaves a constant sensor with a tiny nonzero std, so compare with its own scale.
    flat = stds <= 1e-9 * np.abs(values).max(axis=0)
    if flat.any():
        raise ValueError(f"no training variation in (chart, sensor) {np.argwhere(flat).tolist()}")
    return ControlChart(window, interval, flatness, slot_means, statistics.mean(axis=1), stds)


def score_control_chart(
    chart: ControlChart,
    times: Sequence[datetime],
    values: np.ndarray,
    split_ids: Sequence[str],
    per_sensor: bool = False,
) -> np.ndarray:
    """Return one score per row; NaN until the window is full within the row's own split.

    per_sensor returns (n_times, n_sensors) instead: each sensor's largest |z| over the charts.
    """
    _check(times, values)
    if values.shape[1] != chart.slot_means.shape[1]:
        raise ValueError(f"fitted on {chart.slot_means.shape[1]} sensors, got {values.shape[1]}")
    complete = complete_windows(times, split_ids, chart.window, chart.interval)
    residuals = values - chart.slot_means[time_slots(times, chart.interval)]
    statistics = _statistics(values, residuals, chart.window, chart.flatness)
    z = (statistics - chart.chart_means[:, None]) / chart.chart_stds[:, None]
    if per_sensor:
        return np.where(complete[:, None], np.abs(z).max(axis=0), np.nan)
    return np.where(complete, np.abs(z).max(axis=(0, 2)), np.nan)


def _check(times: Sequence[datetime], values: np.ndarray) -> None:
    if len(times) != len(values):
        raise ValueError(f"{len(times)} times but {len(values)} rows")
    if not np.isfinite(values).all():
        raise ValueError("values must be finite")
