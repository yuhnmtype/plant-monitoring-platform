# M3b pre-validation gate (slice 3a, D-3 added in slice 3b)

All data is simulated. No score was computed on validation or test data. Measured on 2026-12-16.

| Item | Value |
|---|---|
| Base commit | `838eb40` (the slice 3a changes were uncommitted when measured) |
| Profile | `water_treatment`, injection parameters frozen by the tag `m3-injection-frozen` |
| Seeds | D-1: 42-46; D-2: 42 |
| numpy | 2.5.4 |
| Tests | 312 passed, 0 skipped (database running) |
| ruff | All checks passed |
| Command | `python -m plantmon.evaluation.diagnostics profiles/water_treatment/profile.yaml` |

## D-1: can one alarm match two incidents? (schedule only, no scores)

Count of consecutive incident pairs with next.start - prev.end < W + 4 x interval. A window W is eligible for threshold selection only if the count is 0 in every split and seed.

| Seed | Split | Incidents | W = 2 h | W = 8 h | W = 24 h | W = 48 h |
|---|---|---|---|---|---|---|
| 42 | train | 0 | 0 | 0 | 0 | 0 |
| 42 | validation | 35 | 0 | 0 | 1 | 20 |
| 42 | test | 35 | 0 | 0 | 0 | 20 |
| 43 | train | 0 | 0 | 0 | 0 | 0 |
| 43 | validation | 35 | 0 | 0 | 2 | 20 |
| 43 | test | 35 | 0 | 0 | 0 | 15 |
| 44 | train | 0 | 0 | 0 | 0 | 0 |
| 44 | validation | 35 | 0 | 0 | 1 | 19 |
| 44 | test | 35 | 0 | 0 | 0 | 19 |
| 45 | train | 0 | 0 | 0 | 0 | 0 |
| 45 | validation | 35 | 0 | 0 | 1 | 14 |
| 45 | test | 35 | 0 | 0 | 2 | 22 |
| 46 | train | 0 | 0 | 0 | 0 | 0 |
| 46 | validation | 35 | 0 | 0 | 2 | 21 |
| 46 | test | 35 | 0 | 0 | 1 | 18 |

**Eligible: W = 2 h and 8 h.** W = 24 h and 48 h are computed later only as labelled sensitivity rows. The zero counts of the training split are empty: it holds no incidents.

## D-2: does B1 get the flatness chart? (training split only)

Setup, fixed before measuring:

- The training split holds no incidents (criteria section 1, item 5), so the rule could not be applied as first written. Huy chose on 2026-12-16 to inject diagnostic incidents into an in-memory copy of the training split: 35 incidents (5 per class), scheduled by the rules of the other splits with their own random stream, and injected with the frozen parameters. Nothing is stored, and neither the runs nor the criteria change.
- B1 is fitted on the clean training rows and scores the injected copy.
- p99 is the 99th percentile (numpy linear) of the defined scores outside [start, end + W) of every diagnostic incident. An incident counts as above if its highest score over [start, end + W) exceeds p99.

Acceptance rule (Huy, 2026-12-16, written before measuring). The chart is adopted only if all three hold at every eligible W: (a) at least 4 of 5 hold incidents (`stuck_sensor`) exceed p99 with flatness; (b) p99 with flatness / p99 without <= 1.10; (c) every other class loses at most 1 incident above p99.

| W | Flatness | p99 | sensor_drift | stuck_sensor | weak_pump | valve_fault | manipulated_readings | manipulated_commands | replayed_data |
|---|---|---|---|---|---|---|---|---|---|
| 2 h | without | 3.8407 | 5 of 5 | 5 of 5 | 5 of 5 | 5 of 5 | 5 of 5 | 5 of 5 | 5 of 5 |
| 2 h | with | 3.9734 | 5 of 5 | 5 of 5 | 5 of 5 | 5 of 5 | 5 of 5 | 5 of 5 | 5 of 5 |
| 8 h | without | 3.7964 | 4 of 5 | 5 of 5 | 5 of 5 | 5 of 5 | 5 of 5 | 5 of 5 | 5 of 5 |
| 8 h | with | 3.8482 | 5 of 5 | 5 of 5 | 5 of 5 | 5 of 5 | 5 of 5 | 5 of 5 | 5 of 5 |

