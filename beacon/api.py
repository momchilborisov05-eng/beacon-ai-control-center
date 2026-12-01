"""HTTP API and the dashboard page."""

from __future__ import annotations

import hmac
import math
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Literal

import pandas as pd
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from sqlalchemy import Engine, select

from beacon import __version__, db, marts, pipeline, prom
from beacon.config import Settings, get_settings
from beacon.detect import detect_anomalies, detection_notes, forecast_budget
from beacon.gate import check_gate
from beacon.rules import list_alerts, load_rules, quality_regressions

HERE = Path(__file__).resolve().parent
Dataset = Annotated[Literal["demo", "real"], Query(description="which data set to read")]
MAX_EVENTS = 1000


class Event(BaseModel):
    service: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9._-]*$")
    id: str = Field(min_length=1, max_length=128)
    started_at: datetime
    status: Literal["ok", "error"] = "ok"
    duration_ms: float = Field(ge=0, le=86_400_000)
    model: str = Field(default="unknown", min_length=1, max_length=128)
    llm_calls: int = Field(default=1, ge=0)
    tool_calls: int = Field(default=0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    cached_tokens: int = Field(default=0, ge=0)
    cost_usd: float = Field(default=0, ge=0, le=1_000_000)


class EventBatch(BaseModel):
    events: list[Event] = Field(min_length=1, max_length=MAX_EVENTS)


def _clean(value):
    """Make pandas and numpy values safe for JSON."""
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_clean(v) for v in value]
    if isinstance(value, pd.Timestamp | datetime | date):
        return value.isoformat()
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _records(frame: pd.DataFrame) -> list[dict]:
    return _clean(frame.to_dict("records"))


def _budget_for(rules: dict, service: str) -> float | None:
    for rule in rules.get("rules", []):
        if rule["kind"] == "budget":
            return (rule.get("budgets") or {}).get(service, rule.get("default_budget_usd"))
    return None


def create_app(engine: Engine | None = None, settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    engine = engine or db.get_engine(settings.database_url)
    db.init_db(engine)

    app = FastAPI(title="Beacon", version=__version__, docs_url="/docs", redoc_url=None)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")

    def rules() -> dict:
        return load_rules(settings.rules_file) if settings.rules_file.exists() else {"rules": []}

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def index(request: Request):
        return templates.TemplateResponse(request, "index.html", {"version": __version__})

    @app.get("/healthz")
    def healthz():
        with engine.connect() as conn:
            conn.execute(select(1))
        return {"status": "ok", "database": engine.dialect.name, "version": __version__}

    @app.get("/api/overview")
    def overview(dataset: Dataset = "demo"):
        out = marts.overview(engine, dataset)
        counts = {"critical": 0, "warning": 0, "info": 0}
        for a in list_alerts(engine, dataset, include_closed=False):
            counts[a["severity"]] = counts.get(a["severity"], 0) + 1
        out["open_alerts"] = counts
        return _clean(out)

    @app.get("/api/services/{service}")
    def service_detail(service: str, dataset: Dataset = "demo"):
        summary = marts.overview(engine, dataset)
        row = next((s for s in summary["services"] if s["service"] == service), None)
        if row is None:
            raise HTTPException(404, f"no service named {service!r} in the {dataset} data set")
        runs = marts.load_runs(engine, dataset)
        runs = runs[runs["service"] == service]
        daily = marts.daily_from_runs(runs)
        today = date.fromisoformat(summary["as_of"]) if summary["as_of"] else None

        models = [
            {"model": model, "calls": len(g), "cost_usd": float(g["cost_usd"].sum())}
            for model, g in runs.groupby("model", sort=True)
        ]
        budget_usd = _budget_for(rules(), service)
        budget = None
        if budget_usd is not None and len(daily) and today:
            budget = {"budget_usd": budget_usd} | forecast_budget(
                daily, service, float(budget_usd), today
            )
        quality = marts.quality_history(engine, dataset)
        approvals = marts.load_approvals(engine, dataset)
        approvals = approvals[approvals["service"] == service]
        gate = check_gate(engine, dataset, service)
        return _clean(
            row
            | {
                "dataset": dataset,
                "as_of": summary["as_of"],
                "daily": daily.drop(columns=["service"]).to_dict("records"),
                "anomalies": detect_anomalies(daily).to_dict("records"),
                "notes": detection_notes(daily),
                "alerts": [a for a in list_alerts(engine, dataset) if a["service"] == service],
                "quality": quality[quality["service"] == service].to_dict("records"),
                "models": models,
                "budget": budget,
                "approvals": {
                    "total": len(approvals),
                    "by_status": approvals["status"].value_counts().to_dict(),
                },
                "gate": {"ok": gate.ok, "reasons": gate.reasons},
            }
        )

    @app.get("/api/anomalies")
    def anomalies(dataset: Dataset = "demo"):
        daily = marts.daily_metrics(engine, dataset)
        return {
            "anomalies": _records(detect_anomalies(daily)),
            "notes": detection_notes(daily),
        }

    @app.get("/api/alerts")
    def alerts(dataset: Dataset = "demo", include_closed: bool = False):
        return {"alerts": _clean(list_alerts(engine, dataset, include_closed))}

    @app.get("/api/quality")
    def quality(dataset: Dataset = "demo"):
        history = marts.quality_history(engine, dataset)
        return {
            "history": _records(history),
            "comparisons": _clean(quality_regressions(history)),
        }

    @app.get("/api/sources")
    def sources(dataset: Dataset = "demo"):
        return {"sources": _clean(marts.sync_states(engine, dataset))}

    @app.get("/metrics", response_class=PlainTextResponse, include_in_schema=False)
    def metrics():
        return PlainTextResponse(
            prom.render_metrics(engine), media_type="text/plain; version=0.0.4; charset=utf-8"
        )

    @app.post("/api/ingest/events", status_code=202)
    def ingest(batch: EventBatch, authorization: Annotated[str | None, Header()] = None):
        token = settings.ingest_token
        if token and not hmac.compare_digest(authorization or "", f"Bearer {token}"):
            raise HTTPException(401, "a valid bearer token is required")
        return {"accepted": pipeline.ingest_events(engine, [e.model_dump() for e in batch.events])}

    return app
