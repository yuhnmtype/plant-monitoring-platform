# BATADAL verification (M0, 2026-11-06)

Purpose: decide whether BATADAL can be a secondary evaluation set (brief, component 3).
Method: read the official BATADAL data page and the WaterBenchmarkHub page in the browser tools of this session. **No data file was downloaded and no CSV header was inspected in M0.** The files were checked on 2026-12-21, see the last section.

## Verified from primary sources

| Item | Finding | Source |
|---|---|---|
| Official data page | https://www.batadal.net/data.html | fetched 2026-11-06 |
| Training dataset 1 | `BATADAL_dataset03.csv`, about one year, simulated, no attacks, released 20 Nov 2016 | official page |
| Training dataset 2 | `BATADAL_dataset04.csv`, about 6 months, several attacks, "some of which are approximately labeled", released 28 Nov 2016 | official page |
| Test dataset | `BATADAL_test_dataset.zip` (contains `BATADAL_test_dataset.csv`), about 3 months, several attacks, no labels, released 20 Feb 2017 | official page |
| Attack lists | published as images: `Attacks_TrainingDataset2.png`, `Attacks_TestDataset.png` | official page |
| Sampling | hourly historical SCADA operations | official page |
| Units | flow in LPS; pressure and water level in metres | official page |
| Network | C-Town, EPANET `.inp` file provided; data are simulated SCADA observations | official page, hub page |
| Format | CSV; column `ATT_FLAG` (1 = attack) plus 43 sensor columns; readings may have been manipulated by the attacker | WaterBenchmarkHub page |
| Citation request | Taormina et al. (2018), Journal of Water Resources Planning and Management 144(8), 04018048, doi 10.1061/(ASCE)WR.1943-5452.0000969 | official page |

## Licence: ambiguous, handle conservatively

The footer of the official data page contains two statements:
- "(c) BATADAL team. All rights reserved"
- "This work is licensed under a Creative Commons Attribution 4.0 International License"

The footer is site-wide. It does not say explicitly that the CSV files carry CC BY 4.0. A Kaggle mirror (third party) labels its copy CC BY 4.0, but that is a secondary claim and is not used as evidence.

Decision for the repo:
1. Do not commit or redistribute any BATADAL file.
2. A download script fetches the files from the official URLs into a git-ignored folder.
3. Cite the paper above in the README and in results tables.
4. Optional: ask the BATADAL team by email whether the data files themselves are CC BY 4.0.

## Not verified in M0 (the first three were settled on 2026-12-21, see the last section)

- Exact header of each CSV, and whether a timestamp column exists in all three files.
- Whether the test CSV contains an `ATT_FLAG` column or none.
- A machine-readable source of test labels. The official attack list for the test set is an image. The EPyT-Flow loader appears to return test ground truth, but where that truth comes from was not checked.
- The competition's own scoring formula (time-to-detection and classification score combination). It is in the paper or rules document, not read yet.
- Licence and format of BATADAL 2.0 (process data plus network traces, generated with DHALSIM). Out of scope.
- Figures from secondary summaries (for example a sample count of 12,938 and an 80/20 split from a third-party page). Those describe someone else's experiment and are not used.

## Fit for this project

- Usable: simulated, hourly, CSV, public, chronological files that match a train / validation / test layout.
- Limit 1: only an attack flag exists. There are no physical-fault classes, so BATADAL cannot test fault-versus-attack separation. It tests attack detection only.
- Limit 2: dataset 04 labels are approximate, so threshold selection on it carries label noise.
- Limit 3: hourly sampling and a different network, so results are reported separately from simulator results and never pooled.

Verdict: go, as a secondary evaluation, under the protocol in `docs/evaluation-criteria-v1.md` section 8. If a trustworthy test-label source cannot be established, the test-set part is dropped and that is stated in the README.

## Check of 2026-12-21 (M4)

The files were downloaded into the git-ignored folder `data/external/` and none is committed. BATADAL is simulated data.

**Verdict on the test labels (criteria section 8, item 5): usable.** The official image and a machine-readable file by the paper's first author agree on every hour.

| Source | Check | Result |
|---|---|---|
| Official image `Attacks_TestDataset.png` | Read by eye; duration = end - start + 1 h for all 7 rows | 7 attacks (ids 8-14), 407 hours; the end hour is included |
| `data/test_dataset.csv` in `github.com/rtaormina/aeed` (Taormina) | Compared with the official test file and with the image | All 2,089 timestamps and 43 readings are equal; its `ATT_FLAG` marks the same 407 hours |
| EPyT-Flow, `batadal_data.py` and `batadal.py` | Source read, index arithmetic repeated | Same 7 intervals, no source named. The label array is wrong: it divides by 15 minutes on an hourly file, so it flags 276 rows, of which 100 are attack hours. Not used |
| Paper, Taormina et al. (2018) | The open copy at core.ac.uk returned HTTP 403 | Not read |

Settled:
- **Headers and timestamps.** All three files have `DATETIME` (dd/mm/yy HH) and 43 sensor columns on a complete hourly grid: 8,761 rows (dataset 03), 4,177 (dataset 04) and 2,089 (test). The headers of dataset 04 have leading spaces.
- **`ATT_FLAG`.** The official test file has none. In dataset 03 it is always 0. In dataset 04 it is 1 for 219 rows and -999 for 3,958.
- **Dataset 04 labels.** Its official attack list gives 7 attacks and 492 hours. `ATT_FLAG` covers 219 of them and misses attacks 2 and 7. M4 uses the list.
- **Constant columns in dataset 03:** `S_PU1`, `F_PU3`, `S_PU3`, `F_PU5`, `S_PU5`, `F_PU9`, `S_PU9`.

Still not verified: the competition's scoring formula, and whether the data files themselves are CC BY 4.0. The protocol for M4 is in `docs/specs/m4.md`.
