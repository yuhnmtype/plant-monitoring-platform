"""D1 around the diagnoser: the training-only check D1-T, the freeze file and the report helper.

docs/specs/m4.md, "D1 design". All data is simulated. Nothing here reads a test split:
- D1-T uses the D-4 copies of seeds 42-46 (the training split, in memory), with the rules (a) gain,
  (b) harm and (c) control fixed in the spec before measuring.
- The freeze fits D1 on the stored training rows of seeds 47-51, the rows the test run reads
  (I36, I39). The loader is asked for the validation split, never the test split.
- d1_report is for the M4 test run; it is only tested here, on hand-made flags.

Run: python -m plantmon.evaluation.d1 profiles/<profile>/profile.yaml d1t|freeze
"""

import hashlib
import json
import math
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from plantmon.core.profile import load_profile
from plantmon.core.store import connect
from plantmon.detect.control_chart import fit_control_chart, score_control_chart, window_samples
from plantmon.diagnose.relations import (
    ATTACK,
    FAULT,
    PERCENTILE,
    WINDOW_SAMPLES,
    Relations,
    diagnose,
    fit_relations,
    relations_sha256,
)
from plantmon.evaluation.bootstrap import Interval, recall_interval, resample_indices
from plantmon.evaluation.diagnostics import (
    D4_B1_HOURS,
    GATE_BLOCK,
    HARM_RATE,
    best_b1,
    d4_incidents,
    gate_outcome,
    gate_rows,
)
from plantmon.evaluation.diagnostics import SEEDS as D1T_SEEDS
from plantmon.evaluation.events import Alarm, merge_alerts, overlaps
from plantmon.evaluation.final_test import check_training_rows, training_rows_sha256
from plantmon.evaluation.validation import _git, load_checked_run
from plantmon.evaluation.validation_m4 import SEEDS as FREEZE_SEEDS
from plantmon.sim.inject import simulate_run
from plantmon.sim.schedule import Incident
from plantmon.sim.signals import simulate, split_bounds, timestamps

FROZEN_PATH = Path("docs/results/m4-d1-frozen.json")
MAX_HARM_SHARE = 0.20  # rule (b): detected faults called "attack"
MAX_CONTROL_SHARE = 0.05  # rule (c): clean spans called "fault"


def profile_pairs(profile: dict) -> tuple[list[str], list[tuple[int, int]]]:
    """Sensor ids in profile order, and every `follows` pair as (source column, follower column)."""
    ids = [s["id"] for s in profile["sensors"]]
    pairs = [(ids.index(s["follows"]["source"]), k)
             for k, s in enumerate(profile["sensors"]) if "follows" in s]
    return ids, pairs


def incident_types(profile: dict) -> dict[str, str]:
    return {c["id"]: c["type"] for c in profile["incident_classes"]}


def rows_between(times: Sequence[datetime], start: datetime, end: datetime) -> np.ndarray:
    """Row numbers with start <= time < end."""
    return np.flatnonzero([start <= t < end for t in times])


def first_alarms(
    times: Sequence[datetime], alerts: Sequence[bool], incidents: Sequence[Incident],
    interval: timedelta,
) -> list[Alarm | None]:
    """The first alarm matching each incident, as evaluate_events picks it; None if undetected."""
    alarms = merge_alerts(times, alerts, interval)
    return [next((a for a in alarms if overlaps(a, i)), None) for i in incidents]


def top_contributor(per_sensor: np.ndarray, rows: Sequence[int]) -> int:
    """Column of the largest per-sensor score at the alarm row with the highest score.

    per_sensor is (n_times, n_sensors) from a detector's per-sensor scores; NaN rows are skipped.
    Ties go to the earlier row, then the lower column. Descriptive only (spec item 7).
    """
    block = np.asarray(per_sensor, dtype=float)[np.asarray(rows, dtype=int)]
    if np.isnan(block).all():
        raise ValueError("no scored row in the alarm")
    filled = np.where(np.isnan(block), -np.inf, block)
    return int(np.argmax(filled[np.argmax(filled.max(axis=1))]))


def d1_report(
    truths: Sequence[str], calls: Sequence[str], n_resamples: int | None = None
) -> dict:
    """Accuracy with its 95% bootstrap interval over incidents, the confusion matrix, and the
    majority-type baseline: the share of the more frequent type in this population.

    The claim holds only if the lower end of the interval is above the baseline (criteria
    section 6).
    """
    if len(truths) != len(calls) or not truths:
        raise ValueError(f"{len(truths)} truths but {len(calls)} calls")
    if not set(truths) | set(calls) <= {FAULT, ATTACK}:
        raise ValueError("truths and calls must be 'fault' or 'attack'")
    correct = [t == c for t, c in zip(truths, calls)]
    kwargs = {} if n_resamples is None else {"n_resamples": n_resamples}
    accuracy: Interval = recall_interval(correct, resample_indices(len(correct), **kwargs))
    counts = Counter(truths)
    baseline = max(counts[FAULT], counts[ATTACK]) / len(truths)
    confusion = {f"{t} called {c}": sum(1 for x, y in zip(truths, calls) if (x, y) == (t, c))
                 for t in (FAULT, ATTACK) for c in (FAULT, ATTACK)}
    return {
        "n": len(truths),
        "accuracy": accuracy.estimate,
        "low": accuracy.low,
        "high": accuracy.high,
        "baseline": baseline,
        "confusion": confusion,
        "claim": accuracy.low > baseline,
    }


