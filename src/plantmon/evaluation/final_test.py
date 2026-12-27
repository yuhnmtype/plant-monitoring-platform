"""The one evaluation on the test split, at the frozen thresholds (docs/specs/m3.md, rows 28-31).

It refuses to run unless the frozen config is the tagged one and no test result exists yet. Only
the training and test splits are read. All data is simulated.

Run: python -m plantmon.evaluation.final_test profiles/<profile>/profile.yaml
"""

import hashlib
import json
import statistics
import subprocess
import sys
from dataclasses import asdict
from datetime import timedelta
from pathlib import Path

import numpy as np

from plantmon.core.profile import load_profile
from plantmon.core.store import connect
from plantmon.detect.ranges import range_alerts
from plantmon.evaluation.bootstrap import (
    BOOTSTRAP_SEED,
    N_RESAMPLES,
    beats,
    paired_difference,
    recall_interval,
    resample_indices,
)
from plantmon.evaluation.diagnostics import SEEDS
from plantmon.evaluation.events import evaluate_events, merge_alerts, multi_match_count
from plantmon.evaluation.points import point_metrics
from plantmon.evaluation.validation import (
    PRIMARY_BUDGET,
    RunData,
    load_checked_run,
    quiet_alert_share,
    score_window,
)
from plantmon.sim.signals import simulate, split_bounds, timestamps

TAG = "m3-thresholds-frozen"
CONFIG = "docs/results/m3-frozen-config.json"
OUT_JSON = Path("docs/results/m3c-test.json")
OUT_MD = Path("docs/results/m3c-test.md")
# Code that turns rows into scores and metrics: it must be the code the thresholds came from.
FROZEN_CODE = (
    "src/plantmon/detect",
    "src/plantmon/evaluation/events.py",
    "src/plantmon/evaluation/points.py",
    "src/plantmon/evaluation/bootstrap.py",
)
# validation.py was refactored after the tag so that validation and test share the fit and scores.
REFIT_CHECK = (
    "before the test run the refit reproduced all 60 frozen thresholds and all 65 frozen validation"
    " counts on the five real runs (RAN 2026-12-20, script not committed)"
)


class Refused(Exception):
    """The test run must not start; the message says why."""


def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], capture_output=True)


def check_allowed(profile_sha256: str) -> tuple[dict, str]:
    """Return (frozen config, tagged commit), or raise Refused. Reads no database."""
    tagged = _git("rev-parse", "--verify", "--quiet", f"refs/tags/{TAG}^{{commit}}")
    if tagged.returncode:
        raise Refused(f"the tag {TAG} does not exist")
    frozen = _git("show", f"{TAG}:{CONFIG}")
    if frozen.returncode or not Path(CONFIG).exists() or (
        Path(CONFIG).read_bytes() != frozen.stdout
    ):
        raise Refused(f"{CONFIG} differs from its version in the tag {TAG}")
    existing = [str(p) for p in (OUT_MD, OUT_JSON) if p.exists()]
    if existing:
        raise Refused(f"a test result already exists ({', '.join(existing)}); test runs once")
    # Deleting a committed result does not allow a second run; every branch and tag is searched.
    history = _git("log", "--all", "--format=%H", "--", OUT_MD.as_posix(), OUT_JSON.as_posix())
    if history.returncode or history.stdout.strip():
        raise Refused("a test result was committed before; test runs once")
    status = _git(
        "status", "--porcelain", "--", ".", ":(exclude)docs/results", ":(exclude)README.md"
    )
    if status.returncode or status.stdout.strip():
        raise Refused(f"uncommitted changes:\n{status.stdout.decode()}")
    if _git("diff", "--quiet", TAG, "--", *FROZEN_CODE).returncode:
        raise Refused(f"the detector or metric code changed since the tag {TAG}")
    config = json.loads(frozen.stdout)
    if config["profile_sha256"] != profile_sha256:
        raise Refused("the profile file is not the one the thresholds were chosen on")
    return config, tagged.stdout.decode().strip()


TRAINING_ROWS_TOLERANCE = 1e-12  # absolute; Windows and Linux differ in the last bit (spec I39)


def training_rows_sha256(values: np.ndarray) -> str:
    """SHA-256 of stored training rows as little-endian float64 with their shape."""
    data = np.ascontiguousarray(values, dtype="<f8")
    return hashlib.sha256(repr(data.shape).encode() + data.tobytes()).hexdigest()


