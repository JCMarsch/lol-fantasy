"""The backup download, and putting that backup back on another site."""

import io
import json
import os
import sqlite3
import tempfile
import zipfile

import pytest

from tests.conftest import login_as

SECRET = "only-for-this-test"
HEADERS = {"X-Restore-Secret": SECRET}
DRAFT = {"started": True, "complete": False, "current_pick": 3, "picks": [{"pick_num": 0, "team_id": 1}]}


@pytest.fixture
def site(seeded_client, monkeypatch, tmp_path):
    """The seeded test site with the download switched on and its own folder for temporary files."""
    monkeypatch.setenv("RESTORE_SECRET", SECRET)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    temp_dir = tmp_path / "temp"
    temp_dir.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp_dir))
    client, app_module = seeded_client
    return client, app_module, tmp_path, temp_dir


def open_copy(zip_bytes, folder):
    """Unpack the database from a download and open it."""
    path = str(folder / "downloaded.db")
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z, open(path, "wb") as f:
        f.write(z.read("lol_fantasy.db"))
    return sqlite3.connect(path)


def test_download_has_the_newest_rows_and_the_draft(site):
    client, app_module, folder, temp_dir = site
    (folder / "draft_state.json").write_text(json.dumps(DRAFT))

    # This connection stays open, so its new row is still in the -wal file
    # and not in the database file itself.
    writer = app_module.db.get_db()
    writer.execute("PRAGMA wal_autocheckpoint = 0")
    writer.execute("INSERT INTO players (player_name, team_name, role) VALUES ('Newest', 'T1', 'Mid')")
    writer.commit()
    main_file = writer.execute("PRAGMA database_list").fetchone()[2]
    assert b"Newest" not in open(main_file, "rb").read()

    response = client.get("/admin/export-db", headers=HEADERS)
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.data)) as z:
        assert sorted(z.namelist()) == ["draft_state.json", "lol_fantasy.db"]
        assert json.loads(z.read("draft_state.json")) == DRAFT

    copy = open_copy(response.data, folder)
    assert copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert copy.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    for (table,) in copy.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
        count = f'SELECT COUNT(*) FROM "{table}"'
        assert copy.execute(count).fetchone()[0] == writer.execute(count).fetchone()[0], table
    assert copy.execute("SELECT 1 FROM players WHERE player_name = 'Newest'").fetchone()
    copy.close()
    writer.close()
    assert os.listdir(temp_dir) == []


def test_download_leaves_out_changes_that_are_not_saved_yet(site):
    client, app_module, folder, _ = site
    writer = app_module.db.get_db()
    writer.execute("INSERT INTO players (player_name, team_name, role) VALUES ('Half done', 'T1', 'Mid')")
    response = client.get("/admin/export-db", headers=HEADERS)
    writer.rollback()
    writer.close()
    copy = open_copy(response.data, folder)
    assert not copy.execute("SELECT 1 FROM players WHERE player_name = 'Half done'").fetchone()
    copy.close()


def test_download_works_without_a_draft_file(site):
    client, _, _, _ = site
    response = client.get("/admin/export-db", headers=HEADERS)
    assert zipfile.ZipFile(io.BytesIO(response.data)).namelist() == ["lol_fantasy.db"]


def test_temporary_files_go_away_when_the_download_fails(site, monkeypatch):
    client, app_module, _, temp_dir = site

    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(zipfile.ZipFile, "write", broken)
    with pytest.raises(OSError):
        client.get("/admin/export-db", headers=HEADERS)
    assert os.listdir(temp_dir) == []


def test_who_may_download_is_unchanged(site, monkeypatch):
    client, _, _, _ = site
    assert client.get("/admin/export-db").status_code == 403
    assert client.get("/admin/export-db", headers={"X-Restore-Secret": "wrong"}).status_code == 403
    monkeypatch.delenv("RESTORE_SECRET")
    assert client.get("/admin/export-db", headers=HEADERS).status_code == 404


# ── Putting it back (the "Restore from prod" button on the test site) ────────

class FakeResponse:
    def __init__(self, content):
        self.content = content

    def raise_for_status(self):
        pass


def restore(client, monkeypatch, content):
    import requests
    monkeypatch.setenv("PROD_URL", "https://prod.invalid")
    monkeypatch.setattr(requests, "get", lambda *args, **kwargs: FakeResponse(content))
    login_as(client, "admin")
    return client.post("/admin/restore-from-prod")


def player_names(app_module):
    conn = app_module.db.get_db()
    names = {r["player_name"] for r in conn.execute("SELECT player_name FROM players")}
    conn.close()
    return names


def test_a_download_can_be_restored(site, monkeypatch):
    client, app_module, folder, temp_dir = site
    draft_file = folder / "draft_state.json"
    draft_file.write_text(json.dumps(DRAFT))
    before = player_names(app_module)
    backup = client.get("/admin/export-db", headers=HEADERS).data

    # Now the data changes, and the backup must bring the old state back.
    conn = app_module.db.get_db()
    conn.execute("INSERT INTO players (player_name, team_name, role) VALUES ('Later', 'T1', 'Mid')")
    conn.commit()
    conn.close()
    draft_file.write_text("{}")

    assert restore(client, monkeypatch, backup).location.endswith("/login")
    assert player_names(app_module) == before
    assert json.loads(draft_file.read_text()) == DRAFT
    assert os.listdir(temp_dir) == []


def test_a_plain_database_from_the_previous_version_can_be_restored(site, monkeypatch):
    client, app_module, folder, _ = site
    (folder / "draft_state.json").write_text(json.dumps(DRAFT))
    old_file = str(folder / "old.db")
    conn = app_module.db.get_db()
    conn.execute("VACUUM INTO ?", (old_file,))
    conn.execute("DELETE FROM draft_picks")
    conn.commit()
    restore(client, monkeypatch, open(old_file, "rb").read())
    assert conn.execute("SELECT COUNT(*) FROM draft_picks").fetchone()[0] > 0
    conn.close()
    assert (folder / "draft_state.json").exists()        # nothing was said about the draft, so it stays


def test_a_bad_answer_changes_nothing(site, monkeypatch):
    client, app_module, _, _ = site
    before = player_names(app_module)
    response = restore(client, monkeypatch, b"<html>Service unavailable</html>" * 100)
    assert response.location.endswith("/admin")
    assert player_names(app_module) == before
