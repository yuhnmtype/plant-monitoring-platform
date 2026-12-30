"""The single M4 test run and the BATADAL test: refusals and verdict arithmetic, synthetic only.

Every program run happens in a temporary git repository, never in this one; no test split, no
database and no benchmark file is read.
"""

import json
import subprocess

import pytest

import plantmon.evaluation.batadal_test as batadal_test
import plantmon.evaluation.final_test_m4 as final_test_m4
from plantmon.evaluation.bootstrap import BEATS, NO_EVIDENCE, TRADE_OFF
from plantmon.evaluation.final_test import Refused

SHA = "a" * 64


def git(*args):
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run(["git", *identity, *args], check=True, capture_output=True)


@pytest.fixture
def frozen_repo(tmp_path, monkeypatch):
    """A repository with the three frozen files, each tagged, and detector code."""
    root = tmp_path / "repo"
    (root / "docs/results").mkdir(parents=True)
    (root / "src/plantmon/detect").mkdir(parents=True)
    (root / "src/plantmon/detect/code.py").write_text("x = 1\n")
    for path in final_test_m4.FROZEN.values():
        (root / path).write_text(json.dumps({"profile_sha256": SHA}) + "\n")
    monkeypatch.chdir(root)
    git("init", "-q")
    git("config", "core.autocrlf", "false")
    git("add", ".")
    git("commit", "-qm", "frozen")
    for tag in final_test_m4.FROZEN:
        git("tag", "-a", tag, "-m", tag)
    return root


def test_an_untouched_repository_is_allowed_and_results_may_be_added(frozen_repo):
    (frozen_repo / "docs/results/other.md").write_text("new\n")
    frozen = final_test_m4.check_allowed((final_test_m4.OUT_JSON, final_test_m4.OUT_MD))
    assert set(frozen) == set(final_test_m4.FROZEN.values())


def commit_and_delete(root, path):
    (root / path).write_text("done")
    git("add", ".")
    git("commit", "-qm", "result")
    git("rm", "-q", str(path))
    git("commit", "-qm", "deleted")


def edit_code_and_commit(root):
    (root / "src/plantmon/detect/code.py").write_text("x = 2\n")
    git("commit", "-qam", "detector change")


TAGS, FILES = list(final_test_m4.FROZEN), list(final_test_m4.FROZEN.values())
REFUSALS = [
    *[(f"tag {t} does not exist", lambda r, t=t: git("tag", "-d", t)) for t in TAGS],
    *[("differs", lambda r, f=f: (r / f).open("ab").write(b" ")) for f in FILES],
    ("differs", lambda r: (r / FILES[1]).unlink()),
    ("uncommitted", lambda r: (r / "src/plantmon/detect/code.py").write_text("x = 2\n")),
    ("uncommitted", lambda r: (r / "new.py").write_text("x = 1\n")),
    ("code changed", edit_code_and_commit),
]


@pytest.mark.parametrize(("reason", "change"), REFUSALS + [
    ("already exists", lambda r: (r / final_test_m4.OUT_JSON).write_text("{}")),
    ("already exists", lambda r: (r / final_test_m4.OUT_MD).write_text("x")),
    ("committed before", lambda r: commit_and_delete(r, final_test_m4.OUT_MD)),
])
def test_the_simulator_run_is_refused_before_the_database_is_opened(
    frozen_repo, monkeypatch, tmp_path, capsys, reason, change
):
    change(frozen_repo)
    path = tmp_path / "profile.yaml"
    path.write_text("x")
    monkeypatch.setattr(final_test_m4, "load_profile", lambda _: {})
    monkeypatch.setattr(final_test_m4, "connect", lambda: pytest.fail("the database was opened"))
    assert final_test_m4.main(str(path)) == 1
    out = capsys.readouterr().out
    assert out.startswith("Refused:") and reason in out
    assert not final_test_m4.OUT_JSON.exists() or reason == "already exists"


def test_another_profile_is_refused(frozen_repo, monkeypatch, tmp_path, capsys):
    path = tmp_path / "profile.yaml"
    path.write_text("x")  # its hash is not SHA
    monkeypatch.setattr(final_test_m4, "load_profile", lambda _: {})
    monkeypatch.setattr(final_test_m4, "connect", lambda: pytest.fail("the database was opened"))
    assert final_test_m4.main(str(path)) == 1
    assert "profile file is not the one" in capsys.readouterr().out


@pytest.mark.parametrize(("reason", "change"), REFUSALS + [
    ("already exists", lambda r: (r / batadal_test.OUT_JSON).write_text("{}")),
    ("committed before", lambda r: commit_and_delete(r, batadal_test.OUT_MD)),
])
def test_the_batadal_run_is_refused_before_any_file_is_read(
    frozen_repo, monkeypatch, capsys, reason, change
):
    change(frozen_repo)
    monkeypatch.setattr(batadal_test, "run_checks", lambda *a: pytest.fail("a file was read"))
    monkeypatch.setattr(batadal_test, "read_table", lambda *a: pytest.fail("a file was read"))
    assert batadal_test.main() == 1
    out = capsys.readouterr().out
    assert out.startswith("Refused:") and reason in out


def test_the_simulator_results_do_not_block_the_batadal_run_and_back(frozen_repo):
    (frozen_repo / final_test_m4.OUT_JSON).write_text("{}")
    batadal_test.check_allowed((batadal_test.OUT_JSON, batadal_test.OUT_MD))
    (frozen_repo / batadal_test.OUT_JSON).write_text("{}")
    with pytest.raises(Refused, match="already exists"):
        final_test_m4.check_allowed((final_test_m4.OUT_JSON, final_test_m4.OUT_MD))


