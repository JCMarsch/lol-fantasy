"""Bringing a database from an earlier version up to the one of today: services/upgrades.py, scripts/upgrade_database.py.

tests/data/schema_<version>.sql is database/schema.sql as it was in that version."""

import os
import re
import sqlite3
import subprocess
import sys

import pytest

from database import connection as db
from scripts import upgrade_database
from services import backups, upgrades
from tests.test_jobs import PROJECT

OLD = [version for version, _, _ in upgrades.STEPS]


def old_file(path, version):
    with open(f"{PROJECT}/tests/data/schema_{version}.sql", encoding="utf-8") as file:
        sql = file.read()
    conn = sqlite3.connect(path)
    conn.executescript(sql)
    conn.execute("INSERT INTO users (id, username, password_hash, display_name, created_at) VALUES (7, 'ana', 'x', 'Ana', '2027-01-01T00:00:00Z')")
    conn.commit()
    conn.close()


def shape(path):
    """Every table, index and trigger as it was written, without its comments and gaps. And the columns as SQLite reads them."""
    conn = sqlite3.connect(path)
    written = {(kind, name): " ".join(re.sub(r"--[^\n]*", " ", sql or "").split()).replace("( ", "(").replace(" )", ")")
               for kind, name, sql in conn.execute("SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")}
    columns = {name: conn.execute(f"PRAGMA table_xinfo({name})").fetchall() for kind, name in written if kind == "table"}
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    conn.close()
    return written, columns, version


def rows(path, table="users"):
    conn = sqlite3.connect(path)
    found = conn.execute(f"SELECT * FROM {table}").fetchall()
    conn.close()
    return found


@pytest.fixture
def old(tmp_path, monkeypatch):
    """old(version) makes a database of that version and says where it is."""
    path = str(tmp_path / "old.db")
    monkeypatch.setenv("DATABASE_PATH", path)

    def make(version):
        old_file(path, version)
        return path
    return make


def test_the_steps_lead_to_the_version_of_today():
    assert OLD == list(range(OLD[0], db.SCHEMA_VERSION))
    assert all(os.path.exists(f"{PROJECT}/tests/data/schema_{version}.sql") for version in OLD)


@pytest.mark.parametrize("version", OLD)
def test_an_upgraded_database_is_the_same_as_a_new_one(old, tmp_path, version):
    path = old(version)
    assert shape(path)[2] == version
    before = rows(path)
    assert f"from version {version} to {db.SCHEMA_VERSION}" in upgrade_database.upgrade(path)
    db.create(str(tmp_path / "new.db"))
    assert shape(path) == shape(tmp_path / "new.db")
    assert rows(path) == before and before[0][1] == "ana"


def test_a_backup_comes_first_and_the_second_time_nothing_happens(old):
    path = old(OLD[0])
    upgrade_database.upgrade(path)
    made = os.listdir(backups.folder())
    assert len(made) == 1 and upgrades.version_of(os.path.join(backups.folder(), made[0])) == OLD[0]
    assert "up to date" in upgrade_database.upgrade(path) and os.listdir(backups.folder()) == made
    assert upgrades.bring_up(path) == []


@pytest.mark.parametrize("version", [0, 3, db.SCHEMA_VERSION + 1])
def test_an_unknown_version_is_left_alone(old, version):
    path = old(OLD[0])
    conn = sqlite3.connect(path)
    conn.execute(f"PRAGMA user_version = {version}")
    conn.commit()
    conn.close()
    before = shape(path)
    with pytest.raises(SystemExit, match="knows no way"):
        upgrade_database.upgrade(path)
    with pytest.raises(upgrades.UpgradeError):
        upgrades.bring_up(path)
    assert shape(path) == before and not os.path.exists(backups.folder())


def test_if_a_step_fails_nothing_has_happened(old, monkeypatch):
    path = old(OLD[0])
    before = shape(path)

    def half(conn):
        upgrades.add_team_crests(conn)
        conn.execute("INSERT INTO there_is_no_such_table VALUES (1)")
    monkeypatch.setattr(upgrades, "STEPS", [(OLD[0], "half", half)])
    with pytest.raises(SystemExit, match="as it was"):
        upgrade_database.upgrade(path)
    assert shape(path) == before


def test_without_a_backup_there_is_no_upgrade(old, monkeypatch):
    path = old(OLD[0])
    before = shape(path)

    def full(version):
        raise backups.BackupError("The disk is full.")
    monkeypatch.setattr(backups, "make_one_of", full)
    with pytest.raises(SystemExit, match="The disk is full"):
        upgrade_database.upgrade(path)
    assert shape(path) == before


def test_no_database_yet_is_fine(old, tmp_path):
    """The first start of all. The website makes one then, if CREATE_EMPTY_DATABASE says so."""
    assert "nothing to upgrade" in upgrade_database.upgrade(str(tmp_path / "none.db"))
    assert not (tmp_path / "none.db").exists()


def test_a_backup_from_before_the_upgrade_can_be_put_back(old, set_clock):
    path = old(OLD[0])
    set_clock(2027, 5, 14, 3, 0)
    upgrade_database.upgrade(path)
    earlier = os.path.join(backups.folder(), os.listdir(backups.folder())[0])
    db.query("UPDATE users SET display_name = 'Somebody' WHERE id = 7")
    set_clock(2027, 5, 14, 9, 0)                         # putting it back saves what is there now under this time
    backups.restore(earlier)
    assert db.one("SELECT display_name FROM users WHERE id = 7")[0] == "Ana"
    assert upgrades.version_of(path) == db.SCHEMA_VERSION and upgrades.version_of(earlier) == OLD[0]


def test_as_the_server_starts_it(old):
    """In a process of its own. The website starts only if it ends well, see Procfile."""
    path = old(OLD[0])

    def start():
        return subprocess.run([sys.executable, "scripts/upgrade_database.py"], cwd=PROJECT, env=os.environ | {"DATABASE_PATH": path},
                              capture_output=True, text=True, timeout=60)
    first, second = start(), start()
    assert first.returncode == second.returncode == 0, first.stderr + second.stderr
    assert "crests that managers choose" in first.stdout and "up to date" in second.stdout
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA user_version = 99")
    conn.close()
    third = start()
    assert third.returncode == 1 and "version 99" in third.stderr
