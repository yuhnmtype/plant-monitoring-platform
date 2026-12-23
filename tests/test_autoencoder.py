"""L1 autoencoder (docs/adr/0008) on small synthetic data. Fits use a few epochs only."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from fractions import Fraction

import numpy as np
import pytest
import threadpoolctl
from sklearn.neural_network import MLPRegressor

from plantmon.detect.autoencoder import (
    L1_GRID,
    L1Config,
    bottleneck,
    fit_autoencoder,
    score_autoencoder,
    weights_sha256,
)
from plantmon.detect.control_chart import (
    complete_windows,
    fit_control_chart,
    score_control_chart,
    window_samples,
)

STEP = timedelta(minutes=15)
T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
N = 12 * 96  # 12 days
TIMES = [T0 + k * STEP for k in range(N)]
TAIL = timedelta(days=4)
CONFIG = L1Config("test", 2, Fraction(1, 2))  # 8 samples x 2 sensors = 16 inputs, 8 units


def values(seed: int = 0, n: int = N) -> np.ndarray:
    """Two related sensors with a daily cycle and noise."""
    rng = np.random.default_rng(seed)
    hours = np.arange(n) / 4
    first = 10 + 2 * np.sin(2 * np.pi * hours / 24) + rng.normal(0, 0.5, n)
    return np.column_stack([first, 3 + 0.5 * first + rng.normal(0, 0.2, n)])


def fit(data, **kwargs):
    options = {"max_epochs": 3, "tail": TAIL} | kwargs
    return fit_autoencoder(TIMES[: len(data)], data, CONFIG, STEP, **options)


def test_the_grid_is_the_one_of_the_adr():
    six_sensors = [bottleneck(window_samples(c.hours, STEP) * 6, c.ratio) for c in L1_GRID]
    assert [(c.name, c.hours) for c in L1_GRID] == [
        ("L1-a", 2), ("L1-b", 2), ("L1-c", 8), ("L1-d", 8)
    ]
    assert six_sensors == [6, 24, 24, 96]
    with pytest.raises(ValueError):
        bottleneck(10, Fraction(1, 8))


def test_same_random_state_same_weights_and_another_one_differs():
    data = values()
    first, again, other = fit(data), fit(data), fit(data, random_state=1)
    assert weights_sha256(first) == weights_sha256(again)
    assert weights_sha256(first) != weights_sha256(other)
    assert first.network.hidden_layer_sizes == (64, 8, 64)


def test_the_stopping_tail_is_the_last_part_by_time_and_does_not_train_the_network():
    data = values()
    model = fit(data, max_epochs=1)
    assert model.tail_start == TIMES[-1] + STEP - TAIL == TIMES[8 * 96]
    changed_tail = data.copy()
    changed_tail[8 * 96 :] += np.random.default_rng(5).normal(0, 1, changed_tail[8 * 96 :].shape)
    other = fit(changed_tail, max_epochs=1)
    # One epoch: the weights come from the fit rows alone; the tail only sets the error constants.
    for a, b in zip(model.network.coefs_, other.network.coefs_):
        np.testing.assert_array_equal(a, b)
    np.testing.assert_array_equal(model.slot_means, other.slot_means)
    np.testing.assert_array_equal(model.input_stds, other.input_stds)
    assert not np.array_equal(model.error_means, other.error_means)
    changed_fit = data.copy()
    changed_fit[0, 0] += 1.0
    assert not np.array_equal(fit(changed_fit, max_epochs=1).slot_means, model.slot_means)


def test_the_fit_stops_after_patience_epochs_without_a_better_tail_error():
    model = fit(values(), max_epochs=60, patience=2)
    assert 1 <= model.best_epoch <= model.epochs <= 60
    assert model.epochs == 60 or model.epochs - model.best_epoch == 2


def test_scores_are_nan_exactly_where_b1_is_and_never_look_ahead():
    data = values()
    model = fit(data)
    later = values(seed=1, n=3 * 96)
    times = [TIMES[-1] + STEP + k * STEP for k in range(3 * 96)]
    del times[100], times[150]  # two missing rows
    later = np.delete(later, [100, 151], axis=0)
    ids = ["a"] * 200 + ["b"] * (len(times) - 200)  # a split change
    scores = score_autoencoder(model, times, later, ids)
    window = window_samples(CONFIG.hours, STEP)
    chart = fit_control_chart(TIMES, data, window, STEP)
    b1 = score_control_chart(chart, times, later, ids)
    np.testing.assert_array_equal(np.isnan(scores), np.isnan(b1))
    np.testing.assert_array_equal(~np.isnan(scores), complete_windows(times, ids, window, STEP))
    assert np.isfinite(scores[~np.isnan(scores)]).all()

    changed = later.copy()
    changed[230:] += 50.0  # rows after 229 must not change any score up to 229
    rescored = score_autoencoder(model, times, changed, ids)
    np.testing.assert_array_equal(rescored[:230], scores[:230])
    assert not np.array_equal(rescored[230:], scores[230:])


def test_a_jump_on_one_sensor_raises_the_score():
    data = values()
    model = fit(data, max_epochs=20)
    later = values(seed=2, n=96)
    times = [TIMES[-1] + STEP + k * STEP for k in range(96)]
    jumped = later.copy()
    jumped[50:60, 1] += 5.0
    base = score_autoencoder(model, times, later, ["v"] * 96)
    assert np.nanmax(score_autoencoder(model, times, jumped, ["v"] * 96)[50:68]) > np.nanmax(base)


def test_fits_and_scores_run_on_one_blas_thread(monkeypatch):
    seen = []
    partial_fit, predict = MLPRegressor.partial_fit, MLPRegressor.predict

    def blas_threads():
        pools = threadpoolctl.threadpool_info()
        return {pool["num_threads"] for pool in pools if pool["user_api"] == "blas"}

    def spy_fit(self, *args):
        seen.append(blas_threads())
        return partial_fit(self, *args)

    def spy_predict(self, *args):
        seen.append(blas_threads())
        return predict(self, *args)

    monkeypatch.setattr(MLPRegressor, "partial_fit", spy_fit)
    monkeypatch.setattr(MLPRegressor, "predict", spy_predict)
    model = fit(values(), max_epochs=1)
    score_autoencoder(model, TIMES[-96:], values()[-96:], ["v"] * 96)
    assert seen and all(threads == {1} for threads in seen)


@pytest.mark.parametrize(
    ("case", "change"),
    [
        ("non-finite value", lambda t, v: (t, np.vstack([v[:9], [np.nan, 1.0], v[10:]]))),
        ("too few rows for the tail", lambda t, v: (t[:96], v[:96])),
        ("constant sensor", lambda t, v: (t, np.column_stack([v[:, 0], np.ones(len(v))]))),
    ],
)
def test_bad_fit_input_is_refused(case, change):
    times, data = change(TIMES, values())
    with pytest.raises(ValueError):
        fit_autoencoder(times, data, CONFIG, STEP, max_epochs=1, tail=TAIL)


def test_scoring_refuses_another_number_of_sensors_and_non_finite_values():
    model = fit(values(), max_epochs=1)
    with pytest.raises(ValueError):
        score_autoencoder(model, TIMES[:96], values()[:96, :1], ["v"] * 96)
    with pytest.raises(ValueError):
        bad = values()[:96].copy()
        bad[3, 0] = np.inf
        score_autoencoder(model, TIMES[:96], bad, ["v"] * 96)


def test_the_hash_covers_the_constants():
    model = fit(values(), max_epochs=1)
    shifted = replace(model, error_means=model.error_means + 1e-12)
    assert weights_sha256(shifted) != weights_sha256(model)
