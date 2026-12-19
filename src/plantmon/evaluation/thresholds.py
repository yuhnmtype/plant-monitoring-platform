"""Threshold selection on validation scores (evaluation criteria v1, section 4).

The interpretations are recorded in docs/specs/m3.md, rows 11 and 22.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import takewhile

import numpy as np

from plantmon.evaluation.events import evaluate_events
from plantmon.sim.schedule import Incident


@dataclass(frozen=True)
class OperatingPoint:
    threshold: float  # alert = score > threshold
    recall: float
    false_alarms_per_day: float
    n_detected: int
    n_false_alarms: int


@dataclass(frozen=True)
class Selection:
    point: OperatingPoint
    meets_budget: bool


def sweep_thresholds(
    times: Sequence[datetime],
    scores: Sequence[float],
    incidents: Sequence[Incident],
    classes: Sequence[str],
    interval: timedelta,
    split_duration: timedelta,
) -> list[OperatingPoint]:
    """Evaluate every distinct finite score as a threshold, largest first; NaN never alerts.

    Consecutive thresholds with equal recall and false alarms collapse to the largest one.
    """
    values = np.asarray(scores, dtype=float)
    if np.isinf(values).any():
        raise ValueError("scores must be finite, or NaN where undefined")
    candidates = np.unique(values[~np.isnan(values)])[::-1]
    if len(candidates) == 0:
        raise ValueError("no finite score, so there is no candidate threshold")
    if not incidents:
        raise ValueError("threshold selection needs at least one incident")
    points: list[OperatingPoint] = []
    # shortcut: one full evaluation per candidate, vectorise if a real validation sweep is too slow
    for k in candidates:
        m = evaluate_events(times, values > k, incidents, classes, interval, split_duration)
        if points and (points[-1].n_detected, points[-1].n_false_alarms) == (
            m.n_detected,
            m.n_false_alarms,
        ):
            continue
        points.append(
            OperatingPoint(
                threshold=float(k),
                recall=m.recall,
                false_alarms_per_day=m.false_alarms_per_day,
                n_detected=m.n_detected,
                n_false_alarms=m.n_false_alarms,
            )
        )
    return points


def select_threshold(
    points: Sequence[OperatingPoint], budget: float, first_crossing: bool = True
) -> Selection:
    """Highest recall within the budget; ties go to the larger threshold.

    Going down from the largest threshold, the search stops at the first point over the budget.
    Further down, alerts merge into a few long alarms: false alarms fall again and recall reaches
    1.0 whatever the detector does. first_crossing=False gives the rule without that stop, which
    is only reported for comparison (docs/deviations.md).

    If no point meets the budget: lowest false alarms, then highest recall, then larger threshold.
    A sweep never gets there, because its largest threshold raises no alert at all.
    """
    if not points:
        raise ValueError("no operating points to select from")
    ordered = sorted(points, key=lambda p: -p.threshold)
    keep = takewhile if first_crossing else filter
    feasible = list(keep(lambda p: p.false_alarms_per_day <= budget, ordered))
    if feasible:
        return Selection(max(feasible, key=lambda p: (p.recall, p.threshold)), True)
    best = max(points, key=lambda p: (-p.false_alarms_per_day, p.recall, p.threshold))
    return Selection(best, False)
