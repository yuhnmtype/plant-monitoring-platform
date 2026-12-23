"""Checks made before any detector scores validation or test data (docs/specs/m3.md).

D-1 uses the incident schedule only. D-2 compares B1 with and without its flatness chart on the
training split only. D-3 checks the threshold rule that stops at the first budget crossing, also on
the training split only. The acceptance rules of D-2 and D-3 were written down before measuring.
D-4 (docs/specs/m4.md) compares L1 with B1 on the training splits of the M3 seeds, with rules fixed
before measuring.

The training split holds no incidents, so D-2 and D-3 inject diagnostic incidents into a copy of
it, in memory. Nothing is stored, and B1 is still fitted on the clean training rows.

Run: python -m plantmon.evaluation.diagnostics profiles/<profile>/profile.yaml [d4]
"""

import sys
import time
import zlib
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np

from plantmon.core.profile import load_profile
from plantmon.detect.autoencoder import (
    L1_GRID,
    MAX_EPOCHS,
    STOPPING_TAIL,
    L1Config,
    fit_autoencoder,
    score_autoencoder,
    weights_sha256,
)
from plantmon.detect.control_chart import (
    B1_WINDOW_HOURS,
    fit_control_chart,
    score_control_chart,
    window_samples,
)
from plantmon.evaluation.events import evaluate_events, merge_alerts, multi_match_count
from plantmon.evaluation.thresholds import (
    OperatingPoint,
    quiet_mask,
    select_threshold,
    share_cap,
)
from plantmon.sim.inject import simulate_run
from plantmon.sim.schedule import Incident, _schedule_split, generate_schedule
from plantmon.sim.signals import simulate, split_bounds, timestamps

SEEDS = (42, 43, 44, 45, 46)  # P5: the first is the primary seed
BUDGETS = (0.25, 0.5, 1.0, 2.0)  # criteria section 6; B is 1


@dataclass(frozen=True)
class ChartCheck:
    p99: float  # 99th percentile of the scores away from every incident
    above: dict[str, tuple[int, int]]  # class_id -> (incidents above p99, incidents)


def risky_pairs(incidents: Sequence[Incident], window: timedelta, interval: timedelta) -> int:
    """Count consecutive incidents so close that one alarm could match both.

    After an incident its samples stay in the window for almost W, and alerts up to 3 intervals
    apart merge. Pass the incidents of one split.
    """
    ordered = sorted(incidents, key=lambda i: i.start)
    limit = window + 4 * interval
    return sum(b.start - a.end < limit for a, b in zip(ordered, ordered[1:]))


def check_scores(
    times: Sequence[datetime],
    scores: np.ndarray,
    incidents: Sequence[Incident],
    window: timedelta,
) -> ChartCheck:
    """Compare each incident's highest score over [start, end + W) with the p99 of the rest."""
    stamps = np.array(times, dtype=object)
    spans = [((stamps >= i.start) & (stamps < i.end + window)).astype(bool) for i in incidents]
    quiet = ~np.any(spans, axis=0) & ~np.isnan(scores)
    p99 = float(np.percentile(scores[quiet], 99))
    above: dict[str, tuple[int, int]] = {}
    for incident, span in zip(incidents, spans):
        hits, total = above.get(incident.class_id, (0, 0))
        above[incident.class_id] = (hits + bool((scores[span] > p99).any()), total + 1)
    return ChartCheck(p99, above)


def training_check(
    times: Sequence[datetime],
    fit_values: np.ndarray,
    values: np.ndarray,
    incidents: Sequence[Incident],
    train_bounds: tuple[datetime, datetime],
    hours: int,
    interval: timedelta,
    flatness: bool,
) -> ChartCheck:
    """Fit B1 on fit_values and check its scores of values, using rows of the training split only.

    The rows may cover the whole run: everything outside train_bounds is dropped first.
    """
    low, high = train_bounds
    if any(i.start < low or i.end > high for i in incidents):
        raise ValueError("an incident lies outside the training split")
    rows = [k for k, t in enumerate(times) if low <= t < high]
    train_times = [times[k] for k in rows]
    window = window_samples(hours, interval)
    chart = fit_control_chart(train_times, fit_values[rows], window, interval, flatness)
    scores = score_control_chart(chart, train_times, values[rows], ["train"] * len(rows))
    return check_scores(train_times, scores, incidents, timedelta(hours=hours))


