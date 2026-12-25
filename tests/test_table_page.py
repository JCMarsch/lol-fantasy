"""The league table, the table as projected, the fixtures and the way through the playoffs, on the real website."""

import re

import pytest

from database import connection as db
from services import matchups
from tests.league_maker import LEAGUE, by_strength, champion, give_points, make_league_of, match_day, play
from tests.test_week_page import (ALEX, EMPTY, FINISHED, NEWCOMER, PRIYA, RUNNING, STRANGER, WATCHER, read, seven,
                                  words)  # noqa: F401  seven is a fixture
from tests.website import sign_in

PAGES = ["/table", "/table?as=projected", "/fixtures", "/fixtures?view=results"]


@pytest.mark.parametrize("address", PAGES)
def test_everybody_in_the_league_and_nobody_else(season_app, address):
    client = season_app.test_client()
    assert client.get(f"/l/{RUNNING}{address}").status_code == 302
    for user, league, status in ((STRANGER, RUNNING, 404), (NEWCOMER, RUNNING, 404), (NEWCOMER, EMPTY, 200),
                                 (ALEX, RUNNING, 200), (PRIYA, RUNNING, 200), (WATCHER, RUNNING, 200),
                                 (ALEX, FINISHED, 200), (PRIYA, FINISHED, 200), (WATCHER, FINISHED, 200)):
        sign_in(client, user)
        assert client.get(f"/l/{league}{address}").status_code == status, (user, league)


def order(text):
    """The numbers of the teams 700, 701, ... in the order of the table."""
    return re.findall(r"Team (7\d\d) Manager|Team (7\d\d) You", text)


# ── The table ────────────────────────────────────────────────────────────────

def test_the_table_of_a_running_season(season_app):
    client = season_app.test_client()
    text = read(client, ALEX, "/l/2/table")
    assert "You're 1st, in the playoff places" in text
    assert "Playoff line: the top 4 go through after week 7" in text
    assert "Table after week 5. Wins come first, then points." in text
    assert "Callum traded Viper to Meera for Smash" in text
    assert "Baron Nashor's Accountants leads the table" in read(client, WATCHER, "/l/2/table")


def test_the_table_as_projected_adds_this_week(season_app):
    client = season_app.test_client()
    now, then = read(client, PRIYA, "/l/2/table"), read(client, PRIYA, "/l/2/table?as=projected")
    assert "You're 2nd, in the playoff places" in now and "3–2" in now
    assert "You'd be 2nd, in the playoff places, if week 6 ends as projected" in then and "4–2" in then
    assert re.search(r"3 up 2\b.*Smite Club", then)                              # Callum goes up from 5th to 3rd


def test_what_this_week_is_worth(seven, set_clock):
    """The sentence and the table have to agree: win, and the table with your win says the same place."""
    make_league_of(4, playoffs=2, number_of_weeks=5)
    play(1, by_strength(4))
    set_clock(2027, 4, 13, 9)
    text = read(seven, 703, "/l/7/table")
    found = re.search(r"beat (Manager \d+) and you'd be (\d)\w\w, lose and you'd be (\d)\w\w\.", text)
    assert found and int(found[2]) < int(found[3])


def test_a_finished_season(season_app):
    client = season_app.test_client()
    text = read(client, ALEX, "/l/1/table?as=projected")                         # nothing left to project
    assert "Tom won the league You finished 3rd." in text and "As projected" not in text
    assert "You won the league" in read(client, 4, "/l/1/table")


def test_an_empty_league(season_app):
    client = season_app.test_client()
    assert "No teams yet" in read(client, NEWCOMER, "/l/3/table")
    assert "No weeks yet" in read(client, NEWCOMER, "/l/3/fixtures")


def test_before_the_first_result(seven):
    make_league_of(5, playoffs=4)
    text = read(seven, 700, "/l/7/table")
    assert "All level before the first result" in text
    assert "Manager 701 next" in read(seven, 700, "/l/7/fixtures") or "next, from Wed 7 Apr." in read(seven, 700, "/l/7/fixtures")


def test_a_league_without_matchups(seven, set_clock):
    make_league_of(5, points=True)
    play(1, by_strength(5))
    set_clock(2027, 4, 13, 9)
    text = read(seven, 702, "/l/7/table")
    assert "You're 3rd of 5 10.0 behind Manager 701 and 10.0 ahead of Manager 703." in text
    assert "The most points over the whole season wins." in text
    assert "W–L" not in text and "Playoff line" not in text
    assert "You'd be 3rd if week 2 ends as projected" in read(seven, 702, "/l/7/table?as=projected")
    fixtures = read(seven, 702, "/l/7/fixtures?view=results")
    assert "Manager 700 scored the most, 200.0." in fixtures and "Week 1 180.0" in fixtures


def test_a_draw_and_a_bye_week(seven):
    """An odd number of teams has byes, so the average decides and stands in the table."""
    make_league_of(3)
    play(1, {700: 50, 701: 50, 702: 50})
    text = read(seven, 700, "/l/7/table")
    assert "W–L–D" in text and "Average" in text and "0–0–1" in text
    assert "has a bye." in read(seven, 700, "/l/7/fixtures?view=results") or "You have a bye." in read(seven, 700, "/l/7/fixtures?view=results")