def check_training_rows(
    run: RunData, profile: dict, expected_sha256: str | None = None
) -> float:
    """Refuse a run whose stored training rows are not what the seed generates.

    (i) With expected_sha256 (recorded before the test), the stored rows must hash to it exactly.
    (ii) They must equal the rows regenerated from the seed within TRAINING_ROWS_TOLERANCE.
    Returns the largest absolute difference of (ii).
    """
    if expected_sha256 is not None and training_rows_sha256(run.train_values) != expected_sha256:
        raise ValueError(f"run {run.run_id}, seed {run.seed}: training rows hash differs")
    low, high = split_bounds(profile)["train"]
    rows = [low <= t < high for t in timestamps(profile)]
    clean = simulate(profile, run.seed).reported  # the training split holds no incident
    expected = np.column_stack([clean[s["id"]] for s in profile["sensors"]])[rows]
    if run.train_values.shape != expected.shape:
        raise ValueError(f"run {run.run_id}, seed {run.seed}: training rows differ from the seed's")
    largest = float(np.abs(run.train_values - expected).max(initial=0.0))
    if not largest <= TRAINING_ROWS_TOLERANCE:
        raise ValueError(
            f"run {run.run_id}, seed {run.seed}: training rows differ from the seed's"
            f" (max |diff| {largest:.3e})"
        )
    return largest


def entry_alerts(run: RunData, entry: dict) -> np.ndarray:
    if entry["variant"] == "R0":
        return range_alerts(run.values, {None: run.ranges})
    return score_window(run, entry["window_hours"], entry["flatness"]) > entry["threshold"]


def measure(run: RunData, alerts: np.ndarray, indices: np.ndarray) -> tuple[dict, list[bool]]:
    """Return every reported metric, and the detected flag per incident for the paired test."""
    m = evaluate_events(run.times, alerts, run.incidents, run.classes, run.interval, run.duration)
    alarms = merge_alerts(run.times, alerts, run.interval)
    detected = [d is not None for d in m.delays]

    def minutes(delay: timedelta | None) -> float | None:
        return None if delay is None else delay / timedelta(minutes=1)

    return {
        "n_incidents": m.n_incidents,
        "n_detected": m.n_detected,
        "n_undetected": m.n_undetected,
        "recall": asdict(recall_interval(detected, indices)),
        "per_class": {c: [hit, total] for c, (hit, total, _) in m.per_class.items()},
        "median_delay_minutes": minutes(m.median_delay),
        "p90_delay_minutes": minutes(m.p90_delay),
        "n_alarms": m.n_alarms,
        "n_false_alarms": m.n_false_alarms,
        "false_alarms_per_day": m.false_alarms_per_day,
        "event_precision": m.event_precision,
        "point": asdict(point_metrics(run.times, alerts.tolist(), run.incidents)),
        "quiet_alert_share": quiet_alert_share(run, alerts),
        "n_multi_match": multi_match_count(alarms, run.incidents),
    }, detected


def _mean_sd(values: list[float]) -> dict:
    return {"mean": statistics.mean(values), "sd": statistics.stdev(values)}


def evaluate(config: dict, runs: dict[int, RunData]) -> dict:
    """Evaluate every entry marked for test, then compare B1 with R0 on the primary seed."""
    entries, flags = [], {}
    for entry in (c for c in config["configs"] if c["evaluate_on_test"]):
        run = runs[entry["seed"]]
        indices = resample_indices(len(run.incidents))
        metrics, detected = measure(run, entry_alerts(run, entry), indices)
        keys = ("seed", "variant", "flatness", "window_hours", "budget", "threshold")
        entries.append({k: entry[k] for k in keys} | {"test": metrics})
        flags[entry["seed"], entry["variant"], entry["budget"]] = (metrics, detected)

    primary = SEEDS[0]
    b1, r0 = flags[primary, "B1", PRIMARY_BUDGET], flags[primary, "R0", None]
    indices = resample_indices(len(b1[1]))
    comparison = {}
    for name, x, y in (("B1 vs R0", b1, r0), ("R0 vs B1", r0, b1)):
        difference = paired_difference(x[1], y[1], indices)
        per_day = [m["false_alarms_per_day"] for m, _ in (x, y)]
        comparison[name] = {
            "recall_difference": asdict(difference),
            "verdict": beats(difference, *per_day, PRIMARY_BUDGET),
        }
    repeats = [
        metrics for (seed, variant, budget), (metrics, _) in flags.items()
        if seed != primary and variant == "B1" and budget == PRIMARY_BUDGET
    ]
    return {
        "entries": entries,
        "comparison": {"seed": primary, "budget": PRIMARY_BUDGET} | comparison,
        "repeat_seeds_b1": {
            "seeds": [seed for seed in runs if seed != primary],
            "recall": _mean_sd([m["recall"]["estimate"] for m in repeats]),
            "false_alarms_per_day": _mean_sd([m["false_alarms_per_day"] for m in repeats]),
            "quiet_alert_share": _mean_sd([m["quiet_alert_share"] for m in repeats]),
        },
    }


def _number(value: float | None, digits: int = 3) -> str:
    return "-" if value is None else f"{value:.{digits}f}"


def _table(header: str, rows: list[list[str]]) -> str:
    lines = [header, "|---" * (header.count("|") - 1) + "|"]
    return "\n".join(lines + [f"| {' | '.join(row)} |" for row in rows])