def flatness_conditions(
    without: ChartCheck, with_flatness: ChartCheck, hold_class: str
) -> tuple[bool, bool, bool]:
    """Return conditions (a), (b) and (c) for one window. Adoption needs all, at every window."""
    others = [c for c in without.above if c != hold_class]
    return (
        with_flatness.above[hold_class][0] >= 4,
        with_flatness.p99 / without.p99 <= 1.10,
        all(without.above[c][0] - with_flatness.above[c][0] <= 1 for c in others),
    )


def grid_points(
    times: Sequence[datetime],
    scores: np.ndarray,
    incidents: Sequence[Incident],
    interval: timedelta,
    duration: timedelta,
    size: int = 500,
) -> list[tuple[OperatingPoint, int]]:
    """Evaluate a grid of score quantiles, largest first: (point, alarms matching > 1 incident).

    The training split is too long for a full sweep. Recall is 0 when there are no incidents.
    """
    classes = sorted({i.class_id for i in incidents})
    result = []
    for k in np.unique(np.quantile(scores[~np.isnan(scores)], np.linspace(0, 1, size)))[::-1]:
        m = evaluate_events(times, scores > k, incidents, classes, interval, duration)
        point = OperatingPoint(
            float(k), m.recall or 0.0, m.false_alarms_per_day, m.n_detected, m.n_false_alarms
        )
        alarms = merge_alerts(times, scores > k, interval)
        result.append((point, multi_match_count(alarms, incidents)))
    return result


def crossing_conditions(
    grid: Sequence[tuple[OperatingPoint, int]], budget: float
) -> tuple[bool, bool, str]:
    """Return (gain holds, harm holds, table cells) of D-3 for one window and budget."""
    points = [p for p, _ in grid]
    multi = {p.threshold: n for p, n in grid}
    new = select_threshold(points, budget).point
    old = select_threshold(points, budget, first_crossing=False).point
    # The largest threshold raises no alert, so there is always at least one valid point.
    best = max(p.n_detected for p, n in grid if p.false_alarms_per_day <= budget and n == 0)
    cells = " | ".join(
        f"{p.threshold:.4f} | {p.n_detected} | {p.false_alarms_per_day:.3f} | {multi[p.threshold]}"
        for p in (new, old)
    )
    return multi[new.threshold] == 0, new.n_detected >= best - 1, f"{cells} | {best}"


def training_incidents(profile: dict, seed: int) -> list[Incident]:
    """Schedule diagnostic incidents in the training split, by the rules of the other splits."""
    rng = np.random.default_rng([seed, zlib.crc32(b"training_diagnostic")])
    return _schedule_split(profile, "train", split_bounds(profile)["train"], rng)


def main(profile_path: str) -> None:
    profile = load_profile(profile_path)
    interval = timedelta(minutes=profile["sampling"]["interval_minutes"])
    bounds = split_bounds(profile)

    print("D-1: risky pairs\n\n| Seed | Split | Incidents |", end="")
    print("".join(f" W = {h} h |" for h in B1_WINDOW_HOURS))
    print("|---" * (3 + len(B1_WINDOW_HOURS)) + "|")
    worst = dict.fromkeys(B1_WINDOW_HOURS, 0)
    for seed in SEEDS:
        schedule = generate_schedule(profile, seed)
        for split in bounds:
            own = [i for i in schedule if i.split == split]
            counts = [risky_pairs(own, timedelta(hours=h), interval) for h in B1_WINDOW_HOURS]
            worst = {h: max(worst[h], n) for h, n in zip(B1_WINDOW_HOURS, counts)}
            print(f"| {seed} | {split} | {len(own)} | {' | '.join(map(str, counts))} |")
    eligible = [h for h in B1_WINDOW_HOURS if worst[h] == 0]
    print(f"\nEligible W (hours): {eligible}")

    seed = SEEDS[0]
    incidents = training_incidents(profile, seed)
    sensor_ids = [s["id"] for s in profile["sensors"]]
    clean = simulate(profile, seed).reported
    injected = simulate_run(profile, seed, incidents).reported
    fit_values, values = (np.column_stack([r[i] for i in sensor_ids]) for r in (clean, injected))
    classes = profile["incident_classes"]
    (hold_class,) = [c["id"] for c in classes if c["injection"]["primitive"] == "hold"]

    print(f"\nD-2: training split, seed {seed}, {len(incidents)} diagnostic incidents\n")
    print("| W | Flatness | p99 |", "".join(f" {c['id']} |" for c in classes), sep="")
    print("|---" * (3 + len(classes)) + "|")
    adopted = True
    verdicts = []
    for hours in eligible:
        args = (incidents, bounds["train"], hours, interval)
        checks = [
            training_check(timestamps(profile), fit_values, values, *args, flatness)
            for flatness in (False, True)
        ]
        for name, check in zip(("without", "with"), checks):
            cells = " | ".join("{} of {}".format(*check.above[c["id"]]) for c in classes)
            print(f"| {hours} h | {name} | {check.p99:.4f} | {cells} |")
        conditions = flatness_conditions(*checks, hold_class)
        adopted = adopted and all(conditions)
        marks = " | ".join("pass" if ok else "FAIL" for ok in conditions)
        verdicts.append(f"| {hours} h | {checks[1].p99 / checks[0].p99:.4f} | {marks} |")
    print("\n| W | p99 ratio | (a) | (b) | (c) |\n|---|---|---|---|---|", *verdicts, sep="\n")
    print(f"\nFlatness chart adopted: {'yes' if adopted else 'no'}")
    threshold_rule_check(profile, eligible, incidents, values)


