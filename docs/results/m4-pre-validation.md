# M4 pre-validation gate D-4 (slice 1)

All data is simulated. Only the training splits of seeds 42-46 were read. No score was computed on validation or test data, and the runs of seeds 47-51 do not exist yet. Measured on 2026-12-23, run once.

| Item | Value |
|---|---|
| Commit | `4f681ec` (clean tree) |
| Command | `python -m plantmon.evaluation.diagnostics profiles/water_treatment/profile.yaml d4` |
| Profile | `water_treatment`, unchanged, injection parameters frozen by the tag `m3-injection-frozen` |
| Seeds | 42-46, training splits only |
| Versions | numpy 2.5.4, scikit-learn 1.10.0, threadpoolctl 3.8.0, one BLAS thread |
| Wall time | 3 min 38 s (5 processes, one per seed) |
| Tests at commit | 399 passed (database running); ruff: All checks passed |

Setup and limits are in `docs/specs/m4.md`, section "Gate D-4 for L1", fixed before this run. `random_state` 0 decides; 1 and 2 are reported only.

## Result

All four configurations pass (a), (b) and (c) at `random_state` 0. **Configurations left for validation: L1-a, L1-b, L1-c, L1-d.** None leaves the grid.

| Config (rs 0) | (a) Gain: of B1's 10 misses at 0.25/day, L1 detects (limit >= 4) | (b) Detected at 1/day, vs B1 171 (limit: at most 9 fewer than B1, >= 162) | (b) Worst class vs B1 (limit <= 5 fewer) | (b) Share <= q(W) on every seed | (c) Control hits at 0.25/day (limit <= 20) |
|---|---|---|---|---|---|
| L1-a | 6 | 171 | stuck_sensor 22 vs 23 (1 fewer) | yes | 11 |
| L1-b | 7 | 170 | stuck_sensor 20 vs 23 (3 fewer) | yes | 12 |
| L1-c | 4 | 167 | stuck_sensor 19 vs 23 (4 fewer) | yes | 7 |
| L1-d | 4 | 167 | stuck_sensor 19 vs 23 (4 fewer) | yes | 7 |

The control rate at `random_state` 0 (7-12 of 175 clean spans, 4-7%) implies that about 0.4-0.7 of B1's 10 missed incidents would be hit by chance, so 4-7 detected is well above chance (INFERRED from the gate's own numbers).

Correction (2026-12-23, before this file was committed): the rule (b) column was first labelled "limit >= 166". The code checks at most 9 fewer than B1, which is >= 162 here; every configuration also clears 166 (lowest 167). See row I19 of `docs/specs/m4.md`.

Margins (from the tables below):
- (a) L1-c and L1-d pass with 4 of 10, exactly the smallest count that reaches 1/3. With `random_state` 1, L1-c still has 4 and L1-d has 5.
- (b) The per-class limit is reached exactly by L1-c with `random_state` 1 (stuck_sensor 18 vs 23, 5 fewer), which does not decide.
- (b) All L1 quiet shares are below q(W) with room: L1 at W = 2 h at most 0.0529 against about 0.085, at W = 8 h at most 0.1716 against about 0.189.
- (c) 7 to 13 of 175 across all random states, under the limit of 20 and near the chance estimate of about 11 in the spec (INFERRED there).

Negative and notable results, given the same weight:
- **L1 is weaker than B1 on stuck_sensor** in every configuration and random state (18 to 22 of 25, B1 23 of 25). It is better on sensor_drift (24-25 vs 23) and loses one manipulated_commands incident in L1-a and L1-d (every random state) and in L1-c with rs 0.
- **The gain counts are small.** B1 misses only 10 of 175 at 0.25 per day, just above the "not measurable" floor of 9. The gain of L1-c and L1-d rests on 4 incidents.
- **B1 at W = 8 h breaks the v2 share cap** at 1 per day on seeds 42, 44, 45 and 46 (0.1901, 0.2115, 0.2009, 0.2115 against q of about 0.189). The cap does not apply to B1 in this gate; it shows the long-alarm effect that rule v2 addresses in validation.
- Detected counts at 1 per day are near saturation (B1 171 of 175), so rule (b) can show little harm in total.

## All numbers, as printed by the run

