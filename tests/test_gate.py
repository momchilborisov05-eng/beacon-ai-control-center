from datetime import UTC, datetime

from test_rules import _quality

from beacon import db
from beacon.gate import check_gate


def test_improvement_passes(engine):
    _quality(engine, [(9, 22), (18, 22)])
    result = check_gate(engine, "real", "svc")
    assert result.ok and result.reasons


def test_real_drop_fails_and_says_what_dropped(engine):
    _quality(engine, [(18, 22), (9, 22)])
    result = check_gate(engine, "real", "svc")
    assert not result.ok
    assert any("18/22" in r and "9/22" in r for r in result.reasons)


def test_one_miss_in_a_tiny_suite_does_not_fail(engine):
    _quality(engine, [(3, 3), (2, 3)])
    assert check_gate(engine, "real", "svc").ok


def test_stricter_alpha_can_be_requested(engine):
    _quality(engine, [(3, 3), (2, 3)])
    assert not check_gate(engine, "real", "svc", alpha=0.5).ok


def test_single_evaluation_or_none_passes_with_an_explanation(engine):
    assert check_gate(engine, "real", "svc").ok
    _quality(engine, [(1, 22)])
    result = check_gate(engine, "real", "svc")
    assert result.ok and "nothing to compare" in " ".join(result.reasons)


def test_suites_are_compared_only_with_themselves(engine):
    _quality(engine, [(22, 22)], suite="a")
    _quality(engine, [(2, 22)], suite="b")
    assert check_gate(engine, "real", "svc").ok


def test_open_critical_alert_fails_but_closed_or_warning_does_not(engine):
    now = datetime(2026, 11, 2, tzinfo=UTC)
    base = {"dataset": "real", "service": "svc", "message": "m", "opened_at": now}
    with engine.begin() as conn:
        conn.execute(
            db.alert.insert(),
            [
                base | {"rule": "old", "severity": "critical", "closed_at": now},
                base | {"rule": "soft", "severity": "warning", "closed_at": None},
            ],
        )
    assert check_gate(engine, "real", "svc").ok
    with engine.begin() as conn:
        conn.execute(
            db.alert.insert(),
            [base | {"rule": "error-rate", "severity": "critical", "closed_at": None}],
        )
    result = check_gate(engine, "real", "svc")
    assert not result.ok and any("error-rate" in r for r in result.reasons)
    assert check_gate(engine, "real", "other").ok


def test_gate_on_the_demo(demo_engine):
    assert not check_gate(demo_engine, "demo", "agent-eval-lab").ok
    assert check_gate(demo_engine, "demo", "agentic-ai-hub").ok
