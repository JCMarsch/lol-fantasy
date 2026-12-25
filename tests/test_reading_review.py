"""Cases that a second reader of the week, table, fixtures and pro matches pages thought of. Each one was wrong
once, or was not tested by name."""

from datetime import timedelta

import pytest

from database import connection as db
from services import matchups, rules, week_facts
from tests.helpers import fixture, roster, set_rules, swap
from tests.league_maker import (LEAGUE, by_strength, champion, give_points, make_league_of, match_day, monday_of, play,
                                playoff_rows)
from tests.test_week_page import (ALEX, EMPTY, FINISHED, NEWCOMER, PRIYA, RUNNING, STRANGER, WATCHER, big, read,
                                  seven)  # noqa: F401  seven is a fixture
from tests.website import sign_in


# ── The table ────────────────────────────────────────────────────────────────

def test_points_of_a_bye_week_do_not_stand_in_the_table(seven):
    """Three teams, three weeks: everybody won one, lost one and had one bye. The page says that a bye does not
    count and that points decide, so the points on the page have to be in the order of the table."""
    make_league_of(3)
    for week_no in (1, 2, 3):
        pair = db.one("SELECT * FROM matchups WHERE league_id = 7 AND week_no = ?", (week_no,))
        bye = ({700, 701, 702} - {pair["home_team_id"], pair["away_team_id"]}).pop()
        winner = {700: 701, 701: 702, 702: 700}[bye]                             # in a circle, everybody wins once
        loser = ({700, 701, 702} - {bye, winner}).pop()
        play(week_no, {winner: 100 + winner - 700, loser: 50, bye: 900 if bye == 700 else 0})
    table = matchups.standings(LEAGUE)
    assert [team["won"] for team in table] == [1, 1, 1]
    assert [team["points"] for team in table] == sorted((team["points"] for team in table), reverse=True) == [152, 151, 150]


def test_a_hundredth_of_a_point_still_decides(site):
    """300.01 against 300.00 is not level, although the averages look the same with two figures."""
    make_league_of(4, number_of_weeks=3)
    for week_no in (1, 2, 3):
        play(week_no, {})                                                        # nobody scores: all draws
    give_points(1, {702: 0.01})
    matchups.write_results(LEAGUE, match_day(1))
    db.query("UPDATE matchups SET winner_team_id = NULL WHERE league_id = 7")    # only the points differ
    table = matchups.standings(LEAGUE)
    assert table[0]["team_id"] == 702 and [team["place"] for team in table] == [1, 2, 2, 2]


# ── Matches that are over but not counted yet ────────────────────────────────

def a_match_without_statistics(set_clock):
    """Wednesday evening: the match of Chovy is over, and its statistics have not arrived."""
    make_league_of(2)
    roster(LEAGUE, 700, day="2027-04-01", Mid="Chovy")
    set_clock(2027, 4, 7, 20)
    db.query("UPDATE pro_series SET state = 'finished', wins_a = 2 WHERE competition_id = 2 AND match_date = ?", (match_day(1),))


def test_a_match_without_statistics_can_still_change_the_result(seven, set_clock):
    a_match_without_statistics(set_clock)
    headline, more = big(seven, 700, "/l/7/")
    assert "nobody left" not in headline and "change nothing" not in more
    assert more == "Chovy started Wed 09:00. That match is not counted yet. Manager 701 has nobody left."
    text = read(seven, 700, "/l/7/")
    assert "Did not play" not in text


def test_nobody_did_not_play_before_the_statistics_are_in(seven, set_clock):
    a_match_without_statistics(set_clock)
    set_clock(2027, 4, 12, 9)
    text = read(seven, 700, "/l/7/week/1")
    assert "Provisional" in text and "Did not play" not in text and "Chovy Waiting" in text and "Not counted yet: v T1" in text


def test_after_a_swap_each_player_waits_only_for_his_own_days(site):
    """Ruler goes on Thursday and Peyz comes. Ruler has Wednesday's match for this team, Peyz has Friday's."""
    make_league_of(2, lock={"mode": "day"}, waivers={"mode": "rolling"})
    fixture("2027-04-09")
    roster(LEAGUE, 700, day="2027-04-01", ADC="Ruler")
    swap(LEAGUE, 700, "Ruler", "Peyz", "2027-04-08")
    facts = week_facts.season(LEAGUE, "2027-04-07T06:00:00Z")
    week = facts["weeks"][0]
    slot = next(one for one in week_facts.line_ups(facts, week)[700] if one["slot"] == "ADC")
    assert [(player["name"], [match["match_date"] for match in player["upcoming"]]) for player in slot["players"]] == [
        ("Ruler", ["2027-04-07"]), ("Peyz", ["2027-04-09"])]


# ── Sentences ────────────────────────────────────────────────────────────────

