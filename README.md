# plant-monitoring-platform

A generic monitoring platform for industrial plants, built and evaluated entirely on simulated data. It aims to store sensor readings without any plant-specific code in the core, detect incidents and compare detectors against baselines under evaluation criteria fixed in advance, and record who accessed or changed what in an audit log. Plants are added as profiles: a water treatment plant first, then an engine test cell as the test of whether the core is really generic. This is a portfolio project and claims no real industrial (OT) experience.

**All data is simulated.**

## Status

| Milestone | Scope | Status |
|---|---|---|
| M0 | Decisions, evaluation criteria, repo skeleton | Done |
| M1 | Seeded simulator (simulated data), incident schedule with validator, PostgreSQL store, one-command demo; evaluation criteria frozen by the tag `eval-criteria-v1` | Done |
| M2 | Schema, indexes, data-quality checks, profile 2 | Done |
| M3 | Statistical detection and frozen evaluation | Done |
| M4 | ML method and public-benchmark evaluation | Done |
| M5 | Dashboard, alerts, monthly KPI report | Not started |
| M6 | Audit logging, detection rules, threat model | Not started |
| M7 | Docker and CI | Not started |
| M8 | Azure, demo, one-page summary, tag v1.0 | Not started |

Allowed values: Not started / In progress / Done. CV bullets are written only for Done items.

M2: a second simulated profile (a fictional engine test cell) runs through the same core, with zero changed lines under `src/plantmon` and `db` between the tags `profile1-done` and `profile2-done`. The core capabilities for operating regimes were added before `profile1-done`, so that result does not cover them; see the [generality report](docs/generality-report-m2.md).

## How to run

