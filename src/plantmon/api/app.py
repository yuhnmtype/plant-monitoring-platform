"""Read API of M5 (docs/specs/m5.md, must item 1). All data is simulated.

The app refuses to be built unless the two frozen M4 files hash to the constants below. Each
replayable run is checked once, on its first load, with the M4 test run's checks. Every route
depends on current_user(); M6 replaces only that function. Start: python -m plantmon.api
"""

import bisect
import hashlib
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import numpy as np
import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query

from plantmon.core.profile import load_profile
from plantmon.core.store import connect
from plantmon.detect.ranges import range_excess
from plantmon.diagnose.relations import fit_relations
from plantmon.evaluation.d1 import check_frozen, profile_pairs
from plantmon.evaluation.final_test import check_training_rows
from plantmon.evaluation.validation import RunData, load_checked_run

FROZEN_SHA256 = {  # docs/specs/m5.md, start-up check 1 (equal at the tag m4-done)
    "docs/results/m4-frozen-config.json":
        "5af8ab0c76067080f2680a329bd4f80008f47ea00cdd1408996c0825978b59e8",
    "docs/results/m4-d1-frozen.json":
        "0d10b6f324e95e8a0dc4e2838782ad5e0495c0ef20fd80abbb3ab8dc6ba47c42",
}
CONFIG_PATH, D1_PATH = FROZEN_SHA256
RESULT_PATH = "docs/results/m4-test.json"
REPLAY_SPLIT = "test"  # Huy, Q4: the replay is a display, not an evaluation
HOST, PORT = "127.0.0.1", 8000  # reachable from this machine only until M6
D1_LIMIT = ("Tested on simulated data only, with a rule written by the author of the simulator;"
            " every detected manipulated_readings attack was called a fault.")


class Refused(RuntimeError):
    """The app or a run fails a start-up check."""


def check_frozen_files(root: Path) -> dict[str, dict]:
    """Return the two frozen files parsed, or raise Refused if either hash differs."""
    out = {}
    for path, expected in FROZEN_SHA256.items():
        data = (root / path).read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise Refused(f"{path} differs from its frozen version")
        out[path] = json.loads(data)
    return out


def current_user() -> str:
    # shortcut: placeholder user without any check, replaced by authentication in M6.
    return "dev"


def get_conn() -> Iterator[psycopg.Connection]:
    with connect() as conn:
        yield conn


class Runs:
    """The replayable runs (seeds of both freezes, frozen profile), each checked on first load."""

    def __init__(self, root: Path, config: dict, d1: dict):
        self.root, self.config, self.d1 = root, config, d1
        self.seeds = {c["seed"] for c in config["configs"]} & {int(s) for s in d1["seeds"]}
        self._loaded: dict[int, tuple[RunData, list[str]]] = {}

    def replayable(self, profile_id: str, seed: int, profile_sha256: str) -> bool:
        return (profile_id == self.config["profile_id"] and seed in self.seeds
                and profile_sha256 == self.config["profile_sha256"])

    def profile(self) -> dict:
        path = self.root / "profiles" / self.config["profile_id"] / "profile.yaml"
        if hashlib.sha256(path.read_bytes()).hexdigest() != self.config["profile_sha256"]:
            raise Refused("the profile file is not the one the thresholds were chosen on")
        return load_profile(path)

    def load(self, conn: psycopg.Connection, run_id: int) -> tuple[RunData, list[str]]:
        """The run's training and test splits with sensor ids in profile order; LookupError for
        an unknown run, Refused for a run that is not replayable or fails a check (not cached)."""
        if run_id in self._loaded:
            return self._loaded[run_id]
        row = conn.execute("SELECT profile_id, seed, profile_sha256 FROM runs WHERE run_id = %s",
                           (run_id,)).fetchone()
        if row is None:
            raise LookupError(f"no run {run_id}")
        profile_id, seed, sha = row
        if not self.replayable(profile_id, seed, sha):
            raise Refused(f"run {run_id} is not replayable (no frozen thresholds)")
        profile = self.profile()
        try:
            run = load_checked_run(conn, profile, sha, seed, REPLAY_SPLIT)
            check_training_rows(run, profile, self.d1["seeds"][str(seed)]["training_rows_sha256"])
            sensor_ids, pairs = profile_pairs(profile)
            check_frozen(self.d1, seed, fit_relations(run.train_values, pairs))
        except ValueError as reason:
            raise Refused(str(reason)) from reason
        self._loaded[run_id] = run, sensor_ids
        return run, sensor_ids


def _iso(t: datetime) -> str:
    return t.astimezone(UTC).isoformat()


def _rows_to(run: RunData, cursor: datetime) -> int:
    """Number of scored rows with ts <= cursor; 422 unless the cursor lies inside the split."""
    if cursor.tzinfo is None:
        raise HTTPException(422, "cursor needs a time zone")
    if not run.times[0] <= cursor <= run.times[-1]:
        raise HTTPException(422, f"cursor outside the {REPLAY_SPLIT} split")
    return bisect.bisect_right(run.times, cursor)


