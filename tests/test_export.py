import pandas as pd

from beacon.benchmark import run_benchmark
from beacon.export import FILES, export_powerbi


def test_export_writes_a_star_schema_without_orphans(demo_engine, tmp_path):
    counts = export_powerbi(demo_engine, tmp_path, "demo")
    assert set(counts) == set(FILES) and len(FILES) == 5
    t = {name: pd.read_csv(tmp_path / name) for name in FILES}
    runs, quality = t["fact_run.csv"], t["fact_quality.csv"]
    assert len(runs) > 2000 and counts["fact_run.csv"] == len(runs)
    assert set(runs["service"]) <= set(t["dim_service.csv"]["service"])
    assert set(quality["service"]) <= set(t["dim_service.csv"]["service"])
    assert set(runs["model"]) <= set(t["dim_model.csv"]["model"])
    dates = t["dim_date.csv"]
    assert set(runs["date"]) | set(quality["date"]) <= set(dates["date"])
    assert dates["date"].is_unique
    span = pd.to_datetime(dates["date"])
    assert len(dates) == (span.max() - span.min()).days + 1  # no gaps in the calendar
    assert set(runs["is_error"]) <= {0, 1}
    assert {"year", "month", "month_name", "weekday", "is_weekend"} <= set(dates.columns)


def test_export_of_an_empty_dataset_still_writes_headers(engine, tmp_path):
    counts = export_powerbi(engine, tmp_path, "real")
    assert counts["fact_run.csv"] == 0
    assert "cost_usd" in (tmp_path / "fact_run.csv").read_text(encoding="utf-8")


def test_benchmark_meets_the_published_floor():
    out = run_benchmark(seeds=[1, 2, 3])
    assert out["incidents"] == 12
    # Floors, not the measured values (those are in the README, from the 20-seed run).
    assert out["recall"] >= 0.8
    assert out["precision"] >= 0.9
    assert out["precision"] >= 2 * out["forest_only_precision"]
    assert out["quality_drops_caught"] == out["quality_drops"] == 3
