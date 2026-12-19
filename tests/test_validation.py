"""The validation runner: integrity gate, selection per variant, and no access to the test split.

Database tests run in a throwaway schema and are skipped, visibly, when the database is down.
"""

import contextlib
import csv
import hashlib
import json
from dataclasses import replace

import pytest

import plantmon.evaluation.validation as validation
from plantmon.core.migrate import migrate
from plantmon.core.store import replace_run
from plantmon.evaluation.thresholds import OperatingPoint
from plantmon.sim.schedule import generate_schedule
from plantmon.sim.signals import simulate, split_bounds, timestamps

SEED = 42


def point(threshold, recall, per_day=0.0):
    return OperatingPoint(threshold, recall, per_day, int(recall * 4), int(per_day * 4))


@pytest.mark.parametrize(
    ("case", "by_window", "expected"),
    [
        ("higher recall wins", {2: [point(9.0, 0.25)], 8: [point(1.0, 0.5)]}, (8, 1.0)),
        ("equal recall: larger k", {2: [point(3.0, 0.5)], 8: [point(4.0, 0.5)]}, (8, 4.0)),
        ("equal k too: shorter W", {8: [point(3.0, 0.5)], 2: [point(3.0, 0.5)]}, (2, 3.0)),
        (
            "the stop is applied per window",  # pooled, the crossing at W = 2 h would hide 8 h
            {2: [point(9.0, 0.0), point(8.0, 0.25, 5.0)], 8: [point(1.0, 0.5, 1.0)]},
            (8, 1.0),
        ),
    ],
)
def test_select_for_variant(case, by_window, expected):
    hours, chosen = validation.select_for_variant(by_window, 1.0)
    assert (hours, chosen.threshold) == expected, case


def test_a_window_without_a_point_within_the_budget_is_refused():
    with pytest.raises(ValueError, match="W = 2 h"):
        validation.select_for_variant({2: [point(9.0, 0.5, 5.0)]}, 1.0)


@pytest.fixture
def stored(db, profile, tmp_path, monkeypatch):
    """One stored run that the runner accepts. Returns (connection, run id, profile, hash)."""
    profile["sampling"]["interval_minutes"] = 30  # 2 h must hold at least 3 samples
    profile["incident_schedule"]["boundary_margin_hours"] = 48
    del profile["context"]
    del profile["sensors"][0]["signal"]["state_offset"]
    path = tmp_path / "profile.yaml"
    path.write_text("stands in for the profile file\n", encoding="utf-8")
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    migrate(db)
    run_id = replace_run(
        db, profile, sha, SEED, timestamps(profile), simulate(profile, SEED).reported, None,
        generate_schedule(profile, SEED), split_bounds(profile),
    )
    monkeypatch.setattr(validation, "connect", lambda: contextlib.nullcontext(db))
    monkeypatch.setattr(validation, "load_profile", lambda _: profile)
    monkeypatch.setattr(validation, "SEEDS", (SEED,))
    return db, run_id, profile, sha


def run_main(monkeypatch, tmp_path, name):
    """Run the whole program and return the bytes of the sweep log and the frozen config."""
    out = tmp_path / name
    monkeypatch.setattr(validation, "OUT_DIR", out)
    assert validation.main(str(tmp_path / "profile.yaml")) == 0
    assert (out / "m3b-validation.md").exists()
    return [(out / f).read_bytes() for f in ("m3b-validation-sweep.csv", "m3-frozen-config.json")]


VALIDATION_ROW = (
    "run_id = %(run)s AND sensor_id = 's1' AND ts = (SELECT start_ts + interval '5 hours'"
    " FROM run_splits WHERE run_id = %(run)s AND split = 'validation')"
)


