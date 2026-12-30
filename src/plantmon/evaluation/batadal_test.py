"""The single BATADAL test evaluation (docs/specs/m4.md, BATADAL protocol, step 4 of its order).

BATADAL is a public benchmark of simulated data. The 9 entries of the frozen config are fitted on
dataset 03 as in selection and evaluated once on the test file with the committed test list. The
refusals of final_test_m4 apply; in addition every integrity check must pass (both lists
present), the record must be the one selection used, and every L1 refit must reproduce its frozen
weight hash. Column names come from docs/benchmarks/batadal-files.json, never from this module.

Run (in the test container): python -m plantmon.evaluation.batadal_test
"""

import json
import sys
from collections import Counter
from datetime import timedelta
from pathlib import Path

import numpy as np
import sklearn
import threadpoolctl

from plantmon.detect.autoencoder import weights_sha256
from plantmon.detect.ranges import range_alerts, range_excess
from plantmon.evaluation.batadal import (
    FOLDER,
    RECORD,
    read_list,
    read_table,
    run_checks,
    sha256_file,
)
from plantmon.evaluation.batadal_select import (
    BL1_GRID,
    _fit_l1,
    alarm_list,
    benchmark_run,
    fit_b1,
    kept_columns,
    score,
    substitute_ranges,
)
from plantmon.evaluation.bootstrap import BOOTSTRAP_SEED, N_RESAMPLES, resample_indices
from plantmon.evaluation.final_test import Refused, _git, measure
from plantmon.evaluation.final_test_m4 import FROZEN, _n, _table, check_allowed, check_hashes
from plantmon.evaluation.final_test_m4 import compare as compare_pairs

CONFIG = FROZEN["m4-batadal-frozen"]
OUT_JSON = Path("docs/results/m4-batadal-test.json")
OUT_MD = Path("docs/results/m4-batadal-test.md")
SCORED = "test"
DECIDING_BUDGET = 1.0  # budget 1 decides "beats"; the other budgets are descriptive


def check_inputs(record: dict, record_path: Path, config: dict, folder: Path) -> list:
    """Refuse unless the record is the one selection used and every integrity check passes."""
    if sha256_file(record_path) != config["record_sha256"]:
        raise Refused(f"{record_path} is not the record the selection used")
    results = run_checks(record, folder)
    bad = [r for r in results if r[2] != "pass"]
    if bad:  # a FAIL, or a list that is absent
        raise Refused(f"integrity checks did not all pass: {bad}")
    return results


def evaluate(config: dict, record: dict, folder: Path, models: dict) -> dict:
    files = record["files"]
    fit = read_table(folder / files["dataset03"]["file"], record)
    test = read_table(folder / files[SCORED]["file"], record)
    intervals = read_list(Path(files[SCORED]["list"]))
    dropped = record["constant_columns"]
    run = benchmark_run(fit, test, intervals, dropped)
    names = [fit.names[k] for k in kept_columns(fit.names, dropped)]
    attack_ids = [a for a, _, _ in intervals]
    bounds = substitute_ranges(fit)
    indices = resample_indices(len(run.incidents))

    entries, flags = [], {}
    for e in config["entries"]:
        if e["system"] == "R0":
            alerts = range_alerts(test.values, {None: bounds})
            per_sensor, columns = range_excess(test.values, bounds), fit.names
        else:
            model = models[e["l1_config"]] if e["system"] == "L1" else fit_b1(run,
                                                                             e["window_hours"])
            alerts = score(model, run) > e["threshold"]
            per_sensor, columns = score(model, run, per_sensor=True), names
        metrics, detected = measure(run, alerts, indices)
        alarms = [{"start": s.isoformat(), "end": t.isoformat(), "attacks": m, "top_column": c}
                  for s, t, m, c in alarm_list(run, alerts, per_sensor, columns, attack_ids)]
        keys = ("system", "rule", "budget", "window_hours", "l1_config", "threshold")
        entries.append({k: e[k] for k in keys}
                       | {"test": metrics, "attacks_found": [a for a, d in zip(attack_ids, detected)
                                                             if d], "alarms": alarms})
        label = "R0" if e["system"] == "R0" else f"{e['system']} v2"
        if e["budget"] in (None, DECIDING_BUDGET):
            flags[label] = (detected, metrics["false_alarms_per_day"])
    comparison = compare_pairs(flags, DECIDING_BUDGET, descriptive=())  # no M3 rule here
    return {
        "attack_ids": attack_ids,
        "n_rows": len(test.stamps),
        "duration_days": run.duration / timedelta(days=1),
        "entries": entries,
        "comparison": {"budget": DECIDING_BUDGET} | comparison,
    }


