"""The M4 validation runner: both rules, the L1 order, the frozen config and no test rows.

Database tests run in a throwaway schema and are skipped, visibly, when the database is down.
"""

import contextlib
import csv
import json

import pytest

import plantmon.evaluation.validation as validation
import plantmon.evaluation.validation_m4 as m4
from plantmon.evaluation.thresholds import OperatingPoint

SEED = 42
# The small test run has fewer fit windows than the batch size of 256, so scikit-learn
# clips the batch and warns; the real runs are far larger.
CLIPPED_BATCH = pytest.mark.filterwarnings("ignore:Got `batch_size`:UserWarning")


def point(threshold, recall, per_day=0.0, share=0.0):
    return OperatingPoint(threshold, recall, per_day, int(recall * 4), int(per_day * 4), share)


def test_v2_removes_a_point_over_its_window_cap_and_m3_keeps_it():
    by_window = {
        2: [point(9.0, 0.25, 0.0, 0.01), point(5.0, 0.75, 0.5, 0.30)],
        8: [point(4.0, 0.5, 0.0, 0.10)],
    }
    assert m4.select_for_variant(by_window, 1.0) == (2, by_window[2][1])
    # 0.30 is over the cap of W = 2 h; at W = 8 h the share 0.10 is within its own cap.
    assert m4.select_v2(by_window, 1.0, {2: 0.20, 8: 0.20}) == (8, by_window[8][0])
    assert m4.select_v2(by_window, 1.0, {2: 0.30, 8: 0.20}) == (2, by_window[2][1])  # inclusive


def test_v2_keeps_the_first_crossing_and_the_m3_order_across_windows():
    # Below the crossing at k = 8 the long alarm has recall 1.0 and is never reached.
    by_window = {2: [point(9.0, 0.25), point(8.0, 0.25, 5.0), point(1.0, 1.0, 0.0, 0.01)],
                 8: [point(3.0, 0.25)]}
    assert m4.select_v2(by_window, 1.0, {2: 0.5, 8: 0.5}) == (2, by_window[2][0])


def test_v2_refuses_a_window_without_a_point_within_the_budget():
    with pytest.raises(ValueError, match="W = 8 h"):
        m4.select_v2({8: [point(9.0, 0.5, 5.0)]}, 1.0, {8: 1.0})


@pytest.mark.parametrize(
    ("case", "by_config", "expected"),
    [
        ("higher recall wins", {"L1-a": [point(9.0, 0.25)], "L1-b": [point(1.0, 0.5, 0.75)]},
         "L1-b"),
        ("equal recall: fewer false alarms per day",
         {"L1-a": [point(9.0, 0.5, 0.75)], "L1-b": [point(1.0, 0.5, 0.5)]}, "L1-b"),
        ("equal false alarms too: lower share",
         {"L1-a": [point(9.0, 0.5, 0.5, 0.04)], "L1-b": [point(1.0, 0.5, 0.5, 0.03)]}, "L1-b"),
        ("all equal: the order a to d, whatever k",
         {"L1-c": [point(1.0, 0.5, 0.5, 0.03)], "L1-d": [point(9.0, 0.5, 0.5, 0.03)]}, "L1-c"),
        ("the cap is per configuration",
         {"L1-a": [point(9.0, 0.25), point(1.0, 0.75, 0.5, 0.15)],
          "L1-c": [point(2.0, 0.5, 0.5, 0.15)]}, "L1-c"),
    ],
)
def test_select_l1(case, by_config, expected):
    caps = {"L1-a": 0.10, "L1-b": 0.10, "L1-c": 0.20, "L1-d": 0.20}
    assert m4.select_l1(by_config, 1.0, caps)[0] == expected, case


def test_twenty_nine_entries_go_to_test_and_s1_never():
    systems = [("R0", None)] + [
        (s, b) for s in ("B1", "B1", "L1", "S1", "S1") for b in m4.BUDGETS
    ]
    flags = {seed: [m4.evaluate_on_test(seed, s, b) for s, b in systems] for seed in m4.SEEDS}
    assert len(systems) == 21 and sum(map(sum, flags.values())) == 29
    assert sum(flags[47]) == 13 and all(sum(flags[s]) == 4 for s in (48, 49, 50, 51))
    assert not any(m4.evaluate_on_test(s, "S1", b) for s in m4.SEEDS for b in (None, 1.0))


@pytest.fixture
def m4_stored(stored, monkeypatch):
    conn, run_id, profile, sha = stored
    monkeypatch.setattr(m4, "connect", lambda: contextlib.nullcontext(conn))
    monkeypatch.setattr(m4, "load_profile", lambda _: profile)
    monkeypatch.setattr(m4, "SEEDS", (SEED,))
    return stored


def run_main(monkeypatch, tmp_path, name):
    """Run the whole program in one process with few epochs; return the bytes of the outputs."""
    out = tmp_path / name
    monkeypatch.setattr(m4, "OUT_DIR", out)
    assert m4.main(str(tmp_path / "profile.yaml"), workers=1, max_epochs=3) == 0
    assert (out / "m4-validation.md").exists()
    return [(out / f).read_bytes() for f in ("m4-validation-sweep.csv", "m4-frozen-config.json")]


