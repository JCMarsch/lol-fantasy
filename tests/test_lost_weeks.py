"""A week whose matches were moved or cancelled, although people are drawn to play each other in it. The commissioner
decides on the Weeks page: keep the week, or give it new days. After that the background job has nothing to complain.

The season comes from tests/season_2027.py: nine weeks, week 6 begins on 10 May, week 8 and 9 are the playoffs.
"""

from datetime import datetime

import pytest

from database import connection as db
from database import site
from services import jobs, leagues, matchups, weeks
from tests import helpers
from tests.season_2027 import EMPTY, FINISHED, RUNNING
from tests.test_manage import browser, text_of  # noqa: F401
from tests.website import COMMISSIONER, MANAGER, NEW_COMMISSIONER, SITE_ADMIN, STRANGER, WATCHER, everything_in, sign_in

PAGE = f"/l/{RUNNING}/manage/weeks"
WEEK_7, WEEK_8, WEEK_9 = "2027-05-17", "2027-05-24", "2027-05-31"


@pytest.fixture
def at(set_clock):
    def _set(moment):
        moved = datetime.fromisoformat(moment)
        set_clock(moved.year, moved.month, moved.day, moved.hour, moved.minute)
    return _set


@pytest.fixture
def drawn(season_app, at):
    """Friday of week 6, and everything is in order: who plays whom is drawn up to the final."""
    assert round_of_work() == ("ok", "2 leagues looked after.")
    return season_app.test_client()


def round_of_work():
    jobs.run("league_work")
    last = site.last_run("league_work")
    return last["status"], last["detail"]


def cancel(first, last="2027-12-31"):
    db.query("UPDATE pro_series SET state = 'cancelled' WHERE competition_id = 2 AND match_date BETWEEN ? AND ?", (first, last))


def pairs(league_id=RUNNING):
    """{week number: who plays whom}"""
    found = {}
    for row in db.query("SELECT * FROM matchups WHERE league_id = ? AND kind = 'regular' ORDER BY id", (league_id,)):
        found.setdefault(row["week_no"], []).append((row["home_team_id"], row["away_team_id"]))
    return found


def calendar(league_id=RUNNING, since=6):
    return [(row["week_no"], row["label"], row["kind"], row["starts_on"], row["ends_on"]) for row in db.query(
        "SELECT * FROM fantasy_weeks WHERE league_id = ? AND week_no > ? ORDER BY week_no", (league_id, since))]


def decide(browser, week_no, seen_from, do, first="", last=""):  # noqa: F811
    answer = browser.post(f"{PAGE}/{week_no}/days", data={"do": do, "seen_from": seen_from, "starts_on": first, "ends_on": last})
    assert answer.status_code == 302
    return text_of(browser.get(answer.location))


def finish(first, last):
    """The matches of these days are played, as far as the calendar goes. Without statistics nobody scores."""
    db.query("""UPDATE pro_series SET state = 'finished', wins_a = 0, wins_b = 0
                WHERE state <> 'cancelled' AND competition_id = 2 AND match_date BETWEEN ? AND ?""", (first, last))


# ── Keeping the week ─────────────────────────────────────────────────────────

def test_the_week_is_kept_and_the_job_goes_on(drawn, at):
    """Week 7 is cancelled. Until somebody decides, the job says so. After that all is well up to the champion."""
    before, days = pairs(), calendar()
    cancel(WEEK_7, "2027-05-23")
    status, said = round_of_work()
    assert status == "failed" and "Week 7 has matchups but no matches any more." in said
    sign_in(drawn, COMMISSIONER)
    page = text_of(drawn.get(PAGE))
    assert "Week 7 has no matches any more" in page and "Week 8 has no matches" not in page
    assert "counts as a draw" in page and "a week has lost its matches" in page

    assert "Week 7 has no matches any more. It stays, and counts as it stands." in decide(drawn, 7, WEEK_7, "keep")
    assert round_of_work()[0] == round_of_work()[0] == "ok"
    assert pairs() == before and calendar() == days
    assert "What should happen to it?" not in text_of(drawn.get(PAGE))
    history = text_of(drawn.get(f"/l/{RUNNING}/history"))
    assert "Alex" in history and "It stays, and counts as it stands." in history
    told = db.query("SELECT user_id FROM notifications WHERE message LIKE 'Week 7 has no matches any more. It stays%'")
    assert {row["user_id"] for row in told} == {3, 4, 5, 6, 7, 8, 9, 90}                   # everybody but Alex

    at("2027-05-17T01:00:00")                            # the rest of week 6 brings no statistics here
    finish("2027-05-10", "2027-05-16")
    db.query("UPDATE pro_series SET wins_a = 0, wins_b = 0 WHERE match_date BETWEEN '2027-05-14' AND '2027-05-16'")
    assert round_of_work()[0] == "ok"
    at("2027-05-24T01:00:00")
    assert round_of_work()[0] == "ok"
    results = db.query("SELECT * FROM matchups WHERE league_id = 2 AND week_no = 7")
    assert [(row["home_points"], row["away_points"], row["winner_team_id"], row["is_final"]) for row in results] == [(0, 0, None, 1)] * 4
    assert pairs() == before and matchups.playoffs_are_set(RUNNING)
    for path in ("", "week/7", "table", "fixtures", "matches?week=7", "manage/weeks"):
        assert drawn.get(f"/l/{RUNNING}/{path}", follow_redirects=True).status_code == 200, path

    finish(WEEK_8, "2027-06-06")
    at("2027-06-07T01:00:00")
    assert round_of_work()[0] == "ok"
    assert db.one("SELECT champion_team_id FROM leagues WHERE id = 2")[0]


