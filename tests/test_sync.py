import shutil
import sqlite3

from sqlalchemy import func, select

from beacon import db
from beacon.adapters import adapters_from_paths
from beacon.sync import run_sync


def _counts(engine):
    out = {}
    with engine.connect() as conn:
        for table in (db.fact_run, db.fact_quality, db.fact_approval, db.dim_service,
                      db.dim_model, db.sync_state):  # fmt: skip
            out[table.name] = conn.execute(select(func.count()).select_from(table)).scalar_one()
    return out


def test_sync_fills_facts_dims_and_state(engine, demo):
    reports = run_sync(engine, adapters_from_paths(demo.paths), "demo")
    assert {r["service"] for r in reports} == set(demo.paths)
    assert all(r["status"] == "ok" for r in reports)
    counts = _counts(engine)
    assert counts["fact_run"] > 2000
    assert counts["fact_quality"] >= 8
    assert counts["fact_approval"] > 10
    assert counts["dim_service"] == 5
    assert counts["dim_model"] == 2
    assert counts["sync_state"] == 5
    assert sum(r["rows"] for r in reports) == (
        counts["fact_run"] + counts["fact_quality"] + counts["fact_approval"]
    )


def test_second_sync_changes_no_counts(engine, demo):
    adapters = adapters_from_paths(demo.paths)
    run_sync(engine, adapters, "demo")
    first = _counts(engine)
    run_sync(engine, adapters, "demo")
    assert _counts(engine) == first


def test_timestamps_survive_the_round_trip_as_utc(engine, demo):
    adapters = adapters_from_paths({"pr-copilot": demo.paths["pr-copilot"]})
    source = adapters[0].fetch_runs().sort_values("started_at")
    run_sync(engine, adapters, "demo")
    with engine.connect() as conn:
        stored = conn.execute(select(func.min(db.fact_run.c.started_at))).scalar_one()
    assert stored.replace(tzinfo=None) == source["started_at"].iloc[0].tz_localize(None)


def test_broken_sources_are_reported_and_the_rest_still_sync(engine, demo, tmp_path):
    paths = dict(demo.paths)
    paths["ask-your-database"] = tmp_path / "missing.db"
    broken = tmp_path / "pr.db"
    shutil.copy(demo.paths["pr-copilot"], broken)
    conn = sqlite3.connect(broken)
    conn.execute("alter table reviews drop column cost_usd")
    conn.commit()
    conn.close()
    paths["pr-copilot"] = broken

    reports = {r["service"]: r for r in run_sync(engine, adapters_from_paths(paths), "demo")}
    assert reports["ask-your-database"]["status"] == "unavailable"
    assert reports["pr-copilot"]["status"] == "schema_mismatch"
    assert "cost_usd" in reports["pr-copilot"]["detail"]
    assert reports["ecommerce-ops-agent"]["status"] == "ok"
    assert reports["agentic-ai-hub"]["status"] == "ok"
    with engine.connect() as conn:
        services = set(conn.execute(select(db.fact_run.c.service).distinct()).scalars())
        states = dict(conn.execute(select(db.sync_state.c.service, db.sync_state.c.status)).all())
    assert services == {"ecommerce-ops-agent", "agentic-ai-hub"}
    assert states["ask-your-database"] == "unavailable"


def test_datasets_stay_separate(engine, demo):
    adapters = adapters_from_paths({"pr-copilot": demo.paths["pr-copilot"]})
    run_sync(engine, adapters, "demo")
    run_sync(engine, adapters, "real")
    with engine.connect() as conn:
        rows = dict(
            conn.execute(
                select(db.fact_run.c.dataset, func.count()).group_by(db.fact_run.c.dataset)
            ).all()
        )
    assert rows["demo"] == rows["real"] > 0
