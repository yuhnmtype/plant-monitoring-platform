"""Contract tests of the M5 read API (docs/specs/m5.md, must item 1). All data is simulated.

M6 must keep these passing. The stored run comes from conftest's throwaway schema; a stand-in
for Runs makes it replayable, so the frozen seeds' data is never needed here.
"""

import shutil
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

import plantmon.api.app as api
from plantmon.evaluation.final_test import training_rows_sha256
from plantmon.evaluation.validation import load_checked_run

SEED = 42  # conftest's stored run


class StandInRuns:
    """Makes the stored run replayable without the frozen seeds' per-run checks."""

    def __init__(self, conn, run_id, profile, sha):
        self.run_id, self.profile, self.sha = run_id, profile, sha

    def replayable(self, profile_id, seed, sha):
        return seed == SEED

    def load(self, conn, run_id):
        if run_id != self.run_id:
            raise LookupError(f"no run {run_id}")
        run = load_checked_run(conn, self.profile, self.sha, SEED, "test")
        return run, [s["id"] for s in self.profile["sensors"]]


def _client(app, conn) -> TestClient:
    app.dependency_overrides[api.get_conn] = lambda: conn
    return TestClient(app)


@pytest.fixture
def served(stored):
    conn, run_id, profile, sha = stored
    runs = StandInRuns(conn, run_id, profile, sha)
    run, _ = runs.load(conn, run_id)
    return _client(api.create_app(runs=runs), conn), run_id, run


def _iso(t):
    return t.isoformat()


def test_me_and_health():
    app = api.create_app(runs=object())
    client = TestClient(app)
    assert client.get("/me").json() == {"user": "dev"}
    health = client.get("/health").json()
    assert health == {"status": "ok",
                      "frozen_config_sha256": api.FROZEN_SHA256[api.CONFIG_PATH],
                      "d1_frozen_sha256": api.FROZEN_SHA256[api.D1_PATH]}


def test_runs_lists_the_stored_run(served):
    client, run_id, _ = served
    response = client.get("/runs")
    assert response.status_code == 200
    (entry,) = [r for r in response.json() if r["run_id"] == run_id]
    assert set(entry) == {"run_id", "profile_id", "seed", "simulated", "splits", "replayable"}
    assert entry["seed"] == SEED and entry["simulated"] is True and entry["replayable"] is True
    assert set(entry["splits"]) == {"train", "validation", "test"}
    assert all(isinstance(v, list) and len(v) == 2 for v in entry["splits"].values())


def test_sensors(served):
    client, run_id, _ = served
    body = client.get(f"/runs/{run_id}/sensors").json()
    assert [s["id"] for s in body] == ["s1", "s2"]
    assert set(body[0]) == {"id", "asset", "kind", "unit", "nominal_low", "nominal_high"}
    assert isinstance(body[0]["nominal_low"], float)
    assert client.get(f"/runs/{run_id + 1000}/sensors").status_code == 404


def test_readings_stop_at_the_cursor(served):
    client, run_id, run = served
    cursor = run.times[10]
    response = client.get(f"/runs/{run_id}/readings",
                          params={"split": "test", "cursor": _iso(cursor), "sensor": ["s2"],
                                  "since": _iso(run.times[3])})
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"times", "values"} and list(body["values"]) == ["s2"]
    assert len(body["times"]) == 8 and body["times"][-1] == _iso(cursor)
    assert body["values"]["s2"] == run.values[3:11, 1].tolist()
    everything = client.get(f"/runs/{run_id}/readings",
                            params={"split": "test", "cursor": _iso(cursor)}).json()
    assert list(everything["values"]) == ["s1", "s2"] and len(everything["times"]) == 11


@pytest.mark.parametrize("params", [
    {"split": "validation"},  # Q4: the test split only
    {"cursor": "before"},
    {"cursor": "after"},
    {"cursor": "naive"},
    {"sensor": ["unknown"]},
])
def test_readings_refuse_bad_inputs(served, params):
    client, run_id, run = served
    cursors = {"before": run.times[0] - timedelta(hours=1),
               "after": run.times[-1] + timedelta(hours=1),
               "naive": run.times[5].replace(tzinfo=None)}
    query = {"split": "test", "cursor": _iso(run.times[5])} | params
    if query["cursor"] in cursors:
        query["cursor"] = _iso(cursors[query["cursor"]])
    assert client.get(f"/runs/{run_id}/readings", params=query).status_code == 422


def test_out_of_range_uses_rows_up_to_the_cursor(served):
    client, run_id, run = served
    cursor = run.times[-1]
    body = client.get(f"/runs/{run_id}/out-of-range",
                      params={"split": "test", "cursor": _iso(cursor)}).json()
    assert set(body) == {"at_cursor", "intervals"}
    outside = (run.values < run.ranges[:, 0]) | (run.values > run.ranges[:, 1])
    assert sum(len(i["sensors"]) > 0 for i in body["intervals"]) == len(body["intervals"])
    assert bool(body["intervals"]) == bool(outside.any())
    assert body["at_cursor"] == [s for s, o in zip(["s1", "s2"], outside[-1]) if o]


