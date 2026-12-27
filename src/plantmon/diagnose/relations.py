"""D1: fault or attack, from the linear relations between sensors (docs/specs/m4.md, D1 design).

Pure functions on arrays. A pair is (source column, follower column), so no sensor name is here.
The diagnoser sees the training rows for the fit and, for one alarm, the readings between its
start and its end. It never sees a class, an incident bound or a label.

A fault breaks a relation (follower = a + b x source); an attack is assumed to keep it.
"""

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

FAULT, ATTACK = "fault", "attack"
WINDOW_SAMPLES = range(4, 33)  # n = 4..32 samples for c: 1-8 h at 15 min
PERCENTILE = 99.0


@dataclass(frozen=True)
class Relations:
    pairs: tuple[tuple[int, int], ...]  # (source column, follower column)
    intercepts: np.ndarray  # a per pair
    slopes: np.ndarray  # b per pair
    sigmas: np.ndarray  # residual standard deviation per pair, ddof 2
    c: float  # "fault" when the largest S over the pairs is above c


def fit_lines(
    train: np.ndarray, pairs: Sequence[tuple[int, int]]
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Least-squares line per pair on the training rows: (intercepts, slopes, sigmas)."""
    if not pairs:
        raise ValueError("D1 needs at least one pair")
    if len(train) < 3 or not np.isfinite(train).all():
        raise ValueError("the fit needs at least 3 finite training rows")
    a, b, s = [], [], []
    for source, follower in pairs:
        x, y = train[:, source], train[:, follower]
        if x.var() == 0:
            raise ValueError(f"source column {source} has no variation in training")
        slope = float(np.cov(x, y, ddof=0)[0, 1] / x.var())
        intercept = float(y.mean() - slope * x.mean())
        residual = y - intercept - slope * x
        sigma = float(np.sqrt((residual**2).sum() / (len(x) - 2)))
        if sigma <= 0:
            raise ValueError(f"pair {source}->{follower} has no residual noise in training")
        a.append(intercept)
        b.append(slope)
        s.append(sigma)
    return np.array(a), np.array(b), np.array(s)


def standardised_residuals(
    values: np.ndarray,
    pairs: Sequence[tuple[int, int]],
    intercepts: np.ndarray,
    slopes: np.ndarray,
    sigmas: np.ndarray,
) -> np.ndarray:
    """r / sigma per row and pair, shape (n_rows, n_pairs)."""
    sources = values[:, [p[0] for p in pairs]]
    followers = values[:, [p[1] for p in pairs]]
    return (followers - intercepts - slopes * sources) / sigmas


def statistic(z: np.ndarray) -> np.ndarray:
    """S = (sum of z squared - n) / sqrt(2n) per pair, over the n rows of z."""
    n = len(z)
    if n < 1:
        raise ValueError("S needs at least one row")
    return ((z**2).sum(axis=0) - n) / np.sqrt(2 * n)


def window_maxima(z: np.ndarray, n: int) -> np.ndarray:
    """The largest S over the pairs for every window of n consecutive rows."""
    if n < 1 or n > len(z):
        raise ValueError(f"window of {n} rows on {len(z)} rows")
    sums = np.cumsum(np.vstack([np.zeros(z.shape[1]), z**2]), axis=0)
    return ((sums[n:] - sums[:-n] - n) / np.sqrt(2 * n)).max(axis=1)


def fit_relations(
    train: np.ndarray,
    pairs: Sequence[tuple[int, int]],
    window_samples: Sequence[int] = WINDOW_SAMPLES,
    percentile: float = PERCENTILE,
) -> Relations:
    """Fit the lines, then c = the percentile of the window maxima over every n in window_samples.

    The training rows must be one regular grid without gaps; the caller checks that.
    """
    pairs = tuple((int(s), int(f)) for s, f in pairs)
    a, b, sigma = fit_lines(train, pairs)
    z = standardised_residuals(train, pairs, a, b, sigma)
    maxima = np.concatenate([window_maxima(z, n) for n in window_samples])
    return Relations(pairs, a, b, sigma, float(np.percentile(maxima, percentile)))


def diagnose(relations: Relations, values: np.ndarray) -> str:
    """Call the rows of one alarm (all sensors, training column order) a fault or an attack."""
    if not np.isfinite(values).all():
        raise ValueError("values must be finite")
    z = standardised_residuals(
        values, relations.pairs, relations.intercepts, relations.slopes, relations.sigmas
    )
    return FAULT if statistic(z).max() > relations.c else ATTACK


def relations_sha256(relations: Relations) -> str:
    """SHA-256 of the pairs and the fitted constants, for the freeze file."""
    digest = hashlib.sha256()
    digest.update(repr(relations.pairs).encode())
    for array in (relations.intercepts, relations.slopes, relations.sigmas, [relations.c]):
        data = np.ascontiguousarray(array, dtype="<f8")
        digest.update(repr(data.shape).encode())
        digest.update(data.tobytes())
    return digest.hexdigest()
