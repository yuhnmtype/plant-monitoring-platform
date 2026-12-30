"""BATADAL selection runner on synthetic files only (m4 spec, BATADAL design details 1, 2, 5, 7)."""

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from plantmon.evaluation import batadal_select as bs
from plantmon.evaluation.batadal import LIST_TIME_FORMAT, TIME_FORMAT, Table
from plantmon.evaluation.events import evaluate_events
from plantmon.evaluation.validation_m4 import cap_for

H = timedelta(hours=1)
T_FIT = datetime(2020, 1, 1)
T_SEL = datetime(2020, 6, 1)
NAMES = ["a", "b", "c", "d"]  # d is constant in the fit file
N_FIT, N_SEL, N_TEST = 60 * 24, 400, 50
ATTACK_HOURS, FIRST_ATTACK, PERIOD = 4, 30, 44


def stamps(start, n):
    return [start + i * H for i in range(n)]


def fit_values(rng, n):
    hours = np.arange(n) % 24
    return np.column_stack([
        np.sin(2 * np.pi * hours / 24) + 0.1 * rng.standard_normal(n),
        rng.standard_normal(n),
        rng.integers(0, 2, n).astype(float),
        np.full(n, 5.0),
    ])


def intervals():
    return [(k + 1, T_SEL + (FIRST_ATTACK + k * PERIOD) * H,
             T_SEL + (FIRST_ATTACK + k * PERIOD + ATTACK_HOURS - 1) * H) for k in range(7)]


