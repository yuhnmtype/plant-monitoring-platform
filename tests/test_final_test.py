"""The one test run: refusals, splits requested, output files and metrics, on synthetic data.

Every program run happens in a temporary git repository, never in this one.
"""

import contextlib
import json
import subprocess
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

import plantmon.evaluation.final_test as final_test
import plantmon.evaluation.validation as validation
from plantmon.core.store import replace_run
from plantmon.evaluation.bootstrap import resample_indices
from plantmon.sim.schedule import Incident, generate_schedule
from plantmon.sim.signals import simulate, split_bounds, timestamps

SHA = "a" * 64


def git(*args):
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run(["git", *identity, *args], check=True, capture_output=True)


def entry(seed, variant, budget, hours=2, threshold=3.5, on_test=True):
    r0 = variant == "R0"
    return {
        "seed": seed,
        "variant": variant,
        "flatness": None if r0 else variant != "S1",
        "window_hours": None if r0 else hours,
        "budget": None if r0 else budget,
        "threshold": None if r0 else threshold,
        "evaluate_on_test": on_test,
    }


@pytest.fixture
def frozen_repo(tmp_path, monkeypatch):
    """Build a repository with a tagged frozen config and make it the working directory."""

    def build(sha=SHA, configs=()):
        root = tmp_path / "repo"
        (root / "docs/results").mkdir(parents=True)
        (root / "src/plantmon/detect").mkdir(parents=True)
        (root / "src/plantmon/detect/code.py").write_text("x = 1\n")
        (root / "README.md").write_text("readme\n")
        config = {"profile_id": "p", "profile_sha256": sha, "configs": list(configs)}
        (root / final_test.CONFIG).write_bytes(json.dumps(config).encode())
        monkeypatch.chdir(root)
        git("init", "-q")
        git("config", "core.autocrlf", "false")
        git("add", ".")
        git("commit", "-qm", "frozen")
        git("tag", "-a", final_test.TAG, "-m", "frozen")
        return root

    return build


def test_an_untouched_repository_is_allowed_and_results_and_readme_may_change(frozen_repo):
    root = frozen_repo()
    (root / "README.md").write_text("changed\n")
    (root / "docs/results/other.md").write_text("new\n")
    config, commit = final_test.check_allowed(SHA)
    assert config["profile_sha256"] == SHA and len(commit) == 40


def edit_code_and_commit(root):
    (root / "src/plantmon/detect/code.py").write_text("x = 2\n")
    git("commit", "-qam", "detector change")


def commit_and_delete_the_result(root):
    (root / final_test.OUT_MD).write_text("done")
    git("add", ".")
    git("commit", "-qm", "result")
    git("rm", "-q", final_test.OUT_MD.as_posix())
    git("commit", "-qm", "result deleted")


def commit_the_result_on_another_branch(root):
    git("switch", "-qc", "other")
    (root / final_test.OUT_JSON).write_text("{}")
    git("add", ".")
    git("commit", "-qm", "result")
    git("switch", "-q", "-")
    assert not (root / final_test.OUT_JSON).exists()


@pytest.mark.parametrize(
    ("reason", "change"),
    [
        ("does not exist", lambda root: git("tag", "-d", final_test.TAG)),
        ("differs", lambda root: (root / final_test.CONFIG).open("ab").write(b" ")),
        ("differs", lambda root: (root / final_test.CONFIG).unlink()),
        ("already exists", lambda root: (root / final_test.OUT_MD).write_text("done")),
        ("already exists", lambda root: (root / final_test.OUT_JSON).write_text("{}")),
        ("committed before", commit_and_delete_the_result),
        ("committed before", commit_the_result_on_another_branch),
        ("uncommitted", lambda root: (root / "src/plantmon/detect/code.py").write_text("x = 2\n")),
        ("uncommitted", lambda root: (root / "new.py").write_text("x = 1\n")),
        ("code changed", edit_code_and_commit),
    ],
)
def test_the_run_is_refused_before_the_database_is_opened(
    frozen_repo, monkeypatch, tmp_path, capsys, reason, change
):
    change(frozen_repo())
    path = tmp_path / "profile.yaml"
    path.write_text("x")
    monkeypatch.setattr(final_test, "load_profile", lambda _: {})
    monkeypatch.setattr(final_test, "connect", lambda: pytest.fail("the database was opened"))
    assert final_test.main(str(path)) == 1
    out = capsys.readouterr().out
    assert out.startswith("Refused:") and reason in out


