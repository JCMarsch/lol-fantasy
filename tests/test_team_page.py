"""My team and somebody else's team, through the real website, in every part of a season."""

import re

import pytest

from database import connection as db
from services import moves, player_facts
from tests.season_2027 import player
from tests.test_moves import change_rules
from tests.test_week_page import (ALEX, EMPTY, FINISHED, NEWCOMER, PRIYA, RUNNING, STRANGER, WATCHER, read)
from tests.website import sign_in


@pytest.mark.parametrize("address", ["/team", "/team/{}01"])
def test_everybody_in_the_league_and_nobody_else(season_app, address):
    client = season_app.test_client()
    assert client.get(f"/l/{RUNNING}{address.format(RUNNING)}").status_code == 302
    for user, league in ((STRANGER, RUNNING), (1, RUNNING), (NEWCOMER, RUNNING), (ALEX, EMPTY)):
        sign_in(client, user)
        assert client.get(f"/l/{league}{address.format(league)}").status_code == 404, (user, league)
    for user, league in ((ALEX, RUNNING), (WATCHER, RUNNING), (ALEX, FINISHED), (WATCHER, FINISHED)):
        sign_in(client, user)
        assert client.get(f"/l/{league}{address.format(league)}").status_code == 200, (user, league)


def test_teams_of_other_leagues_do_not_exist(season_app):
    client = season_app.test_client()
    sign_in(client, ALEX)
    assert client.get("/l/2/team/101").status_code == 404 and client.get("/l/2/team/9999").status_code == 404
    answer = client.get("/l/2/team/200")
    assert answer.status_code == 302 and answer.location.endswith("/l/2/team")


def test_without_a_team(season_app):
    client = season_app.test_client()
    text = read(client, WATCHER, "/l/2/team")
    assert "You have no team in this league" in text and "Faker It Till You Make It" in text
    assert "You have no team in this league" in read(client, NEWCOMER, "/l/3/team")


def test_my_team_while_the_week_is_played(season_app):
    text = read(season_app.test_client(), ALEX, "/l/2/team")
    assert "Your week 6 line-up is fixed" in text and "Locked until Sun 16 May, 23:00" in text
    assert "Better than Bluffing in week 7" in text and "Namgung" in text
    assert "Trade offer from Elder Drake Appreciation Society" in text and "Change name or colour" in text and "Choose your crest" in text


def test_the_cards_say_what_the_matchup_says(season_app):
    """The six numbers add up to the total of the week, and that is what is stored."""
    client = season_app.test_client()
    sign_in(client, ALEX)
    page = client.get("/l/2/team").get_data(as_text=True)
    cards = [float(number) for number in re.findall(r'<strong class="card-num">([\d.]+)', page)]
    total = db.one("SELECT SUM(points) AS n FROM scores WHERE league_id = 2 AND match_date >= '2027-05-10' AND fantasy_team_id = 200")["n"]
    assert len(cards) == 6 and sum(cards) == pytest.approx(total, abs=.3)
    assert f"Week 6 so far {total:.1f}" in read(client, ALEX, "/l/2/team")


def test_while_rosters_are_open(season_app, season_tuesday):
    client = season_app.test_client()
    text = read(client, ALEX, "/l/2/team")
    assert "Support could be stronger" in text and "Line-ups lock Tue 11 May, 23:00" in text
    assert "projected for week 6" in text or "projected for Week 6" in text or "in week 6" in text
    assert "Claim for Duro" in text and "Bluffing would go" in text


def test_the_button_on_the_suggestion_leads_to_that_move(season_app):
    client = season_app.test_client()
    sign_in(client, ALEX)
    page = client.get("/l/2/team").get_data(as_text=True)
    add, drop = moves.item_code(player("Namgung")), moves.item_code(player("Bluffing"))
    link = f"/l/2/moves/new?add={add}&amp;drop={drop}"
    assert link in page and client.get(link.replace("&amp;", "&")).status_code == 200


