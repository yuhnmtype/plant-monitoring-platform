"""D1 (docs/specs/m4.md, D1 design) on hand-made and synthetic data. No test split is read."""

import json
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from plantmon.core.profile import load_profile
from plantmon.detect.autoencoder import L1Config, fit_autoencoder, score_autoencoder
from plantmon.detect.control_chart import fit_control_chart, score_control_chart
from plantmon.detect.ranges import range_alerts, range_excess
from plantmon.diagnose.relations import (
    ATTACK,
    FAULT,
    diagnose,
    fit_lines,
    fit_relations,
    relations_sha256,
    standardised_residuals,
    statistic,
    window_maxima,
)
from plantmon.evaluation.d1 import (
    check_frozen,
    d1_report,
    d1t_rules,
    first_alarms,
    freeze_bytes,
    frozen_entry,
    profile_pairs,
    top_contributor,
)
from plantmon.evaluation.events import evaluate_events
from plantmon.sim.schedule import Incident
from test_detect_isolation import check_package

STEP = timedelta(minutes=15)
T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def related(n: int = 2000, seed: int = 0) -> np.ndarray:
    """Columns: a source, a follower = 1 + 2 x source + noise, and a sensor in no pair."""
    rng = np.random.default_rng(seed)
    source = 10 + 3 * np.sin(np.arange(n) / 20) + rng.normal(0, 1, n)
    return np.column_stack([source, 1 + 2 * source + rng.normal(0, 0.5, n), rng.normal(0, 1, n)])


PAIRS = [(0, 1)]


def test_s_by_hand():
    z = np.array([[1.0], [-2.0], [0.0]])
    assert statistic(z)[0] == pytest.approx((1 + 4 + 0 - 3) / np.sqrt(6))
    with pytest.raises(ValueError):
        statistic(np.zeros((0, 1)))


def test_the_line_and_sigma_by_hand():
    x = np.array([0.0, 1, 2, 3])
    noise = np.array([1.0, -1, -1, 1])  # sums to 0 and is orthogonal to x
    a, b, sigma = fit_lines(np.column_stack([x, 1 + 2 * x + noise]), PAIRS)
    assert (a[0], b[0]) == pytest.approx((1.0, 2.0))
    assert sigma[0] == pytest.approx(np.sqrt(4 / 2))  # ddof 2


def test_a_fit_without_variation_or_noise_is_refused():
    x = np.arange(10.0)
    with pytest.raises(ValueError):
        fit_lines(np.column_stack([np.ones(10), x]), PAIRS)
    with pytest.raises(ValueError):
        fit_lines(np.column_stack([x, 3 + x]), PAIRS)
    with pytest.raises(ValueError):
        fit_lines(np.column_stack([x, x]), [])


def test_window_maxima_equal_the_direct_statistic():
    z = np.random.default_rng(1).normal(size=(50, 2))
    for n in (1, 4, 32, 50):
        direct = [statistic(z[k:k + n]).max() for k in range(len(z) - n + 1)]
        assert window_maxima(z, n) == pytest.approx(direct)


def test_c_is_the_99th_percentile_over_windows_of_4_to_32_rows():
    train = related(600)
    relations = fit_relations(train, PAIRS)
    z = standardised_residuals(train, PAIRS, relations.intercepts, relations.slopes,
                               relations.sigmas)
    every = [statistic(z[k:k + n]).max() for n in range(4, 33) for k in range(len(z) - n + 1)]
    assert relations.c == pytest.approx(np.percentile(every, 99))
    assert 1 < relations.c < 5  # S is near N(0, 1) under white noise


