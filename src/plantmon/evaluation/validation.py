"""Validation sweep: choose and freeze the thresholds (docs/specs/m3.md, M3b slice 3b).

Reads the training and validation rows of the stored runs. The test split is never requested.
All data is simulated.

Run: python -m plantmon.evaluation.validation profiles/<profile>/profile.yaml
"""

import csv
import hashlib
import json
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import psycopg

from plantmon.core.profile import load_profile
from plantmon.core.store import (
    connect,
    find_run,
    read_incidents,
    read_nominal_ranges,
    read_readings,
    read_split_bounds,
)
from plantmon.detect.control_chart import fit_control_chart, score_control_chart, window_samples
from plantmon.detect.ranges import range_alerts
from plantmon.evaluation.diagnostics import BUDGETS, SEEDS
from plantmon.evaluation.events import evaluate_events, merge_alerts, multi_match_count
from plantmon.evaluation.thresholds import (
    OperatingPoint,
    quiet_mask,
    select_threshold,
    sweep_thresholds,
)
from plantmon.sim.schedule import Incident
from plantmon.sim.signals import split_bounds

PRIMARY_BUDGET = 1.0  # B, P3
# variant -> (flatness chart, window candidates in hours). Only B1 counts for "beats".
VARIANTS = {"B1": (True, (2, 8)), "S1": (False, (2, 8)), "S2": (True, (24, 48))}
ELIGIBLE_HOURS = (2, 8)  # docs/specs/m3.md, row 21
OUT_DIR = Path("docs/results")
CSV_WARNING_BYTES = 5_000_000


@dataclass(frozen=True)
class RunData:
    seed: int
    run_id: int
    interval: timedelta
    classes: list[str]
    train_times: list[datetime]
    train_values: np.ndarray  # (n_times, n_sensors), sensors in profile order
    times: list[datetime]  # the scored split, like everything below
    values: np.ndarray
    ranges: np.ndarray  # (n_sensors, 2)
    incidents: list[Incident]
    duration: timedelta


@dataclass(frozen=True)
class Sweep:
    scores: np.ndarray
    points: list[OperatingPoint]
    multi: dict[float, int]  # threshold -> alarms that match more than one incident
    n_candidates: int
    seconds: float


