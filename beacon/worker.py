"""Background worker: sync the real projects, re-check the rules, repeat."""

from __future__ import annotations

import logging
import time

from sqlalchemy import Engine

from beacon import db, pipeline, sentinel
from beacon.config import Settings, get_settings
from beacon.rules import load_rules

log = logging.getLogger("beacon.worker")


def run_once(engine: Engine, settings: Settings) -> dict:
    """One cycle. Returns what happened, so tests and logs can read it."""
    reports = pipeline.sync_real(engine, settings)
    rules = load_rules(settings.rules_file)
    result = pipeline.analyze(engine, "real", rules)
    pushed = 0
    if settings.sentinel_url:
        pushed = sentinel.push_points(settings.sentinel_url, sentinel.build_points(engine, "real"))
    return {
        "sources": reports,
        "anomalies": len(result["anomalies"]),
        "alerts": len(result["alerts"]),
        "sentinel_points": pushed,
    }


def run_forever(settings: Settings | None = None) -> None:  # pragma: no cover - a loop
    settings = settings or get_settings()
    engine = db.get_engine(settings.database_url)
    db.init_db(engine)
    while True:
        try:
            out = run_once(engine, settings)
            ok = sum(1 for r in out["sources"] if r["status"] == "ok")
            log.info(
                "synced %d/%d sources, %d open alerts, %d unusual days",
                ok, len(out["sources"]), out["alerts"], out["anomalies"],
            )  # fmt: skip
        except Exception:
            log.exception("cycle failed; trying again after the pause")
        time.sleep(settings.sync_interval_s)