def threshold_rule_check(
    profile: dict, eligible: Sequence[int], incidents: Sequence[Incident], injected: np.ndarray
) -> None:
    """D-3. injected holds the rows of the primary seed with the diagnostic incidents."""
    interval = timedelta(minutes=profile["sampling"]["interval_minutes"])
    low, high = split_bounds(profile)["train"]
    all_times = timestamps(profile)
    rows = [k for k, t in enumerate(all_times) if low <= t < high]
    times = [all_times[k] for k in rows]

    def grid(fit_values, values, hours, own):
        chart = fit_control_chart(
            times, fit_values, window_samples(hours, interval), interval, flatness=True
        )
        scores = score_control_chart(chart, times, values, ["train"] * len(rows))
        return grid_points(times, scores, own, interval, high - low)

    clean = {}
    for seed in SEEDS:
        reported = simulate(profile, seed).reported
        clean[seed] = np.column_stack([reported[s["id"]] for s in profile["sensors"]])[rows]

    print("\nD-3 control: highest false alarms per day over the grid, clean training split\n")
    print("| Seed |", "".join(f" W = {h} h |" for h in B1_WINDOW_HOURS), sep="")
    print("|---" * (1 + len(B1_WINDOW_HOURS)) + "|")
    control = True
    for seed, values in clean.items():
        peaks = {
            h: max(p.false_alarms_per_day for p, _ in grid(values, values, h, []))
            for h in B1_WINDOW_HOURS
        }
        control = control and all(peaks[h] > max(BUDGETS) for h in eligible)
        print(f"| {seed} |", "".join(f" {peak:.3f} |" for peak in peaks.values()), sep="")

    print(f"\nD-3 gain and harm: seed {SEEDS[0]}, {len(incidents)} diagnostic incidents")
    print("k, detected, false alarms per day, multi-match alarms: new rule, then old rule;")
    print("best = most detected on the grid within the budget and without a multi-match alarm\n")
    print("| W | Budget | k | Det. | FA/day | Multi | old k | Det. | FA/day | Multi |", end="")
    print(" Best | Gain | Harm |\n" + "|---" * 13 + "|")
    gain = harm = True
    for hours in B1_WINDOW_HOURS:
        points = grid(clean[SEEDS[0]], injected[rows], hours, incidents)
        for budget in BUDGETS:
            gain_ok, harm_ok, cells = crossing_conditions(points, budget)
            if hours in eligible:
                gain, harm = gain and gain_ok, harm and harm_ok
            marks = " | ".join("pass" if ok else "FAIL" for ok in (gain_ok, harm_ok))
            print(f"| {hours} h | {budget:g} | {cells} | {marks} |")
    print(f"\nD-3 at the eligible W: control {control}, gain {gain}, harm {harm}")


# --- D-4: L1 against B1 on the training splits (docs/specs/m4.md, "Gate D-4") -----------------

GATE_BLOCK = timedelta(days=91)
D4_B1_HOURS = (2, 8)  # B1's eligible windows, docs/specs/m3.md row 21
GAIN_RATE, HARM_RATE = 0.25, 1.0  # false alarms per day
D4_RANDOM_STATES = (0, 1, 2)  # 0 decides; 1 and 2 are reported only
MIN_MISSES, MAX_FEWER, MAX_FEWER_PER_CLASS, MAX_CONTROL = 9, 9, 5, 20


