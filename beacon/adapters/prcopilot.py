"""PR Copilot: one row per pull-request review in ``reviews``."""

from __future__ import annotations

import pandas as pd

from beacon.adapters.base import Adapter, finish_runs


class PrCopilotAdapter(Adapter):
    service = "pr-copilot"
    kind = "code-review"
    title = "PR Copilot"

    def fetch_runs(self) -> pd.DataFrame:
        src = self.read(
            "reviews",
            [
                "id",
                "status",
                "model",
                "input_tokens",
                "output_tokens",
                "cache_read_tokens",
                "model_calls",
                "cost_usd",
                "duration_ms",
                "created_at",
            ],
        )
        return finish_runs(
            src.rename(
                columns={
                    "id": "source_id",
                    "cache_read_tokens": "cached_tokens",
                    "model_calls": "llm_calls",
                    "created_at": "started_at",
                }
            )
        )
