"""Bootstrap intervals over incidents and the "beats" rule (evaluation criteria v1, section 7).

The inputs are per-incident detected flags, in the same incident order for both detectors. The
interpretations are recorded in docs/specs/m3.md, rows 8 and 9.
"""

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

BOOTSTRAP_SEED = 20261214
N_RESAMPLES = 10_000

BEATS = "beats"
TRADE_OFF = "trade-off"
NO_EVIDENCE = "no evidence of a difference"


@dataclass(frozen=True)
class Interval:
    estimate: float  # observed on the real incidents, not the mean of the resamples
    low: float  # 2.5th percentile
    high: float  # 97.5th percentile


def resample_indices(
    n_incidents: int, n_resamples: int = N_RESAMPLES, seed: int = BOOTSTRAP_SEED
) -> np.ndarray:
    """Draw incident indices with replacement, one row per resample."""
    if n_incidents < 1:
        raise ValueError("the bootstrap needs at least one incident")
    return np.random.default_rng(seed).integers(0, n_incidents, size=(n_resamples, n_incidents))


def _interval(values: np.ndarray, indices: np.ndarray) -> Interval:
    if len(values) == 0 or indices.shape[1] != len(values):
        raise ValueError(f"{len(values)} incidents but indices drawn for {indices.shape[1]}")
    low, high = np.percentile(values[indices].mean(axis=1), [2.5, 97.5])
    return Interval(estimate=float(values.mean()), low=float(low), high=float(high))


def recall_interval(detected: Sequence[bool], indices: np.ndarray) -> Interval:
    return _interval(np.asarray(detected, dtype=int), indices)


def paired_difference(
    detected_x: Sequence[bool], detected_y: Sequence[bool], indices: np.ndarray
) -> Interval:
    """Recall of X minus recall of Y, with the same resampled incidents for both."""
    if len(detected_x) != len(detected_y):
        raise ValueError(f"{len(detected_x)} flags for X but {len(detected_y)} for Y")
    # Integer differences keep a resampled difference of 0 exactly 0, which the strict rule needs.
    return _interval(np.asarray(detected_x, dtype=int) - np.asarray(detected_y, dtype=int), indices)


def beats(
    difference: Interval, false_alarms_x: float, false_alarms_y: float, budget: float
) -> str:
    """Label the ordered pair (X, Y); call it in both directions to see whether Y is better."""
    if not (difference.estimate > 0 and difference.low > 0):
        return NO_EVIDENCE
    return BEATS if false_alarms_x <= max(false_alarms_y, budget) else TRADE_OFF
