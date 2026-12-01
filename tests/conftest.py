"""Shared fixtures.

Tests run on SQLite by default. Set BEACON_TEST_DATABASE_URL to a PostgreSQL URL
(CI does this) to run the same tests against PostgreSQL.
"""

import os
from datetime import date

import pytest

from beacon import db

DEMO_END = date(2026, 11, 30)


@pytest.fixture
def engine(tmp_path):
    url = os.environ.get("BEACON_TEST_DATABASE_URL") or f"sqlite:///{tmp_path / 'wh.db'}"
    eng = db.get_engine(url)
    db.metadata.drop_all(eng)
    db.init_db(eng)
    yield eng
    db.metadata.drop_all(eng)
    eng.dispose()


@pytest.fixture(scope="session")
def demo(tmp_path_factory):
    """Thirty days of generated source databases, in each project's own schema."""
    from beacon.demo import generate_sources

    return generate_sources(tmp_path_factory.mktemp("demo_src"), days=30, seed=7, end=DEMO_END)


@pytest.fixture
def demo_engine(engine, demo):
    """A warehouse already filled from the demo sources."""
    from beacon.adapters import adapters_from_paths
    from beacon.sync import run_sync

    run_sync(engine, adapters_from_paths(demo.paths), "demo")
    return engine
