"""Settings, read from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DATASETS = ("demo", "real")


@dataclass(frozen=True)
class Settings:
    database_url: str
    sources_file: Path
    rules_file: Path
    demo_dir: Path
    sentinel_url: str | None
    sync_interval_s: int
    ingest_token: str | None = None


def get_settings() -> Settings:
    env = os.environ
    return Settings(
        database_url=env.get("DATABASE_URL") or f"sqlite:///{ROOT / 'beacon.db'}",
        sources_file=Path(env.get("BEACON_SOURCES") or ROOT / "config" / "sources.yaml"),
        rules_file=Path(env.get("BEACON_RULES") or ROOT / "config" / "rules.yaml"),
        demo_dir=Path(env.get("BEACON_DEMO_DIR") or ROOT / "demo_data"),
        sentinel_url=env.get("SENTINEL_URL") or None,
        sync_interval_s=int(env.get("BEACON_SYNC_INTERVAL") or 300),
        ingest_token=env.get("BEACON_INGEST_TOKEN") or None,
    )


def check_dataset(dataset: str) -> str:
    if dataset not in DATASETS:
        raise ValueError(f"dataset must be one of {DATASETS}, got {dataset!r}")
    return dataset
