"""What a second reader found in accounts, messages and the site pages. Each test here once failed."""

import pytest

from blueprints import manage
from database import connection as db
from database import moves as stored
from database import users
from helpers import whole_number
from services import draft, leagues, matchups, rosters, rules
from tests.league_maker import by_strength, make_league_of, play
from tests.season_2027 import FINISHED, NOW, RUNNING
from tests.test_leagues import fill_up, make, summer  # noqa: F401
from tests.test_manage import browser, text_of  # noqa: F401
from tests.test_people import GOOD, clear_inboxes, inbox_of, link  # noqa: F401
from tests.website import COMMISSIONER, MANAGER, SITE_ADMIN, sign_in, sign_out

FRIDAY = NOW["friday"]


# ── The inbox ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("number", ["9" * 30, "-" + "9" * 30, "0", "-1", "x"])
def test_a_number_in_the_address_that_no_database_can_hold(browser, number):  # noqa: F811
    sign_in(browser, MANAGER)
    assert browser.get(f"/inbox?before={number}").status_code == 200
    assert browser.post("/inbox/read", data={"newest": number}).status_code == 302
    assert browser.post(f"/l/{FINISHED}/your-team").status_code == 409


# ── Accounts ─────────────────────────────────────────────────────────────────

def test_signing_in_with_the_name_exactly_as_it_was_typed_at_first(browser, link):  # noqa: F811
    """The account is saved as "robin lee" in one kind of letters. What people type has to lead there."""
    typed = "Jose\u0301  Lee"                              # é as two signs, and two spaces
    answer = browser.post(f"/join/{link}/account", data={**GOOD, "username": typed})
    assert answer.status_code == 302
    sign_out(browser)
    assert browser.post("/login", data={"username": typed, "password": GOOD["password"]}).status_code == 302
    sign_out(browser)
    assert browser.post("/login", data={"username": "José Lee", "password": GOOD["password"]}).status_code == 302
    sign_out(browser)
    again = browser.post(f"/join/{link}/account", data={**GOOD, "username": "José Lee"})
    assert "That username is taken" in text_of(again)


# ── Opening a finished league again ──────────────────────────────────────────

def test_a_league_that_was_given_up_before_its_draft_goes_back_to_the_setup(summer, browser):  # noqa: F811
    league_id = make()
    fill_up(league_id, 3)
    leagues.close(league_id, COMMISSIONER, None, FRIDAY)
    leagues.reopen(league_id, SITE_ADMIN, FRIDAY)
    assert users.league(league_id)["status"] == "setup"
    sign_in(browser, COMMISSIONER)
    for page in ("", "table", "manage/", "manage/invites", "manage/date", "draft"):
        assert browser.get(f"/l/{league_id}/{page}").status_code in (200, 302), page
    leagues.start_season(league_id, COMMISSIONER)
    assert users.league(league_id)["status"] == "drafting"


# ── Sentences that have to be true ───────────────────────────────────────────

def test_who_claimed_the_player_and_then_was_given_them(season_tuesday):
    clear_inboxes()
    waiver = next(one for one in stored.open_waivers(RUNNING)
                  if any(move["waiver_id"] == one["id"] for move in stored.open_moves(RUNNING, "waiting")))
    item = stored.item_in(waiver)
    claim = next(move for move in stored.open_moves(RUNNING, "waiting") if move["waiver_id"] == waiver["id"])
    mine, role = claim["fantasy_team_id"], stored.role_in_pool(RUNNING, item)
    goes = next(stored.item_in(row) for row in stored.roster(RUNNING, mine) if row["role"] == role)
    slots = rules.for_day(RUNNING, "2027-05-11")["season"]["roster"]
    rosters.correct(RUNNING, slots, {mine: ([goes], [item])}, COMMISSIONER, "A mistake", NOW["tuesday"])
    [(_, text, _)] = inbox_of(users_of(mine)[0])
    assert "another team" not in text and "your team" in text
    row = db.one("SELECT * FROM roster_moves WHERE league_id = 2 AND id = ?", (claim["id"],))
    assert "another team" not in row["reason"] and row["status"] != "waiting"


def users_of(team_id):
    return stored.people_of(RUNNING, team_id)


