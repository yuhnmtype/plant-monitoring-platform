"""BATADAL selection on dataset 04 (docs/specs/m4.md, BATADAL protocol, design details 1, 2, 5, 7).

BATADAL is a public benchmark of simulated data. R0, B1 v2 and L1 v2 are fitted on dataset 03 and
selected on dataset 04 with its committed attack list. The test file is read by the integrity
checks only, and the run is refused while the test list exists. Column names come from
docs/benchmarks/batadal-files.json, never from this module. The three result files are written
with fixed key order and LF; they hold no times, so the same inputs give the same bytes.

Run (in the test container, docs/deviations.md 2026-12-27):
python -m plantmon.evaluation.batadal_select
"""

import csv
import io
import json
import sys
import time
from collections import Counter
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from pathlib import Path

import numpy as np
import sklearn
import threadpoolctl

from plantmon.detect.autoencoder import (
    HIDDEN_UNITS,
    MAX_EPOCHS,
    PATIENCE,
    STOPPING_TAIL,
    L1Config,
    fit_autoencoder,
    score_autoencoder,
    weights_sha256,
)
from plantmon.detect.control_chart import (
    ControlChart,
    fit_control_chart,
    score_control_chart,
    window_samples,
)
from plantmon.detect.ranges import range_alerts, range_excess
from plantmon.evaluation.batadal import (
    FOLDER,
    RECORD,
    STEP,
    Table,
    read_list,
    read_table,
    run_checks,
    sha256_file,
)
from plantmon.evaluation.d1 import rows_between, top_contributor
from plantmon.evaluation.diagnostics import BUDGETS
from plantmon.evaluation.events import evaluate_events, merge_alerts, multi_match_count, overlaps
from plantmon.evaluation.thresholds import V2_BASE_SHARE, quiet_mask
from plantmon.evaluation.validation import RunData, _git, quiet_alert_share
from plantmon.evaluation.validation_m4 import (
    FitRecord,
    cap_for,
    select_l1,
    select_v2,
    sweep_scores,
)
from plantmon.sim.schedule import Incident

B_HOURS = (8, 24)  # 2 h is 2 hourly samples, too few for the flatness chart
BL1_GRID = (  # the ADR 0008 rule with B1's windows (design detail 1)
    L1Config("BL1-a", 8, Fraction(1, 8)),
    L1Config("BL1-b", 8, Fraction(1, 2)),
    L1Config("BL1-c", 24, Fraction(1, 8)),
    L1Config("BL1-d", 24, Fraction(1, 2)),
)
L1_RANDOM_STATE = 0
ATTACK = "attack"  # the only incident class of the benchmark lists
SCORED = "dataset04"
OUT_DIR = Path("docs/results")
SWEEP_CSV = OUT_DIR / "m4-batadal-sweep.csv"
SUMMARY_MD = OUT_DIR / "m4-batadal-validation.md"
CONFIG_JSON = OUT_DIR / "m4-batadal-frozen-config.json"


def refuse_if_test_list(record: dict) -> None:
    """Selection runs only while the test list is not in the repository (design detail 3)."""
    path = Path(record["files"]["test"]["list"])
    if path.exists():
        raise ValueError(f"{path} exists: selection must run before the test list is committed")


def as_utc(stamps: Sequence[datetime]) -> list[datetime]:
    """The files carry no time zone; the clock hour is taken as the time-of-day slot (UTC)."""
    return [t.replace(tzinfo=UTC) for t in stamps]


def attack_incidents(intervals) -> list[Incident]:
    """One incident per listed attack over [start, end + 1 h): the lists include the end hour."""
    return [Incident(ATTACK, ATTACK, SCORED, *as_utc([start, end + STEP]))
            for _, start, end in intervals]


def kept_columns(names: Sequence[str], dropped: Sequence[str]) -> list[int]:
    return [k for k, name in enumerate(names) if name not in dropped]


