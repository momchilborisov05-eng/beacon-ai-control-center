"""The steps the CLI, the worker and the API share: sync, analyse, ingest."""

from __future__ import annotations

from datetime import UTC, date, datetime

import yaml
from sqlalchemy import Engine, select

from beacon import db, marts
from beacon.adapters import adapters_from_paths, build_adapters
from beacon.config import Settings, check_dataset
from beacon.demo import DemoResult, generate_sources
from beacon.detect import detect_anomalies, detection_notes
from beacon.rules import evaluate_rules
from beacon.sync import run_sync

DATASET_TABLES = (db.fact_run, db.fact_quality, db.fact_approval, db.alert, db.sync_state)


def as_of(engine: Engine, dataset: str) -> date | None:
    """The last day that has data. Analysis treats it as "today"."""
    latest = []
    for frame, column in (
        (marts.load_runs(engine, dataset), "started_at"),
        (marts.quality_history(engine, dataset), "run_at"),
    ):
        if len(frame):
            latest.append(frame[column].max().date())
    return max(latest) if latest else None


def known_services(engine: Engine, dataset: str) -> set[str]:
    """Services that have any row in this data set."""
    check_dataset(dataset)
    found: set[str] = set()
    with engine.connect() as conn:
        for table in (db.fact_run, db.fact_quality, db.sync_state):
            found |= set(
                conn.execute(
                    select(table.c.service).where(table.c.dataset == dataset).distinct()
                ).scalars()
            )
    return found


def clear_dataset(engine: Engine, dataset: str) -> None:
    check_dataset(dataset)
    with engine.begin() as conn:
        for table in DATASET_TABLES:
            conn.execute(table.delete().where(table.c.dataset == dataset))


def sync_real(engine: Engine, settings: Settings) -> list[dict]:
    """Read the real projects listed in sources.yaml."""
    path = settings.sources_file
    cfg = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    return run_sync(engine, build_adapters(cfg or {}, path.parent), "real")


def sync_demo(
    engine: Engine, settings: Settings, days: int = 30, seed: int = 7, end: date | None = None
) -> tuple[DemoResult, list[dict]]:
    """Generate demo sources, then load them through the normal adapters.

    The demo data set is replaced as a whole, because its dates move with the
    calendar and yesterday's generated rows would otherwise pile up.
    """
    result = generate_sources(settings.demo_dir, days=days, seed=seed, end=end)
    db.init_db(engine)
    clear_dataset(engine, "demo")
    return result, run_sync(engine, adapters_from_paths(result.paths), "demo")


def analyze(engine: Engine, dataset: str, rules: dict, today: date | None = None) -> dict:
    """Detect unusual days and bring the alert table up to date."""
    db.init_db(engine)
    today = today or as_of(engine, dataset)
    daily = marts.daily_metrics(engine, dataset)
    anomalies = detect_anomalies(daily)
    breaches = evaluate_rules(engine, dataset, rules, today) if today else []
    return {
        "dataset": dataset,
        "as_of": today,
        "anomalies": anomalies.to_dict("records"),
        "notes": detection_notes(daily),
        "alerts": breaches,
    }


def ingest_events(engine: Engine, events: list[dict]) -> int:
    """Store pushed events (always in the real data set). Safe to repeat."""
    db.init_db(engine)
    services = sorted({e["service"] for e in events})
    with engine.begin() as conn:
        known = set(conn.execute(select(db.dim_service.c.service)).scalars())
        new = [{"service": s, "kind": "pushed", "title": s} for s in services if s not in known]
        if new:
            conn.execute(db.dim_service.insert(), new)
    db.upsert(
        engine, db.dim_model, [{"model": m} for m in sorted({e["model"] for e in events})],
        ["model"],
    )  # fmt: skip
    rows = []
    for e in events:
        started = e["started_at"]
        if started.tzinfo is None:
            started = started.replace(tzinfo=UTC)
        row = {k: v for k, v in e.items() if k != "id"}
        rows.append(
            row | {"dataset": "real", "source_id": e["id"], "started_at": started.astimezone(UTC)}
        )
    written = db.upsert(engine, db.fact_run, rows, db.FACT_KEYS)
    now = datetime.now(UTC)
    db.upsert(
        engine,
        db.sync_state,
        [
            {
                "dataset": "real",
                "service": s,
                "status": "ok",
                "detail": "pushed through the API",
                "rows": sum(1 for e in events if e["service"] == s),
                "synced_at": now,
            }
            for s in services
        ],
        ["dataset", "service"],
    )
    return written
