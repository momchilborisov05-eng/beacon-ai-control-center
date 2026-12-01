"""Marts: small analysis tables computed from the warehouse with pandas."""

from __future__ import annotations

import numpy as np
import pandas as pd
from sqlalchemy import Engine, func, select

from beacon import db
from beacon.config import check_dataset

DAILY_COLUMNS = [
    "service",
    "day",
    "calls",
    "cost_usd",
    "cost_per_call",
    "p50_ms",
    "p95_ms",
    "error_rate",
    "cache_share",
]
QUALITY_HISTORY_COLUMNS = [
    "service",
    "suite",
    "agent_version",
    "scenarios",
    "passed",
    "pass_rate",
    "run_at",
]


def _read(engine: Engine, stmt, time_columns: list[str]) -> pd.DataFrame:
    with engine.connect() as conn:
        result = conn.execute(stmt)
        frame = pd.DataFrame(result.fetchall(), columns=list(result.keys()))
    for column in time_columns:
        # SQLite hands back naive datetimes, PostgreSQL aware ones; both are UTC.
        frame[column] = pd.to_datetime(frame[column], utc=True)
    return frame


def load_runs(engine: Engine, dataset: str) -> pd.DataFrame:
    t = db.fact_run
    stmt = select(
        t.c.service, t.c.source_id, t.c.model, t.c.started_at, t.c.status, t.c.duration_ms,
        t.c.llm_calls, t.c.tool_calls, t.c.input_tokens, t.c.output_tokens, t.c.cached_tokens,
        t.c.cost_usd,
    ).where(t.c.dataset == check_dataset(dataset))  # fmt: skip
    return _read(engine, stmt, ["started_at"])


def _share(part: float, whole: float) -> float:
    return float(part / whole) if whole else 0.0


def summarize(group: pd.DataFrame) -> dict:
    calls = len(group)
    cost = float(group["cost_usd"].sum())
    cached = float(group["cached_tokens"].sum())
    return {
        "calls": calls,
        "cost_usd": cost,
        "cost_per_call": _share(cost, calls),
        "p50_ms": float(np.percentile(group["duration_ms"], 50)) if calls else 0.0,
        "p95_ms": float(np.percentile(group["duration_ms"], 95)) if calls else 0.0,
        "error_rate": _share(float((group["status"] != "ok").sum()), calls),
        "cache_share": _share(cached, cached + float(group["input_tokens"].sum())),
    }


def daily_from_runs(runs: pd.DataFrame) -> pd.DataFrame:
    """One row per service and day."""
    if runs.empty:
        return pd.DataFrame(columns=DAILY_COLUMNS)
    runs = runs.assign(day=runs["started_at"].dt.date)
    rows = [
        {"service": service, "day": day, **summarize(group)}
        for (service, day), group in runs.groupby(["service", "day"], sort=True)
    ]
    return pd.DataFrame(rows)[DAILY_COLUMNS]


def daily_metrics(engine: Engine, dataset: str) -> pd.DataFrame:
    return daily_from_runs(load_runs(engine, dataset))


def quality_history(engine: Engine, dataset: str) -> pd.DataFrame:
    t = db.fact_quality
    stmt = select(
        t.c.service, t.c.suite, t.c.agent_version, t.c.scenarios, t.c.passed, t.c.run_at
    ).where(t.c.dataset == check_dataset(dataset))
    frame = _read(engine, stmt, ["run_at"])
    if frame.empty:
        return pd.DataFrame(columns=QUALITY_HISTORY_COLUMNS)
    frame["pass_rate"] = frame["passed"] / frame["scenarios"]
    frame = frame.sort_values(["service", "suite", "run_at"]).reset_index(drop=True)
    return frame[QUALITY_HISTORY_COLUMNS]


def load_approvals(engine: Engine, dataset: str) -> pd.DataFrame:
    t = db.fact_approval
    stmt = select(t.c.service, t.c.status, t.c.risk, t.c.created_at).where(
        t.c.dataset == check_dataset(dataset)
    )
    return _read(engine, stmt, ["created_at"])


def sync_states(engine: Engine, dataset: str) -> list[dict]:
    """Every known service with the result of its last sync in this dataset."""
    s, d = db.sync_state, db.dim_service
    stmt = (
        select(
            s.c.service,
            func.coalesce(d.c.title, s.c.service).label("title"),
            func.coalesce(d.c.kind, "custom").label("kind"),
            s.c.status,
            s.c.detail,
            s.c.rows,
            s.c.synced_at,
        )
        .select_from(s.outerjoin(d, d.c.service == s.c.service))
        .where(s.c.dataset == check_dataset(dataset))
        .order_by(s.c.service)
    )
    frame = _read(engine, stmt, ["synced_at"])
    frame["synced_at"] = frame["synced_at"].map(lambda t: t.isoformat())
    return frame.to_dict("records")


def _titles(engine: Engine) -> dict[str, dict]:
    with engine.connect() as conn:
        rows = conn.execute(select(db.dim_service)).mappings().all()
    return {r["service"]: dict(r) for r in rows}


def overview(engine: Engine, dataset: str) -> dict:
    """Everything the first screen of the dashboard needs."""
    runs = load_runs(engine, dataset)
    quality = quality_history(engine, dataset)
    states = {s["service"]: s for s in sync_states(engine, dataset)}
    titles = _titles(engine)

    last_days = []
    if len(runs):
        last_days.append(runs["started_at"].max().date())
    if len(quality):
        last_days.append(quality["run_at"].max().date())
    as_of = max(last_days) if last_days else None

    daily = daily_from_runs(runs)
    names = sorted(set(runs["service"]) | set(quality["service"]) | set(states))
    services = []
    for name in names:
        own = runs[runs["service"] == name]
        own_daily = daily[daily["service"] == name]
        row = {
            "service": name,
            "title": titles.get(name, {}).get("title", name),
            "kind": titles.get(name, {}).get("kind", "custom"),
            "sync_status": states.get(name, {}).get("status", "pushed"),
            **summarize(own),
            "last7_cost": 0.0,
            "prev7_cost": 0.0,
            "pass_rate": None,
            "agent_version": None,
        }
        if as_of is not None and len(own_daily):
            age = own_daily["day"].map(lambda d: (as_of - d).days)  # noqa: B023
            row["last7_cost"] = float(own_daily[age < 7]["cost_usd"].sum())
            row["prev7_cost"] = float(own_daily[(age >= 7) & (age < 14)]["cost_usd"].sum())
        own_quality = quality[quality["service"] == name]
        if len(own_quality):
            latest = own_quality.sort_values("run_at").iloc[-1]
            row["pass_rate"] = float(latest["pass_rate"])
            row["agent_version"] = str(latest["agent_version"])
        services.append(row)

    timeline = []
    for day, group in daily.groupby("day", sort=True):
        calls = int(group["calls"].sum())
        errors = float((group["error_rate"] * group["calls"]).sum())
        timeline.append(
            {
                "day": day.isoformat(),
                "calls": calls,
                "cost_usd": float(group["cost_usd"].sum()),
                "error_rate": _share(errors, calls),
                "by_service": {
                    r.service: {"cost_usd": float(r.cost_usd), "calls": int(r.calls)}
                    for r in group.itertuples()
                },
            }
        )

    return {
        "dataset": dataset,
        "as_of": as_of.isoformat() if as_of else None,
        "days": int(daily["day"].nunique()) if len(daily) else 0,
        "totals": summarize(runs),
        "services": services,
        "timeline": timeline,
    }
