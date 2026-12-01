"""Time handling. Every timestamp inside Beacon is timezone-aware UTC."""

from __future__ import annotations

import pandas as pd


def to_utc(series: pd.Series) -> pd.Series:
    """Parse a column of timestamps into timezone-aware UTC.

    The source projects write three formats: ``2026-10-29T17:23:32Z``,
    ``2026-11-25 08:03:48`` (no zone, which the projects mean as UTC) and
    ``2026-10-29T17:29:37+00:00``. Values that cannot be parsed become ``NaT``.
    """
    if len(series) == 0:
        return pd.Series(pd.DatetimeIndex([], tz="UTC"), index=series.index, name=series.name)
    cleaned = series.astype("object").where(series.notna(), None)
    cleaned = cleaned.map(lambda v: None if isinstance(v, str) and not v.strip() else v)
    return pd.to_datetime(cleaned, utc=True, format="ISO8601", errors="coerce")
