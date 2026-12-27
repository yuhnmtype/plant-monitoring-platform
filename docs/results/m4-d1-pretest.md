# M4 D1 before the test run: D1-T and the freeze (2026-12-27)

All data is simulated. No test split was read and no D1 test score exists. Rules, design and
interpretations: `docs/specs/m4.md` ("D1 design", I28-I39). Every number below was computed
in the test container `docker/test/` (Python 3.15.0, Linux, same package versions as the `.venv`;
`docs/deviations.md`, 2026-12-27). D1-T ran once, with the code at `841868a`.

## D1-T (training data of seeds 42-46 only, run once)

Command: `.\docker\test\run.ps1 python -m plantmon.evaluation.d1 profiles/water_treatment/profile.yaml d1t`
(29 s). The D-4 copies of the training splits: gate block = the last 91 days with 35 diagnostic
incidents per seed; the lines and c are fitted on the clean rows before the block; B1 at its
clean threshold for 1 false alarm per day, better window per seed.

| Seed | B1 W | k | c | Detected | Alarm rows (min-max) | Clean spans called fault |
|---|---|---|---|---|---|---|
| 42 | 2 h | 3.4230 | 3.5989 | 34 of 35 | 1-38 | 0 |
| 43 | 2 h | 3.5866 | 3.6508 | 35 of 35 | 1-39 | 0 |
| 44 | 8 h | 2.7622 | 3.4274 | 33 of 35 | 1-86 | 1 |
| 45 | 2 h | 3.4468 | 3.3812 | 35 of 35 | 7-44 | 0 |
| 46 | 2 h | 3.3408 | 3.5037 | 34 of 35 | 13-38 | 0 |

Calls per class, pooled over the detected incidents:

| Class | Type | Detected | Called fault | Called attack |
|---|---|---|---|---|
| sensor_drift | fault | 23 of 25 | 20 | 3 |
| stuck_sensor | fault | 23 of 25 | 14 | 9 |
| weak_pump | fault | 25 of 25 | 25 | 0 |
| valve_fault | fault | 25 of 25 | 25 | 0 |
| manipulated_readings | attack | 25 of 25 | 25 | 0 |
| manipulated_commands | attack | 25 of 25 | 0 | 25 |
| replayed_data | attack | 25 of 25 | 0 | 25 |

Detected: 171 of 175. Accuracy 0.7836 (134 of 171), 95% bootstrap interval [0.7193, 0.8421]
(10,000 resamples, seed 20261214). Majority-type baseline 0.5614 (96 faults of 171).
Confusion: fault called fault 84, fault called attack 12, attack called fault 25, attack called
attack 50.

| Rule (fixed before measuring) | Measured | Limit | Verdict |
|---|---|---|---|
| (a) Gain | lower end 0.7193 | above 0.5614 | pass |
| (b) Harm | 12 of 96 detected faults called attack = 0.1250 | at most 0.20 | pass |
| (c) Control | 1 of 175 clean spans called fault | at most 9 | pass |

**Mechanical verdict: D1-T passes all three rules.** By Q7, D1 is frozen as it is and evaluated
once on test whatever this verdict was.

### Against what was stated in advance

- The spec expected about 81% if all incidents were detected; D1-T measured 78.4% on 171.
- `manipulated_readings` was expected to be called "fault" every time (wrong by construction):
  25 of 25, as expected.
- `stuck_sensor`: 9 of 23 called "attack", more than the spec's expectation (only the sensor in no
  pair, about 1 in 6, so about 4). Not explained here; reported and not tuned.
- `sensor_drift`: 3 of 23 called "attack", close to the expected 1 in 6.

### Timing of the run against the rule commits

D1-T ran before the rule commits were pushed. The rules (the D1 design in the spec and the D1-T
code) are in `d727b9c`, and the container is in `841868a`; both were committed at
2026-12-27T16:26:23Z. The D1-T output was captured at 2026-12-27T16:30:49Z. Just before the run,
`git ls-remote origin` showed `main` at `2bf2fe8` and no `m4-slice3` branch, and a later check
showed `main` at `841868a`. Git does not record when a push happened, so the push time is not
known here; the push came after the run, not before. Neither commit was changed after the run.
Changes made after the run (I36, I39) touch only the freeze input and the training-row check, not
the D1-T rules.

### Equivalence check on the stored training rows (not a new D1-T)

The D-4 copies exist in memory only; nothing of them is stored. D1-T above ran on training rows
regenerated in the container (Linux). The stored rows of seeds 42-46 were generated on Windows
and differ in the last bit. The decisions were recomputed with the stored rows in place of the
regenerated ones: clean rows = stored rows; the injected copy = stored rows wherever injection
left the regenerated value unchanged, otherwise the regenerated injected value. Scratch script,
training split only, 2026-12-27.

