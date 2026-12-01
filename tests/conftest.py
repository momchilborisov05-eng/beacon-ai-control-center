"""Shared fixtures.

Tests run on SQLite by default. Set BEACON_TEST_DATABASE_URL to a PostgreSQL URL
(CI does this) to run the same tests against PostgreSQL.
"""

import os

import pytest

from beacon import db


@pytest.fixture
def engine(tmp_path):
    url = os.environ.get("BEACON_TEST_DATABASE_URL") or f"sqlite:///{tmp_path / 'wh.db'}"
    eng = db.get_engine(url)
    db.metadata.drop_all(eng)
    db.init_db(eng)
    yield eng
    db.metadata.drop_all(eng)
    eng.dispose()