@CLIPPED_BATCH
def test_the_program_never_requests_or_uses_test_rows_and_is_byte_stable(
    m4_stored, monkeypatch, tmp_path
):
    conn, run_id, _, _ = m4_stored
    requested = []
    for name in ("read_split_bounds", "read_readings", "read_incidents"):
        real = getattr(validation, name)

        def spy(conn, run_id, splits, real=real):
            requested.append(set(splits))
            return real(conn, run_id, splits)

        monkeypatch.setattr(validation, name, spy)
    before = run_main(monkeypatch, tmp_path, "before")
    assert requested == [{"train", "validation"}] * 3
    assert run_main(monkeypatch, tmp_path, "again") == before  # two runs, identical bytes

    # Wreck the test split: the same output shows that nothing of it is used.
    in_test = (
        " run_id = %(run)s AND ts >= (SELECT start_ts FROM run_splits"
        " WHERE run_id = %(run)s AND split = 'test')"
    )
    wrecked = conn.execute(f"UPDATE readings SET value = 1e9 WHERE {in_test}", {"run": run_id})
    removed = conn.execute(
        "DELETE FROM incident_labels WHERE run_id = %s AND split = 'test'", (run_id,)
    )
    assert wrecked.rowcount > 0 and removed.rowcount == 4
    assert run_main(monkeypatch, tmp_path, "after") == before


@CLIPPED_BATCH
def test_the_frozen_config_and_the_log_describe_every_selection(m4_stored, monkeypatch, tmp_path):
    log, frozen = run_main(monkeypatch, tmp_path, "out")
    assert b"\r" not in log + frozen
    config = json.loads(frozen)
    assert list(config) == [
        "simulated", "profile_id", "profile_sha256", "numpy", "scikit-learn", "threadpoolctl",
        "base_commit", "working_tree_dirty", "seeds", "primary_seed", "selection_rules",
        "v2_base_share", "l1", "configs",
    ]
    entries = config["configs"]
    assert len(entries) == 1 + 5 * 4
    keys = ["seed", "system", "rule", "budget", "flatness", "window_hours", "l1_config",
            "threshold", "cap", "weights_sha256", "validation", "evaluate_on_test"]
    assert all(list(e) == keys for e in entries)
    for e in entries:
        assert e["evaluate_on_test"] == (e["system"] != "S1")  # the primary seed: every budget
        assert (e["weights_sha256"] is not None) == (e["system"] == "L1")
        assert (e["cap"] is not None) == (e["rule"] == "v2")
        if e["system"] == "L1":
            assert len(e["weights_sha256"]) == 64 and e["l1_config"].startswith("L1-")
    assert sorted((e["system"], e["rule"]) for e in entries if e["budget"] == 1.0) == [
        ("B1", "m3"), ("B1", "v2"), ("L1", "v2"), ("S1", "m3"), ("S1", "v2"),
    ]

    # Each selected point is a logged row, with the exact threshold, counts and share.
    rows = list(csv.DictReader(log.decode().splitlines()))
    logged = {
        (r["system"], r["window_hours"], r["l1_config"], r["threshold"]): (
            *(int(r[n]) for n in ("n_detected", "n_false_alarms", "n_multi_match")),
            r["quiet_share"],
        )
        for r in rows
    }
    assert len(logged) == len(rows)
    assert {key[:3] for key in logged} == {("R0", "", "")} | {
        (s, str(h), "") for s in ("B1", "S1") for h in (2, 8)
    } | {("L1", str(c.hours), c.name) for c in m4.L1_CONFIGS}
    for e in entries:
        key = ("R0", "", "", "") if e["system"] == "R0" else (
            e["system"], str(e["window_hours"]), e["l1_config"] or "", repr(e["threshold"])
        )
        v = e["validation"]
        assert logged[key] == (v["n_detected"], v["n_false_alarms"], v["n_multi_match"],
                               repr(v["quiet_share"]))


@pytest.mark.parametrize(
    ("check", "sql"),
    [
        ("split bounds", "UPDATE run_splits SET end_ts = end_ts - interval '1 day'"
                         " WHERE run_id = %(run)s AND split = 'validation'"),
        ("finite values", "UPDATE readings SET value = 'NaN' WHERE run_id = %(run)s AND ts ="
                          " (SELECT start_ts FROM run_splits WHERE run_id = %(run)s"
                          " AND split = 'validation')"),
        ("incident counts", "DELETE FROM incident_labels WHERE start_ts ="
                            " (SELECT min(start_ts) FROM incident_labels)"),
    ],
)
def test_a_broken_run_is_refused_before_any_sweep(m4_stored, monkeypatch, tmp_path, check, sql):
    conn, run_id, _, _ = m4_stored
    assert conn.execute(sql, {"run": run_id}).rowcount > 0

    def no_sweep(*_):
        raise AssertionError("a sweep started before the integrity gate passed")

    monkeypatch.setattr(m4, "sweep_seed", no_sweep)
    monkeypatch.setattr(m4, "OUT_DIR", tmp_path / "out")
    with pytest.raises(ValueError, match=check):
        m4.main(str(tmp_path / "profile.yaml"), workers=1)
    assert not (tmp_path / "out").exists()
