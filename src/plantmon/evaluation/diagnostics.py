"""Checks made before any detector scores validation or test data (docs/specs/m3.md).

D-1 uses the incident schedule only. D-2 compares B1 with and without its flatness chart on the
training split only. D-3 checks the threshold rule that stops at the first budget crossing, also on
the training split only. The acceptance rules of D-2 and D-3 were written down before measuring.

The training split holds no incidents, so D-2 and D-3 inject diagnostic incidents into a copy of
it, in memory. Nothing is stored, and B1 is still fitted on the clean training rows.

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
from plantmon.evaluation.events import evaluate_events, merge_alerts, multi_match_count
from plantmon.evaluation.thresholds import OperatingPoint, select_threshold
from plantmon.sim.inject import simulate_run
from plantmon.sim.schedule import Incident, _schedule_split, generate_schedule
from plantmon.sim.signals import simulate, split_bounds, timestamps

SEEDS = (42, 43, 44, 45, 46)  # P5: the first is the primary seed
BUDGETS = (0.25, 0.5, 1.0, 2.0)  # criteria section 6; B is 1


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


def grid_points(
    times: Sequence[datetime],
    scores: np.ndarray,
    incidents: Sequence[Incident],
    interval: timedelta,
    duration: timedelta,
    size: int = 500,
) -> list[tuple[OperatingPoint, int]]:
    """Evaluate a grid of score quantiles, largest first: (point, alarms matching > 1 incident).

    The training split is too long for a full sweep. Recall is 0 when there are no incidents.
    """
    classes = sorted({i.class_id for i in incidents})
    result = []
    for k in np.unique(np.quantile(scores[~np.isnan(scores)], np.linspace(0, 1, size)))[::-1]:
        m = evaluate_events(times, scores > k, incidents, classes, interval, duration)
        point = OperatingPoint(
            float(k), m.recall or 0.0, m.false_alarms_per_day, m.n_detected, m.n_false_alarms
        )
        alarms = merge_alerts(times, scores > k, interval)
        result.append((point, multi_match_count(alarms, incidents)))
    return result


def crossing_conditions(
    grid: Sequence[tuple[OperatingPoint, int]], budget: float
) -> tuple[bool, bool, str]:
    """Return (gain holds, harm holds, table cells) of D-3 for one window and budget."""
    points = [p for p, _ in grid]
    multi = {p.threshold: n for p, n in grid}
    new = select_threshold(points, budget).point
    old = select_threshold(points, budget, first_crossing=False).point
    # The largest threshold raises no alert, so there is always at least one valid point.
    best = max(p.n_detected for p, n in grid if p.false_alarms_per_day <= budget and n == 0)
    cells = " | ".join(
        f"{p.threshold:.4f} | {p.n_detected} | {p.false_alarms_per_day:.3f} | {multi[p.threshold]}"
        for p in (new, old)
    )
    return multi[new.threshold] == 0, new.n_detected >= best - 1, f"{cells} | {best}"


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
    threshold_rule_check(profile, eligible, incidents, values)


def threshold_rule_check(
    profile: dict, eligible: Sequence[int], incidents: Sequence[Incident], injected: np.ndarray
) -> None:
    """D-3. injected holds the rows of the primary seed with the diagnostic incidents."""
    interval = timedelta(minutes=profile["sampling"]["interval_minutes"])
    low, high = split_bounds(profile)["train"]
    all_times = timestamps(profile)
    rows = [k for k, t in enumerate(all_times) if low <= t < high]
    times = [all_times[k] for k in rows]

    def grid(fit_values, values, hours, own):
        chart = fit_control_chart(
            times, fit_values, window_samples(hours, interval), interval, flatness=True
        )
        scores = score_control_chart(chart, times, values, ["train"] * len(rows))
        return grid_points(times, scores, own, interval, high - low)

    clean = {}
    for seed in SEEDS:
        reported = simulate(profile, seed).reported
        clean[seed] = np.column_stack([reported[s["id"]] for s in profile["sensors"]])[rows]

    print("\nD-3 control: highest false alarms per day over the grid, clean training split\n")
    print("| Seed |", "".join(f" W = {h} h |" for h in B1_WINDOW_HOURS), sep="")
    print("|---" * (1 + len(B1_WINDOW_HOURS)) + "|")
    control = True
    for seed, values in clean.items():
        peaks = {
            h: max(p.false_alarms_per_day for p, _ in grid(values, values, h, []))
            for h in B1_WINDOW_HOURS
        }
        control = control and all(peaks[h] > max(BUDGETS) for h in eligible)
        print(f"| {seed} |", "".join(f" {peak:.3f} |" for peak in peaks.values()), sep="")

    print(f"\nD-3 gain and harm: seed {SEEDS[0]}, {len(incidents)} diagnostic incidents")
    print("k, detected, false alarms per day, multi-match alarms: new rule, then old rule;")
    print("best = most detected on the grid within the budget and without a multi-match alarm\n")
    print("| W | Budget | k | Det. | FA/day | Multi | old k | Det. | FA/day | Multi |", end="")
    print(" Best | Gain | Harm |\n" + "|---" * 13 + "|")
    gain = harm = True
    for hours in B1_WINDOW_HOURS:
        points = grid(clean[SEEDS[0]], injected[rows], hours, incidents)
        for budget in BUDGETS:
            gain_ok, harm_ok, cells = crossing_conditions(points, budget)
            if hours in eligible:
                gain, harm = gain and gain_ok, harm and harm_ok
            marks = " | ".join("pass" if ok else "FAIL" for ok in (gain_ok, harm_ok))
            print(f"| {hours} h | {budget:g} | {cells} | {marks} |")
    print(f"\nD-3 at the eligible W: control {control}, gain {gain}, harm {harm}")


if __name__ == "__main__":
    main(sys.argv[1])
