"""Point-level precision, recall and F1 per timestamp (evaluation criteria v1, section 6)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from plantmon.sim.schedule import Incident


@dataclass(frozen=True)
class PointMetrics:
    tp: int
    fp: int
    fn: int
    precision: float | None
    recall: float | None
    f1: float | None


def point_metrics(
    times: Sequence[datetime], alerts: Sequence[bool], incidents: Sequence[Incident]
) -> PointMetrics:
    """Compare the raw alert flags, before merging, with the incidents' half-open intervals."""
    if len(times) != len(alerts):
        raise ValueError(f"{len(times)} times but {len(alerts)} alert flags")
    positives = [any(i.start <= ts < i.end for i in incidents) for ts in times]
    tp = sum(bool(a and p) for a, p in zip(alerts, positives))
    fp = sum(bool(a and not p) for a, p in zip(alerts, positives))
    fn = sum(bool(p and not a) for a, p in zip(alerts, positives))
    return PointMetrics(
        tp=tp,
        fp=fp,
        fn=fn,
        precision=tp / (tp + fp) if tp + fp else None,
        recall=tp / (tp + fn) if tp + fn else None,
        f1=2 * tp / (2 * tp + fp + fn) if tp + fp + fn else None,
    )