def not_built(item: int):
    def handler():
        raise HTTPException(501, f"not built yet: docs/specs/m5.md must item {item}")
    return handler


def create_app(root: Path = Path("."), runs: Runs | None = None) -> FastAPI:
    frozen = check_frozen_files(root)  # refuses to start on a mismatch
    runs = runs or Runs(root, frozen[CONFIG_PATH], frozen[D1_PATH])
    d1 = json.loads((root / RESULT_PATH).read_bytes())["d1"]["B1 v2"]["pooled"]
    # Every route depends on current_user. Routes go on the app itself (a route of an included
    # router is not listed in app.routes), and the docs routes, which take no dependency, are off.
    app = FastAPI(title="plantmon read API (simulated data)", dependencies=[Depends(current_user)],
                  docs_url=None, redoc_url=None, openapi_url=None)

    def loaded(conn, run_id: int) -> tuple[RunData, list[str]]:
        try:
            return runs.load(conn, run_id)
        except LookupError as error:
            raise HTTPException(404, str(error)) from error
        except Refused as error:
            raise HTTPException(409, str(error)) from error

    @app.get("/me")
    def me(user: str = Depends(current_user)):
        return {"user": user}

    @app.get("/health")
    def health():
        return {"status": "ok", "frozen_config_sha256": FROZEN_SHA256[CONFIG_PATH],
                "d1_frozen_sha256": FROZEN_SHA256[D1_PATH]}

    @app.get("/runs")
    def list_runs(conn=Depends(get_conn)):
        out = []
        for run_id, profile_id, seed, simulated, sha in conn.execute(
                "SELECT run_id, profile_id, seed, simulated, profile_sha256 FROM runs"
                " ORDER BY run_id").fetchall():
            splits = conn.execute("SELECT split, start_ts, end_ts FROM run_splits"
                                  " WHERE run_id = %s ORDER BY start_ts", (run_id,)).fetchall()
            out.append({"run_id": run_id, "profile_id": profile_id, "seed": seed,
                        "simulated": simulated,
                        "splits": {s: [_iso(a), _iso(b)] for s, a, b in splits},
                        "replayable": runs.replayable(profile_id, seed, sha)})
        return out

    @app.get("/runs/{run_id}/sensors")
    def sensors(run_id: int, conn=Depends(get_conn)):
        rows = conn.execute("SELECT id, asset, kind, unit, nominal_low, nominal_high FROM sensors"
                            " WHERE run_id = %s ORDER BY id", (run_id,)).fetchall()
        if not rows:
            raise HTTPException(404, f"no run {run_id}")
        keys = ("id", "asset", "kind", "unit", "nominal_low", "nominal_high")
        return [dict(zip(keys, row)) for row in rows]

    @app.get("/runs/{run_id}/readings")
    def readings(run_id: int, split: Literal["test"], cursor: datetime,
                 sensor: list[str] | None = Query(None), since: datetime | None = None,
                 conn=Depends(get_conn)):
        run, ids = loaded(conn, run_id)
        end = _rows_to(run, cursor)
        wanted = sensor or ids
        if set(wanted) - set(ids):
            raise HTTPException(422, f"unknown sensors {sorted(set(wanted) - set(ids))}")
        if since is not None and since.tzinfo is None:
            raise HTTPException(422, "since needs a time zone")
        start = 0 if since is None else bisect.bisect_left(run.times, since)
        return {"times": [_iso(t) for t in run.times[start:end]],
                "values": {s: run.values[start:end, ids.index(s)].tolist() for s in wanted}}

    @app.get("/runs/{run_id}/out-of-range")
    def out_of_range(run_id: int, split: Literal["test"], cursor: datetime,
                     conn=Depends(get_conn)):
        run, ids = loaded(conn, run_id)
        end = _rows_to(run, cursor)
        out = range_excess(run.values[:end], run.ranges) > 0  # R0: each row on its own
        rows = [tuple(ids[k] for k in np.flatnonzero(flags)) for flags in out]
        intervals = []  # maximal runs of consecutive rows with the same non-empty sensor set
        for k, found in enumerate(rows):
            if not found:
                continue
            if intervals and rows[k - 1] == found:
                intervals[-1]["end"] = _iso(run.times[k])
            else:
                intervals.append({"start": _iso(run.times[k]), "end": _iso(run.times[k]),
                                  "sensors": list(found)})
        return {"at_cursor": list(rows[-1]), "intervals": intervals}

    @app.get("/d1-info")
    def d1_info():
        return {"accuracy": d1["accuracy"], "interval": [d1["low"], d1["high"]],
                "baseline": d1["baseline"], "n": d1["n"], "limit": D1_LIMIT,
                "source": RESULT_PATH}

    app.add_api_route("/runs/{run_id}/alerts", not_built(2), methods=["GET"])
    app.add_api_route("/runs/{run_id}/alerts/{start}/events", not_built(2),
                      methods=["GET", "POST"])
    app.add_api_route("/runs/{run_id}/kpi", not_built(4), methods=["GET"])
    app.add_api_route("/model-evaluation", not_built(5), methods=["GET"])

    return app