def benchmark_run(fit: Table, scored: Table, intervals, dropped: Sequence[str]) -> RunData:
    """B1 and L1 data: the columns not constant in dataset 03, fit rows = dataset 03."""
    keep = kept_columns(fit.names, dropped)
    return RunData(
        seed=None,
        run_id=None,
        interval=STEP,
        classes=[ATTACK],
        train_times=as_utc(fit.stamps),
        train_values=fit.values[:, keep],
        times=as_utc(scored.stamps),
        values=scored.values[:, keep],
        ranges=None,  # R0 keeps every column, with substitute_ranges
        incidents=attack_incidents(intervals),
        duration=len(scored.stamps) * STEP,
    )


def substitute_ranges(fit: Table) -> np.ndarray:
    """R0's ranges: minimum and maximum of dataset 03 per column, a labelled substitute."""
    return np.column_stack([fit.values.min(axis=0), fit.values.max(axis=0)])


def score(model, run: RunData, per_sensor: bool = False) -> np.ndarray:
    """Scores of the scored file from its own first row: NaN for the first W - 1 hours."""
    split = ["scored"] * len(run.times)
    if isinstance(model, ControlChart):
        return score_control_chart(model, run.times, run.values, split, per_sensor)
    return score_autoencoder(model, run.times, run.values, split, per_sensor)


def fit_b1(run: RunData, hours: int) -> ControlChart:
    window = window_samples(hours, STEP)
    return fit_control_chart(run.train_times, run.train_values, window, STEP, flatness=True)


def _fit_l1(job: tuple[RunData, L1Config, int]):
    run, config, max_epochs = job
    started = time.perf_counter()
    model = fit_autoencoder(run.train_times, run.train_values, config, STEP, L1_RANDOM_STATE,
                            max_epochs=max_epochs)
    seconds = time.perf_counter() - started
    return model, FitRecord(seconds, model.epochs, model.best_epoch, weights_sha256(model))


def alarm_list(run: RunData, alerts: np.ndarray, per_sensor: np.ndarray, names: Sequence[str],
               attack_ids: Sequence[int]) -> list[tuple[datetime, datetime, list[int], str]]:
    """Every alarm: start, end, the attacks it overlaps and its top contributing column (item 7)."""
    out = []
    for alarm in merge_alerts(run.times, alerts, STEP):
        matched = [a for a, i in zip(attack_ids, run.incidents) if overlaps(alarm, i)]
        rows = rows_between(run.times, alarm.start, alarm.end)
        out.append((alarm.start, alarm.end, matched, names[top_contributor(per_sensor, rows)]))
    return out


def entry(system: str, budget, hours, l1_config, threshold, cap, sha, counts, share,
          run: RunData) -> dict:
    """One frozen-config entry; the key order is fixed."""
    detected, false_alarms, multi = counts
    return {
        "system": system,
        "rule": None if system == "R0" else "v2",
        "budget": budget,
        "flatness": True if system == "B1" else None,
        "window_hours": hours,
        "l1_config": l1_config,
        "threshold": threshold,
        "cap": cap,
        "weights_sha256": sha,
        "selection": {
            "n_attacks": len(run.incidents),
            "n_detected": detected,
            "n_false_alarms": false_alarms,
            "false_alarms_per_day": false_alarms / (run.duration / timedelta(days=1)),
            "n_multi_match": multi,
            "quiet_share": share,
        },
        "evaluate_on_test": True,
    }


