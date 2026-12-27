"""What a page says must be clear by itself: no zeros that mean "not known yet", no name twice, no row that says the wrong thing."""

import re

import pytest

from database import connection as db
from services import leagues
from tests.test_leagues import FRIDAY, fill_up, make, summer, unpublished          # noqa: F401 (two of them are fixtures)
from tests.test_week_page import ALEX, read
from tests.website import sign_in

EVERY_PAGE = ["/", "/team", "/table", "/fixtures", "/players", "/moves", "/trades/new", "/trades/new?with=201", "/history"]


@pytest.fixture
def nothing_known(season_app, season_tuesday):
    """It is Tuesday, rosters are open, and the matches from now on are not published. Results stay."""
    db.query("DELETE FROM pro_series WHERE match_date >= '2027-05-10' AND id NOT IN (SELECT series_id FROM pro_games)")
    return season_app.test_client()


def page_of(client, address):
    sign_in(client, ALEX)
    answer = client.get(f"/l/2{address}")
    assert answer.status_code == 200, address
    return answer.get_data(as_text=True)


# ── A week of which no matches are known ─────────────────────────────────────

def test_nobody_is_projected_nothing_while_no_matches_are_known(nothing_known):
    """Everybody was projected 0.0, on six pages, as if they were all going to play badly."""
    said = read(nothing_known, ALEX, "/l/2/")
    assert "No matches are known for this week yet" in said and "Projected points stand here once" in said
    assert "0.0" not in said and "No match this week" not in said


def test_my_team_shows_points_a_game_until_then(nothing_known):
    page = page_of(nothing_known, "/team")
    numbers = [float(number) for number in re.findall(r'<strong class="card-num">([\d.]+)', page)]
    assert len(numbers) == 6 and min(numbers) > 0
    said = read(nothing_known, ALEX, "/l/2/team")
    assert "You're set for week" in said and "Big numbers are points a game" in said
    assert "isn't playing" not in said and "No match" not in said.replace("No matches", "")


def test_the_players_are_sorted_by_what_is_known(nothing_known):
    said = read(nothing_known, ALEX, "/l/2/players")
    assert "so nobody is projected any points" in said and "Plays in" not in said and "Against yours" not in said


def test_adding_and_trading_without_known_matches(nothing_known):
    free = db.one("""SELECT player_id FROM competition_players WHERE competition_id = 2 AND player_id NOT IN
                     (SELECT player_id FROM roster_spots WHERE league_id = 2 AND player_id IS NOT NULL AND to_date IS NULL)""")["player_id"]
    said = read(nothing_known, ALEX, f"/l/2/moves/new?add=player-{free}")
    assert "Points a game, and the difference" in said and "Projected points in" not in said
    assert "0.0" not in read(nothing_known, ALEX, "/l/2/trades/new?with=201")


# ── Teams that nobody runs ───────────────────────────────────────────────────

def test_a_team_without_a_manager_does_not_say_its_name_twice(season_app):
    name = db.one("SELECT name FROM fantasy_teams WHERE id = 201")["name"]
    db.query("UPDATE league_members SET fantasy_team_id = NULL WHERE league_id = 2 AND fantasy_team_id = 201")
    client = season_app.test_client()
    for address in ("/l/2/table", "/l/2/fixtures", "/l/2/week/6"):
        said = read(client, ALEX, address)
        assert name in said and f"{name} {name}" not in said, address
    assert f"{name} Nobody runs it" in read(client, ALEX, "/l/2/fixtures")


# ── The list before the draft ────────────────────────────────────────────────

def test_the_list_before_the_draft_calls_things_by_their_name(unpublished):          # noqa: F811
    league_id = make()
    fill_up(league_id, 3)
    db.query("UPDATE league_members SET fantasy_team_id = NULL WHERE league_id = ? AND user_id IN (3, 4)", (league_id,))
    lines = {line["title"]: line["say"] for line in leagues.checklist(league_id, FRIDAY)}
    assert lines["Teams"] == "All 4 are in."
    assert lines["Managers"] == "Nobody runs Team 3 and Team 4. They pick by themselves in the draft."
    assert "Add test weeks" in lines["Weeks"]


def test_nothing_is_promised_for_after_a_draft_that_is_over(season_app):
    db.query("DELETE FROM roster_moves WHERE league_id = 2")
    db.query("DELETE FROM trade_items WHERE league_id = 2")
    db.query("DELETE FROM trades WHERE league_id = 2")
    said = read(season_app.test_client(), ALEX, "/l/2/history")
    assert "Every add, drop and trade is listed here." in said


@pytest.mark.parametrize("address", EVERY_PAGE)
def test_no_page_shows_the_code_of_its_template(nothing_known, address):
    """A text inside a macro call printed {{ ... }} once."""
    assert "{{" not in page_of(nothing_known, address)
