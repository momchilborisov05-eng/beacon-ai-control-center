"""Anomaly detection and budget forecast.

Two steps, on purpose:

1. An IsolationForest (scikit-learn) looks at each service's days as points in
   three dimensions (cost per call, p95 latency, error rate) and proposes the
   days that are easiest to separate from the rest.
2. A robust z-score (median and MAD, so one extreme day cannot hide itself)
   confirms a proposal only when one metric is clearly out of range, and
   names that metric.

The forest alone always flags a fixed share of days, even in a quiet month;
the second step is what keeps quiet months quiet.
"""

from __future__ import annotations

import calendar
import math
from datetime import date, timedelta

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

FEATURES = ["cost_per_call", "p95_ms", "error_rate"]
LOG_FEATURES = {"cost_per_call", "p95_ms"}  # noise on these is multiplicative
ANOMALY_COLUMNS = ["service", "day", "score", "metric", "direction", "zscore", "value", "usual"]
Z_MIN = 3.5
N_TREES = 200


def detection_notes(daily: pd.DataFrame, min_days: int = 14) -> list[dict]:
    """Why a service was not analysed (too little history)."""
    notes = []
    for service, group in daily.groupby("service", sort=True):
        n = group["day"].nunique()
        if n < min_days:
            notes.append(
                {
                    "service": service,
                    "reason": f"not enough data: {n} day(s), the detector needs {min_days}",
                }
            )
    return notes


def _robust_z(group: pd.DataFrame) -> pd.DataFrame:
    """Distance of every day from the service's usual level, per metric."""
    z = pd.DataFrame(index=group.index)
    for feature in FEATURES:
        values = group[feature].astype(float)
        if feature in LOG_FEATURES:
            positive = values[values > 0]
            floor = float(positive.min()) if len(positive) else 1.0
            values = np.log(values.clip(lower=floor))
            min_scale = 0.05  # about a 5 % wobble is never an anomaly
        else:
            # An error rate measured on n calls wobbles by sqrt(p(1-p)/n) on its own.
            p = float(np.clip(values.mean(), 0.01, 0.5))
            n = max(float(group["calls"].median()), 1.0)
            min_scale = math.sqrt(p * (1 - p) / n)
        median = float(values.median())
        mad = float((values - median).abs().median())
        z[feature] = (values - median) / max(1.4826 * mad, min_scale)
    return z


def detect_anomalies(
    daily: pd.DataFrame, min_days: int = 14, contamination: float = 0.08
) -> pd.DataFrame:
    """Unusual days per service. Services with too little history are skipped."""
    rows = []
    for service, group in daily.groupby("service", sort=True):
        group = group.sort_values("day")
        if group["day"].nunique() < min_days:
            continue
        z = _robust_z(group)
        forest = IsolationForest(
            n_estimators=N_TREES, contamination=contamination, random_state=0
        ).fit(z.to_numpy())
        proposed = forest.predict(z.to_numpy()) == -1
        scores = -forest.score_samples(z.to_numpy())
        for position in np.flatnonzero(proposed):
            day_z = z.iloc[position]
            metric = str(day_z.abs().idxmax())
            if abs(day_z[metric]) < Z_MIN:
                continue
            rows.append(
                {
                    "service": service,
                    "day": group["day"].iloc[position],
                    "score": round(float(scores[position]), 4),
                    "metric": metric,
                    "direction": "up" if day_z[metric] > 0 else "down",
                    "zscore": round(float(day_z[metric]), 2),
                    "value": float(group[metric].iloc[position]),
                    "usual": float(group[metric].median()),
                }
            )
    return pd.DataFrame(rows, columns=ANOMALY_COLUMNS)


def forecast_budget(daily: pd.DataFrame, service: str, budget_usd: float, today: date) -> dict:
    """Spend so far this month, projected month total and the day the budget runs out.

    The projection is a straight line fitted to the cumulative spend of the
    month so far. With fewer than three days in the month, the average of the
    last seven days is used as the daily rate instead.
    """
    own = daily[daily["service"] == service] if len(daily) else daily
    if own is None or len(own) == 0:
        return {"spent": 0.0, "projected": 0.0, "exhausted_on": None}
    own = own[own["day"] <= today].sort_values("day")
    month = own[own["day"].map(lambda d: (d.year, d.month) == (today.year, today.month))]
    spent = float(month["cost_usd"].sum())
    month_end = date(today.year, today.month, calendar.monthrange(today.year, today.month)[1])

    if len(month) >= 3:
        day_no = month["day"].map(lambda d: d.day).to_numpy(dtype=float)
        rate = float(np.polyfit(day_no, month["cost_usd"].cumsum().to_numpy(dtype=float), 1)[0])
    else:
        recent = own[own["day"] > today - timedelta(days=7)]
        rate = float(recent["cost_usd"].sum()) / 7 if len(recent) else 0.0
    rate = max(rate, 0.0)
    projected = spent + rate * (month_end - today).days

    exhausted_on = None
    if spent >= budget_usd:
        crossed = month[month["cost_usd"].cumsum() >= budget_usd]
        exhausted_on = crossed["day"].iloc[0] if len(crossed) else today
    elif rate > 0:
        hit = today + timedelta(days=math.ceil((budget_usd - spent) / rate - 1e-9))
        exhausted_on = hit if hit <= month_end else None
    return {
        "spent": round(spent, 4),
        "projected": round(projected, 4),
        "exhausted_on": exhausted_on,
    }