def test_out_of_range_intervals_by_hand(served, monkeypatch):
    client, run_id, run = served
    run.values[:6] = run.ranges[:, 0] + 1.0  # inside
    run.values[1, 0] = run.ranges[0, 1] + 5.0  # s1 high at row 1
    run.values[2, 0] = run.ranges[0, 1] + 5.0  # and row 2
    run.values[3, :] = run.ranges[:, 0] - 5.0  # both low at row 3
    monkeypatch.setattr(StandInRuns, "load", lambda self, conn, rid: (run, ["s1", "s2"]))
    body = client.get(f"/runs/{run_id}/out-of-range",
                      params={"split": "test", "cursor": _iso(run.times[5])}).json()
    assert body == {"at_cursor": [], "intervals": [
        {"start": _iso(run.times[1]), "end": _iso(run.times[2]), "sensors": ["s1"]},
        {"start": _iso(run.times[3]), "end": _iso(run.times[3]), "sensors": ["s1", "s2"]},
    ]}


def test_unknown_run_is_404(served):
    client, run_id, run = served
    response = client.get(f"/runs/{run_id + 1000}/readings",
                          params={"split": "test", "cursor": _iso(run.times[0])})
    assert response.status_code == 404


def test_d1_info_equals_the_result_file():
    body = TestClient(api.create_app(runs=object())).get("/d1-info").json()
    assert body["accuracy"] == pytest.approx(0.8050314465408805)
    assert body["interval"] == pytest.approx([0.7421383647798742, 0.8616352201257862])
    assert body["baseline"] == pytest.approx(0.5283018867924528)
    assert body["n"] == 159 and body["source"] == api.RESULT_PATH
    assert "manipulated_readings" in body["limit"]


@pytest.mark.parametrize("method, path", [
    ("GET", "/runs/1/alerts"),
    ("GET", "/runs/1/alerts/2025-01-01T00:00:00Z/events"),
    ("POST", "/runs/1/alerts/2025-01-01T00:00:00Z/events"),
    ("GET", "/runs/1/kpi"),
    ("GET", "/model-evaluation"),
])
def test_later_items_answer_501(method, path):
    response = TestClient(api.create_app(runs=object())).request(method, path)
    assert response.status_code == 501 and "must item" in response.json()["detail"]


@pytest.mark.parametrize("path", list(api.FROZEN_SHA256))
def test_start_up_refuses_a_changed_frozen_file(tmp_path, path):
    for name in [*api.FROZEN_SHA256, api.RESULT_PATH]:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(name, tmp_path / name)
    api.create_app(root=tmp_path, runs=object())  # the unchanged copies are accepted
    data = bytearray((tmp_path / path).read_bytes())
    data[-2] ^= 1  # one byte changed
    (tmp_path / path).write_bytes(bytes(data))
    with pytest.raises(api.Refused, match="differs from its frozen version"):
        api.create_app(root=tmp_path, runs=object())


def _calls(dependant) -> set:
    return {d.call for d in dependant.dependencies} | {
        c for d in dependant.dependencies for c in _calls(d)}


def test_every_route_depends_on_current_user():
    routes = api.create_app(runs=object()).routes
    assert len(routes) == 11 and all(isinstance(r, APIRoute) for r in routes)  # no docs routes
    assert all(api.current_user in _calls(r.dependant) for r in routes)


def test_every_route_fails_when_current_user_refuses(served):
    client, run_id, run = served

    def refuse():
        raise HTTPException(403, "refused")

    client.app.dependency_overrides[api.current_user] = refuse
    assert len(client.app.routes) == 11
    for route in client.app.routes:
        path = route.path.format(run_id=run_id, start=_iso(run.times[0]))
        for method in route.methods:
            response = client.request(method, path,
                                      params={"split": "test", "cursor": _iso(run.times[0])})
            assert response.status_code == 403, (method, path)


def test_the_server_binds_this_machine_only():
    assert api.HOST == "127.0.0.1"
    for path in Path("src/plantmon/api").rglob("*.py"):
        assert "0.0.0.0" not in path.read_text(encoding="utf-8"), path


def test_runs_checks_a_run_on_first_load_and_refuses_a_failed_check(stored, monkeypatch):
    conn, run_id, profile, sha = stored
    train = load_checked_run(conn, profile, sha, SEED, "test").train_values
    config = {"profile_id": profile["profile"]["id"], "profile_sha256": sha,
              "configs": [{"seed": SEED}]}
    d1 = {"seeds": {str(SEED): {"training_rows_sha256": training_rows_sha256(train)}}}
    runs = api.Runs(Path("."), config, d1)
    monkeypatch.setattr(runs, "profile", lambda: profile)
    monkeypatch.setattr(api, "fit_relations", lambda train, pairs: None)  # no pairs here

    def d1_check_fails(frozen, seed, relations):
        raise ValueError(f"seed {seed}: the refit differs from the freeze file")

    monkeypatch.setattr(api, "check_frozen", d1_check_fails)
    with pytest.raises(api.Refused, match="refit differs"):
        runs.load(conn, run_id)
    monkeypatch.setattr(api, "check_frozen", lambda frozen, seed, relations: None)
    run, ids = runs.load(conn, run_id)  # a failure is not cached
    assert ids == ["s1", "s2"] and runs.load(conn, run_id)[0] is run
    with pytest.raises(LookupError):
        runs.load(conn, run_id + 1000)
    runs.seeds = set()
    runs._loaded.clear()
    with pytest.raises(api.Refused, match="not replayable"):
        runs.load(conn, run_id)
