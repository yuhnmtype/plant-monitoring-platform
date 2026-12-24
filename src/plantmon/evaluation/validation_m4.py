"""M4 validation sweep on the fresh seeds 47-51 (docs/specs/m4.md, slice 2).

Reads the training and validation rows of the stored runs through the M3 integrity gate. The test
split is never requested. All data is simulated. The M3 runner (validation.py) and its files stay
as they are.

Systems: R0; B1 (flatness chart) under the M3 rule and under rule v2; L1-a..d (ADR 0008,
random_state 0) under rule v2; S1 (no flatness chart) under both rules, validation only.

Run: python -m plantmon.evaluation.validation_m4 profiles/<profile>/profile.yaml
"""

import csv
import hashlib
import json
import sys
import time
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import numpy as np
import sklearn
import threadpoolctl

from plantmon.core.profile import load_profile
from plantmon.core.store import connect
from plantmon.detect.autoencoder import (
    L1_GRID,
    MAX_EPOCHS,
    PATIENCE,
    STOPPING_TAIL,
    fit_autoencoder,
    score_autoencoder,
    weights_sha256,
)
from plantmon.detect.ranges import range_alerts
from plantmon.evaluation.diagnostics import BUDGETS
from plantmon.evaluation.events import evaluate_events, merge_alerts, multi_match_count
from plantmon.evaluation.thresholds import (
    V2_BASE_SHARE,
    OperatingPoint,
    select_threshold,
    share_cap,
    sweep_thresholds,
)
from plantmon.evaluation.validation import (
    RunData,
    Sweep,
    _git,
    load_checked_run,
    quiet_alert_share,
    select_for_variant,
    sweep_window,
)

SEEDS = (47, 48, 49, 50, 51)  # docs/specs/m4.md: 47 is the primary seed
PRIMARY_BUDGET = 1.0
FLATNESS = {"B1": True, "S1": False}  # S1 is validation only and never goes to test
B_HOURS = (2, 8)
L1_CONFIGS = L1_GRID  # all four passed gate D-4 (docs/results/m4-pre-validation.md)
L1_RANDOM_STATE = 0
OUT_DIR = Path("docs/results")
CSV_WARNING_BYTES = 5_000_000


@dataclass(frozen=True)
class FitRecord:
    seconds: float
    epochs: int
    best_epoch: int
    sha256: str


@dataclass(frozen=True)
class SeedResult:
    b_sweeps: dict[tuple[str, int], Sweep]  # (system, hours) -> sweep
    l1_sweeps: dict[str, Sweep]  # config name -> sweep of its validation scores
    fits: dict[str, FitRecord]


def select_v2(
    points_by_window: Mapping[int, Sequence[OperatingPoint]],
    budget: float,
    caps: Mapping[int, float],
) -> tuple[int, OperatingPoint]:
    """B1 and S1 under rule v2: per window with its cap, then recall, larger k, shorter W."""
    chosen = []
    for hours, points in points_by_window.items():
        selection = select_threshold(points, budget, cap=caps[hours])
        if not selection.meets_budget:
            raise ValueError(f"no threshold meets {budget} false alarms per day at W = {hours} h")
        chosen.append((hours, selection.point))
    return max(chosen, key=lambda c: (c[1].recall, c[1].threshold, -c[0]))


def select_l1(
    points_by_config: Mapping[str, Sequence[OperatingPoint]],
    budget: float,
    caps: Mapping[str, float],
) -> tuple[str, OperatingPoint]:
    """L1 under rule v2: per configuration with its cap, then across configurations recall,
    lower false alarms per day, lower quiet share, then the given order (L1-a to L1-d)."""
    chosen = []
    for name, points in points_by_config.items():
        selection = select_threshold(points, budget, cap=caps[name])
        if not selection.meets_budget:
            raise ValueError(f"no threshold meets {budget} false alarms per day for {name}")
        chosen.append((name, selection.point))
    order = list(points_by_config)
    return min(
        chosen,
        key=lambda c: (-c[1].recall, c[1].false_alarms_per_day, c[1].quiet_share,
                       order.index(c[0])),
    )


def cap_for(run: RunData, hours: int) -> float:
    return share_cap(run.times, run.incidents, run.interval, timedelta(hours=hours))


def sweep_scores(run: RunData, scores: np.ndarray, started: float) -> Sweep:
    """Evaluate every threshold of given validation scores, as validation.sweep_window does."""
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


