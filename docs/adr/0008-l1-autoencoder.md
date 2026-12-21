# ADR 0008: L1 is a small dense autoencoder

- Status: Accepted (Huy, 2026-12-21)
- Date: 2026-12-21

## Context
Criteria section 3 asks for one ML method, L1, recorded in an ADR before it touches validation data and trained on the training split without labels. The baseline B1 looks at each sensor on its own. All data is simulated.

Huy chose on 2026-12-21 a dense autoencoder that reconstructs all sensors together, in scikit-learn, on CPU. This ADR fixes its exact form.

**Why an autoencoder.** Reconstruction error is a common way to detect anomalies in multivariate sensor data with ML, and it needs no labels. It is used in the BATADAL literature: Taormina and Galelli (2018) publish an autoencoder detector with their code (`github.com/rtaormina/aeed`; READ: the README and data files, not the paper).

**What is not a reason.** It was first proposed to find `manipulated_readings` and `replayed_data` through the relations between sensors. The M3 results do not support that:
- READ (`docs/results/m3c-test.json`): on the test splits of seeds 42-46 at budget 1, B1 missed 8 of 175 incidents, 5 `sensor_drift` and 3 `stuck_sensor`. It missed none of the 50 `manipulated_readings` and `replayed_data` incidents.
- READ (`src/plantmon/sim/inject.py`): a replay copies all six sensors with one lag, so the relations between sensors stay intact inside the copied stretch.

So L1 is not chosen because it targets classes that B1 misses, and no gain is promised.

**Constraint from the library.** RAN (scikit-learn 1.10.0 source): `early_stopping=True` holds out a random part of the rows (`train_test_split`). That is not a held-out tail, and overlapping windows would leak between the two parts. The built-in option is therefore not used.

## Decision

**Input.** For each sensor, the residual after the training time-of-day profile, divided by its training standard deviation. The input at t is the flattened window of the W samples ending at t: W x (number of sensors) values. A window never crosses a split or a missing row; otherwise the score is NaN, as for B1. The longest look-back is 8 h, below the 48 h limit.

**Network.** `MLPRegressor` with its input as target, hidden layers (64, b, 64), `tanh`, identity output, Adam with learning rate 0.001, batch size 256, `alpha` 0.0001. The bottleneck is b = r x (number of inputs).

**Grid, fixed here: 4 configurations.**

| Config | W | r | Inputs on profile 1 | b |
|---|---|---|---|---|
| L1-a | 2 h | 1/8 | 48 | 6 |
| L1-b | 2 h | 1/2 | 48 | 24 |
| L1-c | 8 h | 1/8 | 192 | 24 |
| L1-d | 8 h | 1/2 | 192 | 96 |

r is a share of the input size, not a number of units, so no value depends on a plant. W is B1's eligible list.

**Training split use.** The last 28 days of the training split are the stopping tail. The network, the time-of-day profile and the input standard deviations are fitted on the rows before the tail. Training runs one epoch at a time (`partial_fit`), at most 200 epochs. It stops when the tail error has not improved for 10 epochs, and the weights of the best epoch are kept. Validation data is never used for stopping.

**Seeds.** `random_state = 0` for every fit. Fits run on one BLAS thread. The gate also reports `random_state` 1 and 2, as a stability check that selects nothing.

**Score.** Per sensor, the mean squared reconstruction error over the window, standardised with its mean and standard deviation on the stopping tail. The score at t is the largest value over the sensors, so an incident on one sensor is not averaged away. One threshold applies, as for B1.

**Isolation.** The code lives in `src/plantmon/detect/autoencoder.py` as functions on arrays. The static check of `tests/test_detect_isolation.py` gets `sklearn` on its whitelist and nothing else. No label, incident schedule or profile relation reaches the detector.

**Reproducibility.** The frozen config stores a SHA-256 of the fitted weights and constants per configuration. The test command refits and refuses to score if the hash differs.

**Dependency.** `scikit-learn==1.10.0`. RAN on 2026-12-21: it installs from a wheel and imports in the project venv (Python 3.15). It brings scipy 1.18.1, joblib 1.6.0, threadpoolctl 3.8.0, narwhals 2.31.0 and cloudpickle 3.1.3. `pyproject.toml` is changed in the first code slice, not with this ADR.

## Alternatives considered
- PCA reconstruction error: simpler, deterministic and fast. The simulator's relations are linear, so it may do as well. Not chosen because Huy chose the autoencoder. It is in the backlog as a descriptive control, added only if L1 shows a gain.
- Isolation forest on window features: does not model relations directly.
- PyTorch or Keras: a much larger dependency for a network of at most 37,000 weights.
- The mean over sensors as the score: dilutes an incident on one sensor. Not added to the grid, to keep the tuning small.
- Per-timestamp input without a window: simpler, but it cannot see a held or drifting value.

## Consequences
- L1 is tried in 4 configurations and B1 in 2 windows, so L1 has more chances on validation. This is stated in the results.
- Known weakness: `manipulated_commands` moves a source and its followers together, so the relations hold. L1 can see it only as an unusual level.
- Known weakness: a held value can be easy to reconstruct, and the score only counts large errors, so `stuck_sensor` may be missed.
- Known weakness: the stopping tail serves twice, for stopping and for the error constants, so the constants are slightly optimistic. The threshold still comes from validation.
- Known weakness: at W = 2 h, r = 1/2 gives b = 24, which equals 3 independent signals x 8 samples. The author knows the simulator, so this grid is not chosen blind.
- A reconstruction error names the worst sensor, but it is not a diagnosis of fault or attack.
