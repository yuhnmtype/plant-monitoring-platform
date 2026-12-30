"""The single M4 test run on seeds 47-51 (docs/specs/m4.md, must item 6, D1 design).

It refuses to run unless the three frozen files equal their tagged versions, no M4 test result
exists or was ever committed, the working tree is clean, the detector and metric code equal the
last frozen tag, the stored training rows hash to the D1 freeze, every L1 refit reproduces its
frozen weight hash and every D1 refit reproduces its frozen constants hash. Every check runs
before any test score. Only the training and test splits are read. All data is simulated.

Run (in the test container): python -m plantmon.evaluation.final_test_m4 profiles/<p>/profile.yaml
"""

import hashlib
import json
import statistics
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from pathlib import Path

import numpy as np
import sklearn
import threadpoolctl

from plantmon.core.profile import load_profile
from plantmon.core.store import connect
from plantmon.detect.autoencoder import L1_GRID, fit_autoencoder, score_autoencoder, weights_sha256
from plantmon.detect.control_chart import fit_control_chart, score_control_chart, window_samples
from plantmon.detect.ranges import range_alerts, range_excess
from plantmon.diagnose.relations import diagnose, fit_relations
from plantmon.evaluation.bootstrap import (
    BOOTSTRAP_SEED,
    N_RESAMPLES,
    beats,
    paired_difference,
    resample_indices,
)
from plantmon.evaluation.d1 import (
    check_frozen,
    d1_report,
    first_alarms,
    profile_pairs,
    rows_between,
    top_contributor,
)
from plantmon.evaluation.events import merge_alerts, overlaps
from plantmon.evaluation.final_test import Refused, _git, check_training_rows, measure
from plantmon.evaluation.validation import RunData, load_checked_run
from plantmon.evaluation.validation_m4 import L1_RANDOM_STATE, PRIMARY_BUDGET, SEEDS

FROZEN = {  # tag -> file that must equal its version in the tag
    "m4-thresholds-frozen": "docs/results/m4-frozen-config.json",
    "m4-d1-frozen": "docs/results/m4-d1-frozen.json",
    "m4-batadal-frozen": "docs/results/m4-batadal-frozen-config.json",
}
CONFIG, D1_FROZEN = FROZEN["m4-thresholds-frozen"], FROZEN["m4-d1-frozen"]
# The per-sensor scores (item 7) changed detect/ after m4-thresholds-frozen with the ordinary
# scores unchanged; the last tag holds the code every freeze was made with (I55).
CODE_TAG = "m4-batadal-frozen"
FROZEN_CODE = (
    "src/plantmon/detect",
    "src/plantmon/diagnose",
    "src/plantmon/evaluation/events.py",
    "src/plantmon/evaluation/points.py",
    "src/plantmon/evaluation/bootstrap.py",
    "src/plantmon/evaluation/thresholds.py",
)
OUT_JSON = Path("docs/results/m4-test.json")
OUT_MD = Path("docs/results/m4-test.md")
PAIRS = (("L1 v2", "B1 v2"), ("L1 v2", "R0"), ("B1 v2", "R0"))  # "beats", both directions
DESCRIPTIVE_PAIRS = (("L1 v2", "B1 m3"),)


def check_allowed(outputs: Sequence[Path]) -> dict[str, bytes]:
    """Return the frozen files' bytes, or raise Refused. Reads no data."""
    frozen = {}
    for tag, path in FROZEN.items():
        if _git("rev-parse", "--verify", "--quiet", f"refs/tags/{tag}^{{commit}}").returncode:
            raise Refused(f"the tag {tag} does not exist")
        tagged = _git("show", f"{tag}:{path}")
        if tagged.returncode or not Path(path).exists() or Path(path).read_bytes() != tagged.stdout:
            raise Refused(f"{path} differs from its version in the tag {tag}")
        frozen[path] = tagged.stdout
    existing = [str(p) for p in outputs if p.exists()]
    if existing:
        raise Refused(f"a test result already exists ({', '.join(existing)}); test runs once")
    history = _git("log", "--all", "--format=%H", "--", *(p.as_posix() for p in outputs))
    if history.returncode or history.stdout.strip():
        raise Refused("a test result was committed before; test runs once")
    status = _git("status", "--porcelain", "--", ".", ":(exclude)docs/results")
    if status.returncode or status.stdout.strip():
        raise Refused(f"uncommitted changes (working_tree_dirty):\n{status.stdout.decode()}")
    if _git("diff", "--quiet", CODE_TAG, "--", *FROZEN_CODE).returncode:
        raise Refused(f"the detector, diagnoser or metric code changed since the tag {CODE_TAG}")
    return frozen


