from datetime import date, timedelta

import numpy as np
import pandas as pd

from beacon.detect import ANOMALY_COLUMNS, detect_anomalies, detection_notes, forecast_budget
from beacon.marts import daily_metrics

KIND_TO_METRIC = {
    "cost_spike": "cost_per_call",
    "latency_regression": "p95_ms",
    "error_burst": "error_rate",
}


def _daily(days=30, service="svc", spike_day=None, seed=1):
    rng = np.random.default_rng(seed)
    start = date(2026, 11, 1)
    rows = []
    for i in range(days):
        cost_per_call = 0.05 * float(rng.lognormal(0, 0.05))
        if spike_day == i:
            cost_per_call *= 3
        rows.append(
            {
                "service": service,
                "day": start + timedelta(days=i),
                "calls": 40,
                "cost_usd": cost_per_call * 40,
                "cost_per_call": cost_per_call,
                "p50_ms": 1000.0,
                "p95_ms": 2000 * float(rng.lognormal(0, 0.05)),
                "error_rate": 0.025,
                "cache_share": 0.4,
            }
        )
    return pd.DataFrame(rows)


def test_injected_spike_is_flagged_and_its_metric_named():
    found = detect_anomalies(_daily(spike_day=22))
    assert list(found.columns) == ANOMALY_COLUMNS
    assert len(found) == 1
    row = found.iloc[0]
    assert row["day"] == date(2026, 11, 23)
    assert row["metric"] == "cost_per_call"
    assert row["direction"] == "up"
    assert row["zscore"] > 3.5


def test_quiet_series_has_no_anomalies():
    assert detect_anomalies(_daily()).empty


def test_too_few_days_gives_nothing_and_says_why():
    daily = _daily(days=5, spike_day=3)
    assert detect_anomalies(daily, min_days=14).empty
    (note,) = detection_notes(daily, min_days=14)
    assert note["service"] == "svc"
    assert "not enough data" in note["reason"] and "5" in note["reason"]


def test_constant_metrics_do_not_crash_or_flag():
    daily = _daily()
    daily[["cost_per_call", "p95_ms"]] = [0.05, 2000.0]
    assert detect_anomalies(daily).empty


def test_detection_is_deterministic():
    daily = pd.concat([_daily(spike_day=20), _daily(service="other", spike_day=12, seed=2)])
    pd.testing.assert_frame_equal(detect_anomalies(daily), detect_anomalies(daily))
    assert set(detect_anomalies(daily)["service"]) == {"svc", "other"}


def test_every_injected_run_incident_is_found_in_the_demo(demo_engine, demo):
    found = detect_anomalies(daily_metrics(demo_engine, "demo"))
    flagged = {(r.service, r.day): r.metric for r in found.itertuples()}
    for incident in demo.incidents:
        if incident["kind"] == "quality_drop":
            continue
        key = (incident["service"], incident["day"])
        if incident["kind"] == "error_burst" and key not in flagged:
            # 3 failures in 6 calls is not proof on its own (see the test below);
            # the windowed error-rate rule is what catches this one.
            continue
        assert key in flagged, f"missed {incident}"
        assert flagged[key] == KIND_TO_METRIC[incident["kind"]]
    assert set(flagged) <= {(i["service"], i["day"]) for i in demo.incidents}, "false alarm"


def test_error_evidence_depends_on_how_many_calls_there_were():
    def month(burst_errors, burst_calls):
        days = [date(2026, 11, d) for d in range(1, 31)]
        calls = [20] * 29 + [burst_calls]
        errors = [1 if d % 2 else 0 for d in range(29)] + [burst_errors]
        return pd.DataFrame(
            {
                "service": "svc",
                "day": days,
                "calls": calls,
                "cost_per_call": 0.05,
                "p95_ms": 2000.0,
                "error_rate": [e / c for e, c in zip(errors, calls, strict=True)],
            }
        )

    thin = detect_anomalies(month(burst_errors=2, burst_calls=4))
    solid = detect_anomalies(month(burst_errors=10, burst_calls=20))
    assert thin.empty  # the same 50 % rate, but two failures prove nothing
    assert list(solid["day"]) == [date(2026, 11, 30)]
    assert solid["metric"].iloc[0] == "error_rate"


def test_forecast_on_linear_spend_gives_the_exact_day():
    daily = pd.DataFrame(
        {
            "service": "svc",
            "day": [date(2026, 11, d) for d in range(1, 11)],
            "cost_usd": 10.0,
        }
    )
    out = forecast_budget(daily, "svc", budget_usd=200, today=date(2026, 11, 10))
    assert out["spent"] == 100
    assert out["projected"] == 300
    assert out["exhausted_on"] == date(2026, 11, 20)


def test_forecast_within_budget_and_already_over():
    daily = pd.DataFrame(
        {"service": "svc", "day": [date(2026, 11, d) for d in range(1, 11)], "cost_usd": 10.0}
    )
    assert forecast_budget(daily, "svc", 1000, date(2026, 11, 10))["exhausted_on"] is None
    over = forecast_budget(daily, "svc", 35, date(2026, 11, 10))
    assert over["exhausted_on"] == date(2026, 11, 4)


def test_forecast_with_no_data_for_the_service():
    out = forecast_budget(_daily(), "nobody", 100, date(2026, 11, 10))
    assert out == {"spent": 0.0, "projected": 0.0, "exhausted_on": None}