| Seed | Max abs diff, stored vs regenerated | B1 W same | k bit-identical | c (regenerated / stored) | Detected same | Calls same | Control same |
|---|---|---|---|---|---|---|---|
| 42 | 5.7e-14 | yes | no | 3.598946 / 3.598946 | 35 of 35 | 34 of 34 | 35 of 35 |
| 43 | 5.7e-14 | yes | no | 3.650755 / 3.650755 | 35 of 35 | 35 of 35 | 35 of 35 |
| 44 | 5.7e-14 | yes | no | 3.427392 / 3.427392 | 35 of 35 | 33 of 33 | 35 of 35 |
| 45 | 5.7e-14 | yes | yes | 3.381236 / 3.381236 | 35 of 35 | 35 of 35 | 35 of 35 |
| 46 | 8.5e-14 | yes | yes | 3.503682 / 3.503682 | 35 of 35 | 34 of 34 | 35 of 35 |

All 171 calls, all 175 detected flags and all 175 control calls are identical. k differs in the
last bit for seeds 42-44 without changing any decision. The D1-T verdict remains that of the
single run above.

## Freeze file

Command: `.\docker\test\run.ps1 -Writable python -m plantmon.evaluation.d1 profiles/water_treatment/profile.yaml freeze`,
run a second time after I36 changed (option A, Huy, 2026-12-27); the first file, fitted on
regenerated rows, was replaced. `docs/results/m4-d1-frozen.json` (SHA-256 of the file
`0d10b6f324e95e8a0dc4e2838782ad5e0495c0ef20fd80abbb3ab8dc6ba47c42`, LF, 0 CR) holds, per seed
47-51, the SHA-256 of the stored training rows, the three pairs (intercept, slope, σ), c and the
constants' SHA-256. The fit uses the stored training rows (I36), the rows L1 was fitted on.

| Seed | Stored vs regenerated, max abs diff | Rows SHA-256 (first 16) | c | Constants SHA-256 (first 16) |
|---|---|---|---|---|
| 47 | 5.684e-14 | `10e11754372b95b0` | 3.4645 | `2ba43ace9cce875e` |
| 48 | 5.684e-14 | `3a7c4a2993c2420d` | 3.5541 | `6fad523c704ea2d8` |
| 49 | 8.527e-14 | `326213eb3e5be35d` | 3.5627 | `5a3d97e0e05dbdf5` |
| 50 | 5.684e-14 | `9d9d0309e83b022f` | 3.5508 | `c1b7497667d659fe` |
| 51 | 8.527e-14 | `cfdba2c5b3cc3e89` | 3.4817 | `ad3111e0d5312a41` |

Check, as the test command will do it: the stored training rows were read again, their hash
matched the recorded one exactly, they were within 1e-12 of the regenerated rows, and D1 refit
on them matched the constants hash for all 5 seeds. Seed 49's constants hash differs from the
replaced file (`8433c95097a1e4ed`), whose fit used the regenerated rows; the other four are the
same.

The fitted lines are close to the profile's (for seed 47: gain 2.699 and offset 11.06 against
2.7 and 11; σ 3.01, 0.050 and 3.01 against noise 3.0, 0.05 and 3.0).

The file records `code_commit` `6715667`, the commit that holds the freeze code. It was written a
third time at that commit; compared with the file written before the commit, only `code_commit`
changed (all constants, constants hashes and rows hashes identical, RAN 2026-12-27).

### Closed: the stored training rows are not bit-identical to the regenerated ones

The stored rows (Windows) and the rows regenerated in the container (Linux) differ in the last bit
in about 0.4% of the cells (835-851 of 210,240 per seed; largest 8.5e-14, relative 4.1e-16).
INFERRED cause: math-library rounding, as the Windows-only readings hash in `tests/test_inject.py`
already records. Closed on 2026-12-27 before any test split was read: the freeze is fitted on the
stored rows (I36), and the training-row check is now an exact hash of the stored rows plus a 1e-12
tolerance against regenerated rows (I39).

## Known weaknesses

| Weakness | Status |
|---|---|
| `manipulated_readings` is always called "fault" (by construction) | Known before measuring; reported (negative) |
| `stuck_sensor` called "attack" 9 of 23, more than expected | Found in D1-T; reported, not tuned |
| Alarms of 1 row lie outside the calibration range of c (4-32 rows, I31) | Known before measuring; not recalibrated |
| D1-T ran on rows regenerated on Linux, not on the stored Windows rows of seeds 42-46 | Checked: all decisions identical on the stored rows (table above) |
| Last-bit differences between the stored rows and the regenerated rows | Closed: I36 and I39 |
| The 1e-12 tolerance is weaker than exact equality against regenerated rows | Exact hash of the stored rows is kept (I39 (i)) |
| The author knows how the simulator builds each class | Known limit (spec); the README must say so |
