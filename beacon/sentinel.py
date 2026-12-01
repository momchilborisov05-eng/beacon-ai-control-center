"""Forward Beacon's numbers to Log Sentinel as metric points (optional).

Log Sentinel is a separate project that watches metric streams. When
SENTINEL_URL is set, the worker posts one point per service and metric after
every sync, so both tools show the same picture.
"""

from __future__ import annotations

import time

import httpx
from sqlalchemy import Engine

from beacon import marts

METRICS = {
    "beacon.cost_usd": "cost_usd",
    "beacon.calls": "calls",
    "beacon.error_rate": "error_rate",
    "beacon.p95_ms": "p95_ms",
}
BATCH = 500


def build_points(engine: Engine, dataset: str, ts: float | None = None) -> list[dict]:
    ts = float(ts if ts is not None else time.time())
    points = []
    for row in marts.overview(engine, dataset)["services"]:
        if not row["calls"]:
            continue
        for metric, key in METRICS.items():
            points.append(
                {"ts": ts, "metric": metric, "value": float(row[key]), "host": row["service"][:64]}
            )
    return points


def push_points(url: str, points: list[dict], client: httpx.Client | None = None) -> int:
    """POST the points. Returns how many were accepted; network errors return 0."""
    if not points:
        return 0
    own = client is None
    client = client or httpx.Client(timeout=10)
    sent = 0
    try:
        for start in range(0, len(points), BATCH):
            chunk = points[start : start + BATCH]
            response = client.post(url.rstrip("/") + "/api/ingest/metrics", json={"points": chunk})
            response.raise_for_status()
            sent += len(chunk)
    except httpx.HTTPError:
        return sent
    finally:
        if own:
            client.close()
    return sent
