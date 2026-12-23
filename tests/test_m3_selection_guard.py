"""Regression guard: the default rule still rebuilds the 65 committed M3 selections.

Reads the committed sweep log and frozen config of M3 (docs/results), never the database. Rule v2
is an option of select_threshold, so this shows that adding it left the M3 rule unchanged.
"""

import csv
import hashlib
import json
from collections import defaultdict
from datetime import timedelta
from pathlib import Path

from plantmon.core.profile import load_profile
from plantmon.evaluation.diagnostics import BUDGETS
from plantmon.evaluation.thresholds import OperatingPoint
from plantmon.evaluation.validation import select_for_variant
from plantmon.sim.signals import split_bounds

RESULTS = Path("docs/results")


def frozen_profile(sha256: str) -> dict:
    """The profile file the M3 thresholds were chosen on, found by its hash."""
    (path,) = [
        p for p in Path("profiles").glob("*/profile.yaml")
        if hashlib.sha256(p.read_bytes()).hexdigest() == sha256
    ]
    return load_profile(path)


def test_the_default_rule_rebuilds_every_m3_selection():
    config = json.loads((RESULTS / "m3-frozen-config.json").read_text(encoding="utf-8"))
    low, high = split_bounds(frozen_profile(config["profile_sha256"]))["validation"]
    days = (high - low) / timedelta(days=1)
    with (RESULTS / "m3b-validation-sweep.csv").open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    assert list(rows[0]) == [
        "seed", "variant", "window_hours", "threshold", "n_detected", "n_false_alarms",
        "n_multi_match",
    ]

    logs = defaultdict(lambda: defaultdict(list))  # (seed, variant) -> hours -> [(point, multi)]
    r0 = {}
    for row in rows:
        seed, variant = int(row["seed"]), row["variant"]
        counts = (int(row["n_detected"]), int(row["n_false_alarms"]), int(row["n_multi_match"]))
        if variant == "R0":
            r0[seed] = counts
            continue
        point = OperatingPoint(
            float(row["threshold"]),
            counts[0] / 35,  # every validation split holds 35 incidents (checked below)
            counts[1] / days,
            counts[0],
            counts[1],
        )
        logs[seed, variant][int(row["window_hours"])].append((point, counts[2]))

    assert len(config["configs"]) == 65
    rebuilt = 0
    for c in config["configs"]:
        v = c["validation"]
        assert v["n_incidents"] == 35
        expected = (v["n_detected"], v["n_false_alarms"], v["n_multi_match"])
        if c["variant"] == "R0":
            assert r0[c["seed"]] == expected
            continue
        assert c["budget"] in BUDGETS
        windows = logs[c["seed"], c["variant"]]
        hours, point = select_for_variant(
            {h: [p for p, _ in log] for h, log in windows.items()}, c["budget"]
        )
        multi = {p.threshold: n for p, n in windows[hours]}[point.threshold]
        assert (hours, point.threshold) == (c["window_hours"], c["threshold"]), c
        assert (point.n_detected, point.n_false_alarms, multi) == expected, c
        rebuilt += 1
    assert rebuilt == 60 and len(r0) == 5
