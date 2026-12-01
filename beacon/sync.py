"""Sync: read every source through its adapter and upsert into the warehouse."""

from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd
from sqlalchemy import Engine

from beacon import db
from beacon.adapters import Adapter, SchemaMismatch, SourceUnavailable
from beacon.config import check_dataset


def _records(frame: pd.DataFrame, dataset: str, service: str) -> list[dict]:
    if frame.empty:
        return []
    out = frame.copy()
    out.insert(0, "service", service)
    out.insert(0, "dataset", dataset)
    for column in out.columns:
        if isinstance(out[column].dtype, pd.DatetimeTZDtype):
            out[column] = out[column].dt.tz_convert("UTC")
    return out.astype("object").to_dict("records")


def _sync_one(engine: Engine, adapter: Adapter, dataset: str) -> dict:
    report = {"service": adapter.service, "status": "ok", "detail": "", "rows": 0}
    try:
        runs = adapter.fetch_runs()
        quality = adapter.fetch_quality()
        approvals = adapter.fetch_approvals()
    except SourceUnavailable as exc:
        return report | {"status": "unavailable", "detail": str(exc)}
    except SchemaMismatch as exc:
        return report | {"status": "schema_mismatch", "detail": str(exc)}

    models = sorted(set(runs["model"])) if len(runs) else []
    db.upsert(engine, db.dim_model, [{"model": m} for m in models], ["model"])
    n_runs = db.upsert(
        engine, db.fact_run, _records(runs, dataset, adapter.service), db.FACT_KEYS
    )
    n_quality = db.upsert(
        engine, db.fact_quality, _records(quality, dataset, adapter.service), db.FACT_KEYS
    )
    n_approvals = db.upsert(
        engine, db.fact_approval, _records(approvals, dataset, adapter.service), db.FACT_KEYS
    )
    report["rows"] = n_runs + n_quality + n_approvals
    report["detail"] = f"{n_runs} runs, {n_quality} evaluations, {n_approvals} approvals"
    return report


def run_sync(engine: Engine, adapters: list[Adapter], dataset: str) -> list[dict]:
    """Sync every adapter. A broken source is reported; it never stops the others."""
    check_dataset(dataset)
    db.init_db(engine)
    reports = []
    for adapter in adapters:
        db.upsert(
            engine,
            db.dim_service,
            [{"service": adapter.service, "kind": adapter.kind, "title": adapter.title}],
            ["service"],
        )
        report = _sync_one(engine, adapter, dataset)
        db.upsert(
            engine,
            db.sync_state,
            [report | {"dataset": dataset, "synced_at": datetime.now(UTC)}],
            ["dataset", "service"],
        )
        reports.append(report)
    return reports
