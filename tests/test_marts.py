import pandas as pd
import pytest

from beacon.marts import (
    DAILY_COLUMNS,
    daily_from_runs,
    daily_metrics,
    overview,
    quality_history,
)


def _runs():
    day = pd.Timestamp("2026-11-03 10:00", tz="UTC")
    return pd.DataFrame(
        {
            "service": ["a"] * 4 + ["b"],
            "started_at": [day, day, day, day, day + pd.Timedelta(days=1)],
            "status": ["ok", "ok", "error", "ok", "ok"],
            "duration_ms": [100.0, 200.0, 300.0, 400.0, 50.0],
            "cost_usd": [1.0, 1.0, 2.0, 0.0, 0.5],
            "input_tokens": [100, 100, 100, 100, 0],
            "cached_tokens": [100, 0, 0, 0, 0],
        }
    )


def test_daily_from_runs_gives_exact_values():
    daily = daily_from_runs(_runs())
    assert list(daily.columns) == DAILY_COLUMNS
    a = daily[daily["service"] == "a"].iloc[0]
    assert a["day"] == pd.Timestamp("2026-11-03").date()
    assert a["calls"] == 4
    assert a["cost_usd"] == pytest.approx(4.0)
    assert a["cost_per_call"] == pytest.approx(1.0)
    assert a["p50_ms"] == pytest.approx(250.0)
    assert a["p95_ms"] == pytest.approx(385.0)
    assert a["error_rate"] == pytest.approx(0.25)
    assert a["cache_share"] == pytest.approx(0.2)
    b = daily[daily["service"] == "b"].iloc[0]
    assert b["cache_share"] == 0  # no tokens at all must not divide by zero


def test_daily_from_runs_on_empty_input():
    daily = daily_from_runs(_runs().iloc[0:0])
    assert daily.empty and list(daily.columns) == DAILY_COLUMNS


def test_daily_metrics_from_the_warehouse(demo_engine, demo):
    daily = daily_metrics(demo_engine, "demo")
    assert len(daily) == 4 * 30
    assert daily_metrics(demo_engine, "real").empty
    spike = next(i for i in demo.incidents if i["kind"] == "cost_spike")
    service = daily[daily["service"] == spike["service"]]
    on_day = service[service["day"] == spike["day"]]["cost_per_call"].iloc[0]
    assert on_day > 2.5 * service["cost_per_call"].median()


def test_overview_shape(demo_engine, demo):
    out = overview(demo_engine, "demo")
    assert out["dataset"] == "demo"
    assert out["as_of"] == demo.end.isoformat()
    assert out["days"] == 30
    assert out["totals"]["calls"] > 2000 and out["totals"]["cost_usd"] > 0
    assert 0 <= out["totals"]["error_rate"] <= 1
    assert {s["service"] for s in out["services"]} == {
        "ask-your-database", "ecommerce-ops-agent", "pr-copilot", "agentic-ai-hub",
        "agent-eval-lab",
    }  # fmt: skip
    lab = next(s for s in out["services"] if s["service"] == "agent-eval-lab")
    assert lab["calls"] == 0 and lab["pass_rate"] is not None
    assert len(out["timeline"]) == 30


def test_overview_on_an_empty_warehouse(engine):
    out = overview(engine, "real")
    assert out["as_of"] is None and out["services"] == [] and out["totals"]["calls"] == 0


def test_quality_history(demo_engine):
    quality = quality_history(demo_engine, "demo")
    assert set(quality["service"]) == {"agent-eval-lab", "agentic-ai-hub"}
    assert quality["pass_rate"].between(0, 1).all()
    lab = quality[quality["service"] == "agent-eval-lab"]
    assert lab["run_at"].is_monotonic_increasing