def load_checked_run(
    conn: psycopg.Connection,
    profile: dict,
    profile_sha256: str,
    seed: int,
    scored: str = "validation",
) -> RunData:
    """Read the training split and the scored split of one run; nothing else is requested.

    The run is refused unless both are complete. Each error names the failed check.
    """
    splits = ("train", scored)
    if "context" in profile:
        # shortcut: no operating states, add them when a profile with states is evaluated
        raise ValueError("a profile with operating states is not supported here")
    run_id = find_run(conn, profile["profile"]["id"], seed, profile_sha256)

    def refuse(check: str, detail: object) -> ValueError:
        return ValueError(f"run {run_id}, seed {seed}: {check}: {detail}")

    bounds = read_split_bounds(conn, run_id, splits)
    expected = split_bounds(profile)
    if bounds != {split: expected[split] for split in splits}:
        raise refuse("split bounds", bounds)

    sensor_ids = [s["id"] for s in profile["sensors"]]
    ranges = read_nominal_ranges(conn, run_id)
    series = read_readings(conn, run_id, splits)
    wanted = {(split, sensor_id) for split in splits for sensor_id in sensor_ids}
    if set(ranges) != set(sensor_ids) or set(series) != wanted:
        raise refuse("sensors", sorted(wanted ^ set(series)) or sorted(ranges))

    interval = timedelta(minutes=profile["sampling"]["interval_minutes"])
    grids = {
        split: [low + k * interval for k in range((high - low) // interval)]
        for split, (low, high) in bounds.items()
    }
    for (split, sensor_id), (times, values) in series.items():
        if times != grids[split]:
            raise refuse("time grid", f"{split}, {sensor_id}: {len(times)} rows")
        if not np.isfinite(values).all():
            raise refuse("finite values", f"{split}, {sensor_id}")

    incidents = [Incident(*row) for row in read_incidents(conn, run_id, splits)]
    per_class = profile["incident_schedule"]["min_per_class"]
    counts = Counter((i.split, i.class_id) for i in incidents)
    if counts != {(scored, c["id"]): per_class for c in profile["incident_classes"]}:
        raise refuse("incident counts", dict(counts))

    def matrix(split: str) -> np.ndarray:
        return np.column_stack([series[split, sensor_id][1] for sensor_id in sensor_ids])

    low, high = bounds[scored]
    return RunData(
        seed=seed,
        run_id=run_id,
        interval=interval,
        classes=[c["id"] for c in profile["incident_classes"]],
        train_times=grids["train"],
        train_values=matrix("train"),
        times=grids[scored],
        values=matrix(scored),
        ranges=np.array([ranges[sensor_id] for sensor_id in sensor_ids]),
        incidents=incidents,
        duration=high - low,
    )


def score_window(run: RunData, hours: int, flatness: bool) -> np.ndarray:
    """Fit B1 on the training rows and score the rows of the scored split."""
    window = window_samples(hours, run.interval)
    chart = fit_control_chart(run.train_times, run.train_values, window, run.interval, flatness)
    return score_control_chart(chart, run.times, run.values, ["scored"] * len(run.times))


def sweep_window(run: RunData, hours: int, flatness: bool) -> Sweep:
    """Score one window and evaluate every threshold."""
    started = time.perf_counter()
    scores = score_window(run, hours, flatness)
    points = sweep_thresholds(
        run.times, scores, run.incidents, run.classes, run.interval, run.duration
    )
    multi = {
        p.threshold: multi_match_count(
            merge_alerts(run.times, scores > p.threshold, run.interval), run.incidents
        )
        for p in points
    }
    n_candidates = len(np.unique(scores[~np.isnan(scores)]))
    return Sweep(scores, points, multi, n_candidates, time.perf_counter() - started)


def select_for_variant(
    points_by_window: Mapping[int, Sequence[OperatingPoint]],
    budget: float,
    first_crossing: bool = True,
) -> tuple[int, OperatingPoint]:
    """Select per window, then across windows: recall, larger threshold, shorter window."""
    chosen = []
    for hours, points in points_by_window.items():
        selection = select_threshold(points, budget, first_crossing)
        if not selection.meets_budget:
            raise ValueError(f"no threshold meets {budget} false alarms per day at W = {hours} h")
        chosen.append((hours, selection.point))
    return max(chosen, key=lambda c: (c[1].recall, c[1].threshold, -c[0]))


def quiet_alert_share(run: RunData, alerts: np.ndarray) -> float:
    """Return the share of timestamps outside every incident that raise an alert."""
    return float(alerts[quiet_mask(run.times, run.incidents)].mean())


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout.strip()


def _config(run: RunData, variant: str, flatness, hours, budget, threshold, counts) -> dict:
    return {
        "seed": run.seed,
        "variant": variant,
        "flatness": flatness,
        "window_hours": hours,
        "budget": budget,
        "threshold": threshold,
        "validation": {
            "n_incidents": len(run.incidents),
            "n_detected": counts[0],
            "n_false_alarms": counts[1],
            "n_multi_match": counts[2],
        },
        # Criteria section 6: the sensitivity budgets go to test on the primary seed only.
        "evaluate_on_test": budget in (None, PRIMARY_BUDGET) or run.seed == SEEDS[0],
    }


def main(profile_path: str) -> int:
    path = Path(profile_path)
    profile = load_profile(path)
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    commit = _git("rev-parse", "HEAD")
    # The outputs of an earlier run do not count: they cannot change the result.
    dirty = bool(_git("status", "--porcelain", "--", ".", ":(exclude)docs/results"))
    print(f"All data is simulated. Base commit {commit}, uncommitted changes: {dirty}")

    with connect() as conn:
        runs = [load_checked_run(conn, profile, sha, seed) for seed in SEEDS]
    print("Integrity gate passed for every run:", {r.seed: r.run_id for r in runs})

    rows, configs, selected, sweeps_md = [], [], [], []
    for run in runs:
        alerts = range_alerts(run.values, {None: run.ranges})
        m = evaluate_events(
            run.times, alerts, run.incidents, run.classes, run.interval, run.duration
        )
        multi = multi_match_count(merge_alerts(run.times, alerts, run.interval), run.incidents)
        counts = (m.n_detected, m.n_false_alarms, multi)
        r0_share = quiet_alert_share(run, alerts)
        rows.append((run.seed, "R0", "", "", *counts, repr(r0_share)))
        configs.append(_config(run, "R0", None, None, None, None, counts))
        selected.append(
            f"| {run.seed} | R0 | - | - | - | {m.n_detected} of {m.n_incidents} | {m.recall:.3f}"
            f" | {m.false_alarms_per_day:.3f} | {multi} | {r0_share:.4f}"
            " | - |"
        )
        for variant, (flatness, windows) in VARIANTS.items():
            sweeps = {hours: sweep_window(run, hours, flatness) for hours in windows}
            for hours, s in sweeps.items():
                line = f"| {run.seed} | {variant} | {hours} | {s.n_candidates} | {len(s.points)}"
                sweeps_md.append(f"{line} | {sum(n > 0 for n in s.multi.values())}"
                                 f" | {s.seconds:.1f} |")
                print(sweeps_md[-1], flush=True)
                rows += [
                    (run.seed, variant, hours, repr(p.threshold), p.n_detected,
                     p.n_false_alarms, s.multi[p.threshold], repr(p.quiet_share))
                    for p in s.points
                ]
            points = {hours: s.points for hours, s in sweeps.items()}
            for budget in BUDGETS:
                hours, p = select_for_variant(points, budget)
                old_hours, old = select_for_variant(points, budget, first_crossing=False)
                multi = sweeps[hours].multi[p.threshold]
                counts = (p.n_detected, p.n_false_alarms, multi)
                configs.append(
                    _config(run, variant, flatness, hours, budget, p.threshold, counts)
                )
                share = quiet_alert_share(run, sweeps[hours].scores > p.threshold)
                selected.append(
                    f"| {run.seed} | {variant} | {budget:g} | {hours} | {p.threshold:.4f}"
                    f" | {p.n_detected} of {len(run.incidents)} | {p.recall:.3f}"
                    f" | {p.false_alarms_per_day:.3f} | {multi} | {share:.4f}"
                    f" | W {old_hours}, k {old.threshold:.4f}: {old.n_detected} detected,"
                    f" {old.false_alarms_per_day:.3f} per day,"
                    f" {sweeps[old_hours].multi[old.threshold]} multi |"
                )

    flagged = [
        c for c in configs
        if c["window_hours"] in ELIGIBLE_HOURS and c["validation"]["n_multi_match"]
    ]
    config = {
        "simulated": True,
        "profile_id": profile["profile"]["id"],
        "profile_sha256": sha,
        "numpy": np.__version__,
        "base_commit": commit,
        "working_tree_dirty": dirty,
        "selection_rule": "first_budget_crossing",
        "configs": configs,
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "m3-frozen-config.json").write_bytes((json.dumps(config, indent=2) + "\n").encode())
    csv_path = OUT_DIR / "m3b-validation-sweep.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(
            ("seed", "variant", "window_hours", "threshold", "n_detected", "n_false_alarms",
             "n_multi_match", "quiet_share")
        )
        writer.writerows(rows)
    first = runs[0]
    n_test = sum(c["evaluate_on_test"] for c in configs)
    summary = f"""# M3b validation sweep (slice 3b)

All data is simulated. Validation split only; the test split was not read. Generated by
`python -m plantmon.evaluation.validation`; the thresholds in `m3-frozen-config.json` are exact.

| Item | Value |
|---|---|
| Base commit | `{commit}` (uncommitted changes when run: {"yes" if dirty else "no"}) |
| Profile | `{profile["profile"]["id"]}`, SHA-256 `{sha}` |
| Run ids (local database) | {", ".join(f"seed {r.seed}: {r.run_id}" for r in runs)} |
| numpy | {np.__version__} |
| Integrity gate | passed for every run, training and validation split |
| Configurations | {len(configs)}, of which {n_test} go to test |
| Selected points at W = 2 h or 8 h with a multi-match alarm (must be 0) | {len(flagged)} |

## Selected points

B1 is the primary system. S1 (no flatness chart) and S2 (W = 24 h and 48 h) are sensitivity rows
and are never used for "beats". Multi = alarms that match more than one incident. Quiet alert
share = share of the timestamps outside every incident that raise an alert. The last column is
what the rule without the stop at the first budget crossing would select (`docs/deviations.md`).

| Seed | System | Budget | W (h) | k | Detected | Recall | FA/day | Multi | Quiet alert share \
| Old rule |
{"|---" * 11}|
{chr(10).join(selected)}

## Sweeps

Every row of `m3b-validation-sweep.csv` is the largest threshold of a group with equal counts.
Recall = n_detected / {len(first.incidents)}; false alarms per day = n_false_alarms /
{first.duration / timedelta(days=1):g}. Seconds cover the fit, the scores and the sweep.

| Seed | System | W (h) | Thresholds tried | Rows logged | Rows with Multi > 0 | Seconds |
{"|---" * 7}|
{chr(10).join(sweeps_md)}
"""
    (OUT_DIR / "m3b-validation.md").write_bytes(summary.encode())
    size = csv_path.stat().st_size
    print(f"CSV: {size} bytes, {len(rows)} rows. Flagged selected points: {len(flagged)}")
    if size > CSV_WARNING_BYTES:
        print("WARNING: the CSV exceeds 5 MB, ask before committing it")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
