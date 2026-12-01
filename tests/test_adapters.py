import hashlib
import shutil
import sqlite3
from pathlib import Path

import pytest

from beacon.adapters import (
    APPROVAL_COLUMNS,
    QUALITY_COLUMNS,
    RUN_COLUMNS,
    SchemaMismatch,
    SourceUnavailable,
    adapters_from_paths,
    build_adapters,
)
from beacon.adapters.hub import HubAdapter
from beacon.adapters.prcopilot import PrCopilotAdapter
from beacon.demo import RUN_SERVICES

PORTFOLIO = Path(__file__).resolve().parents[2]
REAL = {
    "ask-your-database": PORTFOLIO / "6-ask-your-database" / "askdb.db",
    "ecommerce-ops-agent": PORTFOLIO / "8-ecommerce-ops-agent" / "ops.db",
    "pr-copilot": PORTFOLIO / "10-pr-copilot" / "pr_copilot.db",
    "agentic-ai-hub": PORTFOLIO / "13-agentic-ai-hub" / "hub.db",
    "agent-eval-lab": PORTFOLIO / "9-agent-eval-lab" / "eval_lab.db",
}


def _check_runs(runs):
    assert list(runs.columns) == RUN_COLUMNS
    if len(runs):
        assert str(runs["started_at"].dt.tz) == "UTC"
        assert runs["started_at"].notna().all()
        assert (runs["cost_usd"] >= 0).all()
        assert (runs["duration_ms"] >= 0).all()
        assert set(runs["status"]) <= {"ok", "error"}
        assert runs["source_id"].map(type).eq(str).all()
        assert runs["source_id"].is_unique


@pytest.mark.parametrize("service", RUN_SERVICES)
def test_run_adapters_return_the_common_shape(demo, service):
    adapter = next(a for a in adapters_from_paths(demo.paths) if a.service == service)
    runs = adapter.fetch_runs()
    _check_runs(runs)
    assert len(runs) > 0
    assert {"ok", "error"} == set(runs["status"])
    assert list(adapter.fetch_quality().columns) == QUALITY_COLUMNS
    assert list(adapter.fetch_approvals().columns) == APPROVAL_COLUMNS


def test_eval_lab_gives_quality_rows_only(demo):
    lab = next(a for a in adapters_from_paths(demo.paths) if a.service == "agent-eval-lab")
    assert lab.fetch_runs().empty
    quality = lab.fetch_quality()
    assert list(quality.columns) == QUALITY_COLUMNS
    assert (quality["scenarios"] == 22).all()
    assert (quality["passed"] <= quality["scenarios"]).all()
    assert str(quality["run_at"].dt.tz) == "UTC"


def test_hub_skips_unfinished_runs_and_survives_bad_usage_json(demo, tmp_path):
    path = tmp_path / "hub.db"
    shutil.copy(demo.paths["agentic-ai-hub"], path)
    conn = sqlite3.connect(path)
    total = conn.execute("select count(*) from runs").fetchone()[0]
    waiting = conn.execute(
        "select count(*) from runs where status in ('awaiting_approval','running','pending')"
    ).fetchone()[0]
    conn.execute(
        "insert into runs (id, target, kind, status, model, usage_json, created_at, updated_at)"
        " values ('run_bad', 't', 'agent', 'completed', NULL, '{not json',"
        " '2026-11-20T10:00:00.000Z', '2026-11-20T10:00:04.000Z')"
    )
    conn.commit()
    conn.close()
    runs = HubAdapter(path).fetch_runs()
    _check_runs(runs)
    assert waiting > 0
    assert len(runs) == total - waiting + 1
    bad = runs[runs["source_id"] == "run_bad"].iloc[0]
    assert bad["cost_usd"] == 0 and bad["model"] == "unknown"
    assert bad["duration_ms"] == 4000  # falls back to updated_at - created_at


def test_missing_file_is_source_unavailable(tmp_path):
    with pytest.raises(SourceUnavailable):
        PrCopilotAdapter(tmp_path / "nope.db").fetch_runs()


def test_file_that_is_not_a_database_is_source_unavailable(tmp_path):
    path = tmp_path / "junk.db"
    path.write_bytes(b"this is not sqlite" * 50)
    with pytest.raises(SourceUnavailable):
        PrCopilotAdapter(path).fetch_runs()


def test_missing_column_is_schema_mismatch_naming_it(demo, tmp_path):
    path = tmp_path / "pr.db"
    shutil.copy(demo.paths["pr-copilot"], path)
    conn = sqlite3.connect(path)
    conn.execute("alter table reviews drop column cost_usd")
    conn.commit()
    conn.close()
    with pytest.raises(SchemaMismatch, match="cost_usd"):
        PrCopilotAdapter(path).fetch_runs()


def test_missing_table_is_schema_mismatch_naming_it(tmp_path):
    path = tmp_path / "empty.db"
    sqlite3.connect(path).close()
    with pytest.raises(SchemaMismatch, match="reviews"):
        PrCopilotAdapter(path).fetch_runs()


def test_adapters_never_change_the_source_file(demo):
    before = {s: hashlib.sha256(p.read_bytes()).hexdigest() for s, p in demo.paths.items()}
    for adapter in adapters_from_paths(demo.paths):
        adapter.fetch_runs()
        adapter.fetch_quality()
        adapter.fetch_approvals()
    after = {s: hashlib.sha256(p.read_bytes()).hexdigest() for s, p in demo.paths.items()}
    assert before == after


def test_build_adapters_resolves_relative_paths_and_rejects_unknown(tmp_path):
    cfg = {"sources": {"pr-copilot": {"path": "x/pr.db"}}}
    (adapter,) = build_adapters(cfg, tmp_path)
    assert adapter.path == tmp_path / "x" / "pr.db"
    with pytest.raises(ValueError, match="no-such-service"):
        build_adapters({"sources": {"no-such-service": {"path": "a.db"}}}, tmp_path)


@pytest.mark.parametrize("service", sorted(REAL))
def test_real_project_database(service):
    """Runs against the real sibling project when it is on this machine."""
    if not REAL[service].exists():
        pytest.skip(f"{REAL[service]} is not on this machine")
    (adapter,) = adapters_from_paths({service: REAL[service]})
    runs, quality = adapter.fetch_runs(), adapter.fetch_quality()
    _check_runs(runs)
    assert list(quality.columns) == QUALITY_COLUMNS
    assert list(adapter.fetch_approvals().columns) == APPROVAL_COLUMNS
    assert len(runs) + len(quality) > 0
