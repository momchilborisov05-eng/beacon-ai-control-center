import re
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from beacon.api import create_app
from beacon.config import get_settings
from beacon.pipeline import analyze
from beacon.rules import load_rules

SERVICES = {
    "ask-your-database", "ecommerce-ops-agent", "pr-copilot", "agentic-ai-hub", "agent-eval-lab",
}  # fmt: skip


@pytest.fixture
def client(demo_engine):
    settings = get_settings()
    analyze(demo_engine, "demo", load_rules(settings.rules_file))
    return TestClient(create_app(demo_engine, settings))


def test_health_and_page(client):
    assert client.get("/healthz").json()["status"] == "ok"
    page = client.get("/")
    assert page.status_code == 200 and "Beacon" in page.text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/vendor/chart.umd.min.js").status_code == 200


def test_overview(client, demo):
    out = client.get("/api/overview", params={"dataset": "demo"}).json()
    assert out["as_of"] == demo.end.isoformat()
    assert {s["service"] for s in out["services"]} == SERVICES
    assert out["open_alerts"]["critical"] >= 1
    assert len(out["timeline"]) == 30
    empty = client.get("/api/overview", params={"dataset": "real"}).json()
    assert empty["services"] == [] and empty["as_of"] is None


def test_dataset_is_validated(client):
    assert client.get("/api/overview", params={"dataset": "prod"}).status_code == 422
    assert client.get("/api/overview").status_code == 200  # there is a default


def test_service_detail(client):
    out = client.get("/api/services/pr-copilot", params={"dataset": "demo"}).json()
    assert out["service"] == "pr-copilot" and len(out["daily"]) == 30
    assert {"day", "calls", "cost_usd", "p95_ms", "error_rate"} <= set(out["daily"][0])
    assert out["budget"]["budget_usd"] == 30
    assert any(a["metric"] == "cost_per_call" for a in out["anomalies"])
    assert out["models"] and out["gate"]["ok"] is False  # the budget alert is critical
    lab = client.get("/api/services/agent-eval-lab", params={"dataset": "demo"}).json()
    assert lab["daily"] == [] and len(lab["quality"]) >= 2 and lab["gate"]["ok"] is False
    hub = client.get("/api/services/agentic-ai-hub", params={"dataset": "demo"}).json()
    assert hub["approvals"]["total"] > 0
    assert client.get("/api/services/nope", params={"dataset": "demo"}).status_code == 404


def test_anomalies_alerts_quality_sources(client, demo):
    anomalies = client.get("/api/anomalies", params={"dataset": "demo"}).json()
    days = {(a["service"], a["day"]) for a in anomalies["anomalies"]}
    for incident in demo.incidents:
        if incident["kind"] in ("cost_spike", "latency_regression"):
            assert (incident["service"], incident["day"].isoformat()) in days
    assert anomalies["notes"] == []

    alerts = client.get("/api/alerts", params={"dataset": "demo"}).json()["alerts"]
    assert alerts and all(a["open"] for a in alerts)
    assert {"service", "rule", "severity", "message", "opened_at"} <= set(alerts[0])

    quality = client.get("/api/quality", params={"dataset": "demo"}).json()
    assert {q["service"] for q in quality["history"]} == {"agent-eval-lab", "agentic-ai-hub"}
    drop = next(c for c in quality["comparisons"] if c["service"] == "agent-eval-lab")
    assert drop["significant"] is True

    sources = client.get("/api/sources", params={"dataset": "demo"}).json()["sources"]
    assert {s["service"] for s in sources} == SERVICES
    assert all(s["status"] == "ok" for s in sources)


def test_metrics_is_valid_prometheus_text(client):
    response = client.get("/metrics")
    assert response.headers["content-type"].startswith("text/plain")
    sample = re.compile(r'^[a-z_][a-z0-9_]*\{[a-z_]+="[^"]*"(,[a-z_]+="[^"]*")*\} -?[0-9.e+-]+$')
    lines = response.text.strip().splitlines()
    assert any(line.startswith("# TYPE beacon_cost_usd_total") for line in lines)
    for line in lines:
        assert line.startswith("# ") or sample.match(line), line
    assert 'beacon_calls_total{dataset="demo",service="pr-copilot"}' in response.text


def _event(**kw):
    return {
        "service": "new-bot",
        "id": "e1",
        "started_at": "2026-11-30T10:00:00Z",
        "duration_ms": 1200,
        "model": "claude-haiku-4-5",
        "input_tokens": 900,
        "output_tokens": 100,
        "cost_usd": 0.002,
    } | kw


def test_ingest_accepts_upserts_and_shows_the_new_service(client):
    body = {"events": [_event(), _event(id="e2", status="error")]}
    assert client.post("/api/ingest/events", json=body).json() == {"accepted": 2}
    client.post("/api/ingest/events", json=body)  # the same events again
    out = client.get("/api/overview", params={"dataset": "real"}).json()
    (bot,) = out["services"]
    assert bot["service"] == "new-bot" and bot["calls"] == 2 and bot["error_rate"] == 0.5
    assert bot["kind"] == "pushed"


@pytest.mark.parametrize(
    "bad",
    [
        {"events": []},
        {"events": [_event(duration_ms=-1)]},
        {"events": [_event(status="exploded")]},
        {"events": [_event(service="Has Spaces")]},
        {"events": [_event(started_at="yesterday")]},
        {},
    ],
)
def test_ingest_rejects_bad_input(client, bad):
    assert client.post("/api/ingest/events", json=bad).status_code == 422


def test_ingest_token_is_enforced_when_set(demo_engine):
    settings = replace(get_settings(), ingest_token="s3cret")
    client = TestClient(create_app(demo_engine, settings))
    body = {"events": [_event()]}
    assert client.post("/api/ingest/events", json=body).status_code == 401
    wrong = {"Authorization": "Bearer nope"}
    assert client.post("/api/ingest/events", json=body, headers=wrong).status_code == 401
    right = {"Authorization": "Bearer s3cret"}
    assert client.post("/api/ingest/events", json=body, headers=right).status_code == 202