def test_somebody_who_is_not_playing_comes_first(season_app, season_tuesday):
    db.query("UPDATE competition_players SET active = 0 WHERE player_id = ?", (player("Ruler")[1],))
    ruler = player_facts.board(2, "2027-05-11T18:00:00Z", 200)["people"][player("Ruler")]
    assert not ruler["in_pool"] and ruler["upcoming"] == []
    assert "Ruler isn't playing" in read(season_app.test_client(), ALEX, "/l/2/team")


def test_an_empty_place_comes_first(season_app, season_tuesday):
    db.query("DELETE FROM roster_moves WHERE league_id = 2")
    db.query("UPDATE roster_spots SET to_date = '2027-05-09' WHERE league_id = 2 AND player_id = ? AND to_date IS NULL",
             (player("Ruler")[1],))
    text = read(season_app.test_client(), ALEX, "/l/2/team")
    assert "Bot is empty" in text and "Find somebody" in text


def test_somebody_elses_team(season_app):
    client = season_app.test_client()
    sign_in(client, ALEX)
    page = client.get("/l/2/team/201").get_data(as_text=True)
    assert "/l/2/trades/new?with=201" in page and "players?for=" not in page and "Change name" not in page
    sign_in(client, PRIYA)
    page = client.get("/l/2/team/200").get_data(as_text=True)
    assert "Claim for Duro" not in page and "Move for Duro" not in page          # what you ask for is your own business
    sign_in(client, WATCHER)
    assert "/trades/new" not in client.get("/l/2/team/201").get_data(as_text=True)


def test_a_league_without_trades(season_app):
    change_rules(trades={"veto": "no_trades"})
    client = season_app.test_client()
    sign_in(client, ALEX)
    for address in ("/l/2/team/201", f"/l/2/players/{player('Faker')[1]}"):
        assert "/trades/new" not in client.get(address).get_data(as_text=True)


def test_a_finished_season(season_app):
    client = season_app.test_client()
    text = read(client, ALEX, "/l/1/team")
    assert "The season is over" in text and re.search(r"You (won the league|finished \d\w\w)", text)
    total = db.one("SELECT SUM(points) AS n FROM scores WHERE league_id = 1 AND fantasy_team_id = 100")["n"]
    assert f"Points in the season {total:.1f}" in text and "Swap" not in text


def test_the_season_so_far(season_app):
    text = read(season_app.test_client(), ALEX, "/l/2/team")
    row = db.one("""SELECT SUM(points) AS n FROM scores s JOIN fantasy_weeks w ON w.league_id = s.league_id
                    AND s.match_date BETWEEN w.starts_on AND w.ends_on
                    WHERE s.league_id = 2 AND w.week_no = 1 AND s.fantasy_team_id = 200""")
    assert f"{row['n']:.1f}" in text and "5 won, 0 lost" in text


def test_a_season_without_weeks(season_app):
    db.query("UPDATE leagues SET status = 'active' WHERE id = 3")
    db.query("INSERT INTO fantasy_teams (id, league_id, name) VALUES (300, 3, 'First of all')")
    db.query("UPDATE league_members SET fantasy_team_id = 300 WHERE league_id = 3")
    client = season_app.test_client()
    for address in ("/team", "/players", "/moves"):
        assert read(client, NEWCOMER, f"/l/3{address}")
    db.query("UPDATE leagues SET status = 'setup' WHERE id = 3")
    assert "0 of 6 picked" in read(client, NEWCOMER, "/l/3/team")
    db.query("DELETE FROM league_rules WHERE league_id = 3")
    assert "has not set the rules yet" in read(client, NEWCOMER, "/l/3/team")


def test_a_week_begins_on_the_same_day_as_on_the_fixtures_page(season_app):
    client = season_app.test_client()
    assert "From Wed 19 May" in read(client, ALEX, "/l/2/team") and "Wed 19 May" in read(client, ALEX, "/l/2/fixtures")