@dataclass(frozen=True)
class GateOutcome:
    """One system on one seed at one false-alarm rate."""

    threshold: float
    detected: tuple[bool, ...]  # per incident, on the gate block with incidents
    control: tuple[bool, ...]  # per incident span, on the clean gate block
    quiet_share: float  # on the gate block with incidents
    cap: float  # q(W) of rule v2 on the gate block


@dataclass(frozen=True)
class FitInfo:
    seconds: float
    epochs: int
    best_epoch: int
    sha256: str


def count_alarms(alerts: np.ndarray, gap_intervals: int = 3) -> int:
    """merge_alerts on a regular grid without gaps, counted only (it is too slow per threshold)."""
    on = np.flatnonzero(alerts)
    return 0 if len(on) == 0 else 1 + int((np.diff(on) > gap_intervals).sum())


def clean_threshold(scores: np.ndarray, duration: timedelta, rate: float) -> float:
    """Lowest k before the first crossing of rate, going down from the largest score.

    The scores come from the clean gate block, so every alarm is a false one.
    """
    days = duration / timedelta(days=1)
    candidates = np.unique(scores[~np.isnan(scores)])[::-1]
    chosen = float(candidates[0])
    for k in candidates:
        if count_alarms(scores > k) / days > rate:
            break
        chosen = float(k)
    return chosen


def gate_outcome(
    times: Sequence[datetime],
    clean_scores: np.ndarray,
    scores: np.ndarray,
    incidents: Sequence[Incident],
    classes: Sequence[str],
    interval: timedelta,
    window: timedelta,
    rate: float,
) -> GateOutcome:
    """Threshold from the clean scores at rate, then detection, control and quiet share."""
    steps = {b - a for a, b in zip(times, times[1:])}
    if steps != {interval}:
        raise ValueError("the gate block must be a regular grid without gaps")
    duration = times[-1] + interval - times[0]
    k = clean_threshold(clean_scores, duration, rate)
    found = evaluate_events(times, scores > k, incidents, classes, interval, duration)
    control = evaluate_events(times, clean_scores > k, incidents, classes, interval, duration)
    if len(merge_alerts(times, clean_scores > k, interval)) != count_alarms(clean_scores > k):
        raise RuntimeError(f"the fast alarm count differs from merge_alerts at k = {k}")
    return GateOutcome(
        threshold=k,
        detected=tuple(d is not None for d in found.delays),
        control=tuple(d is not None for d in control.delays),
        quiet_share=float((scores > k)[quiet_mask(times, incidents)].mean()),
        cap=share_cap(times, incidents, interval, window),
    )


def gate_rows(
    times: Sequence[datetime], train_bounds: tuple[datetime, datetime], gate: timedelta
) -> tuple[list[int], list[int]]:
    """Return the training rows before the gate block, and those of the gate block."""
    low, high = train_bounds
    before = [k for k, t in enumerate(times) if low <= t < high - gate]
    block = [k for k, t in enumerate(times) if high - gate <= t < high]
    return before, block


def d4_incidents(profile: dict, seed: int, gate: timedelta = GATE_BLOCK) -> list[Incident]:
    """Schedule diagnostic incidents in the gate block, by the rules of the other splits."""
    high = split_bounds(profile)["train"][1]
    rng = np.random.default_rng([seed, zlib.crc32(b"d4_gate_block")])
    return _schedule_split(profile, "train", (high - gate, high), rng)


