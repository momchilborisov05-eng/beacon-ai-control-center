"""Shared adapter code.

An adapter reads one project's own SQLite database (read-only) and returns
pandas DataFrames in one common shape, whatever the project's schema is.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from urllib.parse import quote

import pandas as pd

from beacon.timeutil import to_utc

RUN_COLUMNS = [
    "source_id",
    "model",
    "started_at",
    "status",
    "duration_ms",
    "llm_calls",
    "tool_calls",
    "input_tokens",
    "output_tokens",
    "cached_tokens",
    "cost_usd",
]
QUALITY_COLUMNS = ["source_id", "suite", "agent_version", "scenarios", "passed", "run_at"]
APPROVAL_COLUMNS = ["source_id", "status", "risk", "created_at"]

# How each project spells "finished well" and "not finished yet".
OK_STATUSES = {"ok", "completed", "success", "succeeded", "done"}
UNFINISHED_STATUSES = {"running", "pending", "queued", "paused", "awaiting_approval"}

_INT_COLUMNS = ["llm_calls", "tool_calls", "input_tokens", "output_tokens", "cached_tokens"]


class SourceUnavailable(Exception):
    """The source database is missing, locked or not a database."""


class SchemaMismatch(Exception):
    """The source database lacks a table or column the adapter needs."""


def _empty(columns: list[str], time_column: str) -> pd.DataFrame:
    frame = pd.DataFrame({c: pd.Series(dtype="object") for c in columns})
    frame[time_column] = pd.Series(pd.DatetimeIndex([], tz="UTC"))
    return frame


def empty_runs() -> pd.DataFrame:
    return _empty(RUN_COLUMNS, "started_at")


def empty_quality() -> pd.DataFrame:
    return _empty(QUALITY_COLUMNS, "run_at")


def empty_approvals() -> pd.DataFrame:
    return _empty(APPROVAL_COLUMNS, "created_at")


def parse_json(text: object) -> dict:
    """Read a JSON object column; anything unreadable counts as empty."""
    if not isinstance(text, str):
        return {}
    try:
        value = json.loads(text)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def finish_runs(frame: pd.DataFrame) -> pd.DataFrame:
    """Bring a mapped frame to the common run shape and clean it."""
    out = frame.copy()
    for column in RUN_COLUMNS:
        if column not in out.columns:
            out[column] = 0
    status = out["status"].astype("object").fillna("").astype(str).str.lower()
    out = out[~status.isin(UNFINISHED_STATUSES)].copy()
    status = status[out.index]
    out["status"] = status.map(lambda s: "ok" if s in OK_STATUSES else "error")
    out["started_at"] = to_utc(out["started_at"])
    out = out[out["started_at"].notna()].copy()
    out["source_id"] = out["source_id"].map(str)
    model = out["model"].astype("object")
    out["model"] = model.where(model.notna() & (model != ""), "unknown").map(str)
    for column in ["duration_ms", "cost_usd", *_INT_COLUMNS]:
        out[column] = pd.to_numeric(out[column], errors="coerce").fillna(0).clip(lower=0)
    out[_INT_COLUMNS] = out[_INT_COLUMNS].round().astype("int64")
    out[["duration_ms", "cost_usd"]] = out[["duration_ms", "cost_usd"]].astype("float64")
    return out[RUN_COLUMNS].reset_index(drop=True)


class Adapter:
    service: str = ""
    kind: str = ""
    title: str = ""

    def __init__(self, path: Path | str):
        self.path = Path(path)

    def read(self, table: str, columns: list[str]) -> pd.DataFrame:
        """Read the named columns of one table, read-only."""
        if not self.path.is_file():
            raise SourceUnavailable(f"{self.path} not found")
        uri = "file:" + quote(self.path.resolve().as_posix(), safe="/:") + "?mode=ro"
        try:
            conn = sqlite3.connect(uri, uri=True, timeout=2)
        except sqlite3.Error as exc:
            raise SourceUnavailable(f"cannot open {self.path}: {exc}") from exc
        try:
            try:
                present = [row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')]
            except sqlite3.Error as exc:
                raise SourceUnavailable(f"cannot read {self.path}: {exc}") from exc
            if not present:
                raise SchemaMismatch(f"table {table} is missing in {self.path.name}")
            missing = [c for c in columns if c not in present]
            if missing:
                raise SchemaMismatch(
                    f"table {table} in {self.path.name} lacks column(s): {', '.join(missing)}"
                )
            select = ", ".join(f'"{c}"' for c in columns)
            try:
                rows = conn.execute(f'SELECT {select} FROM "{table}"').fetchall()
            except sqlite3.Error as exc:
                raise SourceUnavailable(f"cannot read {self.path}: {exc}") from exc
        finally:
            conn.close()
        return pd.DataFrame(rows, columns=columns, dtype="object")

    def fetch_runs(self) -> pd.DataFrame:
        return empty_runs()

    def fetch_quality(self) -> pd.DataFrame:
        return empty_quality()

    def fetch_approvals(self) -> pd.DataFrame:
        return empty_approvals()