@pytest.mark.parametrize(
    ("check", "sql"),
    [
        ("split bounds", "UPDATE run_splits SET end_ts = end_ts - interval '1 day'"
                         " WHERE run_id = %(run)s AND split = 'validation'"),
        ("sensors", "DELETE FROM sensors WHERE run_id = %(run)s AND id = 's2'"),
        ("sensors", "DELETE FROM readings WHERE run_id = %(run)s AND sensor_id = 's2'"
                    " AND ts < (SELECT end_ts FROM run_splits"
                    " WHERE run_id = %(run)s AND split = 'train')"),
        ("sensors", "INSERT INTO sensors SELECT run_id, 's9', asset, kind, unit, nominal_low,"
                    " nominal_high FROM sensors WHERE run_id = %(run)s AND id = 's1'"),
        ("time grid", f"DELETE FROM readings WHERE {VALIDATION_ROW}"),
        ("time grid", f"UPDATE readings SET ts = ts + interval '1 minute' WHERE {VALIDATION_ROW}"),
        ("finite values", f"UPDATE readings SET value = 'NaN' WHERE {VALIDATION_ROW}"),
        ("finite values", f"UPDATE readings SET value = 'Infinity' WHERE {VALIDATION_ROW}"),
        ("incident counts", "DELETE FROM incident_labels WHERE start_ts ="
                            " (SELECT min(start_ts) FROM incident_labels)"),
        ("incident counts", "INSERT INTO incident_labels"
                            " SELECT run_id, start_ts + interval '5 days',"
                            " start_ts + interval '5 days 3 hours', 'c1', 'fault', 'train'"
                            " FROM run_splits WHERE run_id = %(run)s AND split = 'train'"),
    ],
)
def test_the_gate_refuses_a_broken_run(stored, check, sql):
    conn, run_id, profile, sha = stored
    validation.load_checked_run(conn, profile, sha, SEED)  # the run is fine before the change
    assert conn.execute(sql, {"run": run_id}).rowcount > 0
    with pytest.raises(ValueError, match=check):
        validation.load_checked_run(conn, profile, sha, SEED)


def test_a_missing_run_and_a_profile_with_states_are_refused(stored):
    conn, _, profile, sha = stored
    with pytest.raises(ValueError, match="no stored run"):
        validation.load_checked_run(conn, profile, sha, 43)
    with pytest.raises(ValueError, match="states"):
        validation.load_checked_run(conn, profile | {"context": {}}, sha, SEED)


def test_the_program_never_requests_or_uses_test_rows(stored, monkeypatch, tmp_path):
    conn, run_id, _, _ = stored
    requested = []
    for name in ("read_split_bounds", "read_readings", "read_incidents"):
        real = getattr(validation, name)

        def spy(conn, run_id, splits, real=real):
            requested.append(set(splits))
            return real(conn, run_id, splits)

        monkeypatch.setattr(validation, name, spy)
    before = run_main(monkeypatch, tmp_path, "before")
    assert requested == [{"train", "validation"}] * 3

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


def test_the_files_describe_every_configuration(stored, monkeypatch, tmp_path):
    log, frozen = run_main(monkeypatch, tmp_path, "out")
    assert b"\r" not in log + frozen

    configs = json.loads(frozen)["configs"]
    assert len(configs) == 1 + 3 * 4
    assert all(c["evaluate_on_test"] for c in configs)  # the primary seed: every budget
    for c in configs:
        if c["variant"] != "R0":
            flatness, windows = validation.VARIANTS[c["variant"]]
            assert c["flatness"] == flatness and c["window_hours"] in windows

    # Each selected point is a logged row, with the exact threshold and the same counts.
    rows = list(csv.DictReader(log.decode().splitlines()))
    logged = {
        (r["variant"], r["window_hours"], r["threshold"]): tuple(
            int(r[n]) for n in ("n_detected", "n_false_alarms", "n_multi_match")
        )
        for r in rows
    }
    assert len(logged) == len(rows)
    assert {(v, str(h)) for v, (_, windows) in validation.VARIANTS.items() for h in windows} | {
        ("R0", "")
    } == {key[:2] for key in logged}
    for c in configs:
        key = (
            ("R0", "", "") if c["variant"] == "R0"
            else (c["variant"], str(c["window_hours"]), repr(c["threshold"]))
        )
        v = c["validation"]
        assert logged[key] == (v["n_detected"], v["n_false_alarms"], v["n_multi_match"])


def test_only_the_primary_seed_takes_every_budget_to_test(stored):
    conn, _, profile, sha = stored
    run = validation.load_checked_run(conn, profile, sha, SEED)
    flags = {}
    for seed in (42, 43):
        validation_run = replace(run, seed=seed)
        flags[seed] = [
            validation._config(validation_run, "B1", True, 2, b, 1.0, (0, 0, 0))["evaluate_on_test"]
            for b in (None, *validation.BUDGETS)
        ]
    assert flags == {42: [True] * 5, 43: [True, False, False, True, False]}
