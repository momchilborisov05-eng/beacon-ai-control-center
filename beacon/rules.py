"""Alert rules: read from YAML, checked against the warehouse, stored in `alert`.

An alert is identified by (dataset, service, rule name). While the breach lasts
there is exactly one open row for it; when the breach clears the row is closed.
"""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pandas as pd
import yaml
from sqlalchemy import Engine, select

from beacon import db, marts
from beacon.config import check_dataset
from beacon.detect import detect_anomalies, forecast_budget

KINDS = {
    "error_rate",
    "p95_latency",
    "budget",
    "quality_drop",
    "min_pass_rate",
    "anomaly",
    "source_health",
}
SEVERITIES = {"info", "warning", "critical"}
METRIC_LABELS = {
    "cost_per_call": "cost per call",
    "p95_ms": "p95 latency",
    "error_rate": "error rate",
}


def format_metric(metric: str, value: float) -> str:
    """A metric value the way a person reads it: $0.2969, 11.1 s, 50.0%."""
    if metric == "error_rate":
        return f"{value * 100:.1f}%"
    if metric == "p95_ms":
        return f"{value / 1000:.1f} s"
    return f"${value:.4f}"


def load_rules(path: str | Path) -> dict:
    """Read and validate a rules file. Raises on unknown rule kinds."""
    cfg = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    rules = cfg.get("rules") or []
    names = set()
    for rule in rules:
        if rule.get("kind") not in KINDS:
            raise ValueError(f"unknown rule kind {rule.get('kind')!r}; known: {sorted(KINDS)}")
        rule.setdefault("name", rule["kind"])
        rule.setdefault("severity", "warning")
        if rule["severity"] not in SEVERITIES:
            raise ValueError(f"rule {rule['name']!r}: unknown severity {rule['severity']!r}")
        if rule["name"] in names:
            raise ValueError(f"two rules are both named {rule['name']!r}")
        names.add(rule["name"])
    return {"rules": rules}


def two_proportion_z(p1_pass: int, n1: int, p2_pass: int, n2: int) -> float:
    """One-sided p-value that the second pass rate is really lower than the first.

    Two-proportion z-test with a pooled standard error. A small value (below
    0.05, say) means the drop is unlikely to be luck. With tiny suites the
    value stays large, which is the point: 2/3 after 3/3 proves nothing.
    """
    if n1 <= 0 or n2 <= 0:
        return 1.0
    p1, p2 = p1_pass / n1, p2_pass / n2
    pooled = (p1_pass + p2_pass) / (n1 + n2)
    se = math.sqrt(pooled * (1 - pooled) * (1 / n1 + 1 / n2))
    if se == 0:
        return 1.0
    z = (p1 - p2) / se
    return 0.5 * math.erfc(z / math.sqrt(2))


def quality_regressions(quality: pd.DataFrame, alpha: float = 0.05) -> list[dict]:
    """Compare the two latest evaluations of every (service, suite)."""
    out = []
    for (service, suite), group in quality.groupby(["service", "suite"], sort=True):
        group = group.sort_values("run_at")
        if len(group) < 2:
            continue
        before, after = group.iloc[-2], group.iloc[-1]
        p = two_proportion_z(
            int(before["passed"]), int(before["scenarios"]),
            int(after["passed"]), int(after["scenarios"]),
        )  # fmt: skip
        out.append(
            {
                "service": service,
                "suite": suite,
                "before": f"{int(before['passed'])}/{int(before['scenarios'])}",
                "after": f"{int(after['passed'])}/{int(after['scenarios'])}",
                "before_version": str(before["agent_version"]),
                "after_version": str(after["agent_version"]),
                "p_value": p,
                "significant": p < alpha,
            }
        )
    return out


def _window(runs: pd.DataFrame, today: date, days: int) -> pd.DataFrame:
    if runs.empty:
        return runs
    day = runs["started_at"].dt.date
    return runs[(day <= today) & (day > today - timedelta(days=days))]


def _breach(service, rule, message, value=None, threshold=None, severity=None) -> dict:
    return {
        "service": service,
        "rule": rule["name"],
        "severity": severity or rule["severity"],
        "message": message,
        "value": None if value is None else float(value),
        "threshold": None if threshold is None else float(threshold),
    }


def _limit(rule: dict, service: str, key: str = "threshold"):
    return (rule.get("per_service") or {}).get(service, rule.get(key))