| W | p99 ratio | (a) | (b) | (c) |
|---|---|---|---|---|
| 2 h | 1.0345 | pass | pass | pass |
| 8 h | 1.0137 | pass | pass | pass |

**Decision by the rule: the flatness chart is adopted.**

### What D-2 does not show

- **No measured gain on the class the chart was added for.** B1 without flatness already put 5 of 5 `stuck_sensor` incidents above p99 at both windows. The only count that changed is `sensor_drift` at 8 h (4 to 5). The rule tests that the chart does little harm, not that it helps.
- **The counts are saturated and partly due to chance.** Control, added after the result and not part of the rule: on the clean training rows, with the same time spans and no injected incident, B1 exceeds p99 in 5 of 35 spans at 2 h without flatness (4 with) and in 1 of 35 at 8 h (1 with).
- The acceptance rule tested harm but not gain and had no control fixed in advance. It predates the amended weakness policy in CLAUDE.md, which now requires both. The chart was kept because the rule was fixed before measuring; dropping it after seeing the result would be post hoc.
- These counts are not recall. p99 is not the threshold that validation will select.

## D-3: the stop at the first budget crossing (training split only, added in slice 3b)

Measured on 2026-12-19 with the same command, on base commit `83db378` with the slice 3b changes uncommitted, numpy 2.5.4. D-1 and D-2 gave the same numbers as above. No score was computed on validation or test data.

Why: with the selection rule as first written, recall 1.0 is always reachable. At the smallest threshold nearly every timestamp alerts and the alerts merge into one alarm over the whole split, which matches every incident and is no false alarm. The new rule stops before the first point over the budget (`docs/specs/m3.md`, row 22; `docs/deviations.md`).

Setup: B1 with the flatness chart, fitted on the clean training rows, 500 thresholds at evenly spaced quantiles of the scores. The incidents are the 35 diagnostic incidents of D-2, in the same injected copy.

Acceptance rule (design note of slice 3b, accepted by Huy on 2026-12-19, written before measuring). All three must hold at W = 2 h and 8 h:

- **Control, no incidents:** on the clean training rows of seeds 42-46, false alarms per day exceed 2, the largest budget, somewhere on the grid. Otherwise the stop would never act.
- **Gain:** the new rule selects a point with 0 multi-match alarms (alarms that match more than one incident) at all four budgets.
- **Harm:** the new rule detects at most 1 incident fewer than the best grid point that meets the budget and has 0 multi-match alarms.

Control, highest false alarms per day over the grid:

| Seed | W = 2 h | W = 8 h | W = 24 h | W = 48 h |
|---|---|---|---|---|
| 42 | 5.781 | 3.318 | 2.038 | 1.449 |
| 43 | 5.907 | 3.414 | 1.942 | 1.447 |
| 44 | 5.822 | 3.260 | 2.060 | 1.411 |
| 45 | 5.984 | 3.321 | 2.033 | 1.447 |
| 46 | 5.893 | 3.241 | 1.953 | 1.542 |

Gain and harm, seed 42. For the new rule and then the old rule: threshold, detected of 35, false alarms per day, multi-match alarms. Best is the reference of the harm part.

