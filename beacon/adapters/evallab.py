"""Agent Eval Lab: one quality row per evaluation run.

In demo mode the lab records no token usage, so it is a source of quality
rows only, not of cost rows.
"""

from __future__ import annotations

import pandas as pd

from beacon.adapters.base import QUALITY_COLUMNS, Adapter, empty_quality
from beacon.timeutil import to_utc


class EvalLabAdapter(Adapter):
    service = "agent-eval-lab"
    kind = "evaluation"
    title = "Agent Eval Lab"

    def fetch_quality(self) -> pd.DataFrame:
        runs = self.read("runs", ["id", "agent_name", "agent_version", "started_at"])
        results = self.read("scenario_results", ["run_id", "passed"])
        if runs.empty or results.empty:
            return empty_quality()
        results["passed"] = pd.to_numeric(results["passed"], errors="coerce").fillna(0)
        totals = results.groupby("run_id")["passed"].agg(scenarios="size", passed="sum")
        merged = runs.merge(totals, left_on="id", right_index=True, how="inner")
        out = pd.DataFrame(
            {
                "source_id": merged["id"].map(str),
                "suite": merged["agent_name"].fillna("default").map(str),
                "agent_version": merged["agent_version"].fillna("unknown").map(str),
                "scenarios": merged["scenarios"].astype("int64"),
                "passed": merged["passed"].astype("int64"),
                "run_at": to_utc(merged["started_at"]),
            }
        )
        out = out[out["run_at"].notna()]
        return out[QUALITY_COLUMNS].reset_index(drop=True)