| Seed | System | Rate | k | Detected | Control | Quiet share | q(W) |
|---|---|---|---|---|---|---|---|
| 42 | B1 2 h | 0.25 | 4.2201 | 32 of 35 | 0 | 0.0327 | 0.0849 |
| 42 | B1 2 h | 1 | 3.4230 | 34 of 35 | 7 | 0.0562 | 0.0849 |
| 42 | B1 8 h | 0.25 | 3.7297 | 32 of 35 | 5 | 0.1302 | 0.1895 |
| 42 | B1 8 h | 1 | 2.9365 | 32 of 35 | 9 | 0.1901 | 0.1895 |
| 42 | L1-a rs 0 | 0.25 | 6.1285 | 34 of 35 | 1 | 0.0315 | 0.0849 |
| 42 | L1-a rs 0 | 1 | 4.6086 | 34 of 35 | 4 | 0.0464 | 0.0849 |
| 42 | L1-a rs 1 | 0.25 | 6.0892 | 34 of 35 | 1 | 0.0318 | 0.0849 |
| 42 | L1-a rs 1 | 1 | 4.6636 | 34 of 35 | 4 | 0.0463 | 0.0849 |
| 42 | L1-a rs 2 | 0.25 | 6.0523 | 34 of 35 | 1 | 0.0316 | 0.0849 |
| 42 | L1-a rs 2 | 1 | 4.6785 | 34 of 35 | 4 | 0.0459 | 0.0849 |
| 42 | L1-b rs 0 | 0.25 | 5.9441 | 32 of 35 | 2 | 0.0315 | 0.0849 |
| 42 | L1-b rs 0 | 1 | 4.2947 | 34 of 35 | 7 | 0.0494 | 0.0849 |
| 42 | L1-b rs 1 | 0.25 | 5.9709 | 33 of 35 | 2 | 0.0303 | 0.0849 |
| 42 | L1-b rs 1 | 1 | 4.2250 | 34 of 35 | 6 | 0.0508 | 0.0849 |
| 42 | L1-b rs 2 | 0.25 | 5.9970 | 33 of 35 | 2 | 0.0313 | 0.0849 |
| 42 | L1-b rs 2 | 1 | 4.3714 | 34 of 35 | 8 | 0.0482 | 0.0849 |
| 42 | L1-c rs 0 | 0.25 | 4.2700 | 32 of 35 | 1 | 0.1347 | 0.1895 |
| 42 | L1-c rs 0 | 1 | 3.2608 | 34 of 35 | 6 | 0.1696 | 0.1895 |
| 42 | L1-c rs 1 | 0.25 | 4.4377 | 32 of 35 | 1 | 0.1316 | 0.1895 |
| 42 | L1-c rs 1 | 1 | 3.3435 | 33 of 35 | 7 | 0.1685 | 0.1895 |
| 42 | L1-c rs 2 | 0.25 | 4.4932 | 32 of 35 | 1 | 0.1317 | 0.1895 |
| 42 | L1-c rs 2 | 1 | 3.2807 | 33 of 35 | 7 | 0.1716 | 0.1895 |
| 42 | L1-d rs 0 | 0.25 | 4.6141 | 31 of 35 | 0 | 0.1185 | 0.1895 |
| 42 | L1-d rs 0 | 1 | 3.2090 | 33 of 35 | 6 | 0.1619 | 0.1895 |
| 42 | L1-d rs 1 | 0.25 | 4.5793 | 32 of 35 | 1 | 0.1189 | 0.1895 |
| 42 | L1-d rs 1 | 1 | 3.3292 | 33 of 35 | 6 | 0.1535 | 0.1895 |
| 42 | L1-d rs 2 | 0.25 | 4.3618 | 31 of 35 | 1 | 0.1205 | 0.1895 |
| 42 | L1-d rs 2 | 1 | 3.2367 | 33 of 35 | 6 | 0.1588 | 0.1895 |
| 43 | B1 2 h | 0.25 | 4.2513 | 33 of 35 | 3 | 0.0303 | 0.0848 |
| 43 | B1 2 h | 1 | 3.5866 | 35 of 35 | 7 | 0.0491 | 0.0848 |
| 43 | B1 8 h | 0.25 | 3.4390 | 32 of 35 | 2 | 0.1287 | 0.1893 |
| 43 | B1 8 h | 1 | 2.9092 | 32 of 35 | 9 | 0.1877 | 0.1893 |
| 43 | L1-a rs 0 | 0.25 | 5.7373 | 32 of 35 | 3 | 0.0302 | 0.0848 |
| 43 | L1-a rs 0 | 1 | 4.4341 | 33 of 35 | 8 | 0.0453 | 0.0848 |
| 43 | L1-a rs 1 | 0.25 | 5.8534 | 32 of 35 | 3 | 0.0300 | 0.0848 |
| 43 | L1-a rs 1 | 1 | 4.4676 | 33 of 35 | 8 | 0.0451 | 0.0848 |
| 43 | L1-a rs 2 | 0.25 | 5.8832 | 32 of 35 | 3 | 0.0298 | 0.0848 |
| 43 | L1-a rs 2 | 1 | 4.4937 | 33 of 35 | 8 | 0.0450 | 0.0848 |
| 43 | L1-b rs 0 | 0.25 | 5.5430 | 31 of 35 | 2 | 0.0305 | 0.0848 |
| 43 | L1-b rs 0 | 1 | 4.0879 | 33 of 35 | 8 | 0.0482 | 0.0848 |
| 43 | L1-b rs 1 | 0.25 | 5.6678 | 31 of 35 | 3 | 0.0300 | 0.0848 |
| 43 | L1-b rs 1 | 1 | 4.0941 | 33 of 35 | 8 | 0.0479 | 0.0848 |
| 43 | L1-b rs 2 | 0.25 | 5.7491 | 31 of 35 | 3 | 0.0297 | 0.0848 |
| 43 | L1-b rs 2 | 1 | 4.1269 | 32 of 35 | 8 | 0.0471 | 0.0848 |
| 43 | L1-c rs 0 | 0.25 | 4.5152 | 28 of 35 | 1 | 0.1202 | 0.1893 |
| 43 | L1-c rs 0 | 1 | 3.2908 | 31 of 35 | 8 | 0.1440 | 0.1893 |
| 43 | L1-c rs 1 | 0.25 | 4.7659 | 28 of 35 | 1 | 0.1187 | 0.1893 |
| 43 | L1-c rs 1 | 1 | 3.2226 | 32 of 35 | 8 | 0.1477 | 0.1893 |
| 43 | L1-c rs 2 | 0.25 | 4.7708 | 28 of 35 | 1 | 0.1190 | 0.1893 |
| 43 | L1-c rs 2 | 1 | 3.2062 | 32 of 35 | 8 | 0.1476 | 0.1893 |
| 43 | L1-d rs 0 | 0.25 | 4.3025 | 30 of 35 | 3 | 0.1211 | 0.1893 |
| 43 | L1-d rs 0 | 1 | 3.2169 | 31 of 35 | 8 | 0.1450 | 0.1893 |
| 43 | L1-d rs 1 | 0.25 | 4.2245 | 31 of 35 | 4 | 0.1206 | 0.1893 |
| 43 | L1-d rs 1 | 1 | 3.2255 | 31 of 35 | 7 | 0.1447 | 0.1893 |
| 43 | L1-d rs 2 | 0.25 | 4.4409 | 31 of 35 | 4 | 0.1172 | 0.1893 |
| 43 | L1-d rs 2 | 1 | 3.1172 | 33 of 35 | 9 | 0.1497 | 0.1893 |
| 44 | B1 2 h | 0.25 | 4.2868 | 31 of 35 | 1 | 0.0308 | 0.0850 |
| 44 | B1 2 h | 1 | 3.4397 | 32 of 35 | 7 | 0.0547 | 0.0850 |
| 44 | B1 8 h | 0.25 | 3.4026 | 32 of 35 | 2 | 0.1416 | 0.1902 |
| 44 | B1 8 h | 1 | 2.7622 | 33 of 35 | 6 | 0.2115 | 0.1902 |
| 44 | L1-a rs 0 | 0.25 | 5.2721 | 34 of 35 | 1 | 0.0327 | 0.0850 |
| 44 | L1-a rs 0 | 1 | 3.9913 | 34 of 35 | 7 | 0.0503 | 0.0850 |
| 44 | L1-a rs 1 | 0.25 | 5.1418 | 34 of 35 | 1 | 0.0329 | 0.0850 |
| 44 | L1-a rs 1 | 1 | 4.0226 | 34 of 35 | 6 | 0.0492 | 0.0850 |
| 44 | L1-a rs 2 | 0.25 | 5.2201 | 34 of 35 | 1 | 0.0328 | 0.0850 |
| 44 | L1-a rs 2 | 1 | 3.9837 | 34 of 35 | 7 | 0.0504 | 0.0850 |
| 44 | L1-b rs 0 | 0.25 | 5.9196 | 32 of 35 | 3 | 0.0317 | 0.0850 |
| 44 | L1-b rs 0 | 1 | 4.0591 | 34 of 35 | 7 | 0.0528 | 0.0850 |
| 44 | L1-b rs 1 | 0.25 | 5.9395 | 32 of 35 | 3 | 0.0319 | 0.0850 |
| 44 | L1-b rs 1 | 1 | 4.0534 | 34 of 35 | 7 | 0.0529 | 0.0850 |
| 44 | L1-b rs 2 | 0.25 | 5.8858 | 33 of 35 | 3 | 0.0318 | 0.0850 |
| 44 | L1-b rs 2 | 1 | 4.0501 | 34 of 35 | 7 | 0.0523 | 0.0850 |
| 44 | L1-c rs 0 | 0.25 | 3.7053 | 33 of 35 | 1 | 0.1286 | 0.1902 |
| 44 | L1-c rs 0 | 1 | 2.9724 | 33 of 35 | 8 | 0.1588 | 0.1902 |
| 44 | L1-c rs 1 | 0.25 | 3.6550 | 33 of 35 | 0 | 0.1263 | 0.1902 |
| 44 | L1-c rs 1 | 1 | 2.8655 | 33 of 35 | 7 | 0.1608 | 0.1902 |
| 44 | L1-c rs 2 | 0.25 | 3.8006 | 33 of 35 | 1 | 0.1259 | 0.1902 |
| 44 | L1-c rs 2 | 1 | 2.9038 | 33 of 35 | 7 | 0.1603 | 0.1902 |
| 44 | L1-d rs 0 | 0.25 | 4.6337 | 31 of 35 | 1 | 0.1269 | 0.1902 |
| 44 | L1-d rs 0 | 1 | 3.2751 | 34 of 35 | 11 | 0.1590 | 0.1902 |
| 44 | L1-d rs 1 | 0.25 | 4.6361 | 31 of 35 | 1 | 0.1269 | 0.1902 |
| 44 | L1-d rs 1 | 1 | 3.3523 | 34 of 35 | 7 | 0.1566 | 0.1902 |
| 44 | L1-d rs 2 | 0.25 | 4.6837 | 33 of 35 | 1 | 0.1269 | 0.1902 |
| 44 | L1-d rs 2 | 1 | 3.3744 | 34 of 35 | 7 | 0.1558 | 0.1902 |
| 45 | B1 2 h | 0.25 | 4.3751 | 34 of 35 | 4 | 0.0313 | 0.0846 |
| 45 | B1 2 h | 1 | 3.4468 | 35 of 35 | 10 | 0.0548 | 0.0846 |
| 45 | B1 8 h | 0.25 | 3.5220 | 31 of 35 | 3 | 0.1379 | 0.1884 |
| 45 | B1 8 h | 1 | 2.7751 | 32 of 35 | 14 | 0.2009 | 0.1884 |
| 45 | L1-a rs 0 | 0.25 | 5.6057 | 35 of 35 | 3 | 0.0308 | 0.0846 |
| 45 | L1-a rs 0 | 1 | 4.3990 | 35 of 35 | 11 | 0.0450 | 0.0846 |
| 45 | L1-a rs 1 | 0.25 | 5.5620 | 35 of 35 | 3 | 0.0311 | 0.0846 |
| 45 | L1-a rs 1 | 1 | 4.3451 | 35 of 35 | 11 | 0.0461 | 0.0846 |
| 45 | L1-a rs 2 | 0.25 | 5.5686 | 35 of 35 | 3 | 0.0309 | 0.0846 |
| 45 | L1-a rs 2 | 1 | 4.3707 | 35 of 35 | 11 | 0.0456 | 0.0846 |
| 45 | L1-b rs 0 | 0.25 | 5.5791 | 34 of 35 | 2 | 0.0325 | 0.0846 |
| 45 | L1-b rs 0 | 1 | 4.2070 | 34 of 35 | 5 | 0.0488 | 0.0846 |
| 45 | L1-b rs 1 | 0.25 | 5.7039 | 34 of 35 | 2 | 0.0320 | 0.0846 |
| 45 | L1-b rs 1 | 1 | 4.2245 | 34 of 35 | 5 | 0.0487 | 0.0846 |
| 45 | L1-b rs 2 | 0.25 | 5.5575 | 34 of 35 | 2 | 0.0322 | 0.0846 |
| 45 | L1-b rs 2 | 1 | 4.1345 | 34 of 35 | 5 | 0.0497 | 0.0846 |
| 45 | L1-c rs 0 | 0.25 | 4.1396 | 33 of 35 | 1 | 0.1338 | 0.1884 |
| 45 | L1-c rs 0 | 1 | 3.0217 | 34 of 35 | 7 | 0.1611 | 0.1884 |
| 45 | L1-c rs 1 | 0.25 | 4.0047 | 33 of 35 | 3 | 0.1343 | 0.1884 |
| 45 | L1-c rs 1 | 1 | 3.1009 | 34 of 35 | 6 | 0.1594 | 0.1884 |
| 45 | L1-c rs 2 | 0.25 | 4.2165 | 34 of 35 | 2 | 0.1328 | 0.1884 |
| 45 | L1-c rs 2 | 1 | 3.1053 | 34 of 35 | 8 | 0.1591 | 0.1884 |
| 45 | L1-d rs 0 | 0.25 | 4.0477 | 32 of 35 | 1 | 0.1276 | 0.1884 |
| 45 | L1-d rs 0 | 1 | 3.1160 | 34 of 35 | 6 | 0.1516 | 0.1884 |
| 45 | L1-d rs 1 | 0.25 | 3.9927 | 33 of 35 | 0 | 0.1307 | 0.1884 |
| 45 | L1-d rs 1 | 1 | 3.2836 | 34 of 35 | 6 | 0.1477 | 0.1884 |
| 45 | L1-d rs 2 | 0.25 | 3.9922 | 33 of 35 | 2 | 0.1291 | 0.1884 |
| 45 | L1-d rs 2 | 1 | 3.1611 | 34 of 35 | 6 | 0.1506 | 0.1884 |
| 46 | B1 2 h | 0.25 | 4.2755 | 34 of 35 | 2 | 0.0325 | 0.0848 |
| 46 | B1 2 h | 1 | 3.3408 | 34 of 35 | 11 | 0.0612 | 0.0848 |
| 46 | B1 8 h | 0.25 | 3.5224 | 34 of 35 | 1 | 0.1471 | 0.1891 |
| 46 | B1 8 h | 1 | 2.7826 | 34 of 35 | 9 | 0.2115 | 0.1891 |
| 46 | L1-a rs 0 | 0.25 | 5.6238 | 35 of 35 | 3 | 0.0334 | 0.0848 |
| 46 | L1-a rs 0 | 1 | 4.1826 | 35 of 35 | 12 | 0.0493 | 0.0848 |
| 46 | L1-a rs 1 | 0.25 | 5.6294 | 35 of 35 | 4 | 0.0333 | 0.0848 |
| 46 | L1-a rs 1 | 1 | 4.1943 | 35 of 35 | 12 | 0.0493 | 0.0848 |
| 46 | L1-a rs 2 | 0.25 | 5.6056 | 35 of 35 | 4 | 0.0332 | 0.0848 |
| 46 | L1-a rs 2 | 1 | 4.2135 | 35 of 35 | 12 | 0.0492 | 0.0848 |
| 46 | L1-b rs 0 | 0.25 | 5.7194 | 35 of 35 | 3 | 0.0327 | 0.0848 |
| 46 | L1-b rs 0 | 1 | 4.2383 | 35 of 35 | 7 | 0.0489 | 0.0848 |
| 46 | L1-b rs 1 | 0.25 | 5.7575 | 35 of 35 | 3 | 0.0324 | 0.0848 |
| 46 | L1-b rs 1 | 1 | 4.2799 | 35 of 35 | 7 | 0.0482 | 0.0848 |
| 46 | L1-b rs 2 | 0.25 | 5.6560 | 35 of 35 | 3 | 0.0329 | 0.0848 |
| 46 | L1-b rs 2 | 1 | 4.2228 | 35 of 35 | 7 | 0.0488 | 0.0848 |
| 46 | L1-c rs 0 | 0.25 | 4.2489 | 35 of 35 | 3 | 0.1346 | 0.1891 |
| 46 | L1-c rs 0 | 1 | 3.1448 | 35 of 35 | 8 | 0.1657 | 0.1891 |
| 46 | L1-c rs 1 | 0.25 | 4.2681 | 35 of 35 | 3 | 0.1346 | 0.1891 |
| 46 | L1-c rs 1 | 1 | 3.2247 | 35 of 35 | 8 | 0.1626 | 0.1891 |
| 46 | L1-c rs 2 | 0.25 | 4.2838 | 35 of 35 | 3 | 0.1343 | 0.1891 |
| 46 | L1-c rs 2 | 1 | 3.1959 | 35 of 35 | 8 | 0.1628 | 0.1891 |
| 46 | L1-d rs 0 | 0.25 | 4.5262 | 33 of 35 | 2 | 0.1318 | 0.1891 |
| 46 | L1-d rs 0 | 1 | 3.4555 | 35 of 35 | 11 | 0.1545 | 0.1891 |
| 46 | L1-d rs 1 | 0.25 | 4.6093 | 33 of 35 | 2 | 0.1305 | 0.1891 |
| 46 | L1-d rs 1 | 1 | 3.4823 | 35 of 35 | 12 | 0.1540 | 0.1891 |
| 46 | L1-d rs 2 | 0.25 | 4.4254 | 34 of 35 | 3 | 0.1335 | 0.1891 |
| 46 | L1-d rs 2 | 1 | 3.4332 | 35 of 35 | 12 | 0.1569 | 0.1891 |

