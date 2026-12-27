"""L1, a small dense autoencoder over windows of all sensors (exact form: docs/adr/0008).

The input at t is the window of the W samples ending at t: per sensor the residual after the
training time-of-day profile, divided by its training standard deviation, flattened over time and
sensors. The last 28 days of the training rows are the stopping tail; the profile, the input
standard deviations and the network are fitted on the rows before it. The score is the largest,
over the sensors, of the window's mean squared reconstruction error, standardised with its mean and
standard deviation on the stopping tail. Choices left open by the ADR: docs/specs/m4.md.
"""

import hashlib
from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from fractions import Fraction

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from sklearn.neural_network import MLPRegressor
from threadpoolctl import threadpool_limits

from plantmon.detect.control_chart import complete_windows, time_slots, window_samples

STOPPING_TAIL = timedelta(days=28)
MAX_EPOCHS = 200
PATIENCE = 10  # epochs without a lower tail error before the fit stops
HIDDEN_UNITS = 64


@dataclass(frozen=True)
class L1Config:
    name: str
    hours: int  # window W
    ratio: Fraction  # bottleneck units / inputs


L1_GRID = (
    L1Config("L1-a", 2, Fraction(1, 8)),
    L1Config("L1-b", 2, Fraction(1, 2)),
    L1Config("L1-c", 8, Fraction(1, 8)),
    L1Config("L1-d", 8, Fraction(1, 2)),
)


@dataclass(frozen=True)
class Autoencoder:
    window: int  # samples, including the one at t
    interval: timedelta
    slot_means: np.ndarray  # (n_slots, n_sensors), fit rows only
    input_stds: np.ndarray  # (n_sensors,), fit rows only
    network: MLPRegressor  # weights of the best epoch
    error_means: np.ndarray  # (n_sensors,), stopping tail
    error_stds: np.ndarray
    tail_start: datetime
    epochs: int  # epochs run
    best_epoch: int


def bottleneck(n_inputs: int, ratio: Fraction) -> int:
    units = n_inputs * ratio
    if units.denominator != 1 or units < 1:
        raise ValueError(f"{ratio} of {n_inputs} inputs is not a whole number of units")
    return int(units)


def _blas_one_thread():
    return threadpool_limits(limits=1, user_api="blas")


def _inputs(z: np.ndarray, ends: np.ndarray, window: int) -> np.ndarray:
    """Flatten the windows ending at the given rows: (len(ends), window x n_sensors), time-major."""
    windows = sliding_window_view(z, window, axis=0)  # (n - window + 1, n_sensors, window)
    return windows[ends - (window - 1)].transpose(0, 2, 1).reshape(len(ends), -1)


def _sensor_errors(network: MLPRegressor, inputs: np.ndarray, window: int) -> np.ndarray:
    """Mean squared reconstruction error per window and sensor: (n_windows, n_sensors)."""
    squared = (network.predict(inputs) - inputs) ** 2
    return squared.reshape(len(inputs), window, -1).mean(axis=1)


