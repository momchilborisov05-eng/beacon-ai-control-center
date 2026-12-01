"""`/metrics` in the Prometheus text format, so Grafana or any scraper can read Beacon."""

from __future__ import annotations

from sqlalchemy import Engine

from beacon import marts
from beacon.config import DATASETS
from beacon.rules import list_alerts

GAUGES = [
    ("beacon_calls_total", "Runs recorded for the service.", "calls"),
    ("beacon_cost_usd_total", "Money spent by the service, in US dollars.", "cost_usd"),
    ("beacon_error_rate", "Share of runs that failed (0 to 1).", "error_rate"),
    ("beacon_p95_latency_ms", "95th percentile of run duration, in milliseconds.", "p95_ms"),
    ("beacon_cache_share", "Share of input tokens read from cache (0 to 1).", "cache_share"),
    ("beacon_pass_rate", "Pass rate of the newest evaluation (0 to 1).", "pass_rate"),
]


def _label(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def render_metrics(engine: Engine) -> str:
    services = {d: marts.overview(engine, d)["services"] for d in DATASETS}
    lines: list[str] = []
    for name, help_text, key in GAUGES:
        lines += [f"# HELP {name} {help_text}", f"# TYPE {name} gauge"]
        for dataset, rows in services.items():
            for row in rows:
                if row.get(key) is None:
                    continue
                labels = f'dataset="{dataset}",service="{_label(row["service"])}"'
                lines.append(f"{name}{{{labels}}} {float(row[key]):.6g}")
    lines += [
        "# HELP beacon_open_alerts Alerts that are open right now.",
        "# TYPE beacon_open_alerts gauge",
    ]
    for dataset in DATASETS:
        counts = {"critical": 0, "warning": 0, "info": 0}
        for a in list_alerts(engine, dataset, include_closed=False):
            counts[a["severity"]] = counts.get(a["severity"], 0) + 1
        for severity, n in counts.items():
            lines.append(f'beacon_open_alerts{{dataset="{dataset}",severity="{severity}"}} {n}')
    return "\n".join(lines) + "\n"