def d4_seed(
    times: Sequence[datetime],
    clean: np.ndarray,
    injected: np.ndarray,
    incidents: Sequence[Incident],
    classes: Sequence[str],
    train_bounds: tuple[datetime, datetime],
    interval: timedelta,
    configs: Sequence[L1Config] = L1_GRID,
    random_states: Sequence[int] = D4_RANDOM_STATES,
    gate: timedelta = GATE_BLOCK,
    tail: timedelta = STOPPING_TAIL,
    max_epochs: int = MAX_EPOCHS,
) -> tuple[dict, dict]:
    """Run D-4 on one seed. Rows outside the training split are never read.

    Returns ({system: {rate: GateOutcome}}, {system: FitInfo}). Systems are "B1 2 h", "B1 8 h",
    then "<config> rs <random state>". Both detectors are fitted on clean rows before the block.
    """
    before, block = gate_rows(times, train_bounds, gate)
    block_times = [times[k] for k in block]
    if any(i.start < block_times[0] or i.end > block_times[-1] + interval for i in incidents):
        raise ValueError("an incident lies outside the gate block")
    before_times = [times[k] for k in before]
    fit_values, clean_block, injected_block = clean[before], clean[block], injected[block]
    ids = ["gate"] * len(block)
    outcomes: dict[str, dict[float, GateOutcome]] = {}
    fits: dict[str, FitInfo] = {}

    def record(system: str, hours: int, score) -> None:
        clean_scores, scores = score(clean_block), score(injected_block)
        outcomes[system] = {
            rate: gate_outcome(block_times, clean_scores, scores, incidents, classes, interval,
                               timedelta(hours=hours), rate)
            for rate in (GAIN_RATE, HARM_RATE)
        }

    for hours in D4_B1_HOURS:
        chart = fit_control_chart(
            before_times, fit_values, window_samples(hours, interval), interval, flatness=True
        )
        record(f"B1 {hours} h", hours,
               lambda v, chart=chart: score_control_chart(chart, block_times, v, ids))
    for config in configs:
        for state in random_states:
            started = time.perf_counter()
            model = fit_autoencoder(before_times, fit_values, config, interval, state,
                                    max_epochs=max_epochs, tail=tail)
            system = f"{config.name} rs {state}"
            fits[system] = FitInfo(time.perf_counter() - started, model.epochs, model.best_epoch,
                                   weights_sha256(model))
            record(system, config.hours,
                   lambda v, model=model: score_autoencoder(model, block_times, v, ids))
    return outcomes, fits


def best_b1(per_window: Mapping[int, GateOutcome]) -> tuple[int, GateOutcome]:
    """B1's better window at one rate: more detected, then larger k, then shorter W."""
    return max(
        per_window.items(), key=lambda item: (sum(item[1].detected), item[1].threshold, -item[0])
    )


def d4_rules(
    classes: Sequence[str],
    b1_gain: Sequence[bool],
    b1_harm: Sequence[bool],
    gain: Sequence[bool],
    harm: Sequence[bool],
    control: Sequence[bool],
    shares_ok: bool,
) -> tuple[str, bool, bool]:
    """Return (a), (b) and (c) for one configuration, pooled over the seeds.

    classes and every flag list run over the same incidents in one order. gain and b1_gain are
    at 0.25 per day, harm and b1_harm at 1 per day, control at 0.25 per day on the clean block.
    (a) is "pass", "FAIL" or "not measurable"; "not measurable" counts as not shown.
    """
    misses = [k for k, hit in enumerate(b1_gain) if not hit]
    if len(misses) < MIN_MISSES:
        rule_a = "not measurable"
    else:
        rule_a = "pass" if 3 * sum(gain[k] for k in misses) >= len(misses) else "FAIL"

    def found(flags, own):
        return sum(hit for hit, c in zip(flags, classes) if c == own)

    rule_b = (
        sum(b1_harm) - sum(harm) <= MAX_FEWER
        and all(found(b1_harm, c) - found(harm, c) <= MAX_FEWER_PER_CLASS for c in set(classes))
        and shares_ok
    )
    return rule_a, rule_b, sum(control) <= MAX_CONTROL


def _d4_one_seed(job: tuple[str, int]) -> tuple[int, list[Incident], dict, dict]:
    profile_path, seed = job
    profile = load_profile(profile_path)
    interval = timedelta(minutes=profile["sampling"]["interval_minutes"])
    incidents = d4_incidents(profile, seed)
    sensor_ids = [s["id"] for s in profile["sensors"]]
    clean = simulate(profile, seed).reported
    injected = simulate_run(profile, seed, incidents).reported
    clean, injected = (np.column_stack([r[i] for i in sensor_ids]) for r in (clean, injected))
    classes = [c["id"] for c in profile["incident_classes"]]
    outcomes, fits = d4_seed(timestamps(profile), clean, injected, incidents, classes,
                             split_bounds(profile)["train"], interval)
    return seed, incidents, outcomes, fits


