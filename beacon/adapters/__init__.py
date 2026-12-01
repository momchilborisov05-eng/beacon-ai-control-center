"""Adapter registry: which class reads which project."""

from __future__ import annotations

from pathlib import Path

from beacon.adapters.askdb import AskDbAdapter
from beacon.adapters.base import (
    APPROVAL_COLUMNS,
    QUALITY_COLUMNS,
    RUN_COLUMNS,
    Adapter,
    SchemaMismatch,
    SourceUnavailable,
)
from beacon.adapters.evallab import EvalLabAdapter
from beacon.adapters.hub import HubAdapter
from beacon.adapters.opsagent import OpsAgentAdapter
from beacon.adapters.prcopilot import PrCopilotAdapter

REGISTRY: dict[str, type[Adapter]] = {
    cls.service: cls
    for cls in (AskDbAdapter, OpsAgentAdapter, PrCopilotAdapter, HubAdapter, EvalLabAdapter)
}

__all__ = [
    "APPROVAL_COLUMNS",
    "QUALITY_COLUMNS",
    "REGISTRY",
    "RUN_COLUMNS",
    "Adapter",
    "SchemaMismatch",
    "SourceUnavailable",
    "adapters_from_paths",
    "build_adapters",
]


def adapters_from_paths(paths: dict[str, Path | str]) -> list[Adapter]:
    unknown = [s for s in paths if s not in REGISTRY]
    if unknown:
        raise ValueError(f"no adapter for: {', '.join(unknown)} (known: {', '.join(REGISTRY)})")
    return [REGISTRY[service](Path(path)) for service, path in paths.items()]


def build_adapters(cfg: dict, base_dir: Path) -> list[Adapter]:
    """Build adapters from the parsed ``sources.yaml``.

    Relative paths are resolved against ``base_dir`` (the folder of the file).
    """
    paths: dict[str, Path] = {}
    for service, entry in (cfg.get("sources") or {}).items():
        path = Path(str((entry or {}).get("path", "")))
        paths[service] = path if path.is_absolute() else Path(base_dir) / path
    return adapters_from_paths(paths)
