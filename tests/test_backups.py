"""Making, keeping, downloading and putting back copies of the database. services/backups.py and its script."""

import os
import sqlite3
import subprocess
import sys
import threading
import zipfile

import pytest

import app as app_module
from database import connection as db
from database import site
from services import backups, draft_clock, jobs
from tests import website
from tests.test_jobs import PROJECT, at, everything  # noqa: F401


def names():
    return [copy["name"] for copy in backups.listing()]


def path_of(name):
    return os.path.join(backups.folder(), name)


# ── Making ───────────────────────────────────────────────────────────────────

def test_a_copy_has_everything_and_is_one_file(season_tuesday, at):
    at("2027-05-14T03:00:00Z")
    made = backups.make()
    assert (made["name"], made["made_at"]) == ("rifty-20270514-030000.db", "2027-05-14T03:00:00Z")
    assert os.path.dirname(backups.folder()) == os.path.dirname(os.environ["DATABASE_PATH"])
    assert os.listdir(backups.folder()) == [made["name"]]                    # no -wal file, nothing half made
    assert made["bytes"] == os.path.getsize(path_of(made["name"]))
    copy = sqlite3.connect(path_of(made["name"]))
    original = [tuple(row) for row in db.query("SELECT rowid, * FROM scores ORDER BY rowid  -- all leagues")]
    assert copy.execute("SELECT rowid, * FROM scores ORDER BY rowid").fetchall() == original and original
    copy.close()


def test_the_newest_changes_are_in_it_while_people_write(season_tuesday):
    """They sit in the -wal file at first, so a plain copy of the file would miss them."""
    site.save_setting("last", "0")
    stop = threading.Event()

    def write():
        number = 0
        while not stop.is_set():
            number += 1
            with db.transaction():                       # the two always belong together
                site.save_setting("last", str(number))
                site.save_setting("same", str(number))
    writer = threading.Thread(target=write)
    writer.start()
    try:
        for _ in range(3):
            copy = sqlite3.connect(path_of(backups.make()["name"]))
            found = dict(copy.execute("SELECT key, value FROM site_settings WHERE key IN ('last', 'same')").fetchall())
            copy.close()
            assert found.get("last", "0") == found.get("same", "0")
    finally:
        stop.set()
        writer.join()


def test_a_damaged_copy_is_never_kept_and_costs_no_good_one(season_tuesday, at, monkeypatch):
    for day in range(1, 8):
        at(f"2027-05-0{day}T03:00:00Z")
        backups.make()
    good, real = names(), db.backup_to

    def damaged(path):
        real(path)
        with open(path, "r+b") as f:                     # as a bad disk would do it
            f.seek(20 * 4096)
            f.write(b"\xff" * 40 * 4096)
    monkeypatch.setattr(db, "backup_to", damaged)
    at("2027-05-25T03:00:00Z")
    with pytest.raises(backups.BackupError, match="damaged|cannot be read"):
        backups.make()
    assert names() == good == sorted(os.listdir(backups.folder()), reverse=True)

    def disk_full(path):
        with open(path + ".partial", "wb") as f:
            f.write(b"half")
        raise sqlite3.OperationalError("database or disk is full")
    monkeypatch.setattr(db, "backup_to", disk_full)
    with pytest.raises(backups.BackupError, match="disk is full"):
        backups.make()
    assert sorted(os.listdir(backups.folder()), reverse=True) == good
    jobs.run("backup")                                   # and the site admin reads why
    assert "disk is full" in site.last_run("backup")["detail"]


def test_two_weeks_and_the_newest_are_kept(app, at):
    os.makedirs(backups.folder())
    for path in ("notes.txt", "rifty-20270101-000000.db.unchecked", "other.db"):
        open(path_of(path), "w").close()
    for day in range(1, 21):
        at(f"2027-05-{day:02d}T03:00:00Z")
        backups.make()
    for minute in range(7):                              # somebody presses the button seven times
        at(f"2027-05-20T10:0{minute}:00Z")
        backups.make()
    kept = [copy["made_at"][5:16] for copy in backups.listing()]
    assert kept[:5] == [f"05-20T10:0{minute}" for minute in (6, 5, 4, 3, 2)]
    assert kept[5:] == [f"05-{day:02d}T03:00" for day in range(19, 6, -1)]    # with the 20th, 14 days
    assert {"notes.txt", "other.db"} == set(os.listdir(backups.folder())) - set(names())


@pytest.mark.parametrize("now, due", [("2027-05-14T02:59:59Z", "2027-05-13T03:00:00Z"),
                                      ("2027-05-14T03:00:00Z", "2027-05-14T03:00:00Z")])
def test_when_the_last_nightly_one_was_due(set_clock, at, now, due):
    at(now)
    assert backups.last_night() == due


# ── Downloading ──────────────────────────────────────────────────────────────

def test_a_download_is_a_zip_that_explains_itself(season_tuesday):
    name = backups.make()["name"]
    with zipfile.ZipFile(backups.download(name)) as z:
        assert sorted(z.namelist()) == ["HOW-TO-RESTORE.txt", name]
        assert z.read(name) == open(path_of(name), "rb").read()
        assert f"scripts/restore_backup.py /data/{name}" in z.read("HOW-TO-RESTORE.txt").decode()


@pytest.mark.parametrize("name", ["../rifty.db", "/etc/passwd", "", None, "rifty-20200101-000000.db",
                                  "rifty-20270514-030000.db/../x"])
def test_only_our_own_copies_can_be_downloaded(season_tuesday, name):
    assert backups.download(name) is None
    backups.make()
    assert backups.download(name) is None