def sweep_seed(run: RunData, max_epochs: int = MAX_EPOCHS) -> SeedResult:
    """One sweep per B1/S1 window and per L1 configuration; L1 is fitted on training rows only."""
    b_sweeps = {
        (system, hours): sweep_window(run, hours, flatness)
        for system, flatness in FLATNESS.items()
        for hours in B_HOURS
    }
    l1_sweeps, fits = {}, {}
    for config in L1_CONFIGS:
        started = time.perf_counter()
        model = fit_autoencoder(run.train_times, run.train_values, config, run.interval,
                                L1_RANDOM_STATE, max_epochs=max_epochs)
        fits[config.name] = FitRecord(time.perf_counter() - started, model.epochs,
                                      model.best_epoch, weights_sha256(model))
        started = time.perf_counter()
        scores = score_autoencoder(model, run.times, run.values, ["scored"] * len(run.times))
        l1_sweeps[config.name] = sweep_scores(run, scores, started)
    return SeedResult(b_sweeps, l1_sweeps, fits)


def _seed_job(job: tuple[RunData, int]) -> SeedResult:
    return sweep_seed(*job)


def evaluate_on_test(seed: int, system: str, budget: float | None) -> bool:
    """29 entries (spec table): R0 and budget 1 on every seed, every budget on the primary seed;
    S1 never."""
    if system == "S1":
        return False
    return budget in (None, PRIMARY_BUDGET) or seed == SEEDS[0]


def entry(
    run: RunData,
    system: str,
    rule: str | None,
    budget: float | None,
    counts: tuple[int, int, int],
    share: float,
    hours: int | None = None,
    l1_config: str | None = None,
    threshold: float | None = None,
    cap: float | None = None,
    sha256: str | None = None,
) -> dict:
    """One frozen-config entry; the key order is fixed."""
    return {
        "seed": run.seed,
        "system": system,
        "rule": rule,
        "budget": budget,
        "flatness": FLATNESS.get(system),
        "window_hours": hours,
        "l1_config": l1_config,
        "threshold": threshold,
        "cap": cap,
        "weights_sha256": sha256,
        "validation": {
            "n_incidents": len(run.incidents),
            "n_detected": counts[0],
            "n_false_alarms": counts[1],
            "n_multi_match": counts[2],
            "quiet_share": share,
        },
        "evaluate_on_test": evaluate_on_test(run.seed, system, budget),
    }