def find_breaches(engine: Engine, dataset: str, rules: dict, today: date) -> list[dict]:
    """Every rule that is broken right now. Reads only; writes nothing."""
    check_dataset(dataset)
    runs = marts.load_runs(engine, dataset)
    daily = marts.daily_from_runs(runs)
    quality = marts.quality_history(engine, dataset)
    found: list[dict] = []

    for rule in rules.get("rules", []):
        kind = rule["kind"]
        window_days = int(rule.get("window_days", 7))
        recent = _window(runs, today, window_days)
        breaches: list[dict] = []

        if kind in ("error_rate", "p95_latency"):
            field = "error_rate" if kind == "error_rate" else "p95_ms"
            for service, group in recent.groupby("service", sort=True):
                limit = _limit(rule, service)
                value = marts.summarize(group)[field]
                if limit is None or value <= limit:
                    continue
                if kind == "error_rate":
                    text = (
                        f"{value:.1%} of {len(group)} calls failed in the last "
                        f"{window_days} day(s); the limit is {limit:.1%}"
                    )
                else:
                    text = (
                        f"p95 latency was {value / 1000:.1f} s over the last "
                        f"{window_days} day(s); the limit is {limit / 1000:.1f} s"
                    )
                breaches.append(_breach(service, rule, text, value, limit))

        elif kind == "budget":
            budgets = rule.get("budgets") or {}
            for service in sorted(set(daily["service"])):
                budget = budgets.get(service, rule.get("default_budget_usd"))
                if budget is None:
                    continue
                f = forecast_budget(daily, service, float(budget), today)
                if f["exhausted_on"] is None:
                    continue
                spent_out = f["spent"] >= budget
                text = (
                    f"spent ${f['spent']:.2f} of the ${budget:.2f} monthly budget; "
                    f"projected ${f['projected']:.2f}; "
                    + ("the budget ran out on " if spent_out else "the budget runs out on ")
                    + f["exhausted_on"].isoformat()
                )
                breaches.append(
                    _breach(
                        service,
                        rule,
                        text,
                        f["projected"],
                        budget,
                        severity="critical" if spent_out else None,
                    )  # fmt: skip
                )

        elif kind == "quality_drop":
            for r in quality_regressions(quality, float(rule.get("alpha", 0.05))):
                if not r["significant"]:
                    continue
                text = (
                    f"{r['suite']}: pass rate fell from {r['before']} ({r['before_version']}) "
                    f"to {r['after']} ({r['after_version']}); p = {r['p_value']:.4f}"
                )
                breaches.append(
                    _breach(r["service"], rule, text, r["p_value"], rule.get("alpha", 0.05))
                )

        elif kind == "min_pass_rate":
            for (service, suite), group in quality.groupby(["service", "suite"], sort=True):
                limit = _limit(rule, service)
                last = group.sort_values("run_at").iloc[-1]
                if limit is None or last["pass_rate"] >= limit:
                    continue
                text = (
                    f"{suite}: {int(last['passed'])}/{int(last['scenarios'])} scenarios passed "
                    f"({last['pass_rate']:.0%}, {last['agent_version']}); "
                    f"the minimum is {limit:.0%}"
                )
                breaches.append(_breach(service, rule, text, last["pass_rate"], limit))

        elif kind == "anomaly":
            anomalies = detect_anomalies(daily[daily["day"] <= today] if len(daily) else daily)
            for service, group in anomalies.groupby("service", sort=True):
                group = group[group["day"] > today - timedelta(days=window_days)]
                if group.empty:
                    continue
                last = group.sort_values("day").iloc[-1]
                text = (
                    f"unusual {METRIC_LABELS[last['metric']]} on {last['day'].isoformat()}: "
                    f"{format_metric(last['metric'], last['value'])} against a usual "
                    f"{format_metric(last['metric'], last['usual'])} "
                    f"(robust z = {last['zscore']})"
                )
                breaches.append(_breach(service, rule, text, last["zscore"]))

        elif kind == "source_health":
            for s in marts.sync_states(engine, dataset):
                if s["status"] != "ok":
                    breaches.append(
                        _breach(s["service"], rule, f"source is {s['status']}: {s['detail']}")
                    )

        only = rule.get("services")
        found += [b for b in breaches if not only or b["service"] in only]
    return found


def evaluate_rules(engine: Engine, dataset: str, rules: dict, today: date) -> list[dict]:
    """Check every rule, then open, refresh or close rows in `alert` to match."""
    breaches = find_breaches(engine, dataset, rules, today)
    now = datetime(today.year, today.month, today.day, tzinfo=UTC)
    a = db.alert
    with engine.begin() as conn:
        open_rows = conn.execute(
            select(a.c.id, a.c.service, a.c.rule).where(
                a.c.dataset == dataset, a.c.closed_at.is_(None)
            )
        ).all()
        open_ids = {(r.service, r.rule): r.id for r in open_rows}
        for b in breaches:
            key = (b["service"], b["rule"])
            fields = {k: b[k] for k in ("severity", "message", "value", "threshold")}
            if key in open_ids:
                conn.execute(a.update().where(a.c.id == open_ids.pop(key)).values(**fields))
            else:
                conn.execute(a.insert().values(dataset=dataset, opened_at=now, **b))
        if open_ids:
            conn.execute(a.update().where(a.c.id.in_(open_ids.values())).values(closed_at=now))
    return breaches


def list_alerts(engine: Engine, dataset: str, include_closed: bool = True) -> list[dict]:
    a = db.alert
    stmt = select(a).where(a.c.dataset == check_dataset(dataset))
    if not include_closed:
        stmt = stmt.where(a.c.closed_at.is_(None))
    stmt = stmt.order_by(a.c.closed_at.is_not(None), a.c.opened_at.desc(), a.c.id.desc())
    with engine.connect() as conn:
        rows = [dict(r) for r in conn.execute(stmt).mappings()]
    for row in rows:
        for column in ("opened_at", "closed_at"):
            if row[column] is not None:
                row[column] = pd.Timestamp(row[column]).date().isoformat()
        row["open"] = row["closed_at"] is None
    return rows