def check_hashes(expected: Mapping, refitted: Mapping, what: str) -> None:
    """Refuse unless every refit reproduces its frozen hash exactly."""
    if set(expected) != set(refitted):
        raise ValueError(f"{what}: refitted {sorted(refitted)} but frozen {sorted(expected)}")
    differ = sorted(k for k in expected if expected[k] != refitted[k])
    if differ:
        raise ValueError(f"{what}: the refit differs from the frozen hash for {differ}")


def name(entry: Mapping) -> str:
    return "R0" if entry["system"] == "R0" else f"{entry['system']} {entry['rule']}"


def compare(flags: Mapping[str, tuple[list[bool], float]], budget: float,
            descriptive: Sequence[tuple[str, str]] = DESCRIPTIVE_PAIRS) -> dict:
    """Paired recall difference and the "beats" label for every pair, both directions; the
    descriptive pairs get the difference only.

    flags: system -> (detected flag per incident, false alarms per day).
    """
    out = {}
    n = len(next(iter(flags.values()))[0])
    indices = resample_indices(n)
    for x, y in PAIRS + tuple((b, a) for a, b in PAIRS) + tuple(descriptive):
        difference = paired_difference(flags[x][0], flags[y][0], indices)
        out[f"{x} vs {y}"] = {
            "detected": [sum(flags[x][0]), sum(flags[y][0])],
            "won": sum(a and not b for a, b in zip(flags[x][0], flags[y][0])),
            "lost": sum(b and not a for a, b in zip(flags[x][0], flags[y][0])),
            "recall_difference": asdict(difference),
            "verdict": (None if (x, y) in descriptive
                        else beats(difference, flags[x][1], flags[y][1], budget)),
        }
    return out


def alarms_of(times, alerts, incidents, interval, per_sensor, sensor_ids) -> list[dict]:
    """Every alarm with the incidents it overlaps and its top contributing sensor (item 7)."""
    out = []
    for alarm in merge_alerts(times, alerts, interval):
        matched = [k for k, i in enumerate(incidents) if overlaps(alarm, i)]
        rows = rows_between(times, alarm.start, alarm.end)
        out.append({"start": alarm.start.isoformat(), "end": alarm.end.isoformat(),
                    "incidents": matched,
                    "top_sensor": sensor_ids[top_contributor(per_sensor, rows)]})
    return out


def _fit_l1(job: tuple[RunData, str]):
    run, config_name = job
    config = next(c for c in L1_GRID if c.name == config_name)
    return fit_autoencoder(run.train_times, run.train_values, config, run.interval,
                           L1_RANDOM_STATE)


def scores_for(entry: dict, run: RunData, models: Mapping) -> tuple[np.ndarray, np.ndarray]:
    """Alerts and per-sensor scores of one frozen entry on the test split."""
    split = ["scored"] * len(run.times)
    if entry["system"] == "R0":
        return range_alerts(run.values, {None: run.ranges}), range_excess(run.values, run.ranges)
    if entry["system"] == "L1":
        model = models[run.seed, entry["l1_config"]]
        score = score_autoencoder(model, run.times, run.values, split)
        return score > entry["threshold"], score_autoencoder(model, run.times, run.values,
                                                             split, per_sensor=True)
    chart = fit_control_chart(run.train_times, run.train_values,
                              window_samples(entry["window_hours"], run.interval), run.interval,
                              entry["flatness"])
    score = score_control_chart(chart, run.times, run.values, split)
    return score > entry["threshold"], score_control_chart(chart, run.times, run.values, split,
                                                           per_sensor=True)


