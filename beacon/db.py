"""The warehouse: one star schema for every AI service.

Written with SQLAlchemy Core so the same code runs on PostgreSQL (Docker, CI)
and on SQLite (tests, offline demo).
"""

from __future__ import annotations

from sqlalchemy import (
    Column,
    DateTime,
    Engine,
    Float,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
)
from sqlalchemy.dialects import postgresql, sqlite

from beacon.config import get_settings

metadata = MetaData()

dim_service = Table(
    "dim_service",
    metadata,
    Column("service", String(64), primary_key=True),
    Column("kind", String(32), nullable=False),
    Column("title", String(128), nullable=False),
)

dim_model = Table("dim_model", metadata, Column("model", String(128), primary_key=True))

fact_run = Table(
    "fact_run",
    metadata,
    Column("dataset", String(8), primary_key=True),
    Column("service", String(64), primary_key=True),
    Column("source_id", String(128), primary_key=True),
    Column("model", String(128), nullable=False),
    Column("started_at", DateTime(timezone=True), nullable=False, index=True),
    Column("status", String(8), nullable=False),
    Column("duration_ms", Float, nullable=False),
    Column("llm_calls", Integer, nullable=False),
    Column("tool_calls", Integer, nullable=False),
    Column("input_tokens", Integer, nullable=False),
    Column("output_tokens", Integer, nullable=False),
    Column("cached_tokens", Integer, nullable=False),
    Column("cost_usd", Float, nullable=False),
)

fact_quality = Table(
    "fact_quality",
    metadata,
    Column("dataset", String(8), primary_key=True),
    Column("service", String(64), primary_key=True),
    Column("source_id", String(128), primary_key=True),
    Column("suite", String(128), nullable=False),
    Column("agent_version", String(64), nullable=False),
    Column("scenarios", Integer, nullable=False),
    Column("passed", Integer, nullable=False),
    Column("run_at", DateTime(timezone=True), nullable=False),
)

fact_approval = Table(
    "fact_approval",
    metadata,
    Column("dataset", String(8), primary_key=True),
    Column("service", String(64), primary_key=True),
    Column("source_id", String(128), primary_key=True),
    Column("status", String(16), nullable=False),
    Column("risk", String(16), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

alert = Table(
    "alert",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("dataset", String(8), nullable=False),
    Column("service", String(64), nullable=False),
    Column("rule", String(64), nullable=False),
    Column("severity", String(16), nullable=False),
    Column("message", Text, nullable=False),
    Column("value", Float),
    Column("threshold", Float),
    Column("opened_at", DateTime(timezone=True), nullable=False),
    Column("closed_at", DateTime(timezone=True)),
)

sync_state = Table(
    "sync_state",
    metadata,
    Column("dataset", String(8), primary_key=True),
    Column("service", String(64), primary_key=True),
    Column("status", String(24), nullable=False),
    Column("detail", Text, nullable=False),
    Column("rows", Integer, nullable=False),
    Column("synced_at", DateTime(timezone=True), nullable=False),
)

FACT_KEYS = ["dataset", "service", "source_id"]
_CHUNK = 500


def get_engine(url: str | None = None) -> Engine:
    url = url or get_settings().database_url
    if url.startswith("postgres://"):
        url = "postgresql+psycopg://" + url[len("postgres://") :]
    elif url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://") :]
    return create_engine(url, future=True)


def init_db(engine: Engine) -> None:
    metadata.create_all(engine)


def upsert(engine: Engine, table: Table, rows: list[dict], keys: list[str]) -> int:
    """Insert rows; when a row with the same key exists, update it instead.

    This is what makes a repeated sync safe: the same source row always lands
    on the same warehouse row. Returns the number of rows written.
    """
    if not rows:
        return 0
    if engine.dialect.name == "postgresql":
        insert = postgresql.insert
    elif engine.dialect.name == "sqlite":
        insert = sqlite.insert
    else:
        raise NotImplementedError(f"upsert is not implemented for {engine.dialect.name}")
    columns = [c.name for c in table.columns if c.name in rows[0]]
    updatable = [c for c in columns if c not in keys]
    written = 0
    with engine.begin() as conn:
        for start in range(0, len(rows), _CHUNK):
            chunk = rows[start : start + _CHUNK]
            stmt = insert(table).values(chunk)
            if updatable:
                stmt = stmt.on_conflict_do_update(
                    index_elements=keys, set_={c: stmt.excluded[c] for c in updatable}
                )
            else:
                stmt = stmt.on_conflict_do_nothing(index_elements=keys)
            conn.execute(stmt)
            written += len(chunk)
    return written