Fits: seconds, epochs run, best epoch, SHA-256 of weights and constants (first 16)

| Seed | System | Seconds | Epochs | Best | SHA-256 |
|---|---|---|---|---|---|
| 42 | L1-a rs 0 | 3.7 | 59 | 49 | `0b723c58c89a2f73` |
| 42 | L1-a rs 1 | 5.6 | 91 | 81 | `7241c1065108e247` |
| 42 | L1-a rs 2 | 3.7 | 59 | 49 | `5bf2d5d8d1fed6c2` |
| 42 | L1-b rs 0 | 5.1 | 71 | 61 | `2bad1971a0274e80` |
| 42 | L1-b rs 1 | 6.4 | 90 | 80 | `c4d3e2bb307cccaf` |
| 42 | L1-b rs 2 | 6.4 | 90 | 80 | `a5e810e776fae693` |
| 42 | L1-c rs 0 | 15.9 | 105 | 95 | `f0d8a534f682ead4` |
| 42 | L1-c rs 1 | 19.4 | 113 | 103 | `1a522d45466c83d4` |
| 42 | L1-c rs 2 | 16.7 | 99 | 89 | `3de57da4aaf5d97d` |
| 42 | L1-d rs 0 | 25.1 | 112 | 102 | `f7e2e00378608155` |
| 42 | L1-d rs 1 | 26.3 | 115 | 105 | `0d4ac225c200e5f1` |
| 42 | L1-d rs 2 | 33.9 | 148 | 138 | `5fd1dd441cdb2676` |
| 43 | L1-a rs 0 | 7.2 | 115 | 105 | `0c309e7226d8d6eb` |
| 43 | L1-a rs 1 | 5.2 | 85 | 75 | `cf22958824a4381e` |
| 43 | L1-a rs 2 | 5.1 | 81 | 71 | `a3ff208d1e414235` |
| 43 | L1-b rs 0 | 7.1 | 101 | 91 | `d9101c8856908a6c` |
| 43 | L1-b rs 1 | 6.8 | 95 | 85 | `dd143eb4bc587a06` |
| 43 | L1-b rs 2 | 7.9 | 111 | 101 | `bedcdce5b72e6738` |
| 43 | L1-c rs 0 | 19.3 | 116 | 106 | `e3a55880a1a392bf` |
| 43 | L1-c rs 1 | 14.4 | 86 | 76 | `2667bc762f08ded2` |
| 43 | L1-c rs 2 | 13.4 | 78 | 68 | `0ed1fff07ec0e1ba` |
| 43 | L1-d rs 0 | 28.7 | 125 | 115 | `cd1c2d3f12f19ba6` |
| 43 | L1-d rs 1 | 22.7 | 99 | 89 | `9492caff664e2b5a` |
| 43 | L1-d rs 2 | 30.3 | 131 | 121 | `0c44a7965a418f14` |
| 44 | L1-a rs 0 | 5.8 | 92 | 82 | `be661a89e48d87b6` |
| 44 | L1-a rs 1 | 4.9 | 79 | 69 | `7a8cca487180a446` |
| 44 | L1-a rs 2 | 8.0 | 128 | 118 | `f1f117b354e3ddc4` |
| 44 | L1-b rs 0 | 6.6 | 93 | 83 | `88115d0c21459a73` |
| 44 | L1-b rs 1 | 8.4 | 118 | 108 | `c75431e6a096a6f6` |
| 44 | L1-b rs 2 | 7.2 | 100 | 90 | `85b489349219e927` |
| 44 | L1-c rs 0 | 19.1 | 112 | 102 | `8c731512d7e322eb` |
| 44 | L1-c rs 1 | 14.5 | 85 | 75 | `f4da2fab5e28c0f7` |
| 44 | L1-c rs 2 | 24.5 | 142 | 132 | `6dc4d8a47e76b193` |
| 44 | L1-d rs 0 | 34.7 | 152 | 142 | `7682b374a3f7de40` |
| 44 | L1-d rs 1 | 30.7 | 134 | 124 | `4d741624d4bd2509` |
| 44 | L1-d rs 2 | 17.8 | 94 | 84 | `31a1ea4131d7f47d` |
| 45 | L1-a rs 0 | 5.9 | 94 | 84 | `67daf7ec29def516` |
| 45 | L1-a rs 1 | 7.1 | 113 | 103 | `8609f43669090509` |
| 45 | L1-a rs 2 | 5.3 | 86 | 76 | `cef68a1a02cad3c8` |
| 45 | L1-b rs 0 | 10.6 | 149 | 139 | `bc68129b77c38e0b` |
| 45 | L1-b rs 1 | 5.5 | 78 | 68 | `4474425d125cfa32` |
| 45 | L1-b rs 2 | 8.0 | 112 | 102 | `a42e50ed41309395` |
| 45 | L1-c rs 0 | 17.9 | 106 | 96 | `6f5479e2c4866d2a` |
| 45 | L1-c rs 1 | 17.9 | 107 | 97 | `a1d544f503cb1972` |
| 45 | L1-c rs 2 | 18.2 | 107 | 97 | `abbe59cbe41caa59` |
| 45 | L1-d rs 0 | 31.7 | 143 | 133 | `c74597a194babb0d` |
| 45 | L1-d rs 1 | 19.3 | 88 | 78 | `651d8dfdf5a64c76` |
| 45 | L1-d rs 2 | 36.4 | 178 | 168 | `1f6dd434b8f3cb20` |
| 46 | L1-a rs 0 | 6.7 | 107 | 97 | `586f30c1452a2d4e` |
| 46 | L1-a rs 1 | 5.9 | 97 | 87 | `c25f421b1e3a6e3a` |
| 46 | L1-a rs 2 | 8.8 | 142 | 132 | `a88701f226d6d884` |
| 46 | L1-b rs 0 | 7.7 | 109 | 99 | `26dbb6e049c3b213` |
| 46 | L1-b rs 1 | 8.2 | 115 | 105 | `474f9b51f5d14172` |
| 46 | L1-b rs 2 | 9.1 | 124 | 114 | `d734bc296d357da2` |
| 46 | L1-c rs 0 | 17.9 | 103 | 93 | `d5024cb2c9e35efc` |
| 46 | L1-c rs 1 | 18.8 | 111 | 101 | `3b5fb561842e3344` |
| 46 | L1-c rs 2 | 19.6 | 113 | 103 | `a17c04b1badd63c1` |
| 46 | L1-d rs 0 | 29.7 | 131 | 121 | `1c2181686142a0cd` |
| 46 | L1-d rs 1 | 28.6 | 126 | 116 | `6e1fc7c0a7305fb4` |
| 46 | L1-d rs 2 | 35.9 | 198 | 188 | `fe5030719de45846` |