def d1_section(calls: Mapping[int, tuple[list[str], list[str]]], primary: int) -> dict:
    """Pooled D1 over the given seeds (decides) and the primary seed alone (descriptive)."""
    truths = [t for seed in calls for t in calls[seed][0]]
    made = [c for seed in calls for c in calls[seed][1]]
    return {"pooled": d1_report(truths, made), "primary_seed": d1_report(*calls[primary])}


def _mean_sd(values: list[float]) -> dict:
    return {"mean": statistics.mean(values), "sd": statistics.stdev(values)}


def evaluate(config: dict, runs: Mapping[int, RunData], models: Mapping, relations: Mapping,
             sensor_ids: Sequence[str]) -> dict:
    entries, flags, alerts_by = [], {}, {}
    for entry in (c for c in config["configs"] if c["evaluate_on_test"]):
        run = runs[entry["seed"]]
        alerts, per_sensor = scores_for(entry, run, models)
        metrics, detected = measure(run, alerts, resample_indices(len(run.incidents)))
        keys = ("seed", "system", "rule", "budget", "flatness", "window_hours", "l1_config",
                "threshold")
        entries.append({k: entry[k] for k in keys} | {"test": metrics} | {
            "alarms": alarms_of(run.times, alerts, run.incidents, run.interval, per_sensor,
                                sensor_ids)})
        flags[entry["seed"], name(entry), entry["budget"]] = (detected,
                                                              metrics["false_alarms_per_day"])
        alerts_by[entry["seed"], name(entry), entry["budget"]] = alerts

    primary = SEEDS[0]
    at_primary = {n: flags[primary, n, None if n == "R0" else PRIMARY_BUDGET]
                  for n in ("R0", "B1 m3", "B1 v2", "L1 v2")}
    repeats = {}
    for system in at_primary:
        rows = [e["test"] for e in entries if e["seed"] != primary and name(e) == system
                and e["budget"] in (None, PRIMARY_BUDGET)]
        repeats[system] = {key: _mean_sd([r[key]["estimate"] if key == "recall" else r[key]
                                          for r in rows])
                           for key in ("recall", "false_alarms_per_day", "quiet_alert_share")}

    d1 = {}
    for system in ("B1 v2", "L1 v2"):  # B1 v2 decides (Q6); L1 v2 is descriptive
        calls, per_class = {}, Counter()
        for seed, run in runs.items():
            alarms = first_alarms(run.times, alerts_by[seed, system, PRIMARY_BUDGET],
                                  run.incidents, run.interval)
            if [a is not None for a in alarms] != flags[seed, system, PRIMARY_BUDGET][0]:
                raise RuntimeError(f"seed {seed}, {system}: first alarms disagree with detection")
            found = [(i, a) for i, a in zip(run.incidents, alarms) if a is not None]
            made = [diagnose(relations[seed], run.values[rows_between(run.times, a.start, a.end)])
                    for _, a in found]
            calls[seed] = ([i.incident_type for i, _ in found], made)
            per_class.update((i.class_id, c) for (i, _), c in zip(found, made))
        d1[system] = d1_section(calls, primary) | {
            "per_class": [[cls, call, n] for (cls, call), n in sorted(per_class.items())]}

    return {
        "entries": entries,
        "comparison": {"seed": primary, "budget": PRIMARY_BUDGET}
        | compare(at_primary, PRIMARY_BUDGET),
        "repeat_seeds": {"seeds": [s for s in runs if s != primary], "budget": PRIMARY_BUDGET}
        | repeats,
        "d1": {"decides": "B1 v2", "budget": PRIMARY_BUDGET} | d1,
    }


def _n(value: float | None, digits: int = 3) -> str:
    return "-" if value is None else f"{value:.{digits}f}"


def _table(header: str, rows: list[list[str]]) -> str:
    lines = [header, "|---" * (header.count("|") - 1) + "|"]
    return "\n".join(lines + [f"| {' | '.join(row)} |" for row in rows])


def false_alarm_tops(entry: dict) -> str:
    tops = Counter(a["top_sensor"] for a in entry["alarms"] if not a["incidents"])
    return ", ".join(f"{s} {n}" for s, n in tops.most_common()) or "-"


