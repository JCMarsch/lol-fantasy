"""Old links and bookmarks from the 2026 app: each has to end on the page that has taken its place."""

import pytest

from database import connection as db
from tests.season_2027 import pro_team_item
from tests.season_2027 import player as player_item
from tests.website import COMMISSIONER, MANAGER, SITE_ADMIN, WATCHER, sign_in

ALEX, PRIYA, NOBODY, NEWCOMER = 2, 3, 91, 92

# (what the old app called it, where it leads for Alex, who runs leagues 1 and 2. League 2 is the running one)
PAGES = [
    ("/account", "/me"),
    ("/notifications", "/inbox"),
    ("/my-team", "/l/2/team"),
    ("/current-matchup", "/l/2/"),
    ("/scores?date=2026-04-01", "/l/2/"),
    ("/schedule", "/l/2/fixtures"),
    ("/playoffs", "/l/2/fixtures"),
    ("/power-rankings?week=3", "/l/2/table"),
    ("/recap", "/l/2/table"),
    ("/lck", "/l/2/matches"),
    ("/lck/schedule", "/l/2/matches"),
    ("/lck/standings", "/l/2/matches"),
    ("/waivers", "/l/2/moves"),
    ("/trades", "/l/2/moves"),
    ("/trades/offer", "/l/2/trades/new"),
    ("/trades/offer?team_id=203", "/l/2/trades/new?with=203"),
    ("/draft", "/l/2/draft"),
    ("/draft/queue", "/l/2/draft"),
    ("/draft/recap", "/l/2/draft"),
    ("/players", "/l/2/players"),
    ("/players?role=Mid&split=x", "/l/2/players?role=Mid"),
    ("/admin", "/l/2/manage/"),
    ("/admin/settings", "/l/2/manage/"),
    ("/admin/league-settings", "/l/2/manage/rules"),
    ("/draft/setup", "/l/2/manage/date"),
    # about one thing: the first league that has it
    ("/matchup/1000", "/l/1/week/1/1000"),
    ("/matchup/2001", "/l/2/week/1/2001"),
    ("/matchup/77", "/l/2/"),
    ("/trades/2001", "/l/2/trades/2001"),
    ("/trades/77", "/l/2/moves"),
    ("/player/nobody%20at%20all", "/l/2/players?q=nobody+at+all&who=all"),
    ("/pro-team/Nobody", "/l/2/players?role=Team&who=all"),
    ("/team/Nobody", "/l/2/table"),
    ("/lck/game/LCK_9_9", "/l/2/matches"),
    ("/lck/game/a/b", "/l/2/matches"),
]


def leads_to(client, address):
    answer = client.get(address)
    assert answer.status_code == 302, address
    return answer.headers["Location"]


@pytest.mark.parametrize("old, new", PAGES)
def test_an_old_address_leads_to_the_new_page(season_app, old, new):
    client = season_app.test_client()
    sign_in(client, ALEX)
    assert leads_to(client, old) == new
    assert client.get(old, follow_redirects=True).status_code == 200


@pytest.mark.parametrize("old", [old for old, _ in PAGES] + ["/team/Alex%27s", "/player/Smash", "/pro-team/T1"])
def test_a_stranger_signs_in_first(season_app, old):
    answer = season_app.test_client().get(old)
    assert answer.status_code == 302 and answer.headers["Location"].startswith("/login?next=/")


def test_names_are_looked_up_in_the_league(season_app):
    client = season_app.test_client()
    sign_in(client, ALEX)
    team = db.one("SELECT name FROM fantasy_teams WHERE league_id = 2 AND id = 203")["name"]
    assert leads_to(client, f"/team/{team}") == "/l/2/team/203"
    assert leads_to(client, f"/team/{team.upper()}") == "/l/2/team/203"
    assert leads_to(client, "/player/smash") == f"/l/2/players/{player_item('Smash')[1]}"
    name = db.one("SELECT name FROM pro_teams WHERE id = 1")["name"]
    assert leads_to(client, f"/pro-team/{name}") == f"/l/2/pro-teams/{pro_team_item(name)[1]}"


