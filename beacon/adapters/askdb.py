"""Ask Your Database: one row per question in ``questions``."""

from __future__ import annotations

import pandas as pd

from beacon.adapters.base import Adapter, finish_runs


class AskDbAdapter(Adapter):
    service = "ask-your-database"
    kind = "text-to-sql"
    title = "Ask Your Database"

    def fetch_runs(self) -> pd.DataFrame:
        src = self.read(
            "questions",
            [
                "id",
                "status",
                "attempts",
                "model",
                "input_tokens",
                "output_tokens",
                "cached_tokens",
                "cost_usd",
                "elapsed_ms",
                "created_at",
            ],
        )
        return finish_runs(
            pd.DataFrame(
                {
                    "source_id": src["id"],
                    "model": src["model"],
                    "started_at": src["created_at"],
                    "status": src["status"],
                    "duration_ms": src["elapsed_ms"],
                    "llm_calls": src["attempts"],
                    "tool_calls": 0,
                    "input_tokens": src["input_tokens"],
                    "output_tokens": src["output_tokens"],
                    "cached_tokens": src["cached_tokens"],
                    "cost_usd": src["cost_usd"],
                }
            )
        )
