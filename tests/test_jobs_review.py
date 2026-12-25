"""Faults that a second reader found in the background jobs and the backups. Each of these failed before it was put right."""

import subprocess
import sys
import threading
import zipfile

import pytest

from blueprints import _reading
from database import connection as db
from database import pro, screens, site
from integrations import base
from services import backups, competitions, draft_clock, ingest, jobs, scoring
from services import leagues as league_work
from tests import helpers
from tests.test_jobs import PROJECT, at, drafting, everything, last, no_backup, only_leaguepedia, use  # noqa: F401
from tests.test_pro_data import empty, imported, lck, riot, two_leagues, wiki  # noqa: F401


# ── The button ───────────────────────────────────────────────────────────────

def test_the_button_keeps_its_place_until_its_own_thread_begins(season_tuesday, monkeypatch):
    """Between the click and the new thread the scheduler could take the lock. The page had said "started", and
    nothing happened. A second click in that gap was told the same."""
    threads, begin = [], threading.Thread.start

    class LateThread(threading.Thread):
        def start(self):
            threads.append(self)
    monkeypatch.setattr(jobs.threading, "Thread", LateThread)
    assert jobs.start("league_work")
    assert not jobs.start("backup") and not jobs.run("league_work")
    assert site.last_run("league_work") is None
    begin(threads[0])
    threads[0].join()
    assert last("league_work")["status"] == "ok"
    assert jobs.run("league_work")                       # and the lock is free again


def test_a_thread_that_cannot_start_gives_the_lock_back(season_tuesday, monkeypatch):
    class NoThread:
        def __init__(self, **options):
            pass

        def start(self):
            raise RuntimeError("can't start new thread")
    monkeypatch.setattr(jobs.threading, "Thread", NoThread)
    with pytest.raises(RuntimeError):
        jobs.start("league_work")
    assert jobs.run("league_work")


@pytest.mark.parametrize("starter", [jobs.run, jobs.start])
def test_a_competition_that_does_not_exist_is_refused(season_tuesday, starter):
    before = everything(leave_out=())
    for wrong in (0, 999, "x"):
        with pytest.raises(ValueError):
            starter("results", wrong)
    assert everything(leave_out=()) == before


# ── One that fails does not stop the others ──────────────────────────────────

def second_competition():
    """The LEC, with a page at Leaguepedia, followed by league 3."""
    db.query("""INSERT INTO competitions (id, code, year, split, name, region, time_zone)
                VALUES (50, 'LEC', 2026, 'Spring', 'LEC 2026 Spring', 'Europe', 'Europe/Berlin')""")
    use(50, league_id=3)
    pro.set_label("leaguepedia", "LEC/2026 Season/Spring", 50, True)


@pytest.mark.parametrize("module, name", [(competitions, "waiting_for_results"), (ingest, "drafting")])
def test_a_competition_that_breaks_before_it_is_fetched_stops_nobody(imported, wiki, no_backup, monkeypatch, module, name):
    only_leaguepedia()
    use(imported)
    second_competition()
    asked, real = [], getattr(module, name)

    def broken(competition_id):
        if competition_id == imported:
            raise KeyError("something odd")
        return real(competition_id)
    monkeypatch.setattr(module, name, broken)
    monkeypatch.setattr(ingest, "run", lambda competition_id, source: asked.append(competition_id) or
                        {"new_series": 0, "changed_series": 0, "new_games": 0, "changed_games": 0,
                         "unknown_teams": [], "unknown_players": [], "problems": []})
    jobs.run_due()
    assert 50 in asked and last("league_work")["status"] == "ok"
    run = last("results")                                # and the site admin reads which one it was
    if name == "drafting":
        assert run["status"] == "failed" and "LCK 2026 Rounds 1-2: Something broke" in run["detail"]
    jobs.run_due()
    assert asked.count(50) == 1                          # not every minute


def test_the_locks_follow_the_matches_even_if_the_weeks_cannot(season_tuesday, at):
    """The last week has lost all its matches, so the commissioner has to decide. Meanwhile a match of next week
    moves to its Tuesday, and rosters have to lock before it."""
    jobs.run("league_work")                              # who plays whom is drawn up to the final
    db.query("UPDATE pro_series SET state = 'cancelled' WHERE match_date >= '2027-05-31'")
    first = db.one("SELECT MIN(id) AS id FROM pro_series WHERE match_date >= '2027-05-19'")["id"]
    db.query("UPDATE pro_series SET match_date = '2027-05-18', starts_at = '2027-05-18T08:00:00Z' WHERE id = ?", (first,))
    jobs.run("league_work")
    assert "The commissioner has to decide" in last("league_work")["detail"]
    week = db.one("SELECT * FROM fantasy_weeks WHERE league_id = 2 AND week_no = 7")
    assert week["locks_at"] < "2027-05-18T08:00:00Z"
    before = everything()
    jobs.run("league_work")
    assert everything() == before


