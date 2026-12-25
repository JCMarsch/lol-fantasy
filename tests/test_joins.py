"""Where one part of the site hands over to the next: the setup to the draft, the draft to the season."""

from database import leagues as store
from database import users
from services import leagues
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
