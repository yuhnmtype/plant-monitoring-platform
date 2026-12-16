"""Checks made before any detector scores validation or test data (docs/specs/m3.md).

D-1 uses the incident schedule only. D-2 compares B1 with and without its flatness chart on the
training split only. The acceptance rule of D-2 was written down before it was measured.

The training split holds no incidents, so D-2 injects diagnostic incidents into a copy of it, in
memory. Nothing is stored, and B1 is still fitted on the clean training rows.

Run: python -m plantmon.evaluation.diagnostics profiles/<profile>/profile.yaml
"""

import sys
import zlib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np

from plantmon.core.profile import load_profile
from plantmon.detect.control_chart import (
    B1_WINDOW_HOURS,
    fit_control_chart,
    score_control_chart,
    window_samples,
)
from plantmon.sim.inject import simulate_run
from plantmon.sim.schedule import Incident, _schedule_split, generate_schedule
from plantmon.sim.signals import simulate, split_bounds, timestamps

SEEDS = (42, 43, 44, 45, 46)  # P5: the first is the primary seed


@dataclass(frozen=True)
class ChartCheck:
    p99: float  # 99th percentile of the scores away from every incident
    above: dict[str, tuple[int, int]]  # class_id -> (incidents above p99, incidents)


def risky_pairs(incidents: Sequence[Incident], window: timedelta, interval: timedelta) -> int:
    """Count consecutive incidents so close that one alarm could match both.

    After an incident its samples stay in the window for almost W, and alerts up to 3 intervals
    apart merge. Pass the incidents of one split.
    """
    ordered = sorted(incidents, key=lambda i: i.start)
    limit = window + 4 * interval
    return sum(b.start - a.end < limit for a, b in zip(ordered, ordered[1:]))


def check_scores(
    times: Sequence[datetime],
    scores: np.ndarray,
    incidents: Sequence[Incident],
    window: timedelta,
) -> ChartCheck:
    """Compare each incident's highest score over [start, end + W) with the p99 of the rest."""
    stamps = np.array(times, dtype=object)
    spans = [((stamps >= i.start) & (stamps < i.end + window)).astype(bool) for i in incidents]
    quiet = ~np.any(spans, axis=0) & ~np.isnan(scores)
    p99 = float(np.percentile(scores[quiet], 99))
    above: dict[str, tuple[int, int]] = {}
    for incident, span in zip(incidents, spans):
        hits, total = above.get(incident.class_id, (0, 0))
        above[incident.class_id] = (hits + bool((scores[span] > p99).any()), total + 1)
    return ChartCheck(p99, above)


def training_check(
    times: Sequence[datetime],
    fit_values: np.ndarray,
    values: np.ndarray,
    incidents: Sequence[Incident],
    train_bounds: tuple[datetime, datetime],
    hours: int,
    interval: timedelta,
    flatness: bool,
) -> ChartCheck:
    """Fit B1 on fit_values and check its scores of values, using rows of the training split only.

    The rows may cover the whole run: everything outside train_bounds is dropped first.
    """
    low, high = train_bounds
    if any(i.start < low or i.end > high for i in incidents):
        raise ValueError("an incident lies outside the training split")
    rows = [k for k, t in enumerate(times) if low <= t < high]
    train_times = [times[k] for k in rows]
    window = window_samples(hours, interval)
    chart = fit_control_chart(train_times, fit_values[rows], window, interval, flatness)
    scores = score_control_chart(chart, train_times, values[rows], ["train"] * len(rows))
    return check_scores(train_times, scores, incidents, timedelta(hours=hours))


def flatness_conditions(
    without: ChartCheck, with_flatness: ChartCheck, hold_class: str
) -> tuple[bool, bool, bool]:
    """Return conditions (a), (b) and (c) for one window. Adoption needs all, at every window."""
    others = [c for c in without.above if c != hold_class]
    return (
        with_flatness.above[hold_class][0] >= 4,
        with_flatness.p99 / without.p99 <= 1.10,
        all(without.above[c][0] - with_flatness.above[c][0] <= 1 for c in others),
    )


def training_incidents(profile: dict, seed: int) -> list[Incident]:
    """Schedule diagnostic incidents in the training split, by the rules of the other splits."""
    rng = np.random.default_rng([seed, zlib.crc32(b"training_diagnostic")])
    return _schedule_split(profile, "train", split_bounds(profile)["train"], rng)


def main(profile_path: str) -> None:
    profile = load_profile(profile_path)
    interval = timedelta(minutes=profile["sampling"]["interval_minutes"])
    bounds = split_bounds(profile)

    print("D-1: risky pairs\n\n| Seed | Split | Incidents |", end="")
    print("".join(f" W = {h} h |" for h in B1_WINDOW_HOURS))
    print("|---" * (3 + len(B1_WINDOW_HOURS)) + "|")
    worst = dict.fromkeys(B1_WINDOW_HOURS, 0)
    for seed in SEEDS:
        schedule = generate_schedule(profile, seed)
        for split in bounds:
            own = [i for i in schedule if i.split == split]
            counts = [risky_pairs(own, timedelta(hours=h), interval) for h in B1_WINDOW_HOURS]
            worst = {h: max(worst[h], n) for h, n in zip(B1_WINDOW_HOURS, counts)}
            print(f"| {seed} | {split} | {len(own)} | {' | '.join(map(str, counts))} |")
    eligible = [h for h in B1_WINDOW_HOURS if worst[h] == 0]
    print(f"\nEligible W (hours): {eligible}")

    seed = SEEDS[0]
    incidents = training_incidents(profile, seed)
    sensor_ids = [s["id"] for s in profile["sensors"]]
    clean = simulate(profile, seed).reported
    injected = simulate_run(profile, seed, incidents).reported
    fit_values, values = (np.column_stack([r[i] for i in sensor_ids]) for r in (clean, injected))
    classes = profile["incident_classes"]
    (hold_class,) = [c["id"] for c in classes if c["injection"]["primitive"] == "hold"]

    print(f"\nD-2: training split, seed {seed}, {len(incidents)} diagnostic incidents\n")
    print("| W | Flatness | p99 |", "".join(f" {c['id']} |" for c in classes), sep="")
    print("|---" * (3 + len(classes)) + "|")
    adopted = True
    verdicts = []
    for hours in eligible:
        args = (incidents, bounds["train"], hours, interval)
        checks = [
            training_check(timestamps(profile), fit_values, values, *args, flatness)
            for flatness in (False, True)
        ]
        for name, check in zip(("without", "with"), checks):
            cells = " | ".join("{} of {}".format(*check.above[c["id"]]) for c in classes)
            print(f"| {hours} h | {name} | {check.p99:.4f} | {cells} |")
        conditions = flatness_conditions(*checks, hold_class)
        adopted = adopted and all(conditions)
        marks = " | ".join("pass" if ok else "FAIL" for ok in conditions)
        verdicts.append(f"| {hours} h | {checks[1].p99 / checks[0].p99:.4f} | {marks} |")
    print("\n| W | p99 ratio | (a) | (b) | (c) |\n|---|---|---|---|---|", *verdicts, sep="\n")
    print(f"\nFlatness chart adopted: {'yes' if adopted else 'no'}")


if __name__ == "__main__":
    main(sys.argv[1])