def summary(result: dict) -> str:
    detection = []
    for e in result["entries"]:
        t, r = e["test"], e["test"]["recall"]
        budget = "-" if e["budget"] is None else f"{e['budget']:g}"
        detection.append([str(e["seed"]), name(e), budget,
                          "-" if e["window_hours"] is None else str(e["window_hours"]),
                          e["l1_config"] or "-", _n(e["threshold"], 4),
                          f"{t['n_detected']} of {t['n_incidents']}",
                          f"{r['estimate']:.3f} [{r['low']:.3f}, {r['high']:.3f}]",
                          _n(t["false_alarms_per_day"]), _n(t["quiet_alert_share"], 4),
                          str(t["n_multi_match"]), false_alarm_tops(e)])
    comparison = [[pair, f"{c['detected'][0]} vs {c['detected'][1]}",
                   f"{c['won']} / {c['lost']}",
                   f"{c['recall_difference']['estimate']:.3f} [{c['recall_difference']['low']:.3f},"
                   f" {c['recall_difference']['high']:.3f}]", c["verdict"] or "descriptive"]
                  for pair, c in result["comparison"].items() if isinstance(c, dict)]
    rep = result["repeat_seeds"]
    spread = [[s, *(f"{rep[s][k]['mean']:.3f} ({rep[s][k]['sd']:.3f})"
                    for k in ("recall", "false_alarms_per_day", "quiet_alert_share"))]
              for s in ("R0", "B1 m3", "B1 v2", "L1 v2")]
    d1_rows, classes = [], []
    for system in ("B1 v2", "L1 v2"):
        for scope in ("pooled", "primary_seed"):
            d = result["d1"][system][scope]
            d1_rows.append([system, "seeds 47-51 pooled" if scope == "pooled" else "seed 47",
                            str(d["n"]), f"{d['accuracy']:.3f} [{d['low']:.3f}, {d['high']:.3f}]",
                            f"{d['baseline']:.3f}",
                            ", ".join(f"{k} {v}" for k, v in d["confusion"].items()),
                            ("yes" if d["claim"] else "no")
                            if (system, scope) == ("B1 v2", "pooled") else "descriptive"])
        classes += [[system, cls, call, str(n)]
                    for cls, call, n in result["d1"][system]["per_class"]]
    runs = ", ".join(f"seed {seed}: {run_id}" for seed, run_id in result["run_ids"].items())
    checks = "; ".join(f"seed {s}: max diff {d:.3e}" for s, d in result["training_rows"].items())
    return f"""# M4 test run (must item 6, D1)

All data is simulated. The test split of seeds 47-51 was evaluated once, at the frozen entries of
`{CONFIG}` (tag `m4-thresholds-frozen`), with D1 frozen in `{D1_FROZEN}` (tag `m4-d1-frozen`).
Generated by `python -m plantmon.evaluation.final_test_m4`.

| Item | Value |
|---|---|
| Base commit | `{result["base_commit"]}` (no uncommitted changes outside docs/results) |
| Profile | `{result["profile_id"]}`, SHA-256 `{result["profile_sha256"]}` |
| Run ids (local database) | {runs} |
| Versions | numpy {result["numpy"]}, scikit-learn {result["scikit-learn"]}, threadpoolctl \
{result["threadpoolctl"]} |
| Refusal checks | {"; ".join(result["checks"])} |
| Training rows | SHA-256 equal to the D1 freeze; regenerated rows: {checks} |
| Bootstrap | {N_RESAMPLES} resamples of incidents, seed {BOOTSTRAP_SEED}, percentile 95% interval |
| Entries | {len(result["entries"])} |

## "Beats" (seed {result["comparison"]["seed"]}, budget {PRIMARY_BUDGET:g})

Applied mechanically: the lower end of the paired interval above 0, and false alarms per day no
higher than the other system's or the budget. L1 against B1 under the M3 rule is descriptive.

{_table("| Pair (X vs Y) | Detected X vs Y | Won / lost by X | Recall difference [95%]"
        " | Verdict |", comparison)}

## Repeat seeds {", ".join(map(str, rep["seeds"]))} (budget {PRIMARY_BUDGET:g}, mean (sd))

{_table("| System | Recall | FA/day | Quiet share |", spread)}

## D1, fault versus attack (detected incidents at budget {PRIMARY_BUDGET:g})

B1 v2 pooled over seeds 47-51 decides (Q6): the claim holds only if the lower end is above the
majority-type baseline. Seed 47 alone and L1 v2 are descriptive.

{_table("| Alarms of | Population | n | Accuracy [95%] | Baseline | Confusion | Claim |", d1_rows)}

{_table("| Alarms of | Class | Called | Count |", classes)}

## Every entry

Quiet share = share of the timestamps outside every incident that raise an alert. Multi = alarms
matching more than one incident. The top sensors of the false alarms are descriptive (item 7);
every alarm with its top sensor is in `{OUT_JSON.as_posix()}`.

{_table("| Seed | System | Budget | W (h) | L1 config | k | Detected | Recall [95%] | FA/day"
        " | Quiet share | Multi | Top sensor of false alarms |", detection)}
"""