def fit_autoencoder(
    times: Sequence[datetime],
    values: np.ndarray,
    config: L1Config,
    interval: timedelta,
    random_state: int = 0,
    max_epochs: int = MAX_EPOCHS,
    patience: int = PATIENCE,
    tail: timedelta = STOPPING_TAIL,
) -> Autoencoder:
    """Fit on the given rows, which must be training rows only; the last `tail` stops the fit."""
    _check(times, values)
    window = window_samples(config.hours, interval)
    tail_start = times[-1] + interval - tail
    n_fit = bisect_left(times, tail_start)
    if n_fit == 0 or n_fit == len(times):
        raise ValueError("the rows must hold both fit rows and a stopping tail")

    slots = time_slots(times, interval)
    counts = np.bincount(slots[:n_fit], minlength=timedelta(days=1) // interval)
    if (counts == 0).any():
        raise ValueError(f"no fit sample in time-of-day slots {np.flatnonzero(counts == 0)}")
    sums = [np.bincount(slots[:n_fit], weights=c, minlength=len(counts)) for c in values[:n_fit].T]
    slot_means = np.column_stack(sums) / counts[:, None]
    residuals = values - slot_means[slots]
    stds = residuals[:n_fit].std(axis=0, ddof=1)
    flat = stds <= 1e-9 * np.abs(values[:n_fit]).max(axis=0)
    if flat.any():
        raise ValueError(f"no fit variation in sensors {np.flatnonzero(flat).tolist()}")
    z = residuals / stds

    # A window never spans the fit rows and the tail, so the tail stays held out.
    complete = complete_windows(times, ["fit"] * n_fit + ["tail"] * (len(times) - n_fit),
                                window, interval)
    fit_ends = np.flatnonzero(complete[:n_fit])
    tail_ends = n_fit + np.flatnonzero(complete[n_fit:])
    if len(fit_ends) < 2 or len(tail_ends) < 2:
        raise ValueError("the fit rows or the tail hold fewer than two complete windows")
    fit_x, tail_x = _inputs(z, fit_ends, window), _inputs(z, tail_ends, window)

    network = MLPRegressor(
        hidden_layer_sizes=(HIDDEN_UNITS, bottleneck(fit_x.shape[1], config.ratio), HIDDEN_UNITS),
        activation="tanh",
        solver="adam",
        learning_rate_init=0.001,
        batch_size=256,
        alpha=0.0001,
        # An int would be turned into a fresh generator on every partial_fit call, so every
        # epoch would shuffle the rows in the same order. One generator keeps drawing instead.
        random_state=np.random.RandomState(random_state),
    )
    best_error, best_epoch, best_weights = np.inf, 0, None
    with _blas_one_thread():
        for epoch in range(1, max_epochs + 1):
            network.partial_fit(fit_x, fit_x)
            error = float(np.mean((network.predict(tail_x) - tail_x) ** 2))
            if error < best_error:
                best_error, best_epoch = error, epoch
                best_weights = ([w.copy() for w in network.coefs_],
                                [b.copy() for b in network.intercepts_])
            elif epoch - best_epoch >= patience:
                break
        network.coefs_, network.intercepts_ = best_weights
        errors = _sensor_errors(network, tail_x, window)
    error_stds = errors.std(axis=0, ddof=1)
    if (error_stds <= 0).any():
        raise ValueError("a sensor's tail error does not vary")
    return Autoencoder(
        window=window,
        interval=interval,
        slot_means=slot_means,
        input_stds=stds,
        network=network,
        error_means=errors.mean(axis=0),
        error_stds=error_stds,
        tail_start=tail_start,
        epochs=epoch,
        best_epoch=best_epoch,
    )


def score_autoencoder(
    model: Autoencoder,
    times: Sequence[datetime],
    values: np.ndarray,
    split_ids: Sequence[str],
    per_sensor: bool = False,
) -> np.ndarray:
    """Return one score per row; NaN until the window is full within the row's own split.

    per_sensor returns (n_times, n_sensors) instead: each sensor's standardised error.
    """
    _check(times, values)
    if values.shape[1] != model.slot_means.shape[1]:
        raise ValueError(f"fitted on {model.slot_means.shape[1]} sensors, got {values.shape[1]}")
    complete = complete_windows(times, split_ids, model.window, model.interval)
    z = (values - model.slot_means[time_slots(times, model.interval)]) / model.input_stds
    standardised = np.full(values.shape, np.nan)
    ends = np.flatnonzero(complete)
    if len(ends):
        with _blas_one_thread():
            errors = _sensor_errors(model.network, _inputs(z, ends, model.window), model.window)
        standardised[ends] = (errors - model.error_means) / model.error_stds
    if per_sensor:
        return standardised
    scores = np.full(len(times), np.nan)
    scores[ends] = standardised[ends].max(axis=1)
    return scores


def weights_sha256(model: Autoencoder) -> str:
    """SHA-256 of the fitted weights and constants, for the frozen config (ADR 0008)."""
    digest = hashlib.sha256()
    arrays = (
        *model.network.coefs_,
        *model.network.intercepts_,
        model.slot_means,
        model.input_stds,
        model.error_means,
        model.error_stds,
    )
    for array in arrays:
        data = np.ascontiguousarray(array, dtype="<f8")
        digest.update(repr(data.shape).encode())
        digest.update(data.tobytes())
    return digest.hexdigest()


def _check(times: Sequence[datetime], values: np.ndarray) -> None:
    if len(times) != len(values):
        raise ValueError(f"{len(times)} times but {len(values)} rows")
    if not np.isfinite(values).all():
        raise ValueError("values must be finite")