def test_a_broken_relation_is_a_fault_and_a_kept_one_an_attack():
    train = related(seed=0)
    relations = fit_relations(train, PAIRS)
    alarm = related(n=16, seed=5)
    assert diagnose(relations, alarm) == ATTACK  # the relation holds

    held = alarm.copy()
    held[:, 0] = alarm[0, 0]  # a held source: the follower keeps moving
    held[:, 1] = 1 + 2 * (alarm[0, 0] + np.linspace(-6, 6, 16))
    assert diagnose(relations, held) == FAULT

    offset = alarm.copy()
    offset[:, 1] += 5 * relations.sigmas[0]  # a step on the follower
    assert diagnose(relations, offset) == FAULT

    moved = alarm.copy()
    moved[:, 0] += 4
    moved[:, 1] += 8  # source and follower move together, as under a manipulated command
    assert diagnose(relations, moved) == ATTACK

    other = alarm.copy()
    other[:, 2] += 100  # a sensor in no pair is never looked at
    assert diagnose(relations, other) == ATTACK


def test_the_diagnoser_imports_nothing_that_could_reach_the_labels():
    root = Path("src/plantmon/diagnose")
    found = [v for v in check_package(root) if not v.split(": ", 1)[1].startswith("plantmon.diagn")]
    assert found == []
    assert {p.name for p in root.rglob("*.py")} >= {"relations.py"}


def test_the_freeze_file_is_stable_and_the_refit_check_refuses_a_change():
    train = related()
    relations = fit_relations(train, PAIRS)
    ids = ["s0", "s1", "s2"]
    entries = {48: frozen_entry(relations, ids, "r48"), 47: frozen_entry(relations, ids, "r47")}
    data = freeze_bytes(entries, "abc")
    assert data == freeze_bytes(entries, "abc") and b"\r" not in data and data.endswith(b"}\n")
    document = json.loads(data)
    assert list(document) == ["note", "spec", "code_commit", "window_samples", "percentile",
                              "seeds"]
    assert list(document["seeds"]) == ["47", "48"]
    assert list(document["seeds"]["47"]) == ["training_rows_sha256", "pairs", "c", "sha256"]
    assert document["seeds"]["47"]["training_rows_sha256"] == "r47"
    assert document["seeds"]["47"]["pairs"][0]["source"] == "s0"
    assert document["seeds"]["47"]["c"] == relations.c  # floats round-trip exactly

    check_frozen(document, 47, fit_relations(train.copy(), PAIRS))
    changed = train.copy()
    changed[0, 1] += 1e-9
    with pytest.raises(ValueError):
        check_frozen(document, 47, fit_relations(changed, PAIRS))
    with pytest.raises(ValueError):
        check_frozen(document, 49, relations)
    assert relations_sha256(relations) == document["seeds"]["47"]["sha256"]


def test_report_on_hand_made_flags():
    truths = [FAULT, FAULT, FAULT, ATTACK]
    perfect = d1_report(truths, truths, n_resamples=200)
    assert (perfect["accuracy"], perfect["low"], perfect["high"]) == (1.0, 1.0, 1.0)
    assert perfect["baseline"] == 0.75 and perfect["claim"]

    always_fault = d1_report(truths, [FAULT] * 4, n_resamples=200)
    assert always_fault["accuracy"] == 0.75 and not always_fault["claim"]
    assert always_fault["confusion"] == {"fault called fault": 3, "fault called attack": 0,
                                         "attack called fault": 1, "attack called attack": 0}
    with pytest.raises(ValueError):
        d1_report(truths, [FAULT] * 3)
    with pytest.raises(ValueError):
        d1_report(["normal"], [FAULT])


def test_d1t_rules_by_hand():
    truths = [FAULT] * 10 + [ATTACK] * 10
    calls = [FAULT] * 8 + [ATTACK] * 2 + [ATTACK] * 10  # 2 of 10 faults called attack
    calls[0] = None  # an undetected fault is left out
    rules = d1t_rules(truths, calls, [ATTACK] * 171 + [FAULT] * 9)
    assert rules["report"]["n"] == 19
    assert rules["harm_share"] == pytest.approx(2 / 9) and not rules["b_harm"]
    assert rules["control_limit"] == 9 and rules["c_control"]
    rules = d1t_rules(truths, [FAULT] * 10 + [ATTACK] * 10, [ATTACK] * 170 + [FAULT] * 10)
    assert rules["b_harm"] and rules["a_gain"] and not rules["c_control"]