def test_nobody_gets_another_opponent_when_a_kept_week_closes(season_app, at):
    """An early week without matches had moved every later round up by one as soon as it was closed."""
    at("2027-05-11T18:00:00")
    round_of_work()
    db.query("UPDATE fantasy_weeks SET kind = 'regular' WHERE league_id = 2")
    db.query("DELETE FROM matchups WHERE league_id = 2 AND kind = 'playoff'")
    rules = helpers.rules.for_day(RUNNING, "9999-12-31")
    rules["playoffs"]["teams"] = 0
    helpers.set_rules(RUNNING, rules)
    assert round_of_work()[0] == "ok" and set(pairs()) == set(range(1, 10))
    before = pairs()
    cancel(WEEK_7, "2027-05-23")
    leagues.settle_week(RUNNING, COMMISSIONER, 7, WEEK_7, None, "2027-05-11T18:00:00Z")
    at("2027-05-24T01:00:00")
    round_of_work()
    assert db.one("SELECT finalised_at FROM fantasy_weeks WHERE league_id = 2 AND week_no = 7")[0]
    assert pairs() == before


def test_without_a_decision_the_week_is_kept_when_it_begins(drawn, at):
    before = pairs()
    cancel(WEEK_7, "2027-05-23")
    assert round_of_work()[0] == "failed"
    at("2027-05-17T01:00:00")
    assert round_of_work()[0] == "ok" and pairs() == before
    assert weeks.undecided(RUNNING, "2027-05-17T01:00:00Z") == []


def test_in_the_playoffs_the_better_seed_goes_on(drawn, at):
    """The end of the season is cancelled. Each of the three weeks gets its own answer, in any order."""
    cancel(WEEK_7)
    status, said = round_of_work()
    assert status == "failed" and "The same goes for" in said
    sign_in(drawn, COMMISSIONER)
    page = text_of(drawn.get(PAGE))
    assert page.count("What should happen to it?") == 3 and "the better seed wins" in page
    decide(drawn, 9, WEEK_9, "keep")
    assert text_of(drawn.get(PAGE)).count("What should happen to it?") == 2 and round_of_work()[0] == "failed"
    decide(drawn, 7, WEEK_7, "keep")
    decide(drawn, 8, WEEK_8, "keep")
    assert round_of_work()[0] == "ok"

    finish("2027-05-10", "2027-05-16")
    db.query("UPDATE pro_series SET wins_a = 0, wins_b = 0 WHERE match_date BETWEEN '2027-05-14' AND '2027-05-16'")
    at("2027-06-07T01:00:00")
    assert round_of_work()[0] == "ok"
    first = matchups.standings(RUNNING)[0]["team_id"]
    assert db.one("SELECT champion_team_id FROM leagues WHERE id = 2")[0] == first


# ── New days ─────────────────────────────────────────────────────────────────

