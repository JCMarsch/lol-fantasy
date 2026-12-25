"""The test suite must never touch real data or the network, and
DISABLE_SCHEDULER must really keep the background jobs off."""

import os

import pytest
import requests

import database
import scheduler
from services import jobs


def test_default_paths_are_scratch_paths():
    real_db = os.path.join(database._PROJECT_ROOT, "lol_fantasy.db")
    assert os.path.abspath(database.get_db_path()) != real_db
    assert not os.environ["DATA_DIR"].startswith(database._PROJECT_ROOT)      # database/analysis.py reads files there


def test_db_path_falls_back_to_project_root(monkeypatch):
    monkeypatch.delenv("DATABASE_PATH")
    assert database.get_db_path() == os.path.join(database._PROJECT_ROOT, "lol_fantasy.db")


def test_get_db_follows_database_path_after_import(monkeypatch, tmp_path):
    for name in ("one.db", "two.db"):
        monkeypatch.setenv("DATABASE_PATH", str(tmp_path / name))
        conn = database.get_db()
        opened = conn.execute("PRAGMA database_list").fetchone()["file"]
        conn.close()
        assert os.path.basename(opened) == name


def test_network_is_blocked():
    with pytest.raises(requests.ConnectionError):
        requests.get("https://example.com", timeout=1)

    import pandas as pd
    with pytest.raises(OSError):
        pd.read_csv("https://example.com/data.csv")


def test_disable_scheduler_starts_nothing(monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("scheduler was created although DISABLE_SCHEDULER=1")

    monkeypatch.setattr(scheduler, "BackgroundScheduler", fail)
    monkeypatch.setenv("DISABLE_SCHEDULER", "1")
    monkeypatch.setattr(scheduler, "_scheduler", None)
    assert scheduler.start_scheduler() is None


def test_scheduler_starts_without_the_flag(monkeypatch):
    class FakeScheduler:
        def __init__(self, **kwargs):
            self.job_ids = []
            self.started = False

        def add_job(self, func, id=None, **kwargs):
            self.job_ids.append(id)

        def start(self):
            self.started = True

    monkeypatch.setattr(scheduler, "BackgroundScheduler", FakeScheduler)
    monkeypatch.setattr(scheduler, "_scheduler", None)
    monkeypatch.delenv("DISABLE_SCHEDULER")
    monkeypatch.setattr(jobs, "switched_on_at", None)
    started = scheduler.start_scheduler()
    assert started.started and jobs.switched_on_at
    assert started.job_ids == ["jobs"]                   # and none of the 2026 app
    assert scheduler.start_scheduler() is started and started.job_ids == ["jobs"]