def d1t_rules(
    truths: Sequence[str], calls: Sequence[str | None], control_calls: Sequence[str]
) -> dict:
    """Rules (a), (b) and (c) of D1-T, applied mechanically.

    calls is None for an undetected incident. (a) uses the detected incidents only; (b) divides
    the detected faults called "attack" by the detected faults; (c) allows at most
    ceil(5% x spans) clean spans called "fault" (9 of 175, as in the spec).
    """
    detected = [(t, c) for t, c in zip(truths, calls) if c is not None]
    report = d1_report([t for t, _ in detected], [c for _, c in detected])
    faults = [c for t, c in detected if t == FAULT]
    harm = sum(c == ATTACK for c in faults) / len(faults) if faults else 0.0
    control = sum(c == FAULT for c in control_calls)
    control_limit = math.ceil(MAX_CONTROL_SHARE * len(control_calls))
    return {
        "report": report,
        "a_gain": report["claim"],
        "harm_share": harm,
        "b_harm": harm <= MAX_HARM_SHARE,
        "control_faults": control,
        "control_limit": control_limit,
        "c_control": control <= control_limit,
    }


def _d1t_one_seed(job: tuple[str, int]) -> dict:
    profile_path, seed = job
    profile = load_profile(profile_path)
    interval = timedelta(minutes=profile["sampling"]["interval_minutes"])
    ids, pairs = profile_pairs(profile)
    incidents = d4_incidents(profile, seed)
    clean = simulate(profile, seed).reported
    injected = simulate_run(profile, seed, incidents).reported
    clean, injected = (np.column_stack([r[i] for i in ids]) for r in (clean, injected))
    times = timestamps(profile)
    before, block = gate_rows(times, split_bounds(profile)["train"], GATE_BLOCK)
    before_times, block_times = [times[k] for k in before], [times[k] for k in block]
    relations = fit_relations(clean[before], pairs)
    classes = [c["id"] for c in profile["incident_classes"]]
    labels = ["gate"] * len(block)

    outcomes, scores = {}, {}
    for hours in D4_B1_HOURS:
        chart = fit_control_chart(before_times, clean[before], window_samples(hours, interval),
                                  interval, flatness=True)
        clean_scores = score_control_chart(chart, block_times, clean[block], labels)
        scores[hours] = score_control_chart(chart, block_times, injected[block], labels)
        outcomes[hours] = gate_outcome(block_times, clean_scores, scores[hours], incidents,
                                       classes, interval, timedelta(hours=hours), HARM_RATE)
    hours, chosen = best_b1(outcomes)
    alarms = first_alarms(block_times, scores[hours] > chosen.threshold, incidents, interval)
    if [a is not None for a in alarms] != list(chosen.detected):
        raise RuntimeError(f"seed {seed}: first alarms disagree with the detected flags")
    calls = [None if a is None else
             diagnose(relations, injected[block][rows_between(block_times, a.start, a.end)])
             for a in alarms]
    control = [diagnose(relations, clean[block][rows_between(block_times, i.start, i.end)])
               for i in incidents]
    return {"seed": seed, "hours": hours, "k": chosen.threshold, "c": relations.c,
            "incidents": incidents, "calls": calls, "control": control,
            "alarm_rows": [None if a is None else len(rows_between(block_times, a.start, a.end))
                           for a in alarms]}


