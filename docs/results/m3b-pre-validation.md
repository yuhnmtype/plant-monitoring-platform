# M3b pre-validation gate (slice 3a)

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

## Known weaknesses

| Weakness | Found from | Action | Status |
|---|---|---|---|
| A held sensor value can be hard to see at W = 2 h: the residual keeps moving against the daily profile, so the dispersion does not fall to 0 | Training split, slice 3a design note | Flatness chart on the raw value, adopted by the rule above. Its benefit was not demonstrated by D-2 | fixed (rule passed, gain not shown) |
| At long W one alarm can match two incidents, which inflates recall and gives a delay of 0 | Incident schedule (D-1) | Only W = 2 h and 8 h are eligible for threshold selection | fixed for selection; sensitivity rows at 24 h and 48 h still carry it |
| The D-2 rule rests on 5 incidents per class and one seed, and its counts are saturated | D-2 and its control | Not repeated with a changed rule after seeing the result | not fixed, in Known limits of `docs/specs/m3.md` |
| Acceptance rule did not test gain and had no pre-fixed control | D-2 review | Kept the decision; policy amended for later rules; sensitivity row without the chart in 3b/3c | not fixed, reported |
