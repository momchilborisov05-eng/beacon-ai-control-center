"""Agentic AI Hub: runs (usage kept as JSON), human approvals and eval runs."""

from __future__ import annotations

import pandas as pd

from beacon.adapters.base import (
    APPROVAL_COLUMNS,
    QUALITY_COLUMNS,
    Adapter,
    finish_runs,
    parse_json,
)
from beacon.timeutil import to_utc


class HubAdapter(Adapter):
    service = "agentic-ai-hub"
    kind = "multi-agent"
    title = "Agentic AI Hub"

    def fetch_runs(self) -> pd.DataFrame:
        src = self.read(
            "runs", ["id", "status", "model", "usage_json", "created_at", "updated_at"]
        )
        usage = pd.DataFrame([parse_json(v) for v in src["usage_json"]], index=src.index)

        def field(name: str) -> pd.Series:
            if name in usage.columns:
                return pd.to_numeric(usage[name], errors="coerce")
            return pd.Series(float("nan"), index=src.index)

        wall_ms = (
            to_utc(src["updated_at"]) - to_utc(src["created_at"])
        ).dt.total_seconds() * 1000
        active_ms = field("active_seconds") * 1000
        return finish_runs(
            pd.DataFrame(
                {
                    "source_id": src["id"],
                    "model": src["model"],
                    "started_at": src["created_at"],
                    "status": src["status"],
                    "duration_ms": active_ms.where(active_ms.notna(), wall_ms),
                    "llm_calls": field("model_calls"),
                    "tool_calls": field("tool_calls"),
                    "input_tokens": field("input_tokens"),
                    "output_tokens": field("output_tokens"),
                    "cached_tokens": field("cache_read_tokens"),
                    "cost_usd": field("cost_usd"),
                }
            )
        )

    def fetch_quality(self) -> pd.DataFrame:
        src = self.read("eval_runs", ["id", "created_at", "provider", "summary_json"])
        summary = [parse_json(v) for v in src["summary_json"]]
        out = pd.DataFrame(
            {
                "source_id": src["id"].map(str),
                "suite": "hub-scenarios",
                "agent_version": src["provider"].fillna("unknown").map(str),
                "scenarios": [int(s.get("scenarios") or 0) for s in summary],
                "passed": [int(s.get("passed") or 0) for s in summary],
                "run_at": to_utc(src["created_at"]),
            }
        )
        out = out[(out["scenarios"] > 0) & out["run_at"].notna()]
        return out[QUALITY_COLUMNS].reset_index(drop=True)

    def fetch_approvals(self) -> pd.DataFrame:
        src = self.read("approvals", ["id", "status", "risk", "created_at"])
        out = pd.DataFrame(
            {
                "source_id": src["id"].map(str),
                "status": src["status"].fillna("unknown").map(str),
                "risk": src["risk"].fillna("unknown").map(str),
                "created_at": to_utc(src["created_at"]),
            }
        )
        out = out[out["created_at"].notna()]
        return out[APPROVAL_COLUMNS].reset_index(drop=True)