def test_the_week_is_played_after_the_others(drawn, at):
    cancel(WEEK_7, "2027-05-23")
    sign_in(drawn, COMMISSIONER)
    said = decide(drawn, 7, WEEK_7, "move", "2027-06-09", "2027-06-13")
    assert "It has new days: Wed 9 Jun to Sun 13 Jun." in said
    assert calendar() == [(7, "Week 7", "regular", WEEK_8, "2027-05-30"), (8, "Week 8", "playoff", WEEK_9, "2027-06-06"),
                          (9, "Week 9", "playoff", "2027-06-09", "2027-06-13")]
    assert round_of_work()[0] == round_of_work()[0] == "ok"
    assert set(pairs()) == set(range(1, 8)) and len(pairs()[7]) == 4
    rounds = db.query("SELECT round_no, week_no FROM matchups WHERE league_id = 2 AND kind = 'playoff' ORDER BY id")
    assert [tuple(row) for row in rounds] == [(1, 8), (1, 8), (2, 9)]

    # The dates are out: one match on the Monday before is a mistake in the typed days, and those can be changed.
    assert "Change the days of Week 9" in text_of(drawn.get(PAGE))
    decide(drawn, 9, "2027-06-09", "move", "2027-06-07", "2027-06-13")
    db.query("UPDATE pro_series SET state = 'scheduled', match_date = '2027-06-10', starts_at = '2027-06-10T08:00:00Z' WHERE state = 'cancelled'")
    assert round_of_work()[0] == "ok" and calendar()[-1][3:] == ("2027-06-07", "2027-06-13")
    assert "Change the days" not in text_of(drawn.get(PAGE))                               # it has matches again
    assert db.one("SELECT locks_at FROM fantasy_weeks WHERE league_id = 2 AND week_no = 9")[0]


def test_new_days_while_another_week_still_waits(drawn):
    """The weeks are numbered in the order of their days at once, and the playoffs are the last ones all the same."""
    cancel(WEEK_7, "2027-05-30")
    sign_in(drawn, COMMISSIONER)
    decide(drawn, 7, WEEK_7, "move", "2027-06-07", "2027-06-13")
    assert [(row[0], row[2], row[3]) for row in calendar()] == [
        (7, "regular", WEEK_8), (8, "playoff", WEEK_9), (9, "playoff", "2027-06-07")]
    assert "Week 7 has no matches any more" in text_of(drawn.get(PAGE)) and round_of_work()[0] == "failed"
    decide(drawn, 7, WEEK_8, "keep")
    assert round_of_work()[0] == "ok"


def test_days_that_do_not_work(drawn):
    cancel(WEEK_7, "2027-05-23")
    sign_in(drawn, COMMISSIONER)
    before = everything_in(RUNNING)
    for week_no, seen, do, first, last, sentence in [
            (7, WEEK_7, "", "", "", "Choose what should happen"),
            (7, WEEK_7, "move", "", "", "Give the first and the last"),
            (7, WEEK_7, "move", "soon", "later", "Give the first and the last"),
            (7, WEEK_7, "move", "2027-06-13", "2027-06-09", "before the first day"),
            (7, WEEK_7, "move", "2027-05-14", "2027-05-15", "after today"),
            (7, WEEK_7, "move", "2027-06-04", "2027-06-09", "is from Mon 31 May to Sun 6 Jun"),
            (7, WEEK_8, "keep", "", "", "The weeks have changed"),                         # an old page
            (8, WEEK_8, "keep", "", "", "The weeks have changed"),                         # this one has its matches
            (6, "2027-05-10", "keep", "", "", "The weeks have changed"),
            (99, WEEK_7, "keep", "", "", "The weeks have changed")]:
        assert sentence in decide(drawn, week_no, seen, do, first, last), sentence
    assert everything_in(RUNNING) == before


def test_a_playoff_round_cannot_jump_over_the_next(drawn, at):
    """The semi-finals lose their matches after the teams are known."""
    cancel(WEEK_7, "2027-05-23")
    sign_in(drawn, COMMISSIONER)
    decide(drawn, 7, WEEK_7, "keep")
    finish("2027-05-10", "2027-05-16")
    db.query("UPDATE pro_series SET wins_a = 0, wins_b = 0 WHERE match_date BETWEEN '2027-05-14' AND '2027-05-16'")
    at("2027-05-24T00:30:00")                            # Monday morning in Korea: week 8 has begun
    assert round_of_work()[0] == "ok" and matchups.playoffs_are_set(RUNNING)
    cancel(WEEK_9)
    at("2027-05-24T01:00:00")
    assert round_of_work()[0] == "failed"
    page = text_of(drawn.get(PAGE))
    assert "Week 9 has no matches any more" in page and "It has to stay between the weeks before and after it." in page
    decide(drawn, 9, WEEK_9, "move", "2027-06-14", "2027-06-20")
    assert round_of_work()[0] == "ok" and calendar()[-1] == (9, "Week 9", "playoff", "2027-06-14", "2027-06-20")
    # The commissioner typed one more week. The final can't go behind that one.
    leagues.add_week(RUNNING, "", "2027-06-23", "2027-06-27", "2027-05-24T01:00:00Z")
    before = calendar()
    said = decide(drawn, 9, "2027-06-14", "move", "2027-07-01", "2027-07-04")
    assert "this week can't move past Week 10 any more" in said and calendar() == before