@pytest.mark.parametrize("teams", [2, 3, 5, 8, 13])
@pytest.mark.parametrize("points", [False, True])
def test_any_number_of_teams(seven, set_clock, teams, points):
    make_league_of(teams, playoffs=0 if points else 8, points=points)
    play(1, by_strength(teams))
    set_clock(2027, 4, 14, 9)
    for user in (700, 700 + teams - 1):
        for address in PAGES:
            read(seven, user, f"/l/7{address}")
    assert len(order(read(seven, 700, "/l/7/table").split("Week 2")[0])) == teams


# ── The fixtures and the playoffs ────────────────────────────────────────────

def test_the_fixtures_of_a_running_season(season_app):
    client = season_app.test_client()
    text = read(client, ALEX, "/l/2/fixtures")
    assert "Tom now. Priya next, from Wed 19 May." in text
    assert "Semi-finals, week 8" in text and "1st after week 7 against 4th after week 7" in text
    assert "Final, week 9" in text and "Winner of 1st v 4th against Winner of 2nd v 3rd" in text
    assert "Week 5 v Meera Won 612.3–477.9" in text and "Week 7 v Priya Starts Wed 19 May" in text
    results = read(client, ALEX, "/l/2/fixtures?view=results")
    assert results.index("Week 5") < results.index("Week 4") < results.index("Week 1")


@pytest.mark.parametrize("playoffs", [2, 3, 4, 5, 6, 7, 8])
def test_the_bracket_shows_who_comes_before_anybody_is_known(seven, playoffs):
    make_league_of(8, playoffs=playoffs)
    text = read(seven, 700, "/l/7/fixtures")
    for seed in range(1, playoffs + 1):
        assert text.count(f"{seed}{['st', 'nd', 'rd'][seed - 1] if seed < 4 else 'th'} after week") == 1
    assert "Not known yet" not in text


def test_the_winners_stand_in_the_final(seven, set_clock):
    make_league_of(4, playoffs=4, number_of_weeks=4)
    for week_no in (1, 2, 3):
        play(week_no, by_strength(4))
    set_clock(2027, 4, 27, 9)
    text = read(seven, 702, "/l/7/fixtures")
    assert "Team 700 Manager 700 against Team 701 Manager 701" in text
    assert "You finished 3rd, in the playoffs The playoffs decide the rest." in read(seven, 702, "/l/7/table")
    play(4, by_strength(4))
    assert champion() == 700 and "Manager 700 won the league" in read(seven, 702, "/l/7/table")


def change_a_semi_final_too_late(set_clock):
    make_league_of(4, playoffs=4, number_of_weeks=4)
    for week_no in (1, 2, 3):
        play(week_no, by_strength(4))
    set_clock(2027, 4, 29, 9)                                                    # the final has begun
    give_points(3, {703: 500})
    matchups.write_results(LEAGUE, match_day(3))


def test_only_the_commissioner_can_change_a_round_that_has_begun(seven, set_clock):
    change_a_semi_final_too_late(set_clock)
    final = "SELECT home_team_id, away_team_id FROM matchups WHERE league_id = 7 AND week_no = 4"
    assert "A corrected result changes the playoffs" not in read(seven, 701, "/l/7/fixtures")
    assert seven.post("/l/7/fixtures/seats").status_code == 403                  # 701 is a manager
    sign_in(seven, STRANGER)
    assert seven.post("/l/7/fixtures/seats").status_code == 404
    assert tuple(db.one(final)) == (700, 701)

    assert "Final: Team 700 plays, but after the correction it should be Team 703." in read(seven, 700, "/l/7/fixtures")
    answer = seven.post("/l/7/fixtures/seats", follow_redirects=True)
    assert "The playoffs were changed." in words(answer.get_data(as_text=True))
    assert tuple(db.one(final)) == (703, 701)
    assert "There was nothing to change." in words(seven.post("/l/7/fixtures/seats", follow_redirects=True).get_data(as_text=True))


def test_a_finished_league_changes_nothing(season_app):
    client = season_app.test_client()
    sign_in(client, ALEX)
    assert client.post("/l/1/fixtures/seats").status_code == 409


def test_the_form_needs_its_token(app, set_clock):
    set_clock(2027, 4, 1, 10)
    change_a_semi_final_too_late(set_clock)
    app.config["WTF_CSRF_ENABLED"] = True
    client = app.test_client()
    sign_in(client, 700)
    assert client.post("/l/7/fixtures/seats").status_code == 400
    page = client.get("/l/7/fixtures").get_data(as_text=True)
    token = re.search(r'name="csrf_token" value="([^"]+)"', page)[1]
    assert client.post("/l/7/fixtures/seats", data={"csrf_token": token}).status_code == 302


def test_a_league_that_has_only_just_been_made(client):
    """League 4 has a commissioner and nothing else, not even rules."""
    for address in PAGES + ["/", "/matches"]:
        read(client, NEWCOMER, f"/l/4{address}")
    assert "There was nothing to change." in words(client.post("/l/4/fixtures/seats", follow_redirects=True).get_data(as_text=True))
