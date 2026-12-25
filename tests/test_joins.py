"""Where one part of the site hands over to the next: the setup to the draft, the draft to the season."""

import pytest

from database import connection as db
from database import leagues as store
from database import moves as stored_moves
from database import users
from services import draft, leagues, matchups, rosters, rules
from tests.season_2027 import EMPTY, FINISHED, NOW, RUNNING
from tests.test_leagues import fill_up, make, summer  # noqa: F401
from tests.test_manage import browser  # noqa: F401
from tests.website import COMMISSIONER, sign_in


def start_the_draft(browser, league_id):
    """The Start button of the draft room, as its script presses it."""
    sign_in(browser, COMMISSIONER)
    return browser.post(f"/l/{league_id}/draft/admin/start", json={}, headers={"Accept": "application/json"}).get_json()


# ── From the setup to the draft ──────────────────────────────────────────────

def test_start_in_the_draft_room_leaves_out_weeks_that_were_played_meanwhile(summer, browser, set_clock):
    set_clock(2027, 7, 10, 12)
    league_id = make()
    fill_up(league_id, 3)
    set_clock(2027, 7, 20, 12)                           # the draft is late: one weekend has been played
    answer = start_the_draft(browser, league_id)
    assert answer["ok"] and answer["state"]["status"] == "running"
    assert users.league(league_id)["status"] == "drafting"
    first = store.weeks(league_id)[0]
    assert (first["week_no"], first["starts_on"]) == (1, "2027-07-19")
    assert start_the_draft(browser, league_id)["error"] == "already_started"


def test_start_in_the_draft_room_says_what_the_setup_still_misses(summer, browser, set_clock):
    set_clock(2027, 7, 10, 12)
    league_id = make()                                   # nobody has joined yet
    answer = start_the_draft(browser, league_id)
    assert answer["error"] == "setup" and "at least two teams" in answer["message"]
    assert users.league(league_id)["status"] == "setup"


def test_a_rehearsal_does_not_end_the_setup(summer, browser, set_clock):
    set_clock(2027, 7, 10, 12)
    league_id = make()
    fill_up(league_id, 3)
    sign_in(browser, COMMISSIONER)
    ask = {"Accept": "application/json"}
    practice = browser.post(f"/l/{league_id}/draft/admin/mock", json={}, headers=ask).get_json()["draft"]
    answer = browser.post(f"/l/{league_id}/draft/admin/start?draft={practice}", json={}, headers=ask).get_json()
    assert answer["ok"] and users.league(league_id)["status"] == "setup"
    assert leagues.checklist(league_id, "2027-07-10T12:00:00Z")


# ── From the draft to the season ─────────────────────────────────────────────

def drafted(browser, set_clock, **changes):
    """A league of four in the summer split. The server has drafted for everybody, and the season is on."""
    set_clock(2027, 7, 10, 12)
    league_id = make(**changes)
    fill_up(league_id, 3)
    assert start_the_draft(browser, league_id)["ok"]
    play_the_draft(league_id)
    return league_id


def play_the_draft(league_id):
    """Nobody is there, so the server picks for everybody."""
    draft_id = draft.real_draft(league_id)["id"]
    later = draft.now_ms()
    while draft.real_draft(league_id)["status"] == "running":
        later += 5_000                                   # longer steps would count as "the server was down"
        draft.tick(league_id, draft_id, later)


def pairs(league_id, week_no):
    return [(row["home_team_id"], row["away_team_id"]) for row in db.query(
        "SELECT * FROM matchups WHERE league_id = ? AND week_no = ? ORDER BY id", (league_id, week_no))]


def test_the_last_pick_draws_the_matchups(summer, browser, set_clock):
    league_id = drafted(browser, set_clock)
    assert users.league(league_id)["status"] == "active"
    assert [len(pairs(league_id, week_no)) for week_no in range(1, 6)] == [2, 2, 2, 2, 1]
    assert pairs(league_id, 4) == [(None, None)] * 2     # the semi-finals wait for the table


def test_a_running_table_gets_no_matchups(summer, browser, set_clock):
    league_id = drafted(browser, set_clock, season={"format": "points"}, playoffs={"teams": 0})
    assert users.league(league_id)["status"] == "active" and not store.has_matchups(league_id)


