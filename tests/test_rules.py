from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select

from beacon import db
from beacon.config import ROOT
from beacon.rules import evaluate_rules, load_rules, two_proportion_z

START = date(2026, 11, 1)


def _runs(day, n, errors=0, cost=0.01, ms=1000.0, service="svc"):
    at = datetime(day.year, day.month, day.day, 12, tzinfo=UTC)
    return [
        {
            "dataset": "real",
            "service": service,
            "source_id": f"{day.isoformat()}-{i}",
            "model": "m",
            "started_at": at + timedelta(seconds=i),
            "status": "error" if i < errors else "ok",
            "duration_ms": ms,
            "llm_calls": 1,
            "tool_calls": 0,
            "input_tokens": 100,
            "output_tokens": 50,
            "cached_tokens": 0,
            "cost_usd": cost,
        }
        for i in range(n)
    ]


def _fill(engine, rows):
    db.upsert(engine, db.fact_run, rows, db.FACT_KEYS)


def _quality(engine, results, service="svc", suite="main"):
    rows = [
        {
            "dataset": "real",
            "service": service,
            "source_id": f"{suite}-{i}",
            "suite": suite,
            "agent_version": f"v{i + 1}",
            "scenarios": total,
            "passed": passed,
            "run_at": datetime(2026, 11, 1 + i, tzinfo=UTC),
        }
        for i, (passed, total) in enumerate(results)
    ]
    db.upsert(engine, db.fact_quality, rows, db.FACT_KEYS)


def _alerts(engine, only_open=False):
    stmt = select(db.alert).order_by(db.alert.c.id)
    if only_open:
        stmt = stmt.where(db.alert.c.closed_at.is_(None))
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(stmt).mappings()]


def _rule(**kw):
    return {"rules": [{"name": kw["kind"], "severity": "warning", **kw}]}


def test_two_proportion_z_known_cases():
    assert two_proportion_z(18, 22, 9, 22) < 0.01  # clearly worse
    assert two_proportion_z(9, 22, 18, 22) > 0.95  # better, not worse
    assert two_proportion_z(3, 3, 2, 3) > 0.05  # one miss in a tiny suite proves nothing
    assert two_proportion_z(10, 20, 10, 20) == pytest.approx(0.5)
    assert two_proportion_z(22, 22, 22, 22) == 1.0
    assert two_proportion_z(0, 0, 5, 10) == 1.0


def test_error_rate_alert_opens_once_and_closes_when_cleared(engine):
    rules = _rule(kind="error_rate", severity="critical", threshold=0.2, window_days=3)
    _fill(engine, _runs(START, 10, errors=5))
    found = evaluate_rules(engine, "real", rules, START)
    assert [(b["service"], b["rule"], b["severity"]) for b in found] == [
        ("svc", "error_rate", "critical")
    ]
    assert found[0]["value"] == pytest.approx(0.5) and found[0]["threshold"] == 0.2
    evaluate_rules(engine, "real", rules, START)
    assert len(_alerts(engine)) == 1  # second evaluation must not duplicate

    later = START + timedelta(days=5)
    _fill(engine, _runs(later, 10))
    assert evaluate_rules(engine, "real", rules, later) == []
    (row,) = _alerts(engine)
    assert row["closed_at"] is not None

    _fill(engine, _runs(later + timedelta(days=1), 10, errors=9))
    evaluate_rules(engine, "real", rules, later + timedelta(days=1))
    assert len(_alerts(engine)) == 2 and len(_alerts(engine, only_open=True)) == 1


def test_alerts_are_kept_apart_per_dataset(engine):
    rules = _rule(kind="error_rate", threshold=0.2, window_days=3)
    _fill(engine, _runs(START, 10, errors=5))
    evaluate_rules(engine, "real", rules, START)
    assert evaluate_rules(engine, "demo", rules, START) == []
    assert len(_alerts(engine, only_open=True)) == 1


def test_latency_rule(engine):
    _fill(engine, _runs(START, 10, ms=9000.0))
    assert evaluate_rules(engine, "real", _rule(kind="p95_latency", threshold=20000), START) == []
    (found,) = evaluate_rules(engine, "real", _rule(kind="p95_latency", threshold=5000), START)
    assert found["value"] == pytest.approx(9000.0)