def test_first_alarms_match_evaluate_events():
    times = [T0 + k * STEP for k in range(40)]
    alerts = [False] * 40
    for k in (3, 4, 20, 21, 22, 30):
        alerts[k] = True
    incidents = [Incident("x", "fault", "validation", times[2], times[6]),
                 Incident("x", "fault", "validation", times[21], times[25]),
                 Incident("x", "fault", "validation", times[10], times[12])]
    alarms = first_alarms(times, alerts, incidents, STEP)
    found = evaluate_events(times, alerts, incidents, ["x"], STEP, 40 * STEP)
    assert [a is not None for a in alarms] == [d is not None for d in found.delays]
    assert (alarms[1].start, alarms[1].end) == (times[20], times[23])


def test_top_contributor_by_hand():
    per_sensor = np.array([[np.nan, np.nan], [1.0, 3.0], [5.0, 2.0], [5.0, 9.0]])
    assert top_contributor(per_sensor, [0, 1, 2]) == 0  # row 2 has the highest score
    assert top_contributor(per_sensor, [1]) == 1
    assert top_contributor(per_sensor, [0, 1, 2, 3]) == 1
    with pytest.raises(ValueError):
        top_contributor(per_sensor, [0])


def test_range_excess_by_hand():
    bounds = np.array([[0.0, 10.0], [5.0, 5.0]])
    values = np.array([[12.0, 5.0], [-5.0, 6.0], [3.0, 5.0]])
    assert range_excess(values, bounds).tolist() == [[0.2, 0.0], [0.5, np.inf], [0.0, 0.0]]
    with pytest.raises(ValueError):
        range_excess(values, bounds[:1])


FIXED = related(n=12 * 96, seed=3)[:, :2]  # fixed fake input for the per-sensor checks
FIXED_TIMES = [T0 + k * STEP for k in range(len(FIXED))]
FIXED_LABELS = ["x"] * len(FIXED)


def assert_row_maximum(whole: np.ndarray, each: np.ndarray) -> None:
    """The ordinary score is the row maximum of the per-sensor scores, NaN in the same rows."""
    assert each.shape == FIXED.shape
    scored = ~np.isnan(whole)
    assert np.array_equal(scored, ~np.isnan(each).all(axis=1))
    assert np.array_equal(whole[scored], each[scored].max(axis=1))  # bit for bit


def test_b1_score_is_the_row_maximum_of_its_per_sensor_scores():
    chart = fit_control_chart(FIXED_TIMES, FIXED, 8, STEP, flatness=True)
    assert_row_maximum(
        score_control_chart(chart, FIXED_TIMES, FIXED, FIXED_LABELS),
        score_control_chart(chart, FIXED_TIMES, FIXED, FIXED_LABELS, per_sensor=True),
    )


def test_l1_score_is_the_row_maximum_of_its_per_sensor_scores():
    model = fit_autoencoder(FIXED_TIMES, FIXED, L1Config("t", 2, Fraction(1, 2)), STEP,
                            max_epochs=3, tail=timedelta(days=4))
    assert_row_maximum(
        score_autoencoder(model, FIXED_TIMES, FIXED, FIXED_LABELS),
        score_autoencoder(model, FIXED_TIMES, FIXED, FIXED_LABELS, per_sensor=True),
    )


def test_r0_alerts_exactly_where_some_per_sensor_excess_is_positive():
    bounds = np.percentile(FIXED, [2, 98], axis=0).T  # some rows fall outside
    alerts = range_alerts(FIXED, {None: bounds})
    excess = range_excess(FIXED, bounds)
    assert 0 < alerts.sum() < len(FIXED)
    assert np.array_equal(alerts, excess.max(axis=1) > 0)


@pytest.mark.parametrize("path", sorted(Path("profiles").glob("*/profile.yaml")))
def test_profile_pairs_come_from_follows(path):
    profile = load_profile(path)
    ids, pairs = profile_pairs(profile)
    followers = [s for s in profile["sensors"] if "follows" in s]
    assert pairs and len(pairs) == len(followers)
    assert [(ids[s], ids[f]) for s, f in pairs] == [
        (s["follows"]["source"], s["id"]) for s in followers
    ]
