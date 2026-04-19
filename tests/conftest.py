"""Shared pytest fixtures. Kept minimal — this PR's tests target pure logic and need very little."""

import os
import sys

import pytest


sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))


@pytest.fixture
def in_memory_db(monkeypatch, tmp_path):
    """Point DATABASE_PATH at a scratch file so init_db stays out of the real DB.

    Not needed by the current pure-logic tests but included for future
    DB-coupled integration tests. Uses a tmp_path file (not :memory:) because
    init_db() opens multiple connections and :memory: is per-connection.
    """
    db_file = tmp_path / "test.db"
    monkeypatch.setenv("DATABASE_PATH", str(db_file))
    import importlib
    import database
    importlib.reload(database)
    database.init_db()
    return database
