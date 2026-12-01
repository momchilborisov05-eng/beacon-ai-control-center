"""Export the warehouse as CSV files Power BI (or Excel, or Tableau) can load.

Five files in a star schema: two fact tables and three dimensions. See
docs/POWER-BI-GUIDE.md for the relationships and the measures.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
from sqlalchemy import Engine, select

from beacon import db, marts
from beacon.config import check_dataset

FILES = ["dim_service.csv", "dim_model.csv", "dim_date.csv", "fact_run.csv", "fact_quality.csv"]
DATE_COLUMNS = ["date", "year", "month", "month_name", "day", "weekday", "week", "is_weekend"]


def _table(engine: Engine, table) -> pd.DataFrame:
    with engine.connect() as conn:
        result = conn.execute(select(table))
        return pd.DataFrame(result.fetchall(), columns=list(result.keys()))


def _with_date(frame: pd.DataFrame, column: str) -> pd.DataFrame:
    """Add a `date` key column and write the timestamp as ISO text."""
    stamps = pd.to_datetime(frame[column], utc=True)  # an empty frame has no dtype yet
    frame = frame.copy()
    frame.insert(0, "date", stamps.dt.strftime("%Y-%m-%d"))
    frame[column] = stamps.dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    return frame


def _dim_date(days: pd.Series) -> pd.DataFrame:
    if days.empty:
        return pd.DataFrame(columns=DATE_COLUMNS)
    span = pd.date_range(days.min(), days.max(), freq="D")
    return pd.DataFrame(
        {
            "date": span.strftime("%Y-%m-%d"),
            "year": span.year,
            "month": span.month,
            "month_name": span.strftime("%B"),
            "day": span.day,
            "weekday": span.strftime("%A"),
            "week": span.isocalendar().week.to_numpy(),
            "is_weekend": (span.dayofweek >= 5).astype(int),
        }
    )


def export_powerbi(engine: Engine, out_dir: str | Path, dataset: str) -> dict[str, int]:
    """Write the five CSV files. Returns the row count of each."""
    check_dataset(dataset)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    runs = _with_date(marts.load_runs(engine, dataset), "started_at")
    runs["is_error"] = (runs["status"] != "ok").astype(int)
    quality = _with_date(marts.quality_history(engine, dataset), "run_at")

    days = pd.to_datetime(pd.concat([runs["date"], quality["date"]], ignore_index=True))
    tables = {
        "dim_service.csv": _table(engine, db.dim_service),
        "dim_model.csv": _table(engine, db.dim_model),
        "dim_date.csv": _dim_date(days),
        "fact_run.csv": runs,
        "fact_quality.csv": quality,
    }
    for name, frame in tables.items():
        frame.to_csv(out / name, index=False, encoding="utf-8", lineterminator="\n")
    return {name: len(frame) for name, frame in tables.items()}