def test_another_profile_file_is_refused(frozen_repo):
    frozen_repo()
    with pytest.raises(final_test.Refused, match="profile"):
        final_test.check_allowed("b" * 64)


def test_the_whole_run(stored, frozen_repo, monkeypatch, tmp_path, capsys):
    conn, _, profile, sha = stored
    for seed in (43, 44):
        replace_run(
            conn, profile, sha, seed, timestamps(profile), simulate(profile, seed).reported, None,
            generate_schedule(profile, seed), split_bounds(profile),
        )
    configs = [
        e for seed in (42, 43, 44)
        for e in (entry(seed, "R0", None), entry(seed, "B1", 1.0), entry(seed, "S1", 1.0, 8),
                  entry(seed, "B1", 2.0, threshold=2.5, on_test=seed == 42))
    ]
    root = frozen_repo(sha, configs)
    monkeypatch.setattr(final_test, "connect", lambda: contextlib.nullcontext(conn))
    monkeypatch.setattr(final_test, "load_profile", lambda _: profile)
    requested = []
    for name in ("read_split_bounds", "read_readings", "read_incidents"):
        real = getattr(validation, name)

        def spy(conn, run_id, splits, real=real):
            requested.append(set(splits))
            return real(conn, run_id, splits)

        monkeypatch.setattr(validation, name, spy)

    # Wreck the validation split first: the run must neither request nor need it.
    conn.execute(
        "UPDATE readings x SET value = 1e9 FROM run_splits s WHERE s.run_id = x.run_id"
        " AND s.split = 'validation' AND x.ts >= s.start_ts AND x.ts < s.end_ts"
    )
    conn.execute("DELETE FROM incident_labels WHERE split = 'validation'")
    assert final_test.main(str(tmp_path / "profile.yaml")) == 0
    assert requested == [{"train", "test"}] * 9

    raw = (root / final_test.OUT_JSON).read_bytes()
    assert b"\r" not in raw
    result = json.loads(raw)
    assert list(result) == [
        "simulated", "profile_id", "profile_sha256", "numpy", "base_commit", "tag", "tag_commit",
        "run_ids", "bootstrap", "entries", "comparison", "repeat_seeds_b1",
    ]
    done = [(e["seed"], e["variant"], e["budget"]) for e in result["entries"]]
    assert done == [(c["seed"], c["variant"], c["budget"]) for c in configs
                    if c["evaluate_on_test"]]
    assert result["comparison"]["seed"] == 42
    assert result["repeat_seeds_b1"]["seeds"] == [43, 44]
    recalls = [e["test"]["recall"]["estimate"] for e in result["entries"]
               if e["variant"] == "B1" and e["seed"] != 42]
    assert result["repeat_seeds_b1"]["recall"]["mean"] == pytest.approx(sum(recalls) / 2)
    assert "simulated" in (root / final_test.OUT_MD).read_text(encoding="utf-8")

    # The result is the marker: the same command now refuses and leaves the files alone.
    capsys.readouterr()
    assert final_test.main(str(tmp_path / "profile.yaml")) == 1
    assert "already exists" in capsys.readouterr().out
    assert (root / final_test.OUT_JSON).read_bytes() == raw


def test_changed_training_rows_are_refused(stored):
    conn, run_id, profile, sha = stored
    run = validation.load_checked_run(conn, profile, sha, 42, "test")
    assert final_test.check_training_rows(run, profile) == 0.0
    run.train_values[7, 0] += 1e-9
    with pytest.raises(ValueError, match=r"training rows differ.*max \|diff\|"):
        final_test.check_training_rows(run, profile)


