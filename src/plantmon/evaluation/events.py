"""Event metrics of evaluation criteria v1, sections 5 and 6, on plain data.

Interpretations of section 5 are recorded in docs/specs/m3.md: alerts merge when their timestamps
are at most G intervals apart; an alarm is [first alert, last alert + interval); intervals are
half-open, like incident labels. No database access here: the caller passes the incidents.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np

from plantmon.sim.schedule import Incident


@dataclass(frozen=True)
class Alarm:
    start: datetime  # first alert timestamp
    end: datetime  # exclusive: last alert timestamp + interval


@dataclass(frozen=True)
class EventMetrics:
    n_incidents: int
    n_detected: int
    recall: float | None
    per_class: dict[str, tuple[int, int, float | None]]  # class_id -> (detected, total, recall)
    delays: list[timedelta | None]  # per incident, input order; None = undetected
    median_delay: timedelta | None
    p90_delay: timedelta | None
    n_undetected: int
    n_alarms: int
    n_false_alarms: int
    false_alarms_per_day: float
    event_precision: float | None


def merge_alerts(
    times: Sequence[datetime], alerts: Sequence[bool], interval: timedelta, gap_intervals: int = 3
) -> list[Alarm]:
    if len(times) != len(alerts):
        raise ValueError(f"{len(times)} times but {len(alerts)} alert flags")
    if any(b <= a for a, b in zip(times, times[1:])):
        raise ValueError("times must be strictly increasing")
    max_gap = gap_intervals * interval
    alarms = []
    first = last = None
    for ts, on in zip(times, alerts):
        if not on:
            continue
        if last is not None and ts - last > max_gap:
            alarms.append(Alarm(first, last + interval))
            first = None
        if first is None:
            first = ts
        last = ts
    if first is not None:
        alarms.append(Alarm(first, last + interval))
    return alarms


def overlaps(alarm: Alarm, incident: Incident) -> bool:
    return alarm.start < incident.end and incident.start < alarm.end


def multi_match_count(alarms: Sequence[Alarm], incidents: Sequence[Incident]) -> int:
    """Count alarms that match more than one incident, which criteria section 1 rules out."""
    return sum(sum(overlaps(a, i) for i in incidents) > 1 for a in alarms)


def evaluate_events(
    times: Sequence[datetime],
    alerts: Sequence[bool],
    incidents: Sequence[Incident],
    classes: Sequence[str],
    interval: timedelta,
    split_duration: timedelta,
) -> EventMetrics:
    if split_duration <= timedelta(0):
        raise ValueError(f"split_duration must be positive, got {split_duration}")
    for i in incidents:
        if i.class_id not in classes:
            raise ValueError(f"incident class {i.class_id!r} is not in classes")
        if not times or i.start < times[0] or i.end > times[-1] + interval:
            raise ValueError(f"incident {i.start}..{i.end} lies outside the given times")
    alarms = merge_alerts(times, alerts, interval)

    delays: list[timedelta | None] = []
    for i in incidents:
        first = next((a for a in alarms if overlaps(a, i)), None)  # alarms are in time order
        delays.append(None if first is None else max(timedelta(0), first.start - i.start))

    per_class = {}
    for c in classes:
        own = [d for i, d in zip(incidents, delays) if i.class_id == c]
        hit = sum(d is not None for d in own)
        per_class[c] = (hit, len(own), hit / len(own) if own else None)

    found = [d.total_seconds() for d in delays if d is not None]
    n_matched = sum(any(overlaps(a, i) for i in incidents) for a in alarms)
    n_false = len(alarms) - n_matched
    return EventMetrics(
        n_incidents=len(incidents),
        n_detected=len(found),
        recall=len(found) / len(incidents) if incidents else None,
        per_class=per_class,
        delays=delays,
        median_delay=timedelta(seconds=float(np.median(found))) if found else None,
        p90_delay=timedelta(seconds=float(np.percentile(found, 90))) if found else None,
        n_undetected=len(incidents) - len(found),
        n_alarms=len(alarms),
        n_false_alarms=n_false,
        false_alarms_per_day=n_false / (split_duration / timedelta(days=1)),
        event_precision=n_matched / len(alarms) if alarms else None,
    )
