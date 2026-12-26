"""The background jobs: what is due, the one order, and that nothing stops the rest. services/jobs.py, scheduler.py
and /healthz.

The season comes from tests/season_2027.py: on Tuesday 11 May the claims of week 6 are settled at 20:00, on Sunday
16 May rosters open again at 22:00, and on Monday the week can close.
"""

import os
import subprocess
import sys
import threading
from datetime import datetime

import pytest

from database import connection as db
from database import pro, site
from integrations import base
from integrations.oracle_csv import OracleCsv
from services import backups, draft, draft_clock, ingest, jobs, moves, scoring, trades, weeks
from services import leagues as league_work
from tests import helpers, website
from tests.test_moves import CLAIMS, at_once, how
from tests.test_moves import team as team_of
from tests.test_pro_data import empty, game_rows, imported, lck, riot, two_leagues, wiki, write_csv  # noqa: F401

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def everything(leave_out=("job_runs", "site_settings")):
    """Every row of the database, to see that something has changed nothing."""
    tables = [row["name"] for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")]
    return {table: sorted([tuple(row) for row in db.query(f"SELECT * FROM {table}")], key=repr)
            for table in tables if table not in leave_out and not table.startswith("sqlite_")}


PRO_DATA = ("competitions", "competition_sources", "competition_players", "pro_series", "pro_games", "player_games",
            "team_games", "scores_due", "site_settings")


def pro_data():
    rows = everything(leave_out=())
    return {table: rows[table] for table in PRO_DATA}


def only_leaguepedia():
    """The recorded competition has an id at lolesports too. Without it there is one source."""
    db.query("UPDATE competitions SET lolesports_league_id = NULL")


def last(job):
    return dict(site.last_run(job))


@pytest.fixture
def at(set_clock):
    """at("2027-05-11T20:01:00Z") moves the clock."""
    def _set(moment):
        moved = datetime.fromisoformat(moment.replace("Z", "+00:00"))
        set_clock(moved.year, moved.month, moved.day, moved.hour, moved.minute, moved.second)
    return _set


@pytest.fixture
def no_backup(monkeypatch):
    monkeypatch.setattr(jobs, "_backup_is_due", lambda: False)


# ── The one order ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("starter", ["scheduler", "button"])
def test_scheduled_and_manual_runs_have_the_same_order(season_tuesday, no_backup, monkeypatch, starter):
    done = []

    def note(module, name):
        monkeypatch.setattr(module, name, lambda *args: done.append(name))
    competition = pro.competition(2)
    monkeypatch.setattr(jobs, "_sources", lambda competition: [OracleCsv("nowhere")])
    monkeypatch.setattr(site, "competitions_in_use", lambda: [competition])
    monkeypatch.setattr(site, "leagues_to_look_after", lambda: [{"id": 2, "name": "A", "status": "active", "is_drafting": 0}])
    monkeypatch.setattr(ingest, "run", lambda *args: done.append("import") or {
        "new_series": 1, "changed_series": 0, "new_games": 2, "changed_games": 0, "unknown_teams": [], "unknown_players": [],
        "problems": []})
    note(scoring, "score_waiting_days")
    note(weeks, "close_due")
    note(moves, "run_queued")
    note(moves, "run_claims")
    note(trades, "complete_due")
    note(league_work, "make_weeks")

    jobs.run_due() if starter == "scheduler" else jobs.run("results")
    assert done == ["import", "score_waiting_days", "close_due", "run_queued", "run_claims", "complete_due", "make_weeks"]
    assert last("results")["detail"] == f"{competition['name']}, oracle: 1 new matches, 2 new games."
    assert (last("results")["status"], last("league_work")["status"]) == ("ok", "ok")


def test_the_claims_of_tuesday_evening(season_tuesday, no_backup, at):
    at("2027-05-11T19:59:00Z")
    jobs.run_due()
    assert how(206, "Duro") == [("waiting", None)]
    at("2027-05-11T20:05:00Z")
    jobs.run_due()
    assert "Duro" in team_of(206) and how(200, "Duro")[0][0] == "failed"
    assert last("league_work")["detail"] == "2 leagues looked after."       # the finished one is left alone


@pytest.mark.parametrize("moment", ["2027-05-11T20:05:00Z", "2027-05-12T12:00:00Z", "2027-05-16T22:05:00Z", "2027-05-17T09:00:00Z"])
def test_the_second_time_nothing_happens(season_tuesday, no_backup, at, moment):
    at(moment)
    assert jobs.run("league_work")
    before = everything()
    assert jobs.run("league_work")
    assert everything() == before


def test_after_a_long_break_everything_is_caught_up_with(season_tuesday, no_backup, at):
    """The website was down from Tuesday evening until ten days later. Weeks 6 and 7 are played."""
    offered = trades.offer(2, 201, 202, [helpers.player("Faker")], [helpers.player("Zeka")], "", "2027-05-11T18:00:00Z")
    assert trades.answer(2, offered, 202, True, "2027-05-11T18:30:00Z") == "accepted"
    db.query("""UPDATE pro_series SET state = 'finished', wins_a = 2 WHERE match_date BETWEEN '2027-05-12' AND '2027-05-16'""")
    for series in db.query("SELECT id, match_date FROM pro_series WHERE match_date BETWEEN '2027-05-12' AND '2027-05-16'"):
        db.query("DELETE FROM pro_games WHERE series_id = ?", (series["id"],))
        for number in (1, 2):
            db.query("INSERT INTO pro_games (series_id, game_no, source, source_game_id) VALUES (?, ?, 'x', ?)",
                     (series["id"], number, f"{series['id']}-{number}"))
        scoring.queue_day(2, series["match_date"], "2027-05-21T12:00:00Z")

    at("2027-05-21T12:00:00Z")                           # a Friday, rosters are locked again
    jobs.run_due()
    assert last("league_work")["status"] == "ok", last("league_work")["detail"]
    assert db.one("SELECT finalised_at FROM fantasy_weeks WHERE league_id = 2 AND week_no = 6")["finalised_at"]
    before = everything()
    assert "Duro" not in team_of(206)                    # a match of the week has begun, so not under a lock

    at("2027-05-23T22:01:00Z")                           # rosters open
    jobs.run_due()
    assert "Duro" in team_of(206) and {"Zeka"} <= team_of(201) and {"Faker"} <= team_of(202)
    assert everything() != before
    before = everything()
    at("2027-05-23T22:07:00Z")
    jobs.run_due()
    assert everything() == before


# ── One that fails does not stop the others ──────────────────────────────────

def test_a_broken_league_and_a_broken_step_stop_nobody(app, set_clock, monkeypatch):
    set_clock(2027, 4, 7, 12, 0)
    done = []

    def close_due(league_id, now):
        if league_id == 2:
            raise KeyError("something odd")
        done.append(("close", league_id))
    monkeypatch.setattr(weeks, "close_due", close_due)
    monkeypatch.setattr(moves, "run_claims", lambda league_id, now: done.append(("claims", league_id)))
    jobs.run("league_work")
    assert done == [("claims", 2), ("close", 3), ("claims", 3)]
    run = last("league_work")
    assert run["status"] == "failed" and "League2" in run["detail"] and "KeyError" in run["detail"]
    assert "League3" not in run["detail"]
    [overview] = [job for job in jobs.overview() if job["job"] == "league_work"]
    assert overview["problem"] == run["detail"] and overview["last_good"] is None


def test_a_day_that_cannot_be_scored_is_named(app, set_clock, monkeypatch):
    set_clock(2027, 4, 7, 12, 0)
    for league_id in (2, 3):
        helpers.roster(league_id, league_id * 100, Mid="Chovy")
    helpers.series("2027-04-07", "Gen.G", "T1", [{"Chovy": (3, 1, 4, 200, 1)}])
    scoring.queue_day(2, "2027-04-07", helpers.NOW)
    real = scoring.score_day

    def score_day(league_id, day):
        if league_id == 2:
            raise ValueError("bad rules")
        return real(league_id, day)
    monkeypatch.setattr(scoring, "score_day", score_day)
    jobs.run("league_work")
    assert db.one("SELECT points FROM scores WHERE league_id = 3")["points"] > 0
    assert "points of 2027-04-07" in last("league_work")["detail"] and last("league_work")["status"] == "failed"

    monkeypatch.setattr(scoring, "score_day", real)      # put right: the next round does it
    jobs.run("league_work")
    assert db.one("SELECT points FROM scores WHERE league_id = 2")["points"] > 0
    assert last("league_work")["status"] == "ok"


def test_scoring_that_breaks_altogether_does_not_stop_the_claims(season_tuesday, at, monkeypatch):
    def broken():
        raise RuntimeError("no such table")
    monkeypatch.setattr(scoring, "score_waiting_days", broken)
    at("2027-05-11T20:01:00Z")
    jobs.run("league_work")
    assert "Duro" in team_of(206) and last("league_work")["status"] == "failed"


def use(competition_id, league_id=2):
    """A league in its setup that follows this competition."""
    db.query("INSERT INTO leagues (id, name, season_label, max_teams, created_at) VALUES (?, ?, 'x', 8, '2026-01-01T00:00:00Z')",
             (league_id, f"League{league_id}"))
    db.query("INSERT INTO league_competitions (league_id, competition_id, position) VALUES (?, ?, 1)", (league_id, competition_id))


def test_a_source_or_competition_that_fails_stops_nobody(imported, wiki, riot, monkeypatch):
    """The first competition's fixture list is down. The second one has no page at Leaguepedia that works."""
    use(imported)
    db.query("""INSERT INTO competitions (id, code, year, split, name, region, time_zone)
                VALUES (50, 'LEC', 2026, 'Spring', 'LEC 2026 Spring', 'Europe', 'Europe/Berlin')""")
    use(50, league_id=3)
    pro.set_label("leaguepedia", "LEC/2026 Season/Spring", 50, True)
    asked = []
    real = ingest.run

    def run(competition_id, source):
        asked.append((competition_id, source.name))
        if (competition_id, source.name) == (imported, "leaguepedia"):
            raise base.SourceError("Leaguepedia asked us to slow down. Try again later.")
        return real(competition_id, source)
    monkeypatch.setattr(ingest, "run", run)
    jobs.run("results")
    assert asked == [(imported, "leaguepedia"), (imported, "lolesports"), (50, "leaguepedia")]
    run = last("results")
    assert run["status"] == "failed"
    lines = run["detail"].split("\n")
    assert lines[0] == "LCK 2026 Rounds 1-2, leaguepedia: Leaguepedia asked us to slow down. Try again later."
    assert "lolesports" in lines[1] and lines[2].startswith("LEC 2026 Spring, leaguepedia: ")
    assert last("league_work")["status"] == "ok"         # and the leagues still had their turn


# ── What is due ──────────────────────────────────────────────────────────────

def test_how_often_a_source_is_asked(imported, wiki, set_clock, no_backup):
    """Six hours for the dates, a day for the statistics, half an hour while a result is missing."""
    use(imported)

    def round_at(*moment):
        """Which kinds of fetch there were."""
        set_clock(*moment)
        before = {job: site.last_run(job) for job in ("results", "schedule")}
        jobs.run_due()
        return [job for job in before if site.last_run(job) != before[job]]

    assert round_at(2026, 4, 6, 12, 0) == ["results"]
    assert round_at(2026, 4, 6, 17, 59) == []
    assert round_at(2026, 4, 6, 18, 0) == ["schedule"]
    assert round_at(2026, 4, 6, 18, 5) == []
    assert round_at(2026, 4, 7, 11, 59) == ["schedule"]
    assert round_at(2026, 4, 7, 12, 0) == ["results"]

    wiki.match(10).update(Team2Score="1", Winner="1")    # a third game has been played, and its statistics are missing
    assert round_at(2026, 4, 7, 18, 0) == ["schedule"]
    assert round_at(2026, 4, 7, 18, 1) == ["results"]
    assert round_at(2026, 4, 7, 18, 30) == []
    assert round_at(2026, 4, 7, 18, 31) == ["results"]


def test_a_source_that_is_down_is_not_asked_every_minute(imported, wiki, set_clock, no_backup, monkeypatch):
    use(imported)
    asked = []

    def down(competition_id, source):
        asked.append(source.name)
        raise base.SourceError("Leaguepedia could not be reached.")
    monkeypatch.setattr(ingest, "run", down)
    monkeypatch.setattr(ingest, "schedule", down)
    for minute in range(30):
        set_clock(2026, 4, 6, 12, minute)
        jobs.run_due()
    assert asked == ["leaguepedia", "lolesports"]        # each of them once


def test_only_competitions_that_somebody_plays_are_fetched(imported, wiki, no_backup):
    only_leaguepedia()
    wiki.asked.clear()
    jobs.run_due()
    assert wiki.asked == [] and site.last_run("results") is None
    jobs.run("results", imported)                        # but the site admin can fetch one before it is used
    assert wiki.asked and last("results")["status"] == "ok"


def test_the_league_work_comes_every_five_minutes(season_tuesday, no_backup, at):
    def rounds():
        return db.one("SELECT COUNT(*) AS n FROM job_runs WHERE job = 'league_work'")["n"]
    at("2027-05-11T18:00:00Z")
    jobs.run_due()
    jobs.run_due()                                       # a second process, in the same minute
    at("2027-05-11T18:04:00Z")
    jobs.run_due()
    assert rounds() == 1
    at("2027-05-11T18:05:00Z")
    jobs.run_due()
    assert rounds() == 2


# ── Nobody's players change under a draft ────────────────────────────────────

@pytest.fixture
def drafting(imported, wiki, set_clock):
    """League 2 is drafting from the recorded competition. League 3 is in its season."""
    only_leaguepedia()
    two_leagues(imported)
    set_clock(2026, 4, 6, 12, 0)
    db.query("UPDATE leagues SET status = 'drafting' WHERE id = 2")
    db.query("INSERT INTO drafts (id, league_id, status) VALUES (20, 2, 'running')")
    db.query("INSERT INTO draft_events (league_id, draft_id, version, at_ms, kind) VALUES (2, 20, 1, ?, 'started')",
             (draft.now_ms(),))
    wiki.asked.clear()
    return imported


@pytest.mark.parametrize("status", ["running", "paused"])
def test_no_import_during_a_draft(drafting, wiki, set_clock, no_backup, status):
    db.query("UPDATE drafts SET status = ? WHERE id = 20", (status,))
    before = pro_data()
    jobs.run_due()
    assert wiki.asked == [] and pro_data() == before
    assert site.last_run("results") is None and last("league_work")["status"] == "ok"

    jobs.run("results")                                  # nor when the button is pressed, and the site says why
    assert wiki.asked == [] and "a league is drafting" in last("results")["detail"]

    db.query("UPDATE drafts SET status = 'complete' WHERE id = 20")
    jobs.run_due()                                       # nothing was forgotten: it comes at once
    assert wiki.asked


def test_a_draft_that_starts_during_the_download_wins(drafting, wiki, monkeypatch):
    db.query("UPDATE drafts SET status = 'lobby' WHERE id = 20")
    wiki.line("Week 1_1_1", "Zeus")["Kills"] = "9"
    real = wiki.get

    def get(*args, **kwargs):
        db.query("UPDATE drafts SET status = 'running' WHERE id = 20")
        return real(*args, **kwargs)
    monkeypatch.setattr("integrations.leaguepedia.requests.get", get)
    before = pro_data()
    jobs.run("results")
    after = pro_data()
    assert {**after, "site_settings": 0} == {**before, "site_settings": 0}
    assert "A league is drafting" in last("results")["detail"]


def test_an_uploaded_file_waits_for_the_draft_too(drafting, wiki, tmp_path):
    pro.set_label("oracle", "LEC|2027|Winter", drafting, False)
    [report] = ingest.upload(OracleCsv(write_csv(tmp_path / "f.csv", game_rows("A1", 1, "2026-04-02 08:00:00", "T1", "Gen.G"))))
    assert "drafting" in report["problems"][0]


def test_a_forgotten_draft_does_not_hold_up_the_others(drafting, wiki, set_clock, no_backup):
    set_clock(2026, 4, 7, 1, 0)                          # 13 hours without a pick
    jobs.run_due()
    assert wiki.asked and last("results")["status"] == "ok"


def test_the_weeks_stand_still_during_a_draft(drafting, monkeypatch):
    seen = []
    monkeypatch.setattr(league_work, "make_weeks", lambda league_id, now: seen.append(league_id))
    jobs.run("league_work")
    assert seen == [3]
    db.query("UPDATE drafts SET status = 'lobby' WHERE id = 20")
    jobs.run("league_work")
    assert seen == [3, 2, 3]                             # before the draft they follow the fixtures


# ── Weeks from the fixtures ──────────────────────────────────────────────────

def test_a_new_week_that_comes_with_its_first_results_is_scored(app, set_clock):
    """The page of the play-offs was found on Friday. Wednesday's match is over, and until now it was in no week."""
    set_clock(2027, 5, 7, 12, 0)
    helpers.roster(2, 200, Mid="Chovy")
    helpers.series("2027-05-05", "Gen.G", "T1", [{"Chovy": (3, 1, 4, 200, 1)}])
    helpers.fixture("2027-05-08")
    scoring.queue_day(2, "2027-05-05", helpers.NOW)      # by the import: no week has that day yet
    jobs.run("league_work")
    assert db.one("SELECT week_no FROM fantasy_weeks WHERE league_id = 2 AND starts_on = '2027-05-03'")["week_no"] == 5
    jobs.run("league_work")
    assert db.one("SELECT points FROM scores WHERE league_id = 2 AND match_date = '2027-05-05'")["points"] > 0


def test_the_commissioner_hears_once_that_the_weeks_need_a_decision(season_tuesday, at):
    """The rest of the season is cancelled, but people were to play each other in it."""
    db.query("UPDATE pro_series SET state = 'cancelled' WHERE match_date >= '2027-05-17'")
    jobs.run("league_work")
    jobs.run("league_work")
    lines = db.query("SELECT message FROM league_log WHERE league_id = 2 AND action = 'weeks_need_help'")
    assert len(lines) == 1 and "The commissioner has to decide" in lines[0]["message"]
    assert last("league_work")["status"] == "failed" and "has matchups but no matches" in last("league_work")["detail"]


# ── While people click, and two at once ──────────────────────────────────────

def test_the_job_and_a_manager_at_the_same_moment(season_tuesday, at):
    """Beth and Alex wait for Duro. While the job settles that, a third manager asks for him too, one drops
    somebody and one gives up a claim."""
    at("2027-05-11T20:00:00Z")
    for _ in range(3):
        at_once(lambda: jobs.run("league_work"), lambda: jobs.run("league_work"),
                lambda: moves.request(2, 203, helpers.player("Duro"), None, None, CLAIMS),
                lambda: moves.request(2, 204, None, helpers.player("Kiin"), None, CLAIMS),
                lambda: moves.cancel(2, 200, 2000, CLAIMS))
    owners = db.query("SELECT fantasy_team_id FROM roster_now WHERE league_id = 2 AND player_id = ?", (helpers.pid("Duro"),))
    assert [row["fantasy_team_id"] for row in owners] == [206]
    assert db.one("SELECT COUNT(*) AS n FROM roster_moves WHERE league_id = 2 AND status = 'waiting'")["n"] == 0
    assert db.one("SELECT COUNT(*) AS n FROM job_runs WHERE status <> 'ok'")["n"] == 0


def test_only_one_job_runs_at_a_time(season_tuesday):
    code = "from services import draft_clock; lock = draft_clock.take_lock('.jobs.db'); print(bool(lock), flush=True); input()"
    other = subprocess.Popen([sys.executable, "-c", code], cwd=PROJECT, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        assert other.stdout.readline().strip() == b"True"
        before = everything(leave_out=())
        assert not jobs.run("league_work") and not jobs.start("league_work")
        jobs.run_due()
        assert everything(leave_out=()) == before
    finally:
        other.kill()                                     # no goodbye: the system lets go of the lock
        other.communicate()
    assert jobs.run("league_work")


def test_a_run_that_was_cut_off_is_not_left_running(season_tuesday):
    run_id = site.start_run("results", "2027-05-11T17:00:00Z")
    [row] = [job for job in jobs.overview() if job["job"] == "results"]
    assert row["is_running"] and row["last_good"] == "2027-05-11T14:02:00Z"
    jobs.run("league_work")
    row = db.one("SELECT * FROM job_runs WHERE id = ?", (run_id,))
    assert row["status"] == "failed" and "stopped" in row["detail"]


def test_the_button_does_not_wait_for_the_job(season_tuesday, monkeypatch):
    go_on = threading.Event()
    monkeypatch.setattr(scoring, "score_waiting_days", lambda: go_on.wait(10))
    assert jobs.start("league_work")
    thread = next(one for one in threading.enumerate() if one.name == "job-league_work")
    while site.last_run("league_work") is None:
        pass
    assert not jobs.start("backup")                      # one at a time
    go_on.set()
    thread.join()
    assert last("league_work")["status"] == "ok"
    with pytest.raises(ValueError):
        jobs.start("results; drop")


def test_old_records_go_but_the_newest_stay(season_tuesday, at):
    for day, status in (("2027-01-01", "ok"), ("2027-01-02", "failed"), ("2027-05-01", "ok"), ("2027-05-01", "failed")):
        for job in ("league_work", "backup"):
            site.end_run(site.start_run(job, f"{day}T00:00:00Z"), status, "", f"{day}T00:00:01Z")
    jobs.run("league_work")
    left = [(row["job"], row["started_at"][:10], row["status"]) for row in reversed(jobs.history())]
    assert left == [("results", "2027-05-11", "ok"), ("backup", "2027-05-01", "ok"), ("league_work", "2027-05-01", "failed"),
                    ("backup", "2027-05-01", "failed"), ("league_work", "2027-05-11", "ok")]
    assert [row["status"] for row in jobs.history(only_failed=True)] == ["failed", "failed"]


# ── The nightly backup ───────────────────────────────────────────────────────

def test_a_backup_every_night_and_again_after_a_failure(season_tuesday, at, monkeypatch):
    def made():
        return [copy["made_at"] for copy in reversed(backups.listing())]
    at("2027-05-11T18:00:00Z")
    jobs.run_due()                                       # there was none: at once
    at("2027-05-12T02:59:00Z")
    jobs.run_due()
    assert made() == ["2027-05-11T18:00:00Z"]
    at("2027-05-12T03:00:00Z")
    with monkeypatch.context() as patch:
        patch.setattr(backups, "check", lambda *_: (_ for _ in ()).throw(backups.BackupError("The file is damaged.")))
        jobs.run_due()
        assert last("backup")["status"] == "failed" and last("backup")["detail"] == "The file is damaged."
    at("2027-05-12T03:30:00Z")
    jobs.run_due()
    assert len(made()) == 1                              # not every minute
    at("2027-05-12T04:00:00Z")
    jobs.run_due()
    jobs.run_due()
    assert made() == ["2027-05-11T18:00:00Z", "2027-05-12T04:00:00Z"]
    assert last("backup")["detail"].endswith("MB, checked.")


# ── /healthz ─────────────────────────────────────────────────────────────────

def test_healthz_says_only_yes_or_no(app, at, monkeypatch, tmp_path):
    client = app.test_client()

    def answer():
        reply = client.get("/healthz")
        assert set(reply.json) == {"ok"} and reply.json["ok"] is (reply.status_code == 200)
        return reply.status_code

    at("2027-04-07T12:00:00Z")
    monkeypatch.setattr(jobs, "switched_on_at", "2027-04-07T11:50:00Z")
    assert answer() == 200                               # just started, nothing has run yet
    at("2027-04-07T12:30:00Z")
    assert answer() == 503 and len(jobs.problems()) == 2
    jobs.run_due()
    assert answer() == 200 and jobs.problems() == []
    at("2027-04-07T13:01:00Z")
    assert answer() == 503                               # half an hour without a round
    jobs.run_due()
    assert answer() == 200
    monkeypatch.setattr(jobs, "switched_on_at", None)
    assert answer() == 503 and "switched off" in jobs.problems()[0]


def test_healthz_after_a_break_gives_the_jobs_time(app, at, monkeypatch):
    at("2027-04-07T12:00:00Z")
    jobs.run_due()
    at("2027-04-20T12:00:00Z")
    monkeypatch.setattr(jobs, "switched_on_at", "2027-04-20T11:59:00Z")
    assert app.test_client().get("/healthz").status_code == 200


def test_healthz_hears_of_a_missing_backup_and_a_still_clock(app, at, monkeypatch):
    client = app.test_client()
    at("2027-04-07T12:00:00Z")
    monkeypatch.setattr(jobs, "switched_on_at", "2027-04-01T00:00:00Z")
    jobs.run_due()
    monkeypatch.setattr(jobs, "_backup_is_due", lambda: False)
    at("2027-04-09T14:01:00Z")
    jobs.run_due()
    assert jobs.problems() == ["There has been no good backup for two nights."]
    jobs.run("backup")
    assert client.get("/healthz").json == {"ok": True}
    monkeypatch.setattr(draft_clock, "problem", lambda: "A draft is running, but its clock is not.")
    assert client.get("/healthz").json == {"ok": False}


@pytest.mark.parametrize("user", [None, website.STRANGER, website.WATCHER, website.MANAGER, website.COMMISSIONER,
                                  website.NEW_COMMISSIONER, website.SITE_ADMIN])
def test_healthz_is_the_same_for_everybody(app, user):
    client = app.test_client()
    if user:
        website.sign_in(client, user)
    reply = client.get("/healthz")
    assert (reply.status_code, reply.json) == (200, {"ok": True})
    assert client.post("/healthz").status_code == 405


# ── How the website is started ───────────────────────────────────────────────

def test_the_website_starts_the_new_jobs_and_none_of_2026(tmp_path):
    """As gunicorn does it: import app. The first round comes a minute later, so nothing is fetched here."""
    db.create(str(tmp_path / "web.db"))
    code = ("import sys, app, scheduler; from services import jobs;"
            "print([job.id for job in scheduler._scheduler.get_jobs()] if scheduler._scheduler else None, bool(jobs.switched_on_at));"
            "print([name for name in sys.modules if name.startswith(('integrations.fetcher', 'services.legacy', 'services.waivers',"
            " 'services.queued_moves', 'integrations.lolesports_schedule'))])")
    for switch, expected in (("", "['jobs'] True"), ("1", "None False")):
        result = subprocess.run([sys.executable, "-c", code], cwd=PROJECT, capture_output=True, text=True, timeout=30, env={
            **os.environ, "DATABASE_PATH": str(tmp_path / "web.db"), "DISABLE_SCHEDULER": switch, "DISABLE_DRAFT_CLOCK": "1"})
        assert result.stdout.splitlines() == [expected, "[]"], result.stderr


def test_the_server_starts_one_web_process():
    """The jobs, the draft clock and the login waiting times all live in it. The upgrade is over before it starts."""
    with open(os.path.join(PROJECT, "Procfile"), encoding="utf-8") as f:
        lines = f.read().split("\n")
    assert [line for line in lines if line] == [
        "web: python scripts/upgrade_database.py && exec gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 120"]
    others = [name for name in os.listdir(PROJECT) if name.lower() in (
        "railway.json", "railway.toml", "railpack.json", "nixpacks.toml", "dockerfile", "gunicorn.conf.py", "fly.toml")]
    assert others == [], "This file can start the site in another way than the Procfile. Check that it is one worker."