def d1t_main(profile_path: str) -> dict:
    profile = load_profile(profile_path)
    types = incident_types(profile)
    with ProcessPoolExecutor(len(D1T_SEEDS)) as pool:
        results = list(pool.map(_d1t_one_seed, [(profile_path, s) for s in D1T_SEEDS]))

    print("All data is simulated. D1-T on the D-4 copies of the training splits of seeds"
          f" {D1T_SEEDS[0]}-{D1T_SEEDS[-1]}: gate block = the last {GATE_BLOCK.days} days,"
          f" B1 at {HARM_RATE:g} false alarm per day on the clean block.\n")
    print("| Seed | B1 W | k | c | Detected | Alarm rows (min-max) | Clean spans called fault |")
    print("|---" * 7 + "|")
    for r in results:
        sizes = [n for n in r["alarm_rows"] if n is not None]
        print(f"| {r['seed']} | {r['hours']} h | {r['k']:.4f} | {r['c']:.4f}"
              f" | {len(sizes)} of {len(r['calls'])} | {min(sizes)}-{max(sizes)}"
              f" | {sum(c == FAULT for c in r['control'])} |")

    classes = [c["id"] for c in profile["incident_classes"]]
    pooled = [(i.class_id, c) for r in results for i, c in zip(r["incidents"], r["calls"])]
    print("\nCalls per class, pooled (detected incidents)\n")
    print("| Class | Type | Detected | Called fault | Called attack |\n" + "|---" * 5 + "|")
    for own in classes:
        calls = [c for k, c in pooled if k == own and c is not None]
        print(f"| {own} | {types[own]} | {len(calls)} of {sum(k == own for k, _ in pooled)}"
              f" | {calls.count(FAULT)} | {calls.count(ATTACK)} |")

    rules = d1t_rules([types[k] for k, _ in pooled], [c for _, c in pooled],
                      [c for r in results for c in r["control"]])
    rep = rules["report"]
    print(f"\nDetected: {rep['n']}. Accuracy {rep['accuracy']:.4f}, 95% interval"
          f" [{rep['low']:.4f}, {rep['high']:.4f}], majority-type baseline {rep['baseline']:.4f}.")
    print(f"Confusion: {rep['confusion']}\n")
    print("| Rule | Measured | Limit | Verdict |\n|---|---|---|---|")
    print(f"| (a) Gain | lower end {rep['low']:.4f} | above {rep['baseline']:.4f}"
          f" | {'pass' if rules['a_gain'] else 'FAIL'} |")
    print(f"| (b) Harm | {rules['harm_share']:.4f} | at most {MAX_HARM_SHARE:.2f}"
          f" | {'pass' if rules['b_harm'] else 'FAIL'} |")
    print(f"| (c) Control | {rules['control_faults']} of {sum(len(r['control']) for r in results)}"
          f" | at most {rules['control_limit']} | {'pass' if rules['c_control'] else 'FAIL'} |")
    print("\nWhatever the verdict, D1 is frozen as it is and evaluated once on test (Q7).")
    return rules


def frozen_entry(relations: Relations, sensor_ids: Sequence[str], rows_sha256: str) -> dict:
    """rows_sha256: final_test.training_rows_sha256 of the stored training rows of the fit."""
    return {
        "training_rows_sha256": rows_sha256,
        "pairs": [
            {"source": sensor_ids[s], "follower": sensor_ids[f], "intercept": float(a),
             "slope": float(b), "sigma": float(sigma)}
            for (s, f), a, b, sigma in zip(relations.pairs, relations.intercepts,
                                           relations.slopes, relations.sigmas)
        ],
        "c": relations.c,
        "sha256": relations_sha256(relations),
    }


def freeze_bytes(entries: Mapping[int, dict], commit: str) -> bytes:
    """The freeze file: fixed key order, two-space indent, LF line ends, one final newline."""
    document = {
        "note": "All data is simulated. D1 constants fitted on the training splits only.",
        "spec": "docs/specs/m4.md, D1 design",
        "code_commit": commit,
        "window_samples": [WINDOW_SAMPLES.start, WINDOW_SAMPLES.stop - 1],
        "percentile": PERCENTILE,
        "seeds": {str(seed): entries[seed] for seed in sorted(entries)},
    }
    return (json.dumps(document, indent=2, ensure_ascii=True) + "\n").encode("ascii")


def check_frozen(frozen: Mapping, seed: int, relations: Relations) -> None:
    """Refuse to diagnose when a refit on the training split differs from the freeze file."""
    entry = frozen["seeds"].get(str(seed))
    if entry is None:
        raise ValueError(f"seed {seed} is not in the freeze file")
    if entry["sha256"] != relations_sha256(relations):
        raise ValueError(f"seed {seed}: the refit differs from the freeze file")


def freeze_main(profile_path: str, path: Path = FROZEN_PATH) -> None:
    profile = load_profile(profile_path)
    profile_sha256 = hashlib.sha256(Path(profile_path).read_bytes()).hexdigest()
    ids, pairs = profile_pairs(profile)
    entries = {}
    with connect() as conn:
        for seed in FREEZE_SEEDS:
            run = load_checked_run(conn, profile, profile_sha256, seed)  # scored = validation
            largest = check_training_rows(run, profile)
            rows_sha256 = training_rows_sha256(run.train_values)
            entries[seed] = frozen_entry(fit_relations(run.train_values, pairs), ids, rows_sha256)
            print(f"seed {seed}: stored training rows vs regenerated max |diff| {largest:.3e},"
                  f" rows sha256 {rows_sha256[:16]}, c = {entries[seed]['c']:.4f},"
                  f" constants sha256 {entries[seed]['sha256'][:16]}")
    path.write_bytes(freeze_bytes(entries, _git("rev-parse", "HEAD")))
    print(f"wrote {path}")


if __name__ == "__main__":
    {"d1t": d1t_main, "freeze": freeze_main}[sys.argv[2]](sys.argv[1])