def test_of_two_players_with_one_name_the_one_in_the_league_is_meant(season_app):
    db.query("INSERT INTO players (id, name) VALUES (9000, 'Newface')")
    db.query("INSERT INTO players (id, name) VALUES (9001, 'Newface')")
    client = season_app.test_client()
    sign_in(client, ALEX)
    assert leads_to(client, "/player/Newface") == "/l/2/players?q=Newface&who=all"        # neither plays in our leagues
    db.query("INSERT INTO competition_players (competition_id, player_id, pro_team_id, role) VALUES (2, 9001, 1, 'Mid')")
    assert leads_to(client, "/player/Newface") == "/l/2/players/9001"


def test_an_offer_between_two_others_stays_private(season_app):
    client = season_app.test_client()
    sign_in(client, ALEX)
    assert leads_to(client, "/trades/2000") == "/l/2/trades/2000"            # made to Alex
    sign_in(client, PRIYA)
    assert leads_to(client, "/trades/2000") == "/l/2/moves"


def test_without_a_league_the_list_of_leagues_comes(season_app):
    client = season_app.test_client()
    sign_in(client, NOBODY)
    for old, _ in PAGES:
        if old in ("/account", "/notifications"):
            continue
        assert leads_to(client, old) == ("/" if old.startswith(("/admin", "/draft/setup")) else "/leagues"), old
        assert client.get(old, follow_redirects=True).status_code == 200, old


def test_a_league_that_has_only_just_been_made(season_app):
    """No teams, no weeks, no draft yet, and still every old address ends on a page."""
    client = season_app.test_client()
    sign_in(client, NEWCOMER)
    assert leads_to(client, "/trades/offer") == "/l/3/moves"                 # no team, so nothing to offer
    for old, _ in PAGES:
        assert client.get(old, follow_redirects=True).status_code == 200, old


def test_somebody_who_runs_no_league_does_not_end_at_a_closed_door(season_app):
    client = season_app.test_client()
    sign_in(client, PRIYA)
    assert leads_to(client, "/admin") == "/"
    assert client.get("/admin", follow_redirects=True).status_code == 200
    sign_in(client, SITE_ADMIN)
    assert leads_to(client, "/admin/settings") == "/site/"
    assert client.get("/admin", follow_redirects=True).status_code == 200


def test_games_teams_and_trades_that_moved_across_from_2026(app):
    """The migrated season kept its numbers, and the names of its games."""
    client = app.test_client()
    sign_in(client, WATCHER)
    game = db.one("""SELECT g.source_game_id, g.series_id FROM pro_games g JOIN pro_series s ON s.id = g.series_id
                     WHERE g.source = 'legacy' AND s.competition_id = 1 LIMIT 1""")
    assert leads_to(client, f"/lck/game/{game['source_game_id']}") == f"/l/1/matches/{game['series_id']}"
    matchup = db.one("SELECT id, week_no FROM matchups WHERE league_id = 1 LIMIT 1")
    assert leads_to(client, f"/matchup/{matchup['id']}") == f"/l/1/week/{matchup['week_no']}/{matchup["id"]}"
    trade = db.one("SELECT id FROM trades WHERE league_id = 1 AND status = 'completed' LIMIT 1")
    assert leads_to(client, f"/trades/{trade['id']}") == f"/l/1/trades/{trade['id']}"


@pytest.mark.parametrize("user", [COMMISSIONER, MANAGER])
def test_another_league_is_never_reached(app, user):
    """Leagues 2 and 3 have the same pro players, so only what belongs to one league is asked for here."""
    client = app.test_client()
    sign_in(client, user)
    team = db.one("SELECT name FROM fantasy_teams WHERE league_id = 3 LIMIT 1")["name"]
    db.query("UPDATE fantasy_teams SET name = 'Only in three' WHERE league_id = 3 AND name = ?", (team,))
    for old in ("/matchup/3000", "/trades/3000", "/team/Only%20in%20three"):
        assert not leads_to(client, old).startswith("/l/3"), old


def test_a_number_that_is_too_long_is_not_found(season_app):
    client = season_app.test_client()
    sign_in(client, ALEX)
    for old in ("/matchup/" + "9" * 30, "/trades/" + "9" * 30):
        assert client.get(old).status_code == 404


def test_every_file_with_pages_is_there(season_app):
    """The start log named the ones that were still missing. There are none, and a file that goes missing stops the start."""
    import app as app_module
    assert set(app_module.BLUEPRINTS) == set(season_app.blueprints)