def d4_main(profile_path: str) -> None:
    profile = load_profile(profile_path)
    classes = [c["id"] for c in profile["incident_classes"]]
    with ProcessPoolExecutor(len(SEEDS)) as pool:  # one process per seed, one BLAS thread each
        results = list(pool.map(_d4_one_seed, [(profile_path, seed) for seed in SEEDS]))

    print("All data is simulated. D-4 on the training splits only: gate block = the last"
          f" {GATE_BLOCK.days} days, stopping tail = the {STOPPING_TAIL.days} days before it.\n")
    print("| Seed | System | Rate | k | Detected | Control | Quiet share | q(W) |")
    print("|---" * 8 + "|")
    for seed, _, outcomes, _ in results:
        for system, by_rate in outcomes.items():
            for rate, o in by_rate.items():
                print(f"| {seed} | {system} | {rate:g} | {o.threshold:.4f} | {sum(o.detected)}"
                      f" of {len(o.detected)} | {sum(o.control)} | {o.quiet_share:.4f}"
                      f" | {o.cap:.4f} |")

    print("\nFits: seconds, epochs run, best epoch, SHA-256 of weights and constants (first 16)\n")
    print("| Seed | System | Seconds | Epochs | Best | SHA-256 |\n" + "|---" * 6 + "|")
    for seed, _, _, fits in results:
        for system, f in fits.items():
            print(f"| {seed} | {system} | {f.seconds:.1f} | {f.epochs} | {f.best_epoch}"
                  f" | `{f.sha256[:16]}` |")

    incident_classes = [i.class_id for _, incidents, _, _ in results for i in incidents]
    b1: dict[float, list[bool]] = {}
    print()
    for rate in (GAIN_RATE, HARM_RATE):
        b1[rate] = []
        for seed, _, outcomes, _ in results:
            hours, chosen = best_b1({h: outcomes[f"B1 {h} h"][rate] for h in D4_B1_HOURS})
            print(f"B1 at {rate:g} per day, seed {seed}: W = {hours} h")
            b1[rate] += chosen.detected

    def pooled(system: str, rate: float, field: str) -> list[bool]:
        return [x for _, _, outcomes, _ in results for x in getattr(outcomes[system][rate], field)]

    def class_cells(flags: Sequence[bool]) -> str:
        return " | ".join(
            f"{sum(hit for hit, c in zip(flags, incident_classes) if c == own)}"
            f" of {incident_classes.count(own)}"
            for own in classes
        )

    systems = [f"{c.name} rs {s}" for c in L1_GRID for s in D4_RANDOM_STATES]
    print("\nPer class at 1 per day, pooled over the seeds (detected of total)\n")
    print("| System | " + " | ".join(classes) + " |\n" + "|---" * (1 + len(classes)) + "|")
    print(f"| B1 (better W) | {class_cells(b1[HARM_RATE])} |")
    for system in systems:
        print(f"| {system} | {class_cells(pooled(system, HARM_RATE, 'detected'))} |")

    misses = sum(not hit for hit in b1[GAIN_RATE])
    print(f"\nB1 misses at {GAIN_RATE:g} per day: {misses} of {len(b1[GAIN_RATE])}."
          f" B1 detected at {HARM_RATE:g} per day: {sum(b1[HARM_RATE])}.\n")
    print("| System | Gain hits | Detected at 1/day | Control at 0.25/day | Shares within q"
          " | (a) | (b) | (c) | Decides |\n" + "|---" * 9 + "|")
    kept = []
    for system in systems:
        gain = pooled(system, GAIN_RATE, "detected")
        harm = pooled(system, HARM_RATE, "detected")
        control = pooled(system, GAIN_RATE, "control")
        shares_ok = all(
            outcomes[system][HARM_RATE].quiet_share <= outcomes[system][HARM_RATE].cap
            for _, _, outcomes, _ in results
        )
        rule_a, rule_b, rule_c = d4_rules(
            incident_classes, b1[GAIN_RATE], b1[HARM_RATE], gain, harm, control, shares_ok
        )
        hits = sum(g for g, b in zip(gain, b1[GAIN_RATE]) if not b)
        decides = system.endswith(f"rs {D4_RANDOM_STATES[0]}")
        if decides and rule_b and rule_c:
            kept.append(system.split()[0])
        print(f"| {system} | {hits} of {misses} | {sum(harm)} | {sum(control)} | {shares_ok}"
              f" | {rule_a} | {'pass' if rule_b else 'FAIL'} | {'pass' if rule_c else 'FAIL'}"
              f" | {'yes' if decides else 'no'} |")
    print(f"\nConfigurations left for validation: {kept or 'none: stop and ask Huy'}")


if __name__ == "__main__":
    if sys.argv[2:] == ["d4"]:
        d4_main(sys.argv[1])
    else:
        main(sys.argv[1])
