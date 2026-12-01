from datetime import UTC, datetime

from sqlalchemy import func, select

from beacon import db


def _run(source_id="r1", cost=0.5, status="ok"):
    return {
        "dataset": "demo",
        "service": "pr-copilot",
        "source_id": source_id,
        "model": "claude-sonnet-4-5",
        "started_at": datetime(2026, 11, 1, 12, 0, tzinfo=UTC),
        "status": status,
        "duration_ms": 1200,
        "llm_calls": 2,
        "tool_calls": 1,
        "input_tokens": 1000,
        "output_tokens": 200,
        "cached_tokens": 300,
        "cost_usd": cost,
    }


def _count(engine, table):
    with engine.connect() as conn:
        return conn.execute(select(func.count()).select_from(table)).scalar_one()


def test_init_db_creates_all_tables(engine):
    names = set(db.metadata.tables)
    assert {
        "dim_service",
        "dim_model",
        "fact_run",
        "fact_quality",
        "fact_approval",
        "alert",
        "sync_state",
    } <= names
    db.init_db(engine)  # second call must not fail


def test_upsert_twice_leaves_one_row_and_updates_values(engine):
    keys = ["dataset", "service", "source_id"]
    assert db.upsert(engine, db.fact_run, [_run()], keys) == 1
    assert db.upsert(engine, db.fact_run, [_run(cost=0.9, status="error")], keys) == 1
    assert _count(engine, db.fact_run) == 1
    with engine.connect() as conn:
        row = conn.execute(select(db.fact_run)).mappings().one()
    assert row["cost_usd"] == 0.9
    assert row["status"] == "error"


def test_same_source_id_in_other_dataset_is_a_separate_row(engine):
    keys = ["dataset", "service", "source_id"]
    real = _run() | {"dataset": "real"}
    db.upsert(engine, db.fact_run, [_run(), real], keys)
    assert _count(engine, db.fact_run) == 2


def test_upsert_empty_list_is_a_no_op(engine):
    assert db.upsert(engine, db.fact_run, [], ["dataset", "service", "source_id"]) == 0


def test_upsert_many_rows_in_chunks(engine):
    rows = [_run(source_id=f"r{i}") for i in range(1200)]
    assert db.upsert(engine, db.fact_run, rows, ["dataset", "service", "source_id"]) == 1200
    assert _count(engine, db.fact_run) == 1200
