import contextlib
import hashlib
from datetime import date

import psycopg
import pytest

import plantmon.evaluation.validation as validation
from plantmon.core.migrate import migrate
from plantmon.core.store import connect, replace_run
from plantmon.sim.schedule import generate_schedule
from plantmon.sim.signals import simulate, split_bounds, timestamps

SEED = 42


@pytest.fixture
def db():
    """A connection to a throwaway schema, dropped afterwards. Stored demo data is never touched."""
    try:
        connection = connect()
    except psycopg.OperationalError:
        pytest.skip("database not running: docker compose up -d --wait db")
    with connection:
        connection.autocommit = True  # so the runner's transactions are real, not savepoints
        connection.execute("DROP SCHEMA IF EXISTS test_throwaway CASCADE")
        connection.execute("CREATE SCHEMA test_throwaway")
        connection.execute("SET search_path TO test_throwaway")
        yield connection
        connection.execute("DROP SCHEMA test_throwaway CASCADE")


@pytest.fixture
def profile() -> dict:
    """A small neutral profile with an optional context channel."""
    return {
        "profile": {"id": "test_neutral", "name": "Neutral test profile", "simulated": True},
        "sampling": {"interval_minutes": 60},
        "run": {
            "start": date(2025, 1, 1),
            "split_gap_days": 7,
            "split_months": {"train": 1, "validation": 1, "test": 1},
        },
        "assets": [{"id": "a1", "name": "Asset one", "kind": "generic"}],
        "context": {
            "states": ["alpha", "beta"],
            "schedule": {"daily_hours": {"alpha": [0, 12], "beta": [12, 24]}},
        },
        "sensors": [
            {
                "id": "s1",
                "asset": "a1",
                "kind": "measurement",
                "unit": "u",
                "nominal_range": [0, 100],
                "signal": {
                    "base": 50,
                    "daily_amplitude": 5,
                    "noise_std": 1.0,
                    "ar1": 0.5,
                    "state_offset": {"alpha": 0, "beta": 20},
                },
            },
            {
                "id": "s2",
                "asset": "a1",
                "kind": "command",
                "unit": "u",
                "nominal_range": [0, 100],
                "signal": {"base": 10, "daily_amplitude": 1, "noise_std": 0.5, "ar1": 0.0},
            },
        ],
        "incident_schedule": {
            "min_per_class": 2,
            "max_anomalous_share": 0.10,
            "boundary_margin_hours": 24,
            "min_gap_hours": 12,
        },
        "incident_classes": [
            {"id": "c1", "type": "fault", "duration_hours": [2, 4]},
            {"id": "c2", "type": "attack", "duration_hours": [2, 4]},
        ],
    }


@pytest.fixture
def stored(db, profile, tmp_path, monkeypatch):
    """One stored run that the runner accepts. Returns (connection, run id, profile, hash)."""
    profile["sampling"]["interval_minutes"] = 30  # 2 h must hold at least 3 samples
    profile["incident_schedule"]["boundary_margin_hours"] = 48
    del profile["context"]
    del profile["sensors"][0]["signal"]["state_offset"]
    path = tmp_path / "profile.yaml"
    path.write_text("stands in for the profile file\n", encoding="utf-8")
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    migrate(db)
    run_id = replace_run(
        db, profile, sha, SEED, timestamps(profile), simulate(profile, SEED).reported, None,
        generate_schedule(profile, SEED), split_bounds(profile),
    )
    monkeypatch.setattr(validation, "connect", lambda: contextlib.nullcontext(db))
    monkeypatch.setattr(validation, "load_profile", lambda _: profile)
    monkeypatch.setattr(validation, "SEEDS", (SEED,))
    return db, run_id, profile, sha