# ── Leagues side by side ─────────────────────────────────────────────────────

def test_one_leagues_open_question_does_not_hold_up_another(client, set_clock):
    """Leagues 2 and 3 have lost the same week. Only league 2 decides, and then it goes on without league 3."""
    set_clock(2027, 4, 8, 12, 0)
    for day in ("2027-04-07", "2027-04-14", "2027-04-21", "2027-04-28"):
        helpers.fixture(day)
    db.query("DELETE FROM matchups WHERE league_id IN (2, 3)")
    for league_id in (2, 3):
        rules = helpers.rules.for_day(league_id, "9999-12-31")
        rules["playoffs"]["teams"] = 0
        helpers.set_rules(league_id, rules)
        helpers.roster(league_id, league_id * 100, Mid="Chovy")
    jobs.run("league_work")
    cancel("2027-04-19", "2027-04-25")
    status, said = round_of_work()
    assert status == "failed" and said.count("Week 3 has matchups but no matches any more") == 2

    sign_in(client, COMMISSIONER)
    client.post("/l/2/manage/weeks/3/days", data={"do": "keep", "seen_from": "2027-04-19"})
    status, said = round_of_work()
    assert said.count("Week 3 has matchups") == 1 and "League3" in said and "League2" not in said
    assert db.one("SELECT COUNT(*) FROM league_log WHERE league_id = 3 AND action = 'week_settled'")[0] == 0
    # The rest of the work of league 3 goes on too: a week that is over closes.
    db.query("UPDATE pro_series SET state = 'finished' WHERE match_date = '2027-04-07'")
    set_clock(2027, 4, 12, 12, 0)
    jobs.run("league_work")
    assert db.one("SELECT finalised_at FROM fantasy_weeks WHERE league_id = 3 AND week_no = 1")[0]


# ── Who may ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("league_id, runs_it", [(RUNNING, COMMISSIONER), (EMPTY, NEW_COMMISSIONER), (FINISHED, COMMISSIONER)])
def test_only_who_runs_the_league_decides(drawn, league_id, runs_it):
    cancel(WEEK_7, "2027-05-23")
    before = everything_in(league_id)
    form = {"do": "keep", "seen_from": WEEK_7}
    address = f"/l/{league_id}/manage/weeks/7/days"
    assert drawn.post(address, data=form).status_code == 302 and everything_in(league_id) == before    # to the sign-in page
    for user_id in (MANAGER, WATCHER, STRANGER, SITE_ADMIN):
        sign_in(drawn, user_id)
        assert drawn.post(address, data=form).status_code in (403, 404, 409)
        assert everything_in(league_id) == before
    sign_in(drawn, runs_it)
    assert drawn.get(f"/l/{league_id}/manage/weeks").status_code == 200
    answer = drawn.post(address, data=form)
    assert answer.status_code == (409 if league_id == FINISHED else 302)
    assert (everything_in(league_id) == before) == (league_id == FINISHED or league_id == EMPTY)


# ── Said twice, and said right ───────────────────────────────────────────────

def test_the_same_answer_twice_counts_once(drawn):
    """A second click on Save must not tell everybody again."""
    cancel(WEEK_7, "2027-05-23")
    sign_in(drawn, COMMISSIONER)
    decide(drawn, 7, WEEK_7, "keep")
    before = everything_in(RUNNING)
    assert "The weeks have changed" in decide(drawn, 7, WEEK_7, "keep")
    assert everything_in(RUNNING) == before


def test_a_typed_week_that_never_had_matches_has_not_lost_them(drawn):
    leagues.add_week(RUNNING, "", "2027-06-09", "2027-06-13", "2027-05-14T17:40:00Z")
    sign_in(drawn, COMMISSIONER)
    said = decide(drawn, 10, "2027-06-09", "move", "2027-06-10", "2027-06-14")
    assert "Week 10 has new days: Thu 10 Jun to Mon 14 Jun." in said and "Week 10 has no matches any more" not in said
