"""Shared pytest fixtures."""

import importlib
import os
import sys

import pytest


sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))


@pytest.fixture
def in_memory_db(monkeypatch, tmp_path):
    """Point DATABASE_PATH at a scratch file so init_db stays out of the real DB.

    Uses a tmp_path file (not :memory:) because init_db() opens multiple
    connections and :memory: is per-connection.
    """
    db_file = tmp_path / "test.db"
    monkeypatch.setenv("DATABASE_PATH", str(db_file))
    import database
    importlib.reload(database)
    database.init_db()
    return database


@pytest.fixture
def app_client(monkeypatch, tmp_path):
    """Flask test client wired to a scratch DB with scheduler disabled.

    Route tests use this to hit real Flask endpoints without starting the
    APScheduler background threads or touching the production DB.
    """
    db_file = tmp_path / "test.db"
    monkeypatch.setenv("DATABASE_PATH", str(db_file))
    monkeypatch.setenv("SECRET_KEY", "test-secret")

    # Drop any cached module state so reloads pick up the new DATABASE_PATH.
    # queued_moves and waivers also bind `database` at import time, so they
    # must reload too — otherwise their writes go to a prior test's DB.
    for mod_name in ("database", "scheduler", "queued_moves", "waivers", "app"):
        sys.modules.pop(mod_name, None)

    # Prevent the BackgroundScheduler from starting in-test.
    import scheduler
    monkeypatch.setattr(scheduler, "start_scheduler", lambda app: None)

    import app as app_module
    app_module.app.config["TESTING"] = True
    client = app_module.app.test_client()
    return client, app_module
