"""Measure the detector instead of trusting it.

For every seed: generate a month of data with incidents on known days, load it
through the real adapters and sync, run detection, and compare what was flagged
with what was injected. The numbers in the README come from this module.
"""

from __future__ import annotations

import tempfile
from collections.abc import Iterable
from pathlib import Path

from beacon import db, marts
from beacon.adapters import adapters_from_paths
from beacon.demo import generate_sources
from beacon.detect import detect_anomalies
from beacon.gate import check_gate
from beacon.sync import run_sync

KIND_TO_METRIC = {
    "cost_spike": "cost_per_call",
    "latency_regression": "p95_ms",
    "error_burst": "error_rate",
}


def _ratio(part: int, whole: int) -> float:
    return round(part / whole, 4) if whole else 1.0


def run_benchmark(seeds: Iterable[int] = range(1, 21), days: int = 30) -> dict:
    seeds = list(seeds)
    t = dict(incidents=0, found=0, named=0, flagged=0, forest_flagged=0, forest_found=0,
             quality_drops=0, quality_drops_caught=0, service_days=0)  # fmt: skip
    missed: dict[str, int] = {}
    for seed in seeds:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            demo = generate_sources(Path(tmp) / "sources", days=days, seed=seed)
            engine = db.get_engine(f"sqlite:///{Path(tmp) / 'warehouse.db'}")
            try:
                run_sync(engine, adapters_from_paths(demo.paths), "demo")
                daily = marts.daily_metrics(engine, "demo")
                truth = {
                    (i["service"], i["day"]): KIND_TO_METRIC[i["kind"]]
                    for i in demo.incidents
                    if i["kind"] in KIND_TO_METRIC
                }
                flagged = {
                    (r.service, r.day): r.metric for r in detect_anomalies(daily).itertuples()
                }
                proposed = {
                    (r.service, r.day) for r in detect_anomalies(daily, confirm=False).itertuples()
                }
                t["service_days"] += len(daily)
                t["incidents"] += len(truth)
                t["flagged"] += len(flagged)
                t["found"] += len(truth.keys() & flagged.keys())
                t["named"] += sum(1 for k, m in truth.items() if flagged.get(k) == m)
                for incident in demo.incidents:
                    key = (incident["service"], incident["day"])
                    if key in truth and key not in flagged:
                        missed[incident["kind"]] = missed.get(incident["kind"], 0) + 1
                t["forest_flagged"] += len(proposed)
                t["forest_found"] += len(truth.keys() & proposed)
                for incident in demo.incidents:
                    if incident["kind"] == "quality_drop":
                        t["quality_drops"] += 1
                        t["quality_drops_caught"] += not check_gate(
                            engine, "demo", incident["service"]
                        ).ok
            finally:
                engine.dispose()
    return {
        "seeds": len(seeds),
        "days": days,
        "service_days": t["service_days"],
        "incidents": t["incidents"],
        "found": t["found"],
        "false_alarms": t["flagged"] - t["found"],
        "precision": _ratio(t["found"], t["flagged"]),
        "recall": _ratio(t["found"], t["incidents"]),
        "missed_by_kind": dict(sorted(missed.items())),
        "metric_named_correctly": _ratio(t["named"], t["found"]),
        "forest_only_precision": _ratio(t["forest_found"], t["forest_flagged"]),
        "forest_only_recall": _ratio(t["forest_found"], t["incidents"]),
        "quality_drops": t["quality_drops"],
        "quality_drops_caught": t["quality_drops_caught"],
    }


def format_report(r: dict) -> str:
    return "\n".join(
        [
            f"Detector benchmark: {r['seeds']} generated months of {r['days']} days, "
            f"{r['service_days']} service-days",
            f"  injected incidents      {r['incidents']}",
            f"  found                   {r['found']}  (recall {r['recall']:.1%})",
            "  missed, by kind         "
            + (", ".join(f"{k} {v}" for k, v in r["missed_by_kind"].items()) or "none"),
            f"  false alarms           {r['false_alarms']}  (precision {r['precision']:.1%})",
            f"  right metric named      {r['metric_named_correctly']:.1%} of the found ones",
            f"  IsolationForest alone   precision {r['forest_only_precision']:.1%}, "
            f"recall {r['forest_only_recall']:.1%}",
            f"  quality drops caught    {r['quality_drops_caught']} of {r['quality_drops']} "
            "(release gate)",
        ]
    )