def test_the_best_of_the_table_skip_the_first_round_and_are_not_out(seven, set_clock):
    make_league_of(6, playoffs=6)
    for week_no in range(1, 7):
        play(week_no, by_strength(6))
    set_clock(2027, 5, 18, 9)                                                    # Tuesday of the quarter-finals
    text = read(seven, 700, "/l/7/")
    assert "Your season ended" not in text and "You are not in" not in text
    assert "You go straight to the semi-finals" in text
    ahead = read(seven, 700, "/l/7/week/8")                                      # they are in it, their opponent is not known
    assert "Nobody knows yet who you play in the semi-finals" in ahead
    play(7, by_strength(6))
    assert big(seven, 705, "/l/7/week/7")[0] == "You lost by 30.0"
    assert "You are not in the semi-finals" in read(seven, 705, "/l/7/week/8")


def test_teams_that_scored_nothing_are_counted_too(seven):
    make_league_of(4)
    play(1, {700: 100, 701: 90})
    assert "Your score would have beaten both teams you did not play." in read(seven, 700, "/l/7/week/1")


def test_two_managers_with_one_name(seven, set_clock):
    make_league_of(3, points=True)
    db.query("UPDATE users SET display_name = 'Sam' WHERE id IN (701, 702)")
    play(1, {700: 10, 701: 90, 702: 20})
    set_clock(2027, 4, 13, 9)
    assert "Team 701 scored the most, 90.0." in read(seven, 700, "/l/7/fixtures?view=results")
    assert "80.0 behind Team 701 and" not in read(seven, 702, "/l/7/table")
    assert "70.0 behind Team 701" in read(seven, 702, "/l/7/table")


def test_a_manager_who_calls_themselves_you(seven, set_clock):
    make_league_of(2)
    db.query("UPDATE users SET display_name = 'You' WHERE id = 701")
    play(1, {700: 10, 701: 90})
    assert big(seven, 700, "/l/7/week/1")[0] == "You lost by 80.0"
    assert "Team 701 Nobody runs it" not in read(seven, 700, "/l/7/table")       # they do have a manager
    facts = week_facts.season(LEAGUE, "2027-04-13T09:00:00Z")
    assert [row["who"] for row in facts["table"]] == ["Team 701", "Manager 700"]


# ── The calendar changes ─────────────────────────────────────────────────────

def add_week(number):
    first = monday_of(number)
    db.query("INSERT INTO fantasy_weeks (league_id, week_no, label, starts_on, ends_on) VALUES (7, ?, ?, ?, ?)",
             (number, f"Week {number}", str(first), str(first + timedelta(days=6))))


def test_playoffs_that_come_into_the_calendar_late_have_teams_at_once(site, set_clock):
    make_league_of(4, playoffs=0, number_of_weeks=3)
    for week_no in (1, 2, 3):
        play(week_no, by_strength(4))
    set_rules(LEAGUE, rules.make(playoffs={"teams": 2}, trades={"veto_votes": 0}))
    set_clock(2027, 4, 26, 9)
    add_week(4)
    matchups.draw(LEAGUE)
    assert playoff_rows() == [(700, 701, None)]


@pytest.mark.parametrize("now", [(2027, 5, 24, 9), (2027, 5, 26, 9)])            # Monday, and after the first match
def test_new_weeks_in_the_calendar_do_not_break_playoffs_that_have_begun(seven, set_clock, now):
    make_league_of(4, playoffs=4)
    for week_no in range(1, 8):
        play(week_no, by_strength(4))
    set_clock(*now)
    before = [tuple(row) for row in db.query("SELECT * FROM matchups WHERE league_id = 7 ORDER BY id")]
    add_week(10)
    matchups.draw(LEAGUE)
    assert [tuple(row) for row in db.query("SELECT * FROM matchups WHERE league_id = 7 ORDER BY id")] == before
    text = read(seven, 700, "/l/7/fixtures")
    assert "Semi-finals, week 8" in text and "Final, week 9" in text and "The season ends before this week." in text
    assert "There are no matchups this week." in read(seven, 700, "/l/7/week/10")
    play(8, by_strength(4))
    play(9, by_strength(4))
    assert champion() == 700
    assert "You won the league" in read(seven, 700, "/l/7/")


# ── Who may see it ───────────────────────────────────────────────────────────

def test_who_may_see_one_series(season_app):
    client = season_app.test_client()
    number = {year: db.one("SELECT id FROM pro_series WHERE competition_id = ?", (year,))["id"] for year in (1, 2)}
    assert client.get(f"/l/2/matches/{number[2]}").status_code == 302
    for user, league, status in ((STRANGER, RUNNING, 404), (NEWCOMER, RUNNING, 404), (NEWCOMER, EMPTY, 200),
                                 (ALEX, RUNNING, 200), (PRIYA, RUNNING, 200), (WATCHER, RUNNING, 200),
                                 (ALEX, FINISHED, 200), (PRIYA, FINISHED, 200), (WATCHER, FINISHED, 200)):
        sign_in(client, user)
        assert client.get(f"/l/{league}/matches/{number[1 if league == FINISHED else 2]}").status_code == status, (user, league)


def test_a_member_without_a_team_cannot_change_the_playoffs(season_app):
    client = season_app.test_client()
    sign_in(client, WATCHER)
    assert client.post("/l/2/fixtures/seats").status_code == 403
