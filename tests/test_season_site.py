"""Is the realistic site of tests/season_2027.py what it says it is? And does every page open on it?"""

import pytest

from database import connection as db
from services import matchups, rosters, scoring, weeks
from tests import season_2027, website
from tests.season_2027 import EMPTY, FINISHED, RUNNING


def count(sql, *args):
    return db.one(sql, args)[0]


def test_the_running_league(season):
    assert [bool(row["finalised_at"]) for row in db.query(
        "SELECT finalised_at FROM fantasy_weeks WHERE league_id = 2 ORDER BY week_no")] == [True] * 5 + [False] * 4
    assert count("SELECT COUNT(*) FROM matchups WHERE league_id = 2 AND is_final = 1") == 20
    assert count("SELECT COUNT(*) FROM pro_series WHERE match_date BETWEEN '2027-05-10' AND '2027-05-16' AND state = 'finished'") == 6
    assert count("SELECT COUNT(*) FROM pro_series WHERE match_date BETWEEN '2027-05-10' AND '2027-05-16'") == 10
    week = db.one("SELECT * FROM fantasy_weeks WHERE league_id = 2 AND week_no = 6")
    now = season_2027.NOW["friday"]
    assert weeks.state(week, now, "2027-05-15", "2027-05-12T08:00:00Z") == "in play" and week["locks_at"] < now
    assert len(rosters.on_day(RUNNING, "2027-05-14")) == 8 * 6
    table = matchups.standings(RUNNING)
    assert len(table) == 8 and table[0]["won"] > table[-1]["won"]


def test_tuesday_is_before_the_lock(season_tuesday):
    now = season_2027.NOW["tuesday"]
    week = db.one("SELECT * FROM fantasy_weeks WHERE league_id = 2 AND week_no = 6")
    assert now < week["claims_at"] < week["locks_at"]
    assert count("SELECT COUNT(*) FROM scores WHERE league_id = 2 AND match_date >= '2027-05-10'") == 0
    assert count("SELECT COUNT(*) FROM roster_moves WHERE league_id = 2 AND status = 'waiting'") == 2


def test_the_finished_and_the_empty_league(season):
    champion = count("SELECT champion_team_id FROM leagues WHERE id = ? AND status = 'complete'", FINISHED)
    assert champion == count("SELECT winner_team_id FROM matchups WHERE league_id = 1 AND week_no = 9")
    assert count("SELECT COUNT(*) FROM matchups WHERE league_id = 1 AND is_final = 0") == 0
    assert count("SELECT COUNT(*) FROM fantasy_teams WHERE league_id = ?", EMPTY) == 0
    assert count("SELECT COUNT(*) FROM fantasy_weeks WHERE league_id = ?", EMPTY) == 0
    assert count("SELECT previous_league_id FROM leagues WHERE id = ?", RUNNING) == FINISHED


def test_the_stored_scores_can_be_made_again(season):
    """The fixture has to be a site that the real code could have made."""
    before = [tuple(row) for row in db.query("SELECT * FROM scores WHERE league_id = 2 ORDER BY 2, 3, 4")]
    for day in {row[1] for row in before}:
        scoring.score_day(RUNNING, day)
    assert [tuple(row) for row in db.query("SELECT * FROM scores WHERE league_id = 2 ORDER BY 2, 3, 4")] == before
    assert db.query("PRAGMA foreign_key_check") == []


@pytest.mark.parametrize("league_id, people", [
    (FINISHED, (website.COMMISSIONER, website.MANAGER, website.WATCHER)),
    (RUNNING, (website.COMMISSIONER, website.MANAGER, website.WATCHER)), (EMPTY, (website.NEW_COMMISSIONER,))])
def test_every_page_opens_for_everybody(season_app, league_id, people):
    for user_id in people:
        assert website.leaks_and_crashes(season_app, league_id, user_id) == []