def test_without_enough_weeks_the_draft_still_ends_and_the_history_says_why(summer, browser, set_clock):
    set_clock(2027, 7, 10, 12)
    league_id = make()
    fill_up(league_id, 3)
    assert start_the_draft(browser, league_id)["ok"]
    db.query("DELETE FROM fantasy_weeks WHERE league_id = ? AND week_no > 2", (league_id,))     # the calendar changed
    play_the_draft(league_id)
    assert users.league(league_id)["status"] == "active" and not store.has_matchups(league_id)
    matchups.draw_or_tell(league_id)                     # the second time it is not written again
    said = [line["message"] for line in store.log_lines(league_id) if line["action"] == "no_matchups"]
    assert len(said) == 1 and "The season has 2 weeks and the playoffs alone need 2" in said[0]


def test_a_new_week_gets_matchups_and_the_playoffs_move_to_the_end(summer, browser, set_clock):
    league_id = drafted(browser, set_clock)
    first_weeks = [pairs(league_id, week_no) for week_no in (1, 2, 3)]
    db.query("""INSERT INTO pro_series (competition_id, team_a_id, team_b_id, starts_at, match_date)
                VALUES (3, 1, 2, '2027-08-21T15:00:00Z', '2027-08-21')""")
    leagues.make_weeks(league_id, "2027-07-11T12:00:00Z")
    assert [week["kind"] for week in store.weeks(league_id)] == ["regular"] * 4 + ["playoff"] * 2
    assert [pairs(league_id, week_no) for week_no in (1, 2, 3)] == first_weeks
    assert [len(pairs(league_id, week_no)) for week_no in (4, 5, 6)] == [2, 2, 1]
    leagues.add_week(league_id, "", "2027-08-23", "2027-08-29", "2027-07-11T12:00:00Z")
    assert [len(pairs(league_id, week_no)) for week_no in (4, 5, 6, 7)] == [2, 2, 2, 1]


def test_another_number_of_playoff_teams_draws_the_playoffs_again(summer, browser, set_clock):
    league_id = drafted(browser, set_clock)
    new_rules = rules.for_day(league_id, "9999-12-31")
    new_rules["playoffs"]["teams"] = 2
    leagues.save_settings(league_id, COMMISSIONER, "Nexus Nights", None, new_rules, "2027-07-11", "2027-07-11T12:00:00Z")
    assert [week["kind"] for week in store.weeks(league_id)] == ["regular"] * 4 + ["playoff"]
    assert [len(pairs(league_id, week_no)) for week_no in range(1, 6)] == [2, 2, 2, 2, 1]


def test_the_number_of_playoff_teams_is_fixed_once_they_are_known(summer, browser, set_clock):
    league_id = drafted(browser, set_clock)
    team = users.teams_in(league_id)[0]["id"]
    db.query("UPDATE matchups SET home_team_id = ? WHERE league_id = ? AND week_no = 4 AND home_seed = 1", (team, league_id))
    new_rules = rules.for_day(league_id, "9999-12-31")
    new_rules["playoffs"]["teams"] = 2
    with pytest.raises(leagues.LeagueError, match="known already"):
        leagues.save_settings(league_id, COMMISSIONER, "Nexus Nights", None, new_rules, "2027-07-11", "2027-07-11T12:00:00Z")
    assert rules.for_day(league_id, "9999-12-31")["playoffs"]["teams"] == 4


# ── Between the other parts ──────────────────────────────────────────────────

def test_somebody_given_to_a_team_is_not_offered_as_a_claim(season_tuesday):
    waiting = stored_moves.item_in(stored_moves.open_waivers(RUNNING)[0])
    slots = rules.for_day(RUNNING, "2027-05-11")["season"]["roster"]
    role = stored_moves.role_in_pool(RUNNING, waiting)
    goes = next(stored_moves.item_in(row) for row in stored_moves.roster(RUNNING, 200) if row["role"] == role)
    rosters.correct(RUNNING, slots, {200: ([goes], [waiting])}, COMMISSIONER, "A mistake", NOW["tuesday"])
    assert waiting not in [stored_moves.item_in(row) for row in stored_moves.open_waivers(RUNNING)]


def test_moves_can_be_found_from_every_page_of_a_season(season, browser):
    sign_in(browser, COMMISSIONER)
    for league_id in (FINISHED, RUNNING):
        table = browser.get(f"/l/{league_id}/table").get_data(as_text=True)
        for page in ("team", "players"):                                # both are in the bar on every page
            assert f'href="/l/{league_id}/{page}"' in table
            assert f'href="/l/{league_id}/moves"' in browser.get(f"/l/{league_id}/{page}").get_data(as_text=True), page
    sign_in(browser, 92)
    assert f'href="/l/{EMPTY}/moves"' not in browser.get(f"/l/{EMPTY}/rules").get_data(as_text=True)
