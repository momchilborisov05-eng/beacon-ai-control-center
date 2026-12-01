import pytest

from beacon.__main__ import main


@pytest.fixture
def cli_env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'cli.db'}")
    monkeypatch.setenv("BEACON_DEMO_DIR", str(tmp_path / "demo_data"))
    monkeypatch.setenv("BEACON_SOURCES", str(tmp_path / "sources.yaml"))
    (tmp_path / "sources.yaml").write_text(
        "sources:\n  ask-your-database:\n    path: missing/askdb.db\n", encoding="utf-8"
    )
    return tmp_path


@pytest.fixture
def demo_cli(cli_env, capsys):
    assert main(["demo", "--days", "30", "--seed", "7", "--end", "2026-11-30"]) == 0
    out = capsys.readouterr().out
    assert "agent-eval-lab" in out and "incident" in out
    return cli_env


def test_gate_exit_codes(demo_cli, capsys):
    assert main(["gate", "--service", "agent-eval-lab", "--dataset", "demo"]) == 1
    assert "FAIL" in capsys.readouterr().out
    assert main(["gate", "--service", "ask-your-database", "--dataset", "demo"]) == 0
    assert "PASS" in capsys.readouterr().out
    assert main(["gate", "--service", "typo", "--dataset", "demo"]) == 2


def test_analyze_prints_anomalies_and_alerts(demo_cli, capsys):
    assert main(["analyze", "--dataset", "demo"]) == 0
    out = capsys.readouterr().out
    assert "quality-drop" in out and "cost per call" in out


def test_sync_reports_a_missing_source_without_failing(cli_env, capsys):
    assert main(["sync"]) == 0
    out = capsys.readouterr().out
    assert "ask-your-database" in out and "unavailable" in out


def test_export_powerbi(demo_cli, capsys):
    out_dir = demo_cli / "export"
    assert main(["export", "powerbi", "--out", str(out_dir), "--dataset", "demo"]) == 0
    assert len(list(out_dir.glob("*.csv"))) == 5


def test_demo_twice_does_not_duplicate(demo_cli, capsys):
    from beacon import db
    from beacon.marts import load_runs

    before = len(load_runs(db.get_engine(), "demo"))
    assert main(["demo", "--days", "30", "--seed", "7", "--end", "2026-11-30"]) == 0
    assert len(load_runs(db.get_engine(), "demo")) == before