| W | Budget | k | Det. | FA/day | Multi | old k | Det. | FA/day | Multi | Best | Gain | Harm |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2 h | 0.25 | 4.4500 | 34 | 0.170 | 0 | 1.2239 | 35 | 0.233 | 8 | 34 | pass | pass |
| 2 h | 0.5 | 3.8859 | 35 | 0.490 | 0 | 3.8859 | 35 | 0.490 | 0 | 35 | pass | pass |
| 2 h | 1 | 3.8859 | 35 | 0.490 | 0 | 3.8859 | 35 | 0.490 | 0 | 35 | pass | pass |
| 2 h | 2 | 3.8859 | 35 | 0.490 | 0 | 3.8859 | 35 | 0.490 | 0 | 35 | pass | pass |
| 8 h | 0.25 | 3.6038 | 34 | 0.227 | 0 | 1.1853 | 35 | 0.244 | 11 | 34 | pass | pass |
| 8 h | 0.5 | 3.6038 | 34 | 0.227 | 0 | 1.2817 | 35 | 0.496 | 4 | 34 | pass | pass |
| 8 h | 1 | 3.6038 | 34 | 0.227 | 0 | 1.3935 | 35 | 0.995 | 3 | 34 | pass | pass |
| 8 h | 2 | 2.5636 | 35 | 1.616 | 0 | 2.5636 | 35 | 1.616 | 0 | 35 | pass | pass |
| 24 h | 0.25 | 3.4293 | 29 | 0.164 | 0 | 1.2105 | 35 | 0.230 | 9 | 29 | pass | pass |
| 24 h | 0.5 | 3.0745 | 31 | 0.375 | 0 | 1.3634 | 35 | 0.493 | 8 | 31 | pass | pass |
| 24 h | 1 | 2.5282 | 34 | 0.896 | 1 | 1.5404 | 35 | 0.997 | 7 | 31 | FAIL | pass |
| 24 h | 2 | 2.2492 | 35 | 1.397 | 1 | 2.2492 | 35 | 1.397 | 1 | 31 | FAIL | pass |
| 48 h | 0.25 | 3.1749 | 29 | 0.192 | 7 | 1.2748 | 35 | 0.247 | 11 | 8 | FAIL | pass |
| 48 h | 0.5 | 3.0510 | 30 | 0.247 | 7 | 1.4287 | 35 | 0.488 | 11 | 8 | FAIL | pass |
| 48 h | 1 | 2.2132 | 35 | 0.992 | 7 | 2.2132 | 35 | 0.992 | 7 | 8 | FAIL | pass |
| 48 h | 2 | 2.2132 | 35 | 0.992 | 7 | 2.2132 | 35 | 0.992 | 7 | 8 | FAIL | pass |

**Decision by the rule: all three parts hold at W = 2 h and 8 h. The stop is adopted.**

- **The gain was demonstrated.** The old rule selects a merged point at W = 2 h for budget 0.25 and at W = 8 h for budgets 0.25, 0.5 and 1 (3 to 11 multi-match alarms, thresholds 1.19 to 1.39). At the other budgets both rules select the same point. The price is 1 incident of 35 (34 instead of 35), which the old rule gained only through merged alarms.
- **At W = 24 h and 48 h, which decide nothing, the rule is not enough.** Multi-match alarms remain at some budgets (1 at 24 h, 7 at 48 h), as D-1 led to expect. The peak of false alarms per day is 1.94 to 2.06 at 24 h and 1.41 to 1.54 at 48 h, so at budget 2 the stop may never act and a merged point can still be selected.
- Limits: gain and harm rest on one seed and on scores of the split B1 was fitted on, with 35 incidents in 365 days instead of 90. The detected counts are not a validation result.

## Known weaknesses

| Weakness | Found from | Action | Status |
|---|---|---|---|
| A held sensor value can be hard to see at W = 2 h: the residual keeps moving against the daily profile, so the dispersion does not fall to 0 | Training split, slice 3a design note | Flatness chart on the raw value, adopted by the rule above. Its benefit was not demonstrated by D-2 | fixed (rule passed, gain not shown) |
| At long W one alarm can match two incidents, which inflates recall and gives a delay of 0 | Incident schedule (D-1) | Only W = 2 h and 8 h are eligible for threshold selection | fixed for selection; sensitivity rows at 24 h and 48 h still carry it |
| The D-2 rule rests on 5 incidents per class and one seed, and its counts are saturated | D-2 and its control | Not repeated with a changed rule after seeing the result | not fixed, in Known limits of `docs/specs/m3.md` |
| Acceptance rule did not test gain and had no pre-fixed control | D-2 review | Kept the decision; policy amended for later rules; sensitivity row without the chart in 3b/3c | not fixed, reported |
| The threshold rule of criteria section 4 always finds recall 1.0, through a low threshold whose alerts merge into a few very long alarms | Reading the code, slice 3b design note, before any validation score | Selection stops at the first budget crossing; D-3 passed at W = 2 h and 8 h and showed a gain; recorded as a deviation | fixed for W = 2 h and 8 h; at W = 24 h and 48 h (sensitivity rows) it can still occur at budget 2 |
