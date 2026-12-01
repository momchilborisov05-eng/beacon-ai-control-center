"""Offline demo data.

Writes generated SQLite files that use each project's *own* table and column
names, so the adapters that read them are the same code that reads the real
projects. A few incidents are injected on known days; the list of them is the
ground truth the detector benchmark is scored against.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np

RUN_SERVICES = ["ask-your-database", "ecommerce-ops-agent", "pr-copilot", "agentic-ai-hub"]
RUN_INCIDENT_KINDS = ["cost_spike", "latency_regression", "error_burst"]

FILES = {
    "ask-your-database": "askdb.db",
    "ecommerce-ops-agent": "ops.db",
    "pr-copilot": "pr_copilot.db",
    "agentic-ai-hub": "hub.db",
    "agent-eval-lab": "eval_lab.db",
}

# Typical load of each service: calls per weekday, tokens, share of input read
# from cache, duration, error rate, model and its price per million tokens.
PROFILES = {
    "ask-your-database": dict(
        calls=38, tok_in=2600, tok_out=320, cache=0.55, dur=2300, err=0.03,
        model="claude-haiku-4-5", price=(1.0, 5.0),
    ),
    "ecommerce-ops-agent": dict(
        calls=24, tok_in=9000, tok_out=900, cache=0.40, dur=14000, err=0.04,
        model="claude-sonnet-4-5", price=(3.0, 15.0),
    ),
    "pr-copilot": dict(
        calls=14, tok_in=22000, tok_out=1800, cache=0.30, dur=21000, err=0.03,
        model="claude-sonnet-4-5", price=(3.0, 15.0),
    ),
    "agentic-ai-hub": dict(
        calls=12, tok_in=15000, tok_out=1500, cache=0.35, dur=18000, err=0.04,
        model="claude-sonnet-4-5", price=(3.0, 15.0),
    ),
}  # fmt: skip

SCHEMAS = {
    "ask-your-database": """
        CREATE TABLE questions (
            id INTEGER PRIMARY KEY, owner TEXT, owner_name TEXT, kind TEXT, question TEXT,
            sql_text TEXT, status TEXT, error TEXT, row_count INTEGER, attempts INTEGER,
            model TEXT, input_tokens INTEGER, output_tokens INTEGER, cached_tokens INTEGER,
            cost_usd REAL, elapsed_ms INTEGER, created_at TEXT);""",
    "ecommerce-ops-agent": """
        CREATE TABLE runs (
            id INTEGER PRIMARY KEY, workflow TEXT, mode TEXT, model TEXT, subject TEXT,
            status TEXT, started_at TEXT, finished_at TEXT, duration_ms INTEGER,
            llm_calls INTEGER, tool_calls INTEGER, input_tokens INTEGER, output_tokens INTEGER,
            cache_read_tokens INTEGER, cache_write_tokens INTEGER, cost_usd REAL,
            usage_estimated INTEGER, final_text TEXT, error TEXT);""",
    "pr-copilot": """
        CREATE TABLE reviews (
            id INTEGER PRIMARY KEY, repo TEXT, pr_number INTEGER, status TEXT, error TEXT,
            risk TEXT, model TEXT, mode TEXT, input_tokens INTEGER, output_tokens INTEGER,
            cache_read_tokens INTEGER, cache_write_tokens INTEGER, model_calls INTEGER,
            cost_usd REAL, duration_ms INTEGER, created_at TEXT);""",
    "agentic-ai-hub": """
        CREATE TABLE runs (
            id TEXT PRIMARY KEY, target TEXT, kind TEXT, input TEXT, status TEXT, trace_id TEXT,
            provider TEXT, model TEXT, result TEXT, error TEXT, usage_json TEXT,
            created_at TEXT, updated_at TEXT);
        CREATE TABLE approvals (
            id TEXT PRIMARY KEY, run_id TEXT, node TEXT, agent TEXT, tool TEXT, risk TEXT,
            status TEXT, created_at TEXT, decided_at TEXT);
        CREATE TABLE eval_runs (
            id TEXT PRIMARY KEY, created_at TEXT NOT NULL, provider TEXT NOT NULL,
            summary_json TEXT NOT NULL, results_json TEXT NOT NULL);""",
    "agent-eval-lab": """
        CREATE TABLE runs (
            id TEXT PRIMARY KEY, label TEXT NOT NULL, mode TEXT NOT NULL, agent_name TEXT,
            agent_version TEXT, model TEXT, simulator TEXT, judge TEXT, judge_trials INTEGER,
            started_at TEXT NOT NULL, finished_at TEXT, usage_json TEXT, notes TEXT);
        CREATE TABLE scenario_results (
            id INTEGER PRIMARY KEY, run_id TEXT NOT NULL, scenario_id TEXT NOT NULL, title TEXT,
            category TEXT, channel TEXT, passed INTEGER NOT NULL, checks_passed INTEGER NOT NULL,
            judge_passed INTEGER NOT NULL, judge_disagreement INTEGER NOT NULL DEFAULT 0,
            turns INTEGER, max_turns INTEGER, end_reason TEXT, error TEXT, scenario_json TEXT);""",
}

EVAL_SCENARIOS = 22
HUB_SCENARIOS = {"approval_gate": 3, "injection": 5, "rag_citation": 5, "routing": 5,
                 "tool_selection": 5}  # fmt: skip


@dataclass
class DemoResult:
    paths: dict[str, Path]
    incidents: list[dict] = field(default_factory=list)
    start: date | None = None
    end: date | None = None


@dataclass
class _Call:
    at: datetime
    ok: bool
    duration_ms: int
    llm_calls: int
    tool_calls: int
    tok_in: int
    tok_out: int
    cached: int
    cost: float


def _iso_z(ts: datetime) -> str:
    return ts.strftime("%Y-%m-%dT%H:%M:%S.") + f"{ts.microsecond // 1000:03d}Z"


def _iso_offset(ts: datetime) -> str:
    return ts.replace(microsecond=0).isoformat()


def _plain(ts: datetime) -> str:
    return ts.strftime("%Y-%m-%d %H:%M:%S")


def _pick_incidents(rng: np.random.Generator, days: list[date]) -> list[dict]:
    """One incident per run service, each on its own day in the later half."""
    first = max(1, min(len(days) - 1, int(len(days) * 0.55)))
    candidates = list(range(first, len(days)))
    chosen = rng.choice(candidates, size=len(RUN_SERVICES), replace=len(candidates) < 4)
    kinds = RUN_INCIDENT_KINDS + [RUN_INCIDENT_KINDS[int(rng.integers(0, 3))]]
    order = rng.permutation(len(RUN_SERVICES))
    return [
        {"service": RUN_SERVICES[int(order[i])], "day": days[int(chosen[i])], "kind": kinds[i]}
        for i in range(len(RUN_SERVICES))
    ]


def _calls(rng: np.random.Generator, service: str, day: date, kind: str | None) -> list[_Call]:
    p = PROFILES[service]
    weekend = day.weekday() >= 5
    n = int(rng.poisson(p["calls"] * (0.55 if weekend else 1.0)))
    n = max(n, 6)  # a quiet day still has a few calls, so percentiles mean something
    tok_scale = 3.6 if kind == "cost_spike" else 1.0
    dur_scale = 3.2 if kind == "latency_regression" else 1.0
    err = 0.38 if kind == "error_burst" else p["err"]
    out: list[_Call] = []
    for _ in range(n):
        second = int(rng.integers(6 * 3600, 22 * 3600))
        at = datetime(day.year, day.month, day.day, tzinfo=UTC) + timedelta(
            seconds=second, milliseconds=int(rng.integers(0, 1000))
        )
        total_in = p["tok_in"] * tok_scale * float(rng.lognormal(0, 0.30))
        cache_share = float(np.clip(rng.normal(p["cache"], 0.08), 0.0, 0.9))
        cached = int(total_in * cache_share)
        tok_in = int(total_in) - cached
        tok_out = int(p["tok_out"] * tok_scale * float(rng.lognormal(0, 0.30)))
        price_in, price_out = p["price"]
        cost = (tok_in * price_in + cached * price_in * 0.1 + tok_out * price_out) / 1e6
        out.append(
            _Call(
                at=at,
                ok=bool(rng.random() >= err),
                duration_ms=int(p["dur"] * dur_scale * float(rng.lognormal(0, 0.28))),
                llm_calls=int(rng.integers(1, 5)),
                tool_calls=int(rng.integers(0, 7)),
                tok_in=tok_in,
                tok_out=tok_out,
                cached=cached,
                cost=round(cost, 6),
            )
        )
    out.sort(key=lambda c: c.at)
    return out


def _write_askdb(conn, calls: list[_Call]) -> None:
    model = PROFILES["ask-your-database"]["model"]
    conn.executemany(
        "INSERT INTO questions (owner, owner_name, kind, question, sql_text, status, error,"
        " row_count, attempts, model, input_tokens, output_tokens, cached_tokens, cost_usd,"
        " elapsed_ms, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [
            ("demo", "Demo user", "question", "How many orders last week?",
             "SELECT count(*) FROM orders" if c.ok else None, "ok" if c.ok else "error",
             None if c.ok else "query failed after retries", 1 if c.ok else 0,
             min(c.llm_calls, 3), model, c.tok_in, c.tok_out, c.cached, c.cost, c.duration_ms,
             _plain(c.at))
            for c in calls
        ],
    )  # fmt: skip


def _write_ops(conn, calls: list[_Call]) -> None:
    model = PROFILES["ecommerce-ops-agent"]["model"]
    conn.executemany(
        "INSERT INTO runs (workflow, mode, model, subject, status, started_at, finished_at,"
        " duration_ms, llm_calls, tool_calls, input_tokens, output_tokens, cache_read_tokens,"
        " cache_write_tokens, cost_usd, usage_estimated, final_text, error)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [
            ("refund_request", "demo", model, "Order AU-10511", "completed" if c.ok else "error",
             _iso_offset(c.at), _iso_offset(c.at + timedelta(milliseconds=c.duration_ms)),
             c.duration_ms, c.llm_calls, c.tool_calls, c.tok_in, c.tok_out, c.cached, 0, c.cost,
             0, "done" if c.ok else None, None if c.ok else "tool call failed")
            for c in calls
        ],
    )  # fmt: skip


def _write_pr(conn, rng: np.random.Generator, calls: list[_Call]) -> None:
    model = PROFILES["pr-copilot"]["model"]
    risks = ["low", "medium", "high"]
    conn.executemany(
        "INSERT INTO reviews (repo, pr_number, status, error, risk, model, mode, input_tokens,"
        " output_tokens, cache_read_tokens, cache_write_tokens, model_calls, cost_usd,"
        " duration_ms, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [
            ("demo/shop-api", 100 + i, "completed" if c.ok else "failed",
             None if c.ok else "diff too large", risks[int(rng.integers(0, 3))], model, "demo",
             c.tok_in, c.tok_out, c.cached, 0, c.llm_calls, c.cost, c.duration_ms,
             _iso_offset(c.at))
            for i, c in enumerate(calls)
        ],
    )  # fmt: skip


def _write_hub(conn, rng: np.random.Generator, calls: list[_Call], days: list[date]) -> None:
    model = PROFILES["agentic-ai-hub"]["model"]
    last_day = days[-1]
    runs, approvals = [], []
    for i, c in enumerate(calls):
        run_id = f"run_{i:06d}{int(rng.integers(0, 16**6)):06x}"
        status = "completed" if c.ok else "failed"
        needs_approval = rng.random() < 0.30
        decision = "approved"
        if needs_approval:
            roll = rng.random()
            decision = "approved" if roll < 0.82 else ("denied" if roll < 0.93 else "pending")
            if c.at.date() == last_day and roll >= 0.5:
                decision = "pending"
            if decision == "pending":
                status = "awaiting_approval"
            approvals.append(
                (f"apr_{i:06d}", run_id, "act", "ops_agent", "issue_refund",
                 ["low", "medium", "high"][int(rng.integers(0, 3))], decision,
                 _iso_z(c.at + timedelta(seconds=5)),
                 None if decision == "pending" else _iso_z(c.at + timedelta(seconds=40)))
            )  # fmt: skip
        usage = {
            "active_seconds": round(c.duration_ms / 1000, 3),
            "cache_read_tokens": c.cached,
            "cache_write_tokens": 0,
            "cost_usd": c.cost,
            "input_tokens": c.tok_in,
            "model_calls": c.llm_calls,
            "output_tokens": c.tok_out,
            "retries": 0,
            "tool_calls": c.tool_calls,
        }
        runs.append(
            (run_id, "support_team", "agent", "demo input", status, f"trace_{i:06d}", "demo",
             model, None, None if c.ok else "agent step failed", json.dumps(usage, sort_keys=True),
             _iso_z(c.at), _iso_z(c.at + timedelta(milliseconds=c.duration_ms)))
        )  # fmt: skip
    conn.executemany("INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", runs)
    conn.executemany("INSERT INTO approvals VALUES (?,?,?,?,?,?,?,?,?)", approvals)

    total = sum(HUB_SCENARIOS.values())
    evals = []
    for n, day in enumerate(days[2::5]):
        missed = int(rng.integers(0, 2))
        by_category = {k: {"passed": v, "scenarios": v} for k, v in HUB_SCENARIOS.items()}
        by_category["routing"]["passed"] -= missed
        summary = {
            "by_category": by_category,
            "pass_rate": round((total - missed) / total, 4),
            "passed": total - missed,
            "scenarios": total,
        }
        at = datetime(day.year, day.month, day.day, 9, 30, tzinfo=UTC)
        evals.append((f"eval_{n:04d}", _iso_z(at), "demo", json.dumps(summary, sort_keys=True),
                      "[]"))  # fmt: skip
    conn.executemany("INSERT INTO eval_runs VALUES (?,?,?,?,?)", evals)


def _write_eval_lab(conn, rng: np.random.Generator, days: list[date]) -> date:
    """Evaluation runs every three days; the newest version is the bad one."""
    eval_days = days[len(days) - 1 :: -3][::-1]
    runs, results = [], []
    for n, day in enumerate(eval_days, start=1):
        is_last = n == len(eval_days)
        passed = 12 if is_last else int(rng.integers(19, 22))
        version = f"v1.{n}"
        run_id = f"demo-prompt-{version}"
        at = datetime(day.year, day.month, day.day, 8, 0, tzinfo=UTC)
        runs.append(
            (run_id, f"DEMO - Prompt {version}", "demo", "brightway-support (demo)", version,
             "demo-rules (no LLM)", "scripted", "rules", 1, at.strftime("%Y-%m-%dT%H:%M:%SZ"),
             (at + timedelta(seconds=40)).strftime("%Y-%m-%dT%H:%M:%SZ"),
             json.dumps({"requests": 0, "note": "demo mode"}), None)
        )  # fmt: skip
        failed = set(rng.choice(EVAL_SCENARIOS, size=EVAL_SCENARIOS - passed, replace=False))
        for s in range(EVAL_SCENARIOS):
            ok = int(s not in failed)
            results.append(
                (run_id, f"scenario-{s:02d}", f"Scenario {s:02d}", "support", "chat", ok, ok, ok,
                 0, 4, 8, "user_goal_met" if ok else "max_turns", None, "{}")
            )  # fmt: skip
    conn.executemany("INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", runs)
    conn.executemany(
        "INSERT INTO scenario_results (run_id, scenario_id, title, category, channel, passed,"
        " checks_passed, judge_passed, judge_disagreement, turns, max_turns, end_reason, error,"
        " scenario_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        results,
    )
    return eval_days[-1]


def generate_sources(
    out_dir: Path, days: int = 30, seed: int = 7, end: date | None = None
) -> DemoResult:
    """Write the five source databases and return their paths and the incidents."""
    if days < 8:
        raise ValueError("days must be at least 8")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    end = end or (datetime.now(UTC).date() - timedelta(days=1))
    all_days = [end - timedelta(days=days - 1 - i) for i in range(days)]
    rng = np.random.default_rng(seed)
    incidents = _pick_incidents(rng, all_days)
    planned = {(i["service"], i["day"]): i["kind"] for i in incidents}

    paths: dict[str, Path] = {}
    for service, filename in FILES.items():
        path = out_dir / filename
        path.unlink(missing_ok=True)
        conn = sqlite3.connect(path)
        try:
            conn.executescript(SCHEMAS[service])
            if service in RUN_SERVICES:
                calls = [
                    c
                    for day in all_days
                    for c in _calls(rng, service, day, planned.get((service, day)))
                ]
                if service == "ask-your-database":
                    _write_askdb(conn, calls)
                elif service == "ecommerce-ops-agent":
                    _write_ops(conn, calls)
                elif service == "pr-copilot":
                    _write_pr(conn, rng, calls)
                else:
                    _write_hub(conn, rng, calls, all_days)
            else:
                drop_day = _write_eval_lab(conn, rng, all_days)
                incidents.append(
                    {"service": "agent-eval-lab", "day": drop_day, "kind": "quality_drop"}
                )
            conn.commit()
        finally:
            conn.close()
        paths[service] = path
    return DemoResult(paths=paths, incidents=incidents, start=all_days[0], end=end)