def sweep_csv_bytes(rows: Sequence[tuple]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(("system", "window_hours", "l1_config", "threshold", "n_detected",
                     "n_false_alarms", "n_multi_match", "quiet_share"))
    writer.writerows(rows)
    return buffer.getvalue().encode()


def json_bytes(config: dict) -> bytes:
    return (json.dumps(config, indent=2) + "\n").encode()


def run_selection(record_path: Path = RECORD, folder: Path = FOLDER, commit: str = "",
                  dirty: bool = True, workers: int = len(BL1_GRID),
                  max_epochs: int = MAX_EPOCHS) -> tuple[dict[Path, bytes], dict[str, FitRecord]]:
    """Checks, fits, sweeps and selection; returns the three result files and the L1 fit times."""
    record = json.loads(Path(record_path).read_text(encoding="utf-8"))
    refuse_if_test_list(record)  # before any file is read
    failed = [r for r in run_checks(record, Path(folder)) if r[2].startswith("FAIL")]
    if failed:
        raise ValueError(f"integrity checks failed, the run is refused: {failed}")
    files = record["files"]
    fit = read_table(Path(folder) / files["dataset03"]["file"], record)
    scored = read_table(Path(folder) / files[SCORED]["file"], record)
    list_path = Path(files[SCORED]["list"])
    intervals = read_list(list_path)
    dropped = record["constant_columns"]
    run = benchmark_run(fit, scored, intervals, dropped)
    names = [fit.names[k] for k in kept_columns(fit.names, dropped)]
    attack_ids = [a for a, _, _ in intervals]
    caps = {hours: cap_for(run, hours) for hours in B_HOURS}
    days = run.duration / timedelta(days=1)

    charts = {hours: fit_b1(run, hours) for hours in B_HOURS}
    b_sweeps = {h: sweep_scores(run, score(c, run), time.perf_counter()) for h, c in charts.items()}
    jobs = [(run, config, max_epochs) for config in BL1_GRID]
    if workers > 1:  # one process per configuration, one BLAS thread each
        with ProcessPoolExecutor(min(workers, len(jobs))) as pool:
            fitted = list(pool.map(_fit_l1, jobs))
    else:
        fitted = [_fit_l1(job) for job in jobs]
    models = {c.name: model for c, (model, _) in zip(BL1_GRID, fitted)}
    fits = {c.name: fit_record for c, (_, fit_record) in zip(BL1_GRID, fitted)}
    l1_sweeps = {n: sweep_scores(run, score(m, run), time.perf_counter())
                 for n, m in models.items()}

    entries, alarms = [], []

    # R0 on all columns with the substitute ranges; it has no threshold and no budget.
    bounds = substitute_ranges(fit)
    r0_alerts = range_alerts(scored.values, {None: bounds})
    m = evaluate_events(run.times, r0_alerts, run.incidents, run.classes, STEP, run.duration)
    r0_multi = multi_match_count(merge_alerts(run.times, r0_alerts, STEP), run.incidents)
    r0_share = quiet_alert_share(run, r0_alerts)
    entries.append(entry("R0", None, None, None, None, None, None,
                         (m.n_detected, m.n_false_alarms, r0_multi), r0_share, run))
    alarms.append(alarm_list(run, r0_alerts, range_excess(scored.values, bounds), fit.names,
                             attack_ids))

    for budget in BUDGETS:
        hours, p = select_v2({h: s.points for h, s in b_sweeps.items()}, budget, caps)
        counts = (p.n_detected, p.n_false_alarms, b_sweeps[hours].multi[p.threshold])
        entries.append(entry("B1", budget, hours, None, p.threshold, caps[hours], None, counts,
                             p.quiet_share, run))
        alarms.append(alarm_list(run, b_sweeps[hours].scores > p.threshold,
                                 score(charts[hours], run, per_sensor=True), names, attack_ids))
    l1_caps = {c.name: caps[c.hours] for c in BL1_GRID}
    for budget in BUDGETS:
        name, p = select_l1({n: s.points for n, s in l1_sweeps.items()}, budget, l1_caps)
        hours = next(c.hours for c in BL1_GRID if c.name == name)
        counts = (p.n_detected, p.n_false_alarms, l1_sweeps[name].multi[p.threshold])
        entries.append(entry("L1", budget, hours, name, p.threshold, l1_caps[name],
                             fits[name].sha256, counts, p.quiet_share, run))
        alarms.append(alarm_list(run, l1_sweeps[name].scores > p.threshold,
                                 score(models[name], run, per_sensor=True), names, attack_ids))

    rows = [("R0", "", "", "", m.n_detected, m.n_false_alarms, r0_multi, repr(r0_share))]
    for hours, s in b_sweeps.items():
        rows += [("B1", hours, "", repr(p.threshold), p.n_detected, p.n_false_alarms,
                  s.multi[p.threshold], repr(p.quiet_share)) for p in s.points]
    for config in BL1_GRID:
        s = l1_sweeps[config.name]
        rows += [("L1", config.hours, config.name, repr(p.threshold), p.n_detected,
                  p.n_false_alarms, s.multi[p.threshold], repr(p.quiet_share)) for p in s.points]

    quiet_hours = int(quiet_mask(run.times, run.incidents).sum())  # the cap's denominator (I1)
    config = {
        "simulated": True,
        "benchmark": "BATADAL",
        "spec": "docs/specs/m4.md, BATADAL",
        "record": str(record_path),
        "record_sha256": sha256_file(record_path),
        "attack_list": str(list_path),
        "attack_list_sha256": sha256_file(list_path),
        "numpy": np.__version__,
        "scikit-learn": sklearn.__version__,
        "threadpoolctl": threadpoolctl.__version__,
        "base_commit": commit,
        "working_tree_dirty": dirty,
        "fit_file": "dataset03",
        "selection_file": SCORED,
        "dropped_for_b1_l1": list(dropped),
        "n_columns": {"R0": len(fit.names), "B1": len(names), "L1": len(names)},
        "r0_ranges": "minimum and maximum of dataset 03 per column (substitute)",
        "interval": "[start, end + 1 h), the end hour is included in the list",
        "duration_days": days,
        "quiet_hours": quiet_hours,
        "selection_rule": "v2: first_budget_crossing, quiet_share <= v2_base_share + tail(W)",
        "v2_base_share": V2_BASE_SHARE,
        "caps": {str(hours): cap for hours, cap in caps.items()},
        "b1": {"flatness": True, "window_hours": list(B_HOURS)},
        "l1": {
            "random_state": L1_RANDOM_STATE,
            "max_epochs": max_epochs,
            "patience": PATIENCE,
            "stopping_tail_days": STOPPING_TAIL.days,
            "hidden_units": HIDDEN_UNITS,
            "fits": {
                c.name: {
                    "window_hours": c.hours,
                    "ratio": str(c.ratio),
                    "epochs": fits[c.name].epochs,
                    "best_epoch": fits[c.name].best_epoch,
                    "weights_sha256": fits[c.name].sha256,
                }
                for c in BL1_GRID
            },
        },
        "entries": entries,
    }
    summary = summary_text(config, alarms, {**{f"B1 {h} h": s for h, s in b_sweeps.items()},
                                            **{f"L1 {n}": s for n, s in l1_sweeps.items()}})
    outputs = {SWEEP_CSV: sweep_csv_bytes(rows), CONFIG_JSON: json_bytes(config),
               SUMMARY_MD: summary.encode()}
    return outputs, fits


def summary_text(config: dict, alarms: list, sweeps: dict) -> str:
    """The validation summary; every number comes from config, the alarm lists and the sweeps."""
    def num(value, spec: str) -> str:
        return "-" if value is None else format(value, spec)

    selected, detail, false_md = [], [], []
    for e, own in zip(config["entries"], alarms):
        s = e["selection"]
        label = f"{e['system']} {num(e['budget'], 'g')}"
        found = sorted({a for _, _, matched, _ in own for a in matched})
        selected.append(
            f"| {e['system']} | {num(e['budget'], 'g')} | {num(e['window_hours'], 'd')}"
            f" | {e['l1_config'] or '-'} | {num(e['threshold'], '.4f')}"
            f" | {s['n_detected']} of {s['n_attacks']} | {s['n_detected'] / s['n_attacks']:.3f}"
            f" | {', '.join(map(str, found)) or '-'} | {s['n_false_alarms']}"
            f" | {s['false_alarms_per_day']:.3f} | {s['n_multi_match']} | {s['quiet_share']:.4f}"
            f" | {num(e['cap'], '.4f')} |"
        )
        counts = Counter(top for _, _, matched, top in own if not matched)
        false_md.append(f"| {label} | {sum(counts.values())} | "
                        + (", ".join(f"{n} {c}" for n, c in counts.most_common()) or "-") + " |")
        detail += [f"| {label} | {start:%Y-%m-%d %H:%M} | {end:%Y-%m-%d %H:%M}"
                   f" | {', '.join(map(str, matched)) or 'false'} | {top} |"
                   for start, end, matched, top in own]
    sweeps_md = [f"| {name} | {s.n_candidates} | {len(s.points)}"
                 f" | {sum(n > 0 for n in s.multi.values())} |" for name, s in sweeps.items()]
    fits_md = [f"| {name} | {f['window_hours']} | {f['ratio']} | {f['epochs']} | {f['best_epoch']}"
               f" | `{f['weights_sha256']}` |" for name, f in config["l1"]["fits"].items()]
    caps = ", ".join(f"q({h} h) = {q:.4f}" for h, q in config["caps"].items())
    return f"""# M4 BATADAL selection on dataset 04

BATADAL is a public benchmark of simulated data. Fit on dataset 03, selection on dataset 04 with
the committed attack list; the test file was read by the integrity checks only. Generated by
`python -m plantmon.evaluation.batadal_select`; the thresholds in
`m4-batadal-frozen-config.json` are exact.

| Item | Value |
|---|---|
| Base commit | `{config["base_commit"]}` (uncommitted changes when run: \
{"yes" if config["working_tree_dirty"] else "no"}) |
| Record | `{config["record"]}`, SHA-256 `{config["record_sha256"]}` |
| Attack list | `{config["attack_list"]}`, SHA-256 `{config["attack_list_sha256"]}` |
| Versions | numpy {config["numpy"]}, scikit-learn {config["scikit-learn"]}, threadpoolctl \
{config["threadpoolctl"]} |
| Integrity checks | passed on all three files and the dataset 04 list before any fit |
| Columns | R0 {config["n_columns"]["R0"]}; B1 and L1 {config["n_columns"]["B1"]} \
(dropped: {", ".join(config["dropped_for_b1_l1"])}) |
| Dataset 04 | {config["duration_days"]:.2f} days, {config["quiet_hours"]} quiet hours |
| Caps | {caps} (base {config["v2_base_share"]:g}) |
| Entries to test | {sum(e["evaluate_on_test"] for e in config["entries"])} |

## Selected entries

R0 has no threshold and no budget. B1 and L1 are selected under v2 at each budget; across windows
B1 takes recall, then larger k, then shorter W; across BL1-a..d L1 takes recall, then fewer false
alarms per day, then lower quiet share, then the order a-d. Budget 1 decides "beats"; the others
are descriptive.

| System | Budget | W (h) | L1 config | k | Detected | Recall | Attacks found | False alarms \
| FA/day | Multi | Quiet share | q(W) |
{"|---" * 13}|
{chr(10).join(selected)}

## Top contributing column of the false alarms (descriptive only, item 7)

| Entry | False alarms | Top column: count |
|---|---|---|
{chr(10).join(false_md)}

## Every alarm of the selected entries

| Entry | Start | End (exclusive) | Attacks | Top column |
|---|---|---|---|---|
{chr(10).join(detail)}

## Sweeps

Every row of `m4-batadal-sweep.csv` is the largest threshold of a group with equal counts.

| Sweep | Thresholds tried | Rows logged | Rows with Multi > 0 |
|---|---|---|---|
{chr(10).join(sweeps_md)}

## L1 fits (random_state {config["l1"]["random_state"]}, dataset 03 only)

| Config | W (h) | r | Epochs | Best epoch | SHA-256 of weights and constants |
|---|---|---|---|---|---|
{chr(10).join(fits_md)}
"""


def main(workers: int = len(BL1_GRID)) -> int:
    commit = _git("rev-parse", "HEAD")
    # The outputs of an earlier run do not count: they cannot change the result.
    dirty = bool(_git("status", "--porcelain", "--", ".", ":(exclude)docs/results"))
    print(f"BATADAL is simulated data. Base commit {commit}, uncommitted changes: {dirty}")
    started = time.perf_counter()
    outputs, fits = run_selection(commit=commit, dirty=dirty, workers=workers)
    wall = time.perf_counter() - started
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for path, data in outputs.items():
        path.write_bytes(data)
        print(f"{path}: {len(data)} bytes")
    for name, f in fits.items():
        print(f"{name}: fit {f.seconds:.1f} s, {f.epochs} epochs, best {f.best_epoch}")
    print(f"Wall time {wall:.0f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