def test_training_rows_within_the_tolerance_pass_and_report_the_largest_difference(stored):
    conn, run_id, profile, sha = stored
    run = validation.load_checked_run(conn, profile, sha, 42, "test")
    before = run.train_values[7, 0]
    run.train_values[7, 0] = before + 5e-13  # a last-bit-size difference, as Windows vs Linux
    assert final_test.check_training_rows(run, profile) == pytest.approx(5e-13, rel=1e-3)
    run.train_values[7, 0] = before + 2e-12
    with pytest.raises(ValueError, match="training rows differ"):
        final_test.check_training_rows(run, profile)


def test_the_recorded_hash_of_the_stored_training_rows_is_compared_exactly(stored):
    conn, run_id, profile, sha = stored
    run = validation.load_checked_run(conn, profile, sha, 42, "test")
    recorded = final_test.training_rows_sha256(run.train_values)
    assert final_test.check_training_rows(run, profile, recorded) == 0.0
    run.train_values[7, 0] = np.nextafter(run.train_values[7, 0], np.inf)  # one bit, in tolerance
    with pytest.raises(ValueError, match="hash differs"):
        final_test.check_training_rows(run, profile, recorded)
    assert final_test.check_training_rows(run, profile) <= final_test.TRAINING_ROWS_TOLERANCE


STEP = timedelta(minutes=15)
T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
TIMES = [T0 + k * STEP for k in range(96)]


def hand_run(seed=42, values=None):
    """One day of 15-minute rows, incident a = rows 20-23 (class c1), b = rows 60-63 (c2)."""
    return validation.RunData(
        seed=seed, run_id=1, interval=STEP, classes=["c1", "c2"], train_times=[],
        train_values=np.empty((0, 1)), times=TIMES,
        values=np.zeros((96, 1)) if values is None else values, ranges=np.array([[-1.0, 1.0]]),
        incidents=[Incident("c1", "fault", "test", TIMES[20], TIMES[24]),
                   Incident("c2", "fault", "test", TIMES[60], TIMES[64])],
        duration=timedelta(days=1),
    )


def test_metrics_on_a_hand_made_case():
    # Alerts at rows 21, 22 (inside a) and 40 (false alarm); b is missed. Of 88 quiet rows 1 alerts.
    alerts = np.isin(np.arange(96), [21, 22, 40])
    metrics, detected = final_test.measure(hand_run(), alerts, resample_indices(2))
    assert detected == [True, False]
    assert metrics == {
        "n_incidents": 2,
        "n_detected": 1,
        "n_undetected": 1,
        "recall": {"estimate": 0.5, "low": 0.0, "high": 1.0},
        "per_class": {"c1": [1, 1], "c2": [0, 1]},
        "median_delay_minutes": 15.0,
        "p90_delay_minutes": 15.0,
        "n_alarms": 2,
        "n_false_alarms": 1,
        "false_alarms_per_day": 1.0,
        "event_precision": 0.5,
        "point": {"tp": 2, "fp": 1, "fn": 6, "precision": 2 / 3, "recall": 0.25, "f1": 4 / 11},
        "quiet_alert_share": 1 / 88,
        "n_multi_match": 0,
    }


def test_the_comparison_uses_the_primary_seed_only(monkeypatch):
    # B1 finds both incidents on seed 42 and none on 43 and 44; R0 finds none anywhere.
    both = np.isin(np.arange(96), [21, 61])
    monkeypatch.setattr(
        final_test, "entry_alerts",
        lambda run, e: both & (e["variant"] == "B1" and run.seed == 42),
    )
    configs = [e for s in (42, 43, 44) for e in (entry(s, "R0", None), entry(s, "B1", 1.0))]
    result = final_test.evaluate({"configs": configs}, {s: hand_run(s) for s in (42, 43, 44)})
    full = {"estimate": 1.0, "low": 1.0, "high": 1.0}
    assert result["comparison"]["B1 vs R0"] == {"recall_difference": full, "verdict": "beats"}
    assert result["comparison"]["R0 vs B1"]["verdict"] == "no evidence of a difference"
    assert result["repeat_seeds_b1"]["recall"] == {"mean": 0.0, "sd": 0.0}


def test_r0_alerts_come_from_the_ranges():
    values = np.zeros((96, 1))
    values[30] = 1.5
    alerts = final_test.entry_alerts(hand_run(values=values), entry(42, "R0", None))
    assert np.flatnonzero(alerts).tolist() == [30]