def test_budget_rule_warns_on_projection_and_escalates_when_spent(engine):
    for d in range(10):
        _fill(engine, _runs(START + timedelta(days=d), 10, cost=1.0))
    today = START + timedelta(days=9)
    ok = _rule(kind="budget", budgets={"svc": 1000})
    assert evaluate_rules(engine, "real", ok, today) == []
    (found,) = evaluate_rules(engine, "real", _rule(kind="budget", budgets={"svc": 200}), today)
    assert found["severity"] == "warning" and found["value"] == pytest.approx(300)
    assert "2026-11-20" in found["message"]
    (over,) = evaluate_rules(engine, "real", _rule(kind="budget", default_budget_usd=50), today)
    assert over["severity"] == "critical"
    assert len(_alerts(engine, only_open=True)) == 1  # same alert, updated in place


def test_quality_drop_rule(engine):
    rules = _rule(kind="quality_drop", severity="critical", alpha=0.05)
    _quality(engine, [(9, 22), (18, 22)])
    assert evaluate_rules(engine, "real", rules, START) == []
    _quality(engine, [(18, 22), (9, 22)], service="other")
    (found,) = evaluate_rules(engine, "real", rules, START)
    assert found["service"] == "other"
    assert "18/22" in found["message"] and "9/22" in found["message"]


def test_source_health_rule(engine):
    db.upsert(
        engine,
        db.sync_state,
        [
            {
                "dataset": "real",
                "service": s,
                "status": status,
                "detail": "file is missing",
                "rows": 0,
                "synced_at": datetime(2026, 11, 1, tzinfo=UTC),
            }
            for s, status in [("good", "ok"), ("gone", "unavailable")]
        ],
        ["dataset", "service"],
    )
    (found,) = evaluate_rules(engine, "real", _rule(kind="source_health"), START)
    assert found["service"] == "gone" and "file is missing" in found["message"]


def test_anomaly_rule_on_the_demo(demo_engine, demo):
    rules = _rule(kind="anomaly", window_days=30)
    found = evaluate_rules(demo_engine, "demo", rules, demo.end)
    clear = {
        i["service"] for i in demo.incidents if i["kind"] in ("cost_spike", "latency_regression")
    }
    injected = {i["service"] for i in demo.incidents if i["kind"] != "quality_drop"}
    assert clear <= {b["service"] for b in found} <= injected
    recent = _rule(kind="anomaly", window_days=1)
    quiet_day = demo.end + timedelta(days=3)
    assert evaluate_rules(demo_engine, "demo", recent, quiet_day) == []


def test_services_filter(engine):
    _fill(engine, _runs(START, 10, errors=5))
    rules = _rule(kind="error_rate", threshold=0.2, services=["someone-else"])
    assert evaluate_rules(engine, "real", rules, START) == []


def test_load_rules_rejects_unknown_kinds(tmp_path):
    bad = tmp_path / "rules.yaml"
    bad.write_text("rules:\n  - name: x\n    kind: telepathy\n", encoding="utf-8")
    with pytest.raises(ValueError, match="telepathy"):
        load_rules(bad)
    with pytest.raises(FileNotFoundError):
        load_rules(tmp_path / "nope.yaml")


def test_shipped_rules_file_is_valid_and_runs_on_the_demo(demo_engine, demo):
    rules = load_rules(ROOT / "config" / "rules.yaml")
    assert len(rules["rules"]) >= 5
    found = evaluate_rules(demo_engine, "demo", rules, demo.end)
    assert any(b["rule"] == "quality-drop" and b["service"] == "agent-eval-lab" for b in found)


def test_min_pass_rate_rule(engine):
    _quality(engine, [(20, 22), (10, 22)])
    rules = _rule(kind="min_pass_rate", threshold=0.4)
    assert evaluate_rules(engine, "real", rules, START) == []
    (found,) = evaluate_rules(engine, "real", _rule(kind="min_pass_rate", threshold=0.6), START)
    assert found["value"] == pytest.approx(10 / 22) and "10/22" in found["message"]
