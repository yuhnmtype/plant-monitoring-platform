# Backlog

Triage questions for every new idea:

1. Which job-description gap does it fill?
2. How many hours does it take?
3. What gets cut to make room?

| Idea | Gap | Hours | What gets cut | Outcome (replace / buffer / Future work) |
|---|---|---|---|---|
| `follows`: lag | None named; simulator realism only | About 2 (estimate) | Nothing while it stays in Future work | Future work |
| `follows`: integrator relation (tank level = integral of inflow minus outflow) | None named; simulator realism only | About 4 (estimate) | Nothing while it stays in Future work | Future work |
| Regime-dependent gain or noise (relations and noise level that change with the context state) | None named; simulator realism only | About 4 (estimate) | Nothing while it stays in Future work | Future work |
| Context schedules other than `daily_hours` (test cycles not tied to the clock) | None named; simulator realism only | About 5 (estimate) | Nothing while it stays in Future work | Future work |
| Behaviour checks in data quality (stuck value, physical limits) | None named; this is detector work under the M2 decision, not pipeline integrity | About 3 (estimate) | Nothing while it stays in Future work | Future work |
| A separate `python -m plantmon dq --run <id>` command | None named; convenience | Not estimated | Nothing while it stays in Future work | Future work |
| Context row count check (when a profile has states, context rows equal the kept timestamps) | None named; pipeline integrity | Not estimated | Nothing while it stays in Future work | Future work |
| Injection targets for profile 2, as a labelled v2 of the profile (profile 2 is frozen at `profile2-done`) | Tests that the injection code is generic; M3 does not test it (`docs/specs/m3.md`, Q5) | Not estimated | Nothing while it stays in Future work | Future work |
| Relation-residual detector B2: scores the deviation from the profile's `follows` relations | Relation-based classes that a per-sensor baseline can miss (weak pump, valve fault, manipulated readings) | Not estimated | Nothing while it stays in Future work | Future work |
| Threshold selection v2: the first-crossing rule plus a cap on the quiet alert share (share of incident-free timestamps that alert), with the cap fixed in advance, checked on new seeds 47 and up. Labelled v2; the v1 results stay | None named; fixes the weakness found after validation in slice 3b (S1 at budget 2 and S2 reach high recall by alerting about half the time or more, `docs/results/m3b-validation.md`) | Not estimated | Nothing | Must item of M4 (Huy, 2026-12-21), with the cap 5% + tail(W), `docs/specs/m4.md` |
| Harder incident set: magnitudes of about 1.5-3 sigma_s, fixed before any result, as a labelled v2 experiment | None named; gives detectors room to differ. In M3, B1 missed only 1 to 3 of 35 test incidents per seed at budget 1, and "beats" needs at least 4 more detections with none lost. Ceiling found before any M4 result (weakness policy, `docs/specs/m4.md`) | About 8 (estimate; needs a new injection freeze and chart review) | Nothing while it waits | After M8 (Huy, 2026-12-21) |
| PCA reconstruction error as a control for L1 | None named; shows whether a gain comes from the network or from any reconstruction, since the simulator's relations are linear | About 2 (estimate) | Nothing while it waits | Only if L1 shows a gain, then descriptive only (Huy, 2026-12-21) |
| Stuck-value detector on raw readings (for example N consecutive equal or near-equal samples) for `stuck_sensor`, the open weakness of B1 and L1 (M3 test 4/5; flatness chart no gain; L1 weaker in D-4). Labelled v2 idea, checked on new seeds only | None named; targets `stuck_sensor` (B1 missed 3 of its 25 test incidents at budget 1 in M3, READ from ADR 0008) | Not estimated | Nothing while it waits | Not scheduled (Huy, 2026-12-24) |
| Report the EPyT-Flow BATADAL test-label bug upstream: it divides by 15 minutes on hourly data, so 100 of 407 attack hours are right. With a minimal reproduction | Open-source contribution | About 1 (estimate) | Nothing while it waits | Not scheduled |
| pillow 13.0.0, GHSA-rr9w-vmjp-9cg9 (moderate, DoS, local): no patched release as of 2026-12-28; surfaced when docker/test/requirements-test.txt pinned it directly; only reached via matplotlib in core/chart.py; upgrade after m4-done (environment frozen for the M4 test run), then rebuild docker/test and re-run ruff + pytest. | None named; dependency hygiene (Dependabot alert, left open) | Not estimated | Nothing | After m4-done (Huy, 2026-12-28) |
| starlette TestClient warns that httpx is deprecated in favour of httpx2 (seen 2027-01-01 with fastapi 0.170.9 / starlette 1.11.2); revisit when pins are next updated; not urgent, tests pass | None named; dependency hygiene | Not estimated | Nothing | When pins are next updated |

Free-form formulas in `follows` are not planned.