@pytest.fixture
def record(tmp_path):
    path = tmp_path / "record.json"
    path.write_text("{}")
    return path


def test_batadal_refuses_another_record(record, monkeypatch):
    monkeypatch.setattr(batadal_test, "run_checks", lambda *a: pytest.fail("checks ran"))
    with pytest.raises(Refused, match="not the record"):
        batadal_test.check_inputs({}, record, {"record_sha256": SHA}, record.parent)


@pytest.mark.parametrize("outcome", ["FAIL: hash", "absent: docs/benchmarks/x.csv"])
def test_batadal_refuses_a_failed_or_absent_check(record, monkeypatch, outcome):
    sha = batadal_test.sha256_file(record)
    monkeypatch.setattr(batadal_test, "run_checks",
                        lambda *a: [("dataset03", "hash", "pass"), ("test", "list", outcome)])
    with pytest.raises(Refused, match="did not all pass"):
        batadal_test.check_inputs({}, record, {"record_sha256": sha}, record.parent)


def test_batadal_allows_when_every_check_passes(record, monkeypatch):
    sha = batadal_test.sha256_file(record)
    monkeypatch.setattr(batadal_test, "run_checks", lambda *a: [("test", "list", "pass")])
    assert batadal_test.check_inputs({}, record, {"record_sha256": sha}, record.parent)


def test_refits_must_reproduce_every_hash():
    final_test_m4.check_hashes({(47, "L1-a"): "x"}, {(47, "L1-a"): "x"}, "L1")
    with pytest.raises(ValueError, match=r"differs .*\(47, 'L1-a'\)"):
        final_test_m4.check_hashes({(47, "L1-a"): "x"}, {(47, "L1-a"): "y"}, "L1")
    with pytest.raises(ValueError, match="refitted"):
        final_test_m4.check_hashes({(47, "L1-a"): "x", (48, "L1-b"): "z"},
                                   {(47, "L1-a"): "x"}, "L1")


def flags(n, base, won=0, lost=0):
    """Detected flags: `base` incidents found by both, then `won` by X only, `lost` by Y only."""
    x = [True] * base + [True] * won + [False] * lost
    y = [True] * base + [False] * won + [True] * lost
    return x + [False] * (n - len(x)), y + [False] * (n - len(y))


def verdicts(n, base, won, lost, fa_x=0.5, fa_y=0.5):
    x, y = flags(n, base, won, lost)
    systems = {"L1 v2": (x, fa_x), "B1 v2": (y, fa_y), "R0": (y, fa_y), "B1 m3": (y, fa_y)}
    return final_test_m4.compare(systems, 1.0)


@pytest.mark.parametrize(("n", "base", "won", "lost", "verdict"), [
    (35, 30, 4, 0, BEATS),  # spec: at least 4 more of 35 and none lost
    (35, 30, 3, 0, NO_EVIDENCE),
    (35, 25, 7, 1, BEATS),  # spec: with 1 lost, 7 won
    (35, 25, 6, 1, NO_EVIDENCE),
    (7, 3, 3, 0, BEATS),  # BATADAL: at least 3 more of 7 and none lost
    (7, 3, 2, 0, NO_EVIDENCE),
    (7, 2, 3, 1, NO_EVIDENCE),
])
def test_the_beats_verdict_follows_the_spec_counts(n, base, won, lost, verdict):
    out = verdicts(n, base, won, lost)
    pair = out["L1 v2 vs B1 v2"]
    assert (pair["won"], pair["lost"], pair["verdict"]) == (won, lost, verdict)
    assert out["B1 v2 vs L1 v2"]["verdict"] == NO_EVIDENCE
    assert out["L1 v2 vs B1 m3"]["verdict"] is None  # descriptive only


def test_more_false_alarms_than_both_the_other_and_the_budget_is_a_trade_off():
    assert verdicts(35, 30, 5, 0, fa_x=1.5, fa_y=0.5)["L1 v2 vs B1 v2"]["verdict"] == TRADE_OFF
    assert verdicts(35, 30, 5, 0, fa_x=1.0, fa_y=0.5)["L1 v2 vs B1 v2"]["verdict"] == BEATS


def test_every_pair_is_judged_in_both_directions():
    out = verdicts(35, 30, 4, 0)
    assert set(out) == {"L1 v2 vs B1 v2", "L1 v2 vs R0", "B1 v2 vs R0", "B1 v2 vs L1 v2",
                        "R0 vs L1 v2", "R0 vs B1 v2", "L1 v2 vs B1 m3"}
    x, y = flags(7, 3, 3, 0)
    batadal = final_test_m4.compare({"L1 v2": (x, 0.0), "B1 v2": (y, 0.0), "R0": (y, 0.0)}, 1.0,
                                    descriptive=())
    assert "L1 v2 vs B1 m3" not in batadal and len(batadal) == 6


def test_d1_is_decided_on_the_pooled_seeds_and_the_primary_seed_is_separate():
    calls = {47: (["fault"] * 6 + ["attack"] * 4, ["fault"] * 6 + ["attack"] * 4),
             48: (["fault"] * 10, ["attack"] * 10)}
    out = final_test_m4.d1_section(calls, 47)
    assert out["primary_seed"]["n"] == 10 and out["primary_seed"]["accuracy"] == 1.0
    assert out["pooled"]["n"] == 20 and out["pooled"]["accuracy"] == 0.5
    assert out["pooled"]["baseline"] == 0.8 and out["pooled"]["claim"] is False