def test_the_weeks_of_one_league_do_not_send_another_back_to_scoring(season_tuesday, at):
    """League 3 is only being set up. Its new weeks had put every day of league 2 on the list again, and while
    something is on that list the commissioner cannot close the season."""
    league_work.make_weeks(3, "2027-04-01T10:00:00Z")
    assert db.query("SELECT * FROM scores_due  -- all leagues") == []


# ── Due, and when ────────────────────────────────────────────────────────────

def test_a_fetch_that_a_new_draft_threw_away_is_made_up_for(drafting, wiki, set_clock, no_backup, monkeypatch):
    """The draft began during the download, so nothing was stored. After it the fetch is still due, and does not
    wait for tomorrow."""
    db.query("UPDATE drafts SET status = 'lobby' WHERE id = 20")
    real = wiki.get

    def get(*args, **kwargs):
        db.query("UPDATE drafts SET status = 'running' WHERE id = 20")
        return real(*args, **kwargs)
    monkeypatch.setattr("integrations.leaguepedia.requests.get", get)
    jobs.run_due()
    assert "A league is drafting" in last("results")["detail"]
    monkeypatch.setattr("integrations.leaguepedia.requests.get", real)
    wiki.asked.clear()
    set_clock(2026, 4, 6, 12, 5)
    jobs.run_due()
    assert wiki.asked == []                              # the draft is still running
    db.query("UPDATE drafts SET status = 'complete' WHERE id = 20")
    set_clock(2026, 4, 6, 12, 50)
    jobs.run_due()
    assert wiki.asked and last("results")["status"] == "ok"


# ── "updated 15:02" on the pages ─────────────────────────────────────────────

def test_the_pages_only_say_updated_for_their_own_competition(imported, wiki, set_clock, monkeypatch):
    only_leaguepedia()
    use(imported)
    second_competition()
    set_clock(2026, 4, 6, 12, 0)
    jobs.run("results", imported)
    assert screens.results_fetched_at(2) == "2026-04-06T12:00:00Z"
    assert screens.results_fetched_at(3) is None         # nobody has asked for the LEC

    real = ingest.run

    def run(competition_id, source):
        if competition_id == imported:
            raise base.SourceError("Leaguepedia could not be reached.")
        return real(competition_id, source)
    monkeypatch.setattr(ingest, "run", run)
    set_clock(2026, 4, 6, 15, 0)
    jobs.run("results")
    assert screens.results_fetched_at(2) == "2026-04-06T12:00:00Z"          # the last time that it went well
    assert screens.results_fetched_at(3) == "2026-04-06T15:00:00Z"          # and the LEC did not fail


def test_a_fetch_that_was_not_made_does_not_count_as_an_update(drafting, wiki):
    jobs.run("results")
    assert last("results")["status"] == "ok" and "a league is drafting" in last("results")["detail"]
    assert screens.results_fetched_at(3) is None


# ── Backups ──────────────────────────────────────────────────────────────────

def test_the_note_in_the_zip_works_as_it_is_written(season_tuesday, tmp_path):
    """The database lies on the volume and the script in the app's folder, so a bare name would find nothing."""
    name = backups.make()["name"]
    with zipfile.ZipFile(backups.download(name)) as z:
        note = z.read("HOW-TO-RESTORE.txt").decode()
        z.extract(name, tmp_path)
    [command] = [line.split("python ")[1] for line in note.splitlines() if "python " in line]
    words = command.replace("/data/", f"{tmp_path}/").split()
    db.query("DELETE FROM matchups WHERE league_id = 2")
    result = subprocess.run([sys.executable, *words, "--yes"], cwd=PROJECT, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert db.one("SELECT COUNT(*) AS n FROM matchups WHERE league_id = 2")["n"] > 0


def test_the_database_of_another_app_is_never_moved_away(season_tuesday, tmp_path, monkeypatch):
    """DATABASE_PATH still pointed at the 2026 file. It is a healthy database, so it is not "broken"."""
    copy = backups.folder() + "/" + backups.make()["name"]
    old = tmp_path / "elsewhere" / "old.db"
    old.parent.mkdir()
    helpers.write_old_season(old.parent)
    before = old.read_bytes()
    monkeypatch.setenv("DATABASE_PATH", str(old))
    with pytest.raises(backups.BackupError, match="another app"):
        backups.restore(copy)
    assert old.read_bytes() == before
    assert not [path for path in old.parent.iterdir() if ".broken" in path.name or ".restore" in path.name]
