import sqlite3
from datetime import date, timedelta

from beacon.adapters import adapters_from_paths
from beacon.demo import RUN_SERVICES, generate_sources

END = date(2026, 11, 30)


def _dump(path):
    conn = sqlite3.connect(path)
    try:
        tables = [r[0] for r in conn.execute("select name from sqlite_master where type='table'")]
        return {t: conn.execute(f"select * from {t} order by 1").fetchall() for t in sorted(tables)}
    finally:
        conn.close()


def test_same_seed_gives_identical_data(tmp_path):
    a = generate_sources(tmp_path / "a", days=20, seed=3, end=END)
    b = generate_sources(tmp_path / "b", days=20, seed=3, end=END)
    assert a.incidents == b.incidents
    for service in a.paths:
        assert _dump(a.paths[service]) == _dump(b.paths[service])


def test_other_seed_gives_other_data(tmp_path):
    a = generate_sources(tmp_path / "a", days=20, seed=3, end=END)
    c = generate_sources(tmp_path / "c", days=20, seed=4, end=END)
    assert _dump(a.paths["pr-copilot"]) != _dump(c.paths["pr-copilot"])


def test_incidents_are_inside_the_range_and_cover_every_kind(demo):
    start = END - timedelta(days=29)
    assert (demo.start, demo.end) == (start, END)
    kinds = {i["kind"] for i in demo.incidents}
    assert kinds == {"cost_spike", "latency_regression", "error_burst", "quality_drop"}
    for incident in demo.incidents:
        assert start <= incident["day"] <= END
    run_incidents = [i for i in demo.incidents if i["kind"] != "quality_drop"]
    assert {i["service"] for i in run_incidents} == set(RUN_SERVICES)
    assert len({(i["service"], i["day"]) for i in run_incidents}) == len(run_incidents)


def test_adapters_read_the_generated_files(demo):
    by_service = {a.service: a for a in adapters_from_paths(demo.paths)}
    assert set(by_service) == set(RUN_SERVICES) | {"agent-eval-lab"}
    for service in RUN_SERVICES:
        runs = by_service[service].fetch_runs()
        assert len(runs) > 100
        days = runs["started_at"].dt.date
        assert days.min() == demo.start and days.max() == demo.end
        assert days.nunique() == 30
    assert len(by_service["agent-eval-lab"].fetch_quality()) >= 5
    assert len(by_service["agentic-ai-hub"].fetch_quality()) >= 3
    assert len(by_service["agentic-ai-hub"].fetch_approvals()) > 10


def test_quality_drop_is_the_latest_eval_lab_run(demo):
    lab = next(a for a in adapters_from_paths(demo.paths) if a.service == "agent-eval-lab")
    quality = lab.fetch_quality().sort_values("run_at")
    last, prev = quality.iloc[-1], quality.iloc[-2]
    assert last["passed"] / last["scenarios"] < 0.7
    assert prev["passed"] / prev["scenarios"] > 0.8
    drop = next(i for i in demo.incidents if i["kind"] == "quality_drop")
    assert drop["day"] == last["run_at"].date()