def main(profile_path: str) -> int:
    path = Path(profile_path)
    profile = load_profile(path)
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    try:
        frozen = check_allowed((OUT_JSON, OUT_MD))
        config, d1_frozen = json.loads(frozen[CONFIG]), json.loads(frozen[D1_FROZEN])
        if config["profile_sha256"] != sha:
            raise Refused("the profile file is not the one the thresholds were chosen on")
    except Refused as reason:
        print(f"Refused: {reason}")
        return 1
    commit = _git("rev-parse", "HEAD").stdout.decode().strip()
    checks = [f"frozen files equal the tags {', '.join(FROZEN)}", "no M4 test result",
              "clean working tree", f"code equal to {CODE_TAG}", "profile hash"]
    sensor_ids, pairs = profile_pairs(profile)
    test_entries = [c for c in config["configs"] if c["evaluate_on_test"]]
    try:
        with connect() as conn:
            runs = {seed: load_checked_run(conn, profile, sha, seed, "test") for seed in SEEDS}
        rows = {seed: check_training_rows(run, profile,
                                          d1_frozen["seeds"][str(seed)]["training_rows_sha256"])
                for seed, run in runs.items()}
        relations = {seed: fit_relations(run.train_values, pairs) for seed, run in runs.items()}
        for seed, rel in relations.items():
            check_frozen(d1_frozen, seed, rel)
        expected = {(e["seed"], e["l1_config"]): e["weights_sha256"]
                    for e in test_entries if e["system"] == "L1"}
        jobs = sorted(expected)
        with ProcessPoolExecutor(len(jobs)) as pool:  # one BLAS thread per fit (I27)
            fitted = dict(zip(jobs, pool.map(_fit_l1, [(runs[s], c) for s, c in jobs])))
        check_hashes(expected, {k: weights_sha256(m) for k, m in fitted.items()}, "L1")
    except ValueError as reason:
        print(f"Refused: {reason}")
        return 1
    checks += ["integrity gate (training and test)", "training rows hash", "D1 constants hash",
               f"{len(jobs)} L1 weight hashes"]
    for seed, largest in rows.items():
        print(f"seed {seed}: training rows hash equal, regenerated max |diff| {largest:.3e}")
    print(f"Every refusal check passed ({len(jobs)} L1 refits, {len(relations)} D1 refits)")

    result = {
        "simulated": True,
        "profile_id": config["profile_id"],
        "profile_sha256": sha,
        "numpy": np.__version__,
        "scikit-learn": sklearn.__version__,
        "threadpoolctl": threadpoolctl.__version__,
        "base_commit": commit,
        "frozen_tags": dict(FROZEN),
        "checks": checks,
        "run_ids": {str(seed): run.run_id for seed, run in runs.items()},
        "training_rows": {str(seed): largest for seed, largest in rows.items()},
        "bootstrap": {"resamples": N_RESAMPLES, "seed": BOOTSTRAP_SEED},
    } | evaluate(config, runs, fitted, relations, sensor_ids)
    text = summary(result)  # rendered first, so a formatting error leaves no half-written result
    OUT_JSON.write_bytes((json.dumps(result, indent=2) + "\n").encode())
    OUT_MD.write_bytes(text.encode())
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