B1 at 0.25 per day, seed 42: W = 2 h
B1 at 0.25 per day, seed 43: W = 2 h
B1 at 0.25 per day, seed 44: W = 8 h
B1 at 0.25 per day, seed 45: W = 2 h
B1 at 0.25 per day, seed 46: W = 2 h
B1 at 1 per day, seed 42: W = 2 h
B1 at 1 per day, seed 43: W = 2 h
B1 at 1 per day, seed 44: W = 8 h
B1 at 1 per day, seed 45: W = 2 h
B1 at 1 per day, seed 46: W = 2 h

Per class at 1 per day, pooled over the seeds (detected of total)

| System | sensor_drift | stuck_sensor | weak_pump | valve_fault | manipulated_readings | manipulated_commands | replayed_data |
|---|---|---|---|---|---|---|---|
| B1 (better W) | 23 of 25 | 23 of 25 | 25 of 25 | 25 of 25 | 25 of 25 | 25 of 25 | 25 of 25 |
| L1-a rs 0 | 25 of 25 | 22 of 25 | 25 of 25 | 25 of 25 | 25 of 25 | 24 of 25 | 25 of 25 |
| L1-a rs 1 | 25 of 25 | 22 of 25 | 25 of 25 | 25 of 25 | 25 of 25 | 24 of 25 | 25 of 25 |
| L1-a rs 2 | 25 of 25 | 22 of 25 | 25 of 25 | 25 of 25 | 25 of 25 | 24 of 25 | 25 of 25 |
| L1-b rs 0 | 25 of 25 | 20 of 25 | 25 of 25 | 25 of 25 | 25 of 25 | 25 of 25 | 25 of 25 |
| L1-b rs 1 | 25 of 25 | 20 of 25 | 25 of 25 | 25 of 25 | 25 of 25 | 25 of 25 | 25 of 25 |
| L1-b rs 2 | 24 of 25 | 20 of 25 | 25 of 25 | 25 of 25 | 25 of 25 | 25 of 25 | 25 of 25 |
| L1-c rs 0 | 24 of 25 | 19 of 25 | 25 of 25 | 25 of 25 | 25 of 25 | 24 of 25 | 25 of 25 |
| L1-c rs 1 | 24 of 25 | 18 of 25 | 25 of 25 | 25 of 25 | 25 of 25 | 25 of 25 | 25 of 25 |
| L1-c rs 2 | 24 of 25 | 18 of 25 | 25 of 25 | 25 of 25 | 25 of 25 | 25 of 25 | 25 of 25 |
| L1-d rs 0 | 24 of 25 | 19 of 25 | 25 of 25 | 25 of 25 | 25 of 25 | 24 of 25 | 25 of 25 |
| L1-d rs 1 | 24 of 25 | 19 of 25 | 25 of 25 | 25 of 25 | 25 of 25 | 24 of 25 | 25 of 25 |
| L1-d rs 2 | 25 of 25 | 20 of 25 | 25 of 25 | 25 of 25 | 25 of 25 | 24 of 25 | 25 of 25 |

