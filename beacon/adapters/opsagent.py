"""E-commerce Ops Agent: one row per agent run in ``runs``."""

from __future__ import annotations

import pandas as pd

from beacon.adapters.base import Adapter, finish_runs


class OpsAgentAdapter(Adapter):
    service = "ecommerce-ops-agent"
    kind = "agent"
    title = "E-commerce Ops Agent"

    def fetch_runs(self) -> pd.DataFrame:
        src = self.read(
            "runs",
            [
                "id",
                "model",
                "status",
                "started_at",
                "duration_ms",
                "llm_calls",
                "tool_calls",
                "input_tokens",
                "output_tokens",
                "cache_read_tokens",
                "cost_usd",
            ],
        )
        return finish_runs(
            src.rename(columns={"id": "source_id", "cache_read_tokens": "cached_tokens"})
        )