def test_a_draft_date_that_is_taken_away(summer, browser):  # noqa: F811
    league_id = make()
    fill_up(league_id, 2)
    sign_in(browser, COMMISSIONER)
    clear_inboxes()
    browser.post(f"/l/{league_id}/manage/date", data={"draft_day": "", "draft_time": ""})
    assert inbox_of(3) == []                               # there was none, so nothing has changed
    date = {"draft_day": "2027-07-10", "draft_time": "19:00"}
    browser.post(f"/l/{league_id}/manage/date", data=date)
    browser.post(f"/l/{league_id}/manage/date", data=date)
    assert len(inbox_of(3)) == 1                           # sent twice, told once
    browser.post(f"/l/{league_id}/manage/date", data={"draft_day": "", "draft_time": ""})
    assert "no date" in inbox_of(3)[0][1]


def test_the_end_of_the_setup_is_told_once(summer, browser):  # noqa: F811
    league_id = make(teams=2)
    fill_up(league_id, 1)
    sign_in(browser, COMMISSIONER)
    clear_inboxes()
    for _ in range(2):
        browser.post(f"/l/{league_id}/manage/start")
    assert users.league(league_id)["status"] == "drafting"
    assert [text for _, text, _ in inbox_of(3)] == ["The setup is done. The draft can start."]


def test_the_first_team_hears_of_the_start_although_it_drafts_from_its_list(summer, set_clock):  # noqa: F811
    set_clock(2027, 7, 10, 12)
    league_id = make()
    fill_up(league_id, 3)
    draft_id = draft.open_lobby(league_id)
    teams = [row["id"] for row in users.teams_in(league_id)]
    draft.set_order(league_id, draft_id, teams)
    draft.autopick(league_id, draft_id, teams[0], True)
    clear_inboxes()
    draft.kick_off(league_id, draft_id, {})
    assert [text for _, text, _ in inbox_of(2)] == ["The draft has started."]


def test_a_correction_that_turns_a_result_round_is_told(season):
    """"You lost" must not be the last word when the table says that you won."""
    match = db.one("SELECT * FROM matchups WHERE league_id = 2 AND week_no = 1 AND is_final = 1")
    week = db.one("SELECT * FROM fantasy_weeks WHERE league_id = 2 AND week_no = 1")
    home, away = match["home_team_id"], match["away_team_id"]
    loser = away if match["winner_team_id"] == home else home
    clear_inboxes()
    matchups.write_results(RUNNING, week["starts_on"])
    assert inbox_of(users_of(home)[0]) == inbox_of(users_of(away)[0]) == []          # nothing has changed
    row = db.one("SELECT * FROM scores WHERE league_id = 2 AND fantasy_team_id = ? AND match_date BETWEEN ? AND ?",
                 (loser, week["starts_on"], week["ends_on"]))
    db.query("UPDATE scores SET points = points + 5000 WHERE league_id = 2 AND fantasy_team_id = ? AND match_date = ? AND "
             "player_id IS ? AND pro_team_id IS ?", (loser, row["match_date"], row["player_id"], row["pro_team_id"]))
    for _ in range(3):
        matchups.write_results(RUNNING, week["starts_on"])
    [(kind, text, _)] = inbox_of(users_of(loser)[0])
    assert kind == "week" and text.startswith("Corrected result, Week 1. ") and "You won" in text
    assert "You lost" in inbox_of(users_of(home if loser == away else away)[0])[0][1]


# ── The next season, sent twice at the same moment ───────────────────────────

def test_the_next_season_is_announced_once_even_if_two_forms_race(season_app):
    clear_inboxes()
    with season_app.test_request_context("/"):
        from flask import g
        g.user = users.get(COMMISSIONER)
        for _ in range(2):
            manage._tell_about_next_season(RUNNING, "2027-07-10T18:00:00Z")
    assert len(inbox_of(MANAGER)) == 2                     # the season and the date, once each


# ── A playoff week that was closed before its teams were known ───────────────

def test_the_result_of_a_playoff_match_that_comes_with_an_earlier_week(site, set_clock):
    set_clock(2027, 4, 1, 10)
    make_league_of(4, playoffs=4, number_of_weeks=4)
    clear_inboxes()
    play(1, by_strength(4))
    play(3, by_strength(4))                                # the semi-finals are closed, and nobody is in them yet
    play(2, by_strength(4))
    links = [address for _, _, address in inbox_of(700)]
    assert inbox_of(700)[0][1].startswith("Final result, ")
    assert len(links) == 3 and len(set(links)) == 3        # weeks 1 and 2, and the semi-final


# ── Small pieces ─────────────────────────────────────────────────────────────────────────────────────────────

def test_a_tidy_name():
    assert leagues.tidy("  Jose\u0301 \u200b  Lee\n") == "José Lee"
    assert whole_number("12") == 12
    assert [whole_number(text) for text in (None, "", "²", "١", "-1", "1" * 19)] == [None] * 6