def summary(result: dict) -> str:
    rows = []
    for e in result["entries"]:
        t, r = e["test"], e["test"]["recall"]
        tops = Counter(a["top_column"] for a in e["alarms"] if not a["attacks"])
        rows.append([e["system"], "-" if e["budget"] is None else f"{e['budget']:g}",
                     "-" if e["window_hours"] is None else str(e["window_hours"]),
                     e["l1_config"] or "-", _n(e["threshold"], 4),
                     f"{t['n_detected']} of {t['n_incidents']}",
                     f"{r['estimate']:.3f} [{r['low']:.3f}, {r['high']:.3f}]",
                     ", ".join(map(str, e["attacks_found"])) or "-",
                     str(t["n_false_alarms"]), _n(t["false_alarms_per_day"]),
                     _n(t["quiet_alert_share"], 4), str(t["n_multi_match"]),
                     ", ".join(f"{c} {n}" for c, n in tops.most_common()) or "-"])
    comparison = [[pair, f"{c['detected'][0]} vs {c['detected'][1]}",
                   f"{c['won']} / {c['lost']}",
                   f"{c['recall_difference']['estimate']:.3f} [{c['recall_difference']['low']:.3f},"
                   f" {c['recall_difference']['high']:.3f}]", c["verdict"]]
                  for pair, c in result["comparison"].items() if isinstance(c, dict)]
    alarms = [[f"{e['system']} {'-' if e['budget'] is None else f'{e['budget']:g}'}",
               a["start"], a["end"], ", ".join(map(str, a["attacks"])) or "false", a["top_column"]]
              for e in result["entries"] for a in e["alarms"]]
    return f"""# M4 BATADAL test evaluation

BATADAL is a public benchmark of simulated data. The 9 entries of `{CONFIG}` (tag
`m4-batadal-frozen`) were fitted on dataset 03 and evaluated once on the test file with
`{result["attack_list"]}`. Generated by `python -m plantmon.evaluation.batadal_test`.

| Item | Value |
|---|---|
| Base commit | `{result["base_commit"]}` (no uncommitted changes outside docs/results) |
| Record | `{result["record"]}`, SHA-256 `{result["record_sha256"]}` (the selection's) |
| Test list | `{result["attack_list"]}`, SHA-256 `{result["attack_list_sha256"]}` |
| Versions | numpy {result["numpy"]}, scikit-learn {result["scikit-learn"]}, threadpoolctl \
{result["threadpoolctl"]} |
| Refusal checks | {"; ".join(result["checks"])} |
| Test file | {result["n_rows"]} rows, {result["duration_days"]:.2f} days, attacks \
{", ".join(map(str, result["attack_ids"]))} |
| Bootstrap | {N_RESAMPLES} resamples of attacks, seed {BOOTSTRAP_SEED}, percentile 95% interval |

## "Beats" (budget {DECIDING_BUDGET:g}, 7 attacks)

Applied mechanically with the rule of the simulator; with 7 attacks it needs at least 3 more
found and none lost. One dataset, no repeat seeds.

{_table("| Pair (X vs Y) | Detected X vs Y | Won / lost by X | Recall difference [95%]"
        " | Verdict |", comparison)}

## Every entry

{_table("| System | Budget | W (h) | L1 config | k | Detected | Recall [95%] | Attacks found"
        " | False alarms | FA/day | Quiet share | Multi | Top column of false alarms |", rows)}

## Every alarm (top contributing column, descriptive only)

{_table("| Entry | Start | End (exclusive) | Attacks | Top column |", alarms)}
"""


def main(record_path: Path = RECORD, folder: Path = FOLDER) -> int:
    try:
        frozen = check_allowed((OUT_JSON, OUT_MD))
        config = json.loads(frozen[CONFIG])
        record = json.loads(Path(record_path).read_text(encoding="utf-8"))
        check_inputs(record, Path(record_path), config, Path(folder))
    except Refused as reason:
        print(f"Refused: {reason}")
        return 1
    commit = _git("rev-parse", "HEAD").stdout.decode().strip()
    files = record["files"]
    fit = read_table(Path(folder) / files["dataset03"]["file"], record)
    run = benchmark_run(fit, fit, [], record["constant_columns"])  # training rows only
    used = sorted({e["l1_config"] for e in config["entries"] if e["system"] == "L1"})
    grid = {c.name: c for c in BL1_GRID}
    fitted = {n: _fit_l1((run, grid[n], config["l1"]["max_epochs"]))[0] for n in used}
    try:
        check_hashes({n: config["l1"]["fits"][n]["weights_sha256"] for n in used},
                     {n: weights_sha256(m) for n, m in fitted.items()}, "BL1")
    except ValueError as reason:
        print(f"Refused: {reason}")
        return 1
    checks = [f"frozen files equal their tags {', '.join(FROZEN)}", "no BATADAL test result",
              "clean working tree", "detector code equal to the last tag", "record hash",
              "every integrity check pass (both lists)", f"{len(used)} L1 weight hashes"]
    print("Every refusal check passed")
    list_path = Path(files[SCORED]["list"])
    result = {
        "simulated": True,
        "benchmark": "BATADAL",
        "numpy": np.__version__,
        "scikit-learn": sklearn.__version__,
        "threadpoolctl": threadpoolctl.__version__,
        "base_commit": commit,
        "frozen_config": CONFIG,
        "record": Path(record_path).as_posix(),
        "record_sha256": sha256_file(record_path),
        "attack_list": list_path.as_posix(),
        "attack_list_sha256": sha256_file(list_path),
        "checks": checks,
        "bootstrap": {"resamples": N_RESAMPLES, "seed": BOOTSTRAP_SEED},
    } | evaluate(config, record, Path(folder), fitted)
    text = summary(result)
    OUT_JSON.write_bytes((json.dumps(result, indent=2) + "\n").encode())
    OUT_MD.write_bytes(text.encode())
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