# ── Putting one back ─────────────────────────────────────────────────────────

@pytest.fixture
def accident(season_tuesday, at, tmp_path):
    """A copy was made, then half the league was deleted. Returns (every row as it was, the zip, the copy)."""
    at("2027-05-11T18:00:00Z")
    before, name = everything(), backups.make()["name"]
    zipped = tmp_path / "download.zip"
    zipped.write_bytes(backups.download(name).read())
    db.query("DELETE FROM scores WHERE league_id = 2")
    db.query("DELETE FROM matchups WHERE league_id = 2")
    at("2027-05-11T18:20:00Z")
    return before, str(zipped), path_of(name)


@pytest.mark.parametrize("kind", ["zip", "db"])
def test_a_backup_brings_everything_back(accident, kind):
    before, zipped, copy = accident
    after_the_accident = everything()
    client = app_module.app.test_client()
    website.sign_in(client, db.one("SELECT user_id FROM league_members WHERE league_id = 2 AND role = 'manager'")["user_id"])
    reader = sqlite3.connect(os.environ["DATABASE_PATH"])                    # another process has it open, so there
    assert reader.execute("SELECT COUNT(*) FROM matchups WHERE league_id = 2").fetchone()[0] == 0    # is a -wal file
    site.save_setting("only in the -wal file", "yes")
    saved = backups.restore(zipped if kind == "zip" else copy)
    assert reader.execute("SELECT COUNT(*) FROM matchups WHERE league_id = 2").fetchone()[0] > 0
    reader.close()
    assert everything() == before and site.setting("only in the -wal file") == ""
    assert client.get("/l/2/table").status_code == 200                   # the site was up all the time
    connection = sqlite3.connect(os.environ["DATABASE_PATH"])
    assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    connection.close()
    assert jobs.run("league_work") and site.last_run("league_work")["status"] == "ok"
    # Restoring was the mistake? Then the state from before it can be put back in the same way.
    backups.restore(path_of(saved))
    assert everything() == after_the_accident
    assert not os.path.exists(os.environ["DATABASE_PATH"] + ".restore")


def test_when_the_database_is_gone_or_broken(accident):
    before, zipped, _ = accident
    live = os.environ["DATABASE_PATH"]
    for part in ("-wal", "-shm"):
        if os.path.exists(live + part):
            os.remove(live + part)
    with open(live, "wb") as f:
        f.write(b"rubbish" * 1000)
    assert backups.restore(zipped) is None and everything() == before
    [aside] = [name for name in os.listdir(os.path.dirname(live)) if ".broken-" in name and not name.endswith(("-wal", "-shm"))]
    assert open(os.path.join(os.path.dirname(live), aside), "rb").read().startswith(b"rubbish")
    for part in ("", "-wal", "-shm"):
        if os.path.exists(live + part):
            os.remove(live + part)
    assert backups.restore(zipped) is None and everything() == before


def make_bad(kind, tmp_path):
    path = str(tmp_path / f"{kind}.db")
    if kind == "empty":
        open(path, "w").close()
    elif kind == "text":
        open(path, "w").write("hello" * 2000)
    elif kind == "2026":
        old = sqlite3.connect(path)
        old.execute("CREATE TABLE users (id INTEGER)")
        old.commit()
        old.close()
    elif kind == "two in a zip":
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("a.db", "x")
            z.writestr("b.db", "x")
    return path                                          # "missing": nothing is there


@pytest.mark.parametrize("kind", ["empty", "text", "2026", "two in a zip", "missing"])
def test_a_bad_file_changes_nothing(season_tuesday, tmp_path, kind):
    before = everything(leave_out=())
    with pytest.raises(backups.BackupError):
        backups.restore(make_bad(kind, tmp_path))
    assert everything(leave_out=()) == before and names() == []
    assert not os.path.exists(os.environ["DATABASE_PATH"] + ".restore")


def test_a_healthy_database_is_not_replaced_unless_it_can_be_saved_first(accident, monkeypatch):
    now = everything()

    def disk_full(path):
        raise sqlite3.OperationalError("database or disk is full")
    monkeypatch.setattr(db, "backup_to", disk_full)
    with pytest.raises(backups.BackupError, match="disk is full"):
        backups.restore(accident[1])
    assert everything() == now


def test_not_while_a_job_is_running(accident):
    lock = draft_clock.take_lock(draft_clock.JOBS_LOCK)
    with pytest.raises(backups.BackupError, match="busy"):
        backups.restore(accident[1])
    lock.close()
    backups.restore(accident[1])


def run_script(*arguments, answer="", path=None):
    environment = {**os.environ, "DATABASE_PATH": path or os.environ["DATABASE_PATH"]}
    return subprocess.run([sys.executable, "scripts/restore_backup.py", *arguments], cwd=PROJECT, input=answer, text=True,
                          capture_output=True, timeout=30, env=environment)


def test_the_script(accident, tmp_path):
    before, zipped, _ = accident
    broken = everything()
    result = run_script(zipped, answer="no\n")
    assert result.returncode == 1 and "Nothing was changed" in result.stderr and everything() == broken
    result = run_script(str(tmp_path / "nowhere.db"), "--yes")
    assert result.returncode == 1 and "There is no file" in result.stderr
    result = run_script(make_bad("2026", tmp_path), "--yes")
    assert result.returncode == 1 and "not a database of this app" in result.stderr and everything() == broken
    result = run_script(zipped, answer="yes\n")
    assert result.returncode == 0, result.stderr
    assert "is saved as" in result.stdout and everything() == before