def main(profile_path: str, workers: int = len(SEEDS), max_epochs: int = MAX_EPOCHS) -> int:
    path = Path(profile_path)
    profile = load_profile(path)
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    commit = _git("rev-parse", "HEAD")
    # The outputs of an earlier run do not count: they cannot change the result.
    dirty = bool(_git("status", "--porcelain", "--", ".", ":(exclude)docs/results"))
    print(f"All data is simulated. Base commit {commit}, uncommitted changes: {dirty}")

    with connect() as conn:  # every seed passes the integrity gate before the first sweep
        runs = [load_checked_run(conn, profile, sha, seed) for seed in SEEDS]
    print("Integrity gate passed for every run:", {r.seed: r.run_id for r in runs}, flush=True)

    started = time.perf_counter()
    jobs = [(run, max_epochs) for run in runs]
    if workers > 1:  # one process per seed, one BLAS thread each
        with ProcessPoolExecutor(min(workers, len(jobs))) as pool:
            results = list(pool.map(_seed_job, jobs))
    else:
        results = [_seed_job(job) for job in jobs]
    wall = time.perf_counter() - started

    rows, configs, selected, compare, sweeps_md, fits_md = [], [], [], [], [], []

    def show(run, system, rule, budget, hours, name, p, multi, cap, test):
        selected.append(
            f"| {run.seed} | {system} | {rule} | {budget:g} | {hours} | {name or '-'}"
            f" | {p.threshold:.4f} | {p.n_detected} of {len(run.incidents)} | {p.recall:.3f}"
            f" | {p.false_alarms_per_day:.3f} | {multi} | {p.quiet_share:.4f}"
            f" | {'-' if cap is None else f'{cap:.4f}'} | {'yes' if test else 'no'} |"
        )

    for run, result in zip(runs, results):
        alerts = range_alerts(run.values, {None: run.ranges})
        m = evaluate_events(
            run.times, alerts, run.incidents, run.classes, run.interval, run.duration
        )
        multi = multi_match_count(merge_alerts(run.times, alerts, run.interval), run.incidents)
        r0_share = quiet_alert_share(run, alerts)
        rows.append((run.seed, "R0", "", "", "", m.n_detected, m.n_false_alarms, multi,
                     repr(r0_share)))
        configs.append(entry(run, "R0", None, None, (m.n_detected, m.n_false_alarms, multi),
                             r0_share))
        selected.append(
            f"| {run.seed} | R0 | - | - | - | - | - | {m.n_detected} of {m.n_incidents}"
            f" | {m.recall:.3f} | {m.false_alarms_per_day:.3f} | {multi} | {r0_share:.4f}"
            f" | - | yes |"
        )

        for (system, hours), s in result.b_sweeps.items():
            sweeps_md.append(f"| {run.seed} | {system} | {hours} h | {s.n_candidates}"
                             f" | {len(s.points)} | {sum(n > 0 for n in s.multi.values())}"
                             f" | {s.seconds:.1f} |")
            rows += [(run.seed, system, hours, "", repr(p.threshold), p.n_detected,
                      p.n_false_alarms, s.multi[p.threshold], repr(p.quiet_share))
                     for p in s.points]
        for config in L1_CONFIGS:
            s, f = result.l1_sweeps[config.name], result.fits[config.name]
            sweeps_md.append(f"| {run.seed} | L1 | {config.name} ({config.hours} h)"
                             f" | {s.n_candidates} | {len(s.points)}"
                             f" | {sum(n > 0 for n in s.multi.values())} | {s.seconds:.1f} |")
            fits_md.append(f"| {run.seed} | {config.name} | {f.seconds:.1f} | {f.epochs}"
                           f" | {f.best_epoch} | `{f.sha256}` |")
            rows += [(run.seed, "L1", config.hours, config.name, repr(p.threshold),
                      p.n_detected, p.n_false_alarms, s.multi[p.threshold],
                      repr(p.quiet_share))
                     for p in s.points]

        caps = {hours: cap_for(run, hours) for hours in B_HOURS}
        for budget in BUDGETS:
            for system in FLATNESS:
                sweeps = {h: result.b_sweeps[system, h] for h in B_HOURS}
                points = {h: s.points for h, s in sweeps.items()}
                picks = {"m3": select_for_variant(points, budget),
                         "v2": select_v2(points, budget, caps)}
                for rule, (hours, p) in picks.items():
                    cap = caps[hours] if rule == "v2" else None
                    multi = sweeps[hours].multi[p.threshold]
                    configs.append(entry(run, system, rule, budget,
                                         (p.n_detected, p.n_false_alarms, multi), p.quiet_share,
                                         hours=hours, threshold=p.threshold, cap=cap))
                    show(run, system, rule, budget, hours, None, p, multi, cap,
                         configs[-1]["evaluate_on_test"])
                (h3, p3), (h2, p2) = picks["m3"], picks["v2"]
                compare.append(
                    f"| {run.seed} | {system} | {budget:g}"
                    f" | W {h3}, k {p3.threshold:.4f}, {p3.n_detected} det, share"
                    f" {p3.quiet_share:.4f} (q {caps[h3]:.4f})"
                    f" | W {h2}, k {p2.threshold:.4f}, {p2.n_detected} det, share"
                    f" {p2.quiet_share:.4f}"
                    f" | {'yes' if (h3, p3.threshold) == (h2, p2.threshold) else 'no'} |"
                )

            l1_caps = {c.name: caps[c.hours] for c in L1_CONFIGS}
            name, p = select_l1({c.name: result.l1_sweeps[c.name].points for c in L1_CONFIGS},
                                budget, l1_caps)
            hours = next(c.hours for c in L1_CONFIGS if c.name == name)
            multi = result.l1_sweeps[name].multi[p.threshold]
            configs.append(entry(run, "L1", "v2", budget, (p.n_detected, p.n_false_alarms, multi),
                                 p.quiet_share, hours=hours, l1_config=name,
                                 threshold=p.threshold, cap=l1_caps[name],
                                 sha256=result.fits[name].sha256))
            show(run, "L1", "v2", budget, hours, name, p, multi, l1_caps[name],
                 configs[-1]["evaluate_on_test"])

    flagged = {
        system: sum(c["validation"]["n_multi_match"] > 0 for c in configs
                    if c["system"] == system)
        for system in ("B1", "L1", "S1")
    }
    n_test = sum(c["evaluate_on_test"] for c in configs)
    config = {
        "simulated": True,
        "profile_id": profile["profile"]["id"],
        "profile_sha256": sha,
        "numpy": np.__version__,
        "scikit-learn": sklearn.__version__,
        "threadpoolctl": threadpoolctl.__version__,
        "base_commit": commit,
        "working_tree_dirty": dirty,
        "seeds": list(SEEDS),
        "primary_seed": SEEDS[0],
        "selection_rules": {
            "m3": "first_budget_crossing",
            "v2": "first_budget_crossing, quiet_share <= v2_base_share + tail(W)",
        },
        "v2_base_share": V2_BASE_SHARE,
        "l1": {
            "random_state": L1_RANDOM_STATE,
            "max_epochs": max_epochs,
            "patience": PATIENCE,
            "stopping_tail_days": STOPPING_TAIL.days,
        },
        "configs": configs,
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "m4-frozen-config.json").write_bytes((json.dumps(config, indent=2) + "\n").encode())
    csv_path = OUT_DIR / "m4-validation-sweep.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(("seed", "system", "window_hours", "l1_config", "threshold", "n_detected",
                         "n_false_alarms", "n_multi_match", "quiet_share"))
        writer.writerows(rows)
    first = runs[0]
    summary = f"""# M4 validation sweep (slice 2)

All data is simulated. Validation split only; the test split was not read. Generated by
`python -m plantmon.evaluation.validation_m4`; the thresholds in `m4-frozen-config.json` are exact.

| Item | Value |
|---|---|
| Base commit | `{commit}` (uncommitted changes when run: {"yes" if dirty else "no"}) |
| Profile | `{profile["profile"]["id"]}`, SHA-256 `{sha}` |
| Run ids (local database) | {", ".join(f"seed {r.seed}: {r.run_id}" for r in runs)} |
| Versions | numpy {np.__version__}, scikit-learn {sklearn.__version__}, threadpoolctl \
{threadpoolctl.__version__} |
| Integrity gate | passed for every run, training and validation split, before the first sweep |
| Configurations | {len(configs)}, of which {n_test} go to test (S1 never) |
| Selected points with a multi-match alarm (must be 0 for B1 and L1) | B1 {flagged["B1"]}, \
L1 {flagged["L1"]}; S1 {flagged["S1"]} |
| Wall time of the sweeps | {wall:.0f} s ({min(workers, len(jobs))} process(es)) |

## Selected points

Rule m3 = first budget crossing (M3); rule v2 adds the cap q(W) = {V2_BASE_SHARE:g} + tail(W) on
the quiet alert share. L1 is selected under v2 only, across L1-a..d by recall, then lower false
alarms per day, then lower quiet share, then the order a-d. S1 is never evaluated on test.

| Seed | System | Rule | Budget | W (h) | L1 config | k | Detected | Recall | FA/day | Multi \
| Quiet share | q(W) | Test |
{"|---" * 14}|
{chr(10).join(selected)}

## M3 rule against v2 (B1 and S1)

| Seed | System | Budget | M3 rule | v2 | Same point |
{"|---" * 6}|
{chr(10).join(compare)}

## Sweeps

Every row of `m4-validation-sweep.csv` is the largest threshold of a group with equal counts.
Recall = n_detected / {len(first.incidents)}; false alarms per day = n_false_alarms /
{first.duration / timedelta(days=1):g}. B1/S1 seconds cover the fit, the scores and the sweep;
L1 seconds cover the scores and the sweep (the fit is below).

| Seed | System | W or config | Thresholds tried | Rows logged | Rows with Multi > 0 | Seconds |
{"|---" * 7}|
{chr(10).join(sweeps_md)}

## L1 fits (random_state {L1_RANDOM_STATE}, training split only)

| Seed | Config | Seconds | Epochs | Best epoch | SHA-256 of weights and constants |
{"|---" * 6}|
{chr(10).join(fits_md)}
"""
    (OUT_DIR / "m4-validation.md").write_bytes(summary.encode())
    size = csv_path.stat().st_size
    print(f"CSV: {size} bytes, {len(rows)} rows. Selected points with multi-match: {flagged}."
          f" Wall time {wall:.0f} s")
    if size > CSV_WARNING_BYTES:
        print("WARNING: the CSV exceeds 5 MB, ask before committing it")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