B1 misses at 0.25 per day: 10 of 175. B1 detected at 1 per day: 171.

| System | Gain hits | Detected at 1/day | Control at 0.25/day | Shares within q | (a) | (b) | (c) | Decides |
|---|---|---|---|---|---|---|---|---|
| L1-a rs 0 | 6 of 10 | 171 | 11 | True | pass | pass | pass | yes |
| L1-a rs 1 | 6 of 10 | 171 | 12 | True | pass | pass | pass | no |
| L1-a rs 2 | 6 of 10 | 171 | 12 | True | pass | pass | pass | no |
| L1-b rs 0 | 7 of 10 | 170 | 12 | True | pass | pass | pass | yes |
| L1-b rs 1 | 7 of 10 | 170 | 13 | True | pass | pass | pass | no |
| L1-b rs 2 | 7 of 10 | 169 | 13 | True | pass | pass | pass | no |
| L1-c rs 0 | 4 of 10 | 167 | 7 | True | pass | pass | pass | yes |
| L1-c rs 1 | 4 of 10 | 167 | 8 | True | pass | pass | pass | no |
| L1-c rs 2 | 4 of 10 | 167 | 8 | True | pass | pass | pass | no |
| L1-d rs 0 | 4 of 10 | 167 | 7 | True | pass | pass | pass | yes |
| L1-d rs 1 | 5 of 10 | 167 | 8 | True | pass | pass | pass | no |
| L1-d rs 2 | 6 of 10 | 169 | 11 | True | pass | pass | pass | no |

Configurations left for validation: ['L1-a', 'L1-b', 'L1-c', 'L1-d']

## Known weaknesses

| Weakness | Found from | Action | Status |
|---|---|---|---|
| L1 detects fewer stuck_sensor incidents than B1 (up to 5 fewer of 25, at the limit, with rs 1 of L1-c) | D-4 (training split), this run | No change after seeing the gate. Per-class recall of L1 is reported in validation and test | not fixed, reported |
| Gain rests on B1's 10 misses, 4 to 7 hits; one injection draw per seed, 5 incidents per class | D-4 design and this run | Not repeated with changed limits (spec) | not fixed, reported |
| Control hits (7-13 of 175) are near chance (about 11, INFERRED in the spec), so part of every detected count is chance | D-4 rule (c) | Reported next to recall, as in M3 | not fixed, reported |
| B1 at W = 8 h exceeds q(W) at 1 per day on 4 of 5 seeds: long alarms | D-4, this run | Rule v2 cap applies to every system in the validation sweep | fix in place (v2 cap), effect to be shown in validation |
| Determinism and the weights hash depend on the thread count | Slice 1 design (ADR 0008) | One BLAS thread via public `threadpoolctl`, pinned versions, a test checks one thread; random states 1 and 2 shown above | fixed |