Needs Python 3.15 and a running Docker. In Windows PowerShell, from the repo root:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m plantmon demo --profile water_treatment
```

This starts a local PostgreSQL container, stores one simulated run and writes `data/generated/chart.png`. Stop the database with `docker compose down`.

## Running the tests

With the database up (`docker compose up -d --wait db`), this runs ruff and the full pytest in a Linux container with the same Python and package versions as the `.venv` (`docker/test/`; why: `docs/deviations.md`, 2026-12-27):

```powershell
.\docker\test\run.ps1
```

## Results

**All data is simulated.** The numbers below come from the test split, which was evaluated once (2026-12-20), at thresholds chosen on the validation split and frozen before by the tag `m3-thresholds-frozen`. Sources: [test results](docs/results/m3c-test.md) and, for the choice of thresholds, [validation results](docs/results/m3b-validation.md).

Two systems are compared: B1, a statistical control chart, and R0, a baseline that alerts when a reading leaves its nominal range. Main result, seed 42, with a budget of 1 false alarm per day:

| System | Detected | Recall [95% interval] | Quiet alert share | False alarms per day | Event precision |
|---|---|---|---|---|---|
| B1, control chart | 34 of 35 | 0.971 [0.914, 1.000] | 5.2% | 0.92 | 0.294 |
| R0, nominal ranges | 0 of 35 | 0.000 [0.000, 0.000] | 0.0% | 0.00 | - |

B1 on the repeat seeds 43-46 at the same budget, mean ± standard deviation: recall 0.950 ± 0.027, quiet alert share 6.6% ± 3.6%, false alarms per day 0.53 ± 0.36.

B1 beats R0 by the rule fixed in the [evaluation criteria](docs/evaluation-criteria-v1.md): the recall difference is 0.971 [0.914, 1.000] on seed 42, within the false-alarm budget. In the other direction, R0 against B1, the label is "no evidence of a difference": the rule gives it to every pair that does not qualify, also when the second system is clearly better.

The quiet alert share is the share of the timestamps outside every incident that raise an alert. Event precision is the share of alarms that match an incident. Intervals are 95% bootstrap intervals over the 35 incidents.

All 29 frozen configurations. S1 (B1 without the flatness chart) and S2 (B1 with windows of 24 and 48 hours) are sensitivity checks and are never used for "beats":

| Seed | System | Budget per day | Window (h) | Detected | Recall [95% interval] | Quiet alert share | False alarms per day | Event precision |
|---|---|---|---|---|---|---|---|---|
| 42 | R0 | - | - | 0 of 35 | 0.000 [0.000, 0.000] | 0.0% | 0.00 | - |
| 42 | B1 | 0.25 | 2 | 32 of 35 | 0.914 [0.800, 1.000] | 2.9% | 0.14 | 0.729 |
| 42 | B1 | 0.5 | 2 | 33 of 35 | 0.943 [0.857, 1.000] | 3.5% | 0.33 | 0.552 |
| 42 | B1 | 1 | 2 | 34 of 35 | 0.971 [0.914, 1.000] | 5.2% | 0.92 | 0.294 |
| 42 | B1 | 2 | 2 | 35 of 35 | 1.000 [1.000, 1.000] | 7.3% | 1.47 | 0.212 |
| 42 | S1 | 0.25 | 2 | 32 of 35 | 0.914 [0.800, 1.000] | 2.8% | 0.12 | 0.761 |
| 42 | S1 | 0.5 | 2 | 34 of 35 | 0.971 [0.914, 1.000] | 3.6% | 0.43 | 0.487 |
| 42 | S1 | 1 | 2 | 34 of 35 | 0.971 [0.914, 1.000] | 3.9% | 0.54 | 0.430 |
| 42 | S1 | 2 | 8 | 35 of 35 | 1.000 [1.000, 1.000] | 56.6% | 1.85 | 0.176 |
| 42 | S2 | 0.25 | 48 | 33 of 35 | 0.943 [0.857, 1.000] | 55.0% | 0.01 | 0.950 |
| 42 | S2 | 0.5 | 48 | 35 of 35 | 1.000 [1.000, 1.000] | 92.2% | 0.23 | 0.344 |
| 42 | S2 | 1 | 48 | 35 of 35 | 1.000 [1.000, 1.000] | 92.2% | 0.23 | 0.344 |
| 42 | S2 | 2 | 24 | 35 of 35 | 1.000 [1.000, 1.000] | 78.5% | 0.95 | 0.265 |
| 43 | R0 | - | - | 0 of 35 | 0.000 [0.000, 0.000] | 0.0% | 0.00 | - |
| 43 | B1 | 1 | 2 | 33 of 35 | 0.943 [0.857, 1.000] | 3.8% | 0.51 | 0.418 |
| 43 | S1 | 1 | 2 | 33 of 35 | 0.943 [0.857, 1.000] | 3.4% | 0.40 | 0.478 |
| 43 | S2 | 1 | 48 | 33 of 35 | 0.943 [0.857, 1.000] | 71.8% | 0.27 | 0.444 |
| 44 | R0 | - | - | 0 of 35 | 0.000 [0.000, 0.000] | 0.0% | 0.00 | - |
| 44 | B1 | 1 | 2 | 34 of 35 | 0.971 [0.914, 1.000] | 5.9% | 0.95 | 0.306 |
| 44 | S1 | 1 | 2 | 35 of 35 | 1.000 [1.000, 1.000] | 5.3% | 0.87 | 0.319 |
| 44 | S2 | 1 | 48 | 35 of 35 | 1.000 [1.000, 1.000] | 88.3% | 0.27 | 0.306 |
| 45 | R0 | - | - | 0 of 35 | 0.000 [0.000, 0.000] | 0.0% | 0.00 | - |
| 45 | B1 | 1 | 2 | 34 of 35 | 0.971 [0.914, 1.000] | 4.8% | 0.58 | 0.411 |
| 45 | S1 | 1 | 2 | 34 of 35 | 0.971 [0.914, 1.000] | 4.6% | 0.53 | 0.422 |
| 45 | S2 | 1 | 24 | 35 of 35 | 1.000 [1.000, 1.000] | 66.3% | 0.93 | 0.303 |
| 46 | R0 | - | - | 0 of 35 | 0.000 [0.000, 0.000] | 0.0% | 0.00 | - |
| 46 | B1 | 1 | 8 | 32 of 35 | 0.914 [0.800, 1.000] | 11.9% | 0.08 | 0.821 |
| 46 | S1 | 1 | 2 | 33 of 35 | 0.943 [0.857, 1.000] | 4.9% | 0.87 | 0.295 |
| 46 | S2 | 1 | 48 | 34 of 35 | 0.971 [0.914, 1.000] | 83.6% | 0.32 | 0.293 |

### Negative results and limits

- **R0 detected nothing.** It found 0 of 35 incidents on every seed, on validation and on test, and raised no alarm on test. B1 therefore beats a very weak baseline; this says little about how it compares with a stronger detector.
- **Most B1 alarms are false.** On seed 42 at budget 1, 84 of 119 alarms match no incident. The budget limits false alarms per day, not their share.
- **High recall of S1 and S2 can be bought with long alarms.** S1 at budget 2 detected 35 of 35 but was in alert for 56.6% of the quiet time. S2 was in alert for 55.0% to 92.2% of it in every configuration. These results are not useful detection. The weakness was seen on validation, and the thresholds were kept unchanged for the test.
- **No gain shown for the flatness chart.** The check on training data (D-2 in the [pre-validation diagnostics](docs/results/m3b-pre-validation.md)) showed none. On test, S1 detected at least as many incidents as B1 in all 8 pairs with the same seed and budget.
- **Deviation from the plan.** Threshold selection stops at the first budget crossing. This rule was added before any validation score was computed, because the original one could select a threshold that alerts nearly all the time ([deviations](docs/deviations.md)).
- **Next.** A labelled v2 with a cap on the quiet alert share, checked on new seeds from 47 up, is planned for the start of M4. The results above stay as they are.

### M4

**All data is simulated.** M4 added L1, an autoencoder (a small neural network that rebuilds the readings and alerts when the rebuilding error is large), and B1 v2, which is B1 with the selection rule v2 (a cap on the quiet alert share). Both were compared with B1 and R0 on new seeds 47-51 and on BATADAL, a public benchmark of simulated data. M4 also tested D1, a rule that calls each detected incident a fault or an attack. Thresholds and rules were chosen on validation data only and frozen by the tags `m4-thresholds-frozen`, `m4-d1-frozen` and `m4-batadal-frozen`. Each test split was then evaluated once, on 2026-12-30. Every scored run ran in the `docker/test` container ([deviations](docs/deviations.md), 2026-12-27). Sources: [simulator test](docs/results/m4-test.md), [BATADAL test](docs/results/m4-batadal-test.md), [simulator validation](docs/results/m4-validation.md), [BATADAL selection](docs/results/m4-batadal-validation.md), [D1 before the test](docs/results/m4-d1-pretest.md).

Simulator, seed 47, budget of 1 false alarm per day:

| System | Detected | False alarms per day | Quiet alert share |
|---|---|---|---|
| R0, nominal ranges | 0 of 35 | 0.000 | 0.0000 |
| B1 v2, control chart | 31 of 35 | 0.099 | 0.0265 |
| L1 v2, autoencoder | 32 of 35 | 1.209 | 0.0549 |

- L1 v2 against B1 v2: 1 incident won, 0 lost, recall difference 0.029 [0.000, 0.086]: "no evidence of a difference".
- L1 v2 against R0: recall difference 0.914 [0.800, 1.000], but "trade-off", because L1 v2 had 1.209 false alarms per day, above the budget and above R0.
- B1 v2 against R0: recall difference 0.886 [0.771, 0.971]: "beats".
- L1 may be called an improvement only if it beats both B1 v2 and R0. It does not.
- Repeat seeds 48-51 at budget 1, mean (sd): B1 v2 recall 0.914 (0.047), 0.299 (0.343) false alarms per day; L1 v2 recall 0.943 (0.040), 0.508 (0.473) false alarms per day; R0 recall 0.000. B1 under the M3 rule and B1 v2 gave the same result on every test entry.

**D1, fault or attack.** On the incidents that B1 v2 detected at budget 1, pooled over seeds 47-51 (159 incidents), D1 was right for 0.805 [0.742, 0.862], against 0.528 for always guessing the more common type. The claim fixed in advance (lower end above that baseline) holds. Limits: the same author wrote the simulator and D1. `manipulated_readings` was called a fault in 25 of 25 detected incidents; the spec predicted this before any measurement, because by construction such an attack breaks a relation between sensors as a fault does.

BATADAL test file (7 attacks, budget 1):

| System | Detected | False alarms per day |
|---|---|---|
| R0, substitute ranges | 7 of 7 | 0.781 |
| B1 v2 | 2 of 7 | 0.000 |
| L1 v2 | 6 of 7 | 0.034 |

- L1 v2 against B1 v2: 4 won, 0 lost, 0.571 [0.143, 0.857]: "beats". L1 v2 against R0: 0 won, 1 lost: "no evidence of a difference". R0 against B1 v2: "beats". So L1 is not an improvement here either.
- B1 v2 found 7 of 7 attacks on dataset 04, where its threshold was chosen, but 2 of 7 on the test file. Likely cause (INFERRED, checked against the sweep file, not tested): every budget reached 7 of 7, so the tie-break "larger threshold first" chose the largest threshold that still found all 7, and that edge did not carry over.

### Negative results and limits (M4)

- **L1 is not an improvement.** On the simulator it shows no evidence of a difference from B1 v2 and a trade-off against R0; on BATADAL it beats B1 v2 but not R0.
- **L1 exceeded the false-alarm budget on test.** 1.209 per day on seed 47 and 1.088 on seed 48, at a budget of 1.
- **B1 v2 dropped on BATADAL** from 7 of 7 on dataset 04 to 2 of 7 on the test file.
- **R0 is not a stable baseline.** It found 0 of 35 on every simulator seed but 7 of 7 on BATADAL, with 0.781 false alarms per day.
- **stuck_sensor is still the weakest class.** B1 v2 found 17 of 25 over seeds 47-51 (it was also missed in M3).
- **One simulator, one author.** The incidents, the detectors and D1 come from the same person, who knew the M3 results.
- **One benchmark dataset, 7 attacks, no repeat seeds.** The intervals are wide (B1 v2 recall on BATADAL 0.286 [0.000, 0.714]). The BATADAL attack lists and the check against them come from the same benchmark authors.
- **Next.** A labelled v2 would test a tie-break that does not choose the largest threshold when recall saturates, and better handling of pumps with few running hours, on fresh data. The results above stay as they are.

## Known limitations

- All data is simulated, and the simulator and the detectors are written by the same author.
- The simulator has a daily cycle but no annual cycle.
- The validation and test splits hold 35 incidents each, so the confidence intervals are wide.
- Incidents weaker than 3 sigma_s (the standard deviation of a sensor after its daily profile is removed) are not evaluated, so nothing is claimed about them.
- B1 looks at each sensor on its own and does not use relations between sensors.
- Telling faults from attacks is evaluated only by D1 on the simulator: 0.805 [0.742, 0.862] against a baseline of 0.528, with a rule written by the author of the simulator, which called all 25 detected `manipulated_readings` attacks a fault.
- Profile 2 does not test whether the incident injection code is generic.

The [M3 spec](docs/specs/m3.md) has the full list of known limits.