def write_table(path, start, values):
    lines = ["TIME," + ",".join(NAMES)]
    lines += [f"{t.strftime(TIME_FORMAT)}," + ",".join(repr(float(v)) for v in row)
              for t, row in zip(stamps(start, len(values)), values)]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def make_benchmark(folder: Path, test_list_exists=False) -> Path:
    rng = np.random.default_rng(0)
    selection = fit_values(rng, N_SEL)
    for _, start, end in intervals():
        rows = slice((start - T_SEL) // H, (end - T_SEL) // H + 1)
        selection[rows, 0] += 5.0
    sha = {
        "fit.csv": write_table(folder / "fit.csv", T_FIT, fit_values(rng, N_FIT)),
        "sel.csv": write_table(folder / "sel.csv", T_SEL, selection),
        "test.csv": write_table(folder / "test.csv", T_SEL + N_SEL * H, fit_values(rng, N_TEST)),
    }
    list_path = folder / "list-04.csv"
    list_path.write_text("attack_id,start,end\n" + "".join(
        f"{a},{s.strftime(LIST_TIME_FORMAT)},{e.strftime(LIST_TIME_FORMAT)}\n"
        for a, s, e in intervals()), encoding="utf-8")
    test_list = folder / "list-test.csv"
    if test_list_exists:
        test_list.write_text("attack_id,start,end\n", encoding="utf-8")

    def entry(name, start, n, listed):
        return {"file": name, "rows": n, "first": start.strftime(TIME_FORMAT),
                "last": (start + (n - 1) * H).strftime(TIME_FORMAT), "list": listed}

    record = {
        "time_column": "TIME",
        "label_column": "LABEL",
        "sensors": NAMES,
        "constant_columns": ["d"],
        "downloads": {"x/fit.csv": sha["fit.csv"], "x/sel.csv": sha["sel.csv"]},
        "zip_member": {"name": "test.csv", "sha256": sha["test.csv"]},
        "files": {
            "dataset03": entry("fit.csv", T_FIT, N_FIT, None),
            "dataset04": entry("sel.csv", T_SEL, N_SEL, str(list_path)),
            "test": entry("test.csv", T_SEL + N_SEL * H, N_TEST, str(test_list)),
        },
    }
    path = folder / "record.json"
    path.write_text(json.dumps(record), encoding="utf-8")
    return path


def small_run():
    rng = np.random.default_rng(1)
    fit = Table(stamps(T_FIT, N_FIT), NAMES, fit_values(rng, N_FIT))
    scored = Table(stamps(T_SEL, N_SEL), NAMES, fit_values(rng, N_SEL))
    return bs.benchmark_run(fit, scored, intervals(), ["d"])


@pytest.fixture(scope="module")
def outputs(tmp_path_factory):
    folder = tmp_path_factory.mktemp("batadal")
    record = make_benchmark(folder)
    runs = [bs.run_selection(record, folder, "c0", False, workers=1, max_epochs=2)[0]
            for _ in range(2)]
    return runs


# guard and integrity


def test_selection_is_refused_while_the_test_list_exists(tmp_path):
    record = make_benchmark(tmp_path, test_list_exists=True)
    for name in ("fit.csv", "sel.csv"):  # the guard comes before any file is read
        (tmp_path / name).unlink()
    with pytest.raises(ValueError, match="before the test list is committed"):
        bs.run_selection(record, tmp_path, "c0", False, workers=1, max_epochs=2)


def test_a_failed_integrity_check_refuses_the_run(tmp_path):
    record = make_benchmark(tmp_path)
    with open(tmp_path / "sel.csv", "a", encoding="utf-8") as handle:
        handle.write("\n")  # changes the hash only
    with pytest.raises(ValueError, match="integrity checks failed"):
        bs.run_selection(record, tmp_path, "c0", False, workers=1, max_epochs=2)


# arithmetic on hand-made data


def test_the_listed_end_hour_is_inside_the_attack():
    (incident,) = bs.attack_incidents([(1, datetime(2020, 1, 1, 5), datetime(2020, 1, 1, 7))])
    assert (incident.start, incident.end) == (datetime(2020, 1, 1, 5, tzinfo=UTC),
                                              datetime(2020, 1, 1, 8, tzinfo=UTC))
    run = small_run()
    end_hour = run.incidents[0].end - H  # the listed end
    alerts = np.array([t == end_hour for t in run.times])
    m = evaluate_events(run.times, alerts, run.incidents, run.classes, H, run.duration)
    assert (m.n_detected, m.n_false_alarms) == (1, 0)
    alerts = np.array([t == run.incidents[0].end for t in run.times])  # the hour after it
    m = evaluate_events(run.times, alerts, run.incidents, run.classes, H, run.duration)
    assert (m.n_detected, m.n_false_alarms) == (0, 1)


def test_cap_is_five_percent_plus_seven_windows_over_the_quiet_hours():
    run = small_run()
    quiet = N_SEL - 7 * ATTACK_HOURS  # 372 h, the attacks do not overlap
    for hours in bs.B_HOURS:
        assert cap_for(run, hours) == 0.05 + 7 * (hours / quiet)
    assert cap_for(run, 8) == pytest.approx(0.05 + 56 / 372)


def test_the_first_w_minus_one_hours_are_unscored():
    run = small_run()
    for hours in bs.B_HOURS:
        scores = bs.score(bs.fit_b1(run, hours), run)
        assert np.isnan(scores[: hours - 1]).all()
        assert np.isfinite(scores[hours - 1 :]).all()


def test_b1_and_l1_get_the_columns_not_constant_in_the_fit_file():
    run = small_run()
    assert run.train_values.shape == (N_FIT, 3) and run.values.shape == (N_SEL, 3)
    assert run.classes == ["attack"] and run.duration == N_SEL * H


def test_bl1_grid_matches_the_spec_table():
    inputs = {"BL1-a": 288, "BL1-b": 288, "BL1-c": 864, "BL1-d": 864}
    b = {"BL1-a": 36, "BL1-b": 144, "BL1-c": 108, "BL1-d": 432}
    for config in bs.BL1_GRID:
        assert 36 * config.hours == inputs[config.name]
        assert inputs[config.name] * config.ratio == b[config.name]


# outputs


def test_output_bytes_are_stable_and_lf(outputs):
    first, second = outputs
    assert set(first) == {bs.SWEEP_CSV, bs.CONFIG_JSON, bs.SUMMARY_MD}
    for path in first:
        assert first[path] == second[path], path
        assert b"\r" not in first[path] and first[path].endswith(b"\n")


def test_frozen_config_holds_nine_entries_in_a_fixed_order(outputs):
    config = json.loads(outputs[0][bs.CONFIG_JSON])
    assert config["simulated"] is True
    systems = [(e["system"], e["budget"]) for e in config["entries"]]
    assert systems == [("R0", None)] + [(s, b) for s in ("B1", "L1")
                                        for b in (0.25, 0.5, 1.0, 2.0)]
    assert all(e["evaluate_on_test"] for e in config["entries"])
    assert list(config["entries"][0]) == ["system", "rule", "budget", "flatness", "window_hours",
                                          "l1_config", "threshold", "cap", "weights_sha256",
                                          "selection", "evaluate_on_test"]
    fits = config["l1"]["fits"]
    assert list(fits) == ["BL1-a", "BL1-b", "BL1-c", "BL1-d"]
    for e in config["entries"]:
        if e["system"] == "L1":
            assert e["weights_sha256"] == fits[e["l1_config"]]["weights_sha256"]
            assert re.fullmatch(r"[0-9a-f]{64}", e["weights_sha256"])
        if e["system"] != "R0":
            assert e["selection"]["quiet_share"] <= e["cap"]
            assert e["cap"] == config["caps"][str(e["window_hours"])]
    assert config["n_columns"] == {"R0": 4, "B1": 3, "L1": 3}
    assert config["quiet_hours"] == N_SEL - 7 * ATTACK_HOURS


def test_sweep_csv_logs_every_system(outputs):
    lines = outputs[0][bs.SWEEP_CSV].decode().splitlines()
    assert lines[0] == ("system,window_hours,l1_config,threshold,n_detected,n_false_alarms,"
                        "n_multi_match,quiet_share")
    systems = {line.split(",")[0] for line in lines[1:]}
    configs = {line.split(",")[2] for line in lines[1:] if line.startswith("L1,")}
    assert systems == {"R0", "B1", "L1"} and configs == {"BL1-a", "BL1-b", "BL1-c", "BL1-d"}


def test_every_alarm_names_a_top_column(outputs):
    text = outputs[0][bs.SUMMARY_MD].decode()
    alarm_row = re.compile(r"\| (R0|B1|L1) [-0-9.]+ \| \d{4}-\d\d-\d\d ")
    rows = [line for line in text.splitlines() if alarm_row.match(line)]
    assert rows
    assert all(line.rstrip(" |").rsplit("| ", 1)[1] in NAMES for line in rows)


# isolation


def test_benchmark_column_names_are_not_in_core_code():
    record = json.loads(Path("docs/benchmarks/batadal-files.json").read_text(encoding="utf-8"))
    names = {record["time_column"], record["label_column"], *record["sensors"],
             *record["constant_columns"]}
    pattern = re.compile(r"\b(" + "|".join(map(re.escape, sorted(names))) + r")\b")
    hits = [f"{path}: {match.group()}"
            for root in ("src/plantmon", "db") for path in Path(root).rglob("*")
            if path.is_file() and path.suffix in {".py", ".sql", ".yaml", ".yml"}
            for match in pattern.finditer(path.read_text(encoding="utf-8"))]
    assert not hits, hits