def summary(result: dict) -> str:
    detection, quality, per_class = [], [], []
    for e in result["entries"]:
        t = e["test"]
        name = [str(e["seed"]), e["variant"], "-" if e["budget"] is None else f"{e['budget']:g}"]
        r, p = t["recall"], t["point"]
        detection.append(name + [
            "-" if e["window_hours"] is None else str(e["window_hours"]),
            _number(e["threshold"], 4),
            f"{t['n_detected']} of {t['n_incidents']}",
            f"{r['estimate']:.3f} [{r['low']:.3f}, {r['high']:.3f}]",
            _number(t["quiet_alert_share"], 4),
            _number(t["false_alarms_per_day"]),
            str(t["n_multi_match"]),
        ])
        quality.append(name + [
            _number(t["median_delay_minutes"], 1), _number(t["p90_delay_minutes"], 1),
            str(t["n_undetected"]), _number(t["event_precision"]),
            _number(p["precision"]), _number(p["recall"]), _number(p["f1"]),
        ])
        per_class.append(name + [f"{hit} of {n}" for hit, n in t["per_class"].values()])
    classes = result["entries"][0]["test"]["per_class"]
    comparison = [
        [name, f"{c['recall_difference']['estimate']:.3f}"
               f" [{c['recall_difference']['low']:.3f}, {c['recall_difference']['high']:.3f}]",
         c["verdict"]]
        for name, c in result["comparison"].items() if isinstance(c, dict)
    ]
    repeats = result["repeat_seeds_b1"]
    spread = [
        [label, f"{repeats[key]['mean']:.3f}", f"{repeats[key]['sd']:.3f}"]
        for label, key in (("Recall", "recall"), ("False alarms per day", "false_alarms_per_day"),
                           ("Quiet alert share", "quiet_alert_share"))
    ]
    runs = ", ".join(f"seed {seed}: {run_id}" for seed, run_id in result["run_ids"].items())
    return f"""# M3b test run (slice 3c)

All data is simulated. The test split was evaluated once, at the thresholds frozen by the tag
`{TAG}`. Generated by `python -m plantmon.evaluation.final_test`.

| Item | Value |
|---|---|
| Base commit | `{result["base_commit"]}` (no uncommitted changes) |
| Tagged commit of the thresholds | `{result["tag_commit"]}` |
| Profile | `{result["profile_id"]}`, SHA-256 `{result["profile_sha256"]}` |
| Run ids (local database) | {runs} |
| numpy | {result["numpy"]} |
| Integrity gate | passed for every run, training and test split |
| Training rows | identical to the rows generated from each seed |
| Refit check | {REFIT_CHECK} |
| Bootstrap | {N_RESAMPLES} resamples of incidents, seed {BOOTSTRAP_SEED}, percentile 95% interval |
| Entries | {len(result["entries"])} |

## B1 against R0 (seed {result["comparison"]["seed"]}, budget {PRIMARY_BUDGET:g})

{_table("| Pair | Recall difference [95% interval] | Verdict |", comparison)}

## B1 on the repeat seeds {", ".join(map(str, repeats["seeds"]))} (budget {PRIMARY_BUDGET:g})

{_table("| Metric | Mean | Standard deviation |", spread)}

## Every entry: detection

B1 is the primary system; S1 (no flatness chart) and S2 (W = 24 h and 48 h) are sensitivity rows,
never used for "beats". Quiet alert share = share of the timestamps outside every incident that
raise an alert; a high recall with a high share is bought with long alarms. Multi = alarms that
match more than one incident.

{_table("| Seed | System | Budget | W (h) | k | Detected | Recall [95% interval]"
        " | Quiet alert share | FA/day | Multi |", detection)}

## Every entry: delay and precision

Delays in minutes over the detected incidents.

{_table("| Seed | System | Budget | Median delay | 90th percentile | Undetected"
        " | Event precision | Point precision | Point recall | Point F1 |", quality)}

## Every entry: detected incidents per class

{_table(f"| Seed | System | Budget | {' | '.join(classes)} |", per_class)}
"""


def main(profile_path: str) -> int:
    path = Path(profile_path)
    profile = load_profile(path)
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    try:
        config, tag_commit = check_allowed(sha)
    except Refused as reason:
        print(f"Refused: {reason}")
        return 1
    commit = _git("rev-parse", "HEAD").stdout.decode().strip()

    seeds = list(dict.fromkeys(c["seed"] for c in config["configs"]))
    with connect() as conn:
        runs = {seed: load_checked_run(conn, profile, sha, seed, "test") for seed in seeds}
    for run in runs.values():
        largest = check_training_rows(run, profile)
        print(f"seed {run.seed}: training rows within tolerance, max |diff| {largest:.3e}")

    result = {
        "simulated": True,
        "profile_id": config["profile_id"],
        "profile_sha256": sha,
        "numpy": np.__version__,
        "base_commit": commit,
        "tag": TAG,
        "tag_commit": tag_commit,
        "run_ids": {str(seed): run.run_id for seed, run in runs.items()},
        "bootstrap": {"resamples": N_RESAMPLES, "seed": BOOTSTRAP_SEED},
    } | evaluate(config, runs)
    text = summary(result)  # rendered first, so a formatting error leaves no half-written result
    OUT_JSON.write_bytes((json.dumps(result, indent=2) + "\n").encode())
    OUT_MD.write_bytes(text.encode())
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
