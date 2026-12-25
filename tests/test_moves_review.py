"""Faults found when moves and trades were reviewed, and two sums worked out by hand.

The season is the one of tests/test_moves.py and tests/test_trading.py. Look there for who is who.
"""

import pytest

from database import connection as db
from database import moves as stored
from database import trades as stored_trades
from services import matchups, moves, projections, trades
from tests import website
from tests.helpers import player
from tests.test_moves import ALEX, FRIDAY, PRIYA, TUESDAY, UNLOCK, WATCHER, ask, change_rules, everything, owners, team
from tests.test_trading import MONDAY, NEXT_DAY, attempt, make_offer, status, swapped

HUGE = "9" * 30              # more than a number in the database can be


@pytest.fixture
def tuesday(season_tuesday):
    moves.catch_up(2, TUESDAY)


@pytest.fixture
def friday(season):
    moves.catch_up(2, FRIDAY)


@pytest.fixture
def monday(season):
    moves.catch_up(2, MONDAY)


@pytest.fixture
def visit(season_app, set_clock):
    set_clock(2027, 5, 17, 9, 0)
    moves.catch_up(2, MONDAY)
    client = season_app.test_client()

    def go(user_id, address, form=None, league_id=2):
        website.sign_in(client, user_id)
        address = f"/l/{league_id}{address}"
        answer = client.get(address) if form is None else client.post(address, data=form, follow_redirects=True)
        return answer.status_code, answer.get_data(as_text=True)
    return go


# ── Your own list ────────────────────────────────────────────────────────────

def wishes(team_id=200):
    """[(number, name of the player who should come)], in the order in which they are tried."""
    rows = stored.open_moves_of(2, team_id)
    names = stored.names([stored.item_in(row, "add_") for row in rows])
    return [(row["id"], names[stored.item_in(row, "add_")]) for row in rows]


def test_a_second_tap_on_earlier_does_not_undo_the_first(tuesday):
    ask(203, None, "Thanatos")
    ask(200, "Thanatos", "Doran")
    (first, _), (second, name) = wishes()
    for _ in range(2):
        assert moves.try_earlier(2, 200, second, TUESDAY, player(name)) is True
        assert wishes() == [(first, "Thanatos"), (second, "Duro")]


def test_an_old_page_cannot_cancel_somebody_else(tuesday):
    """Thanatos was moved up in another window. This one still shows him on the second line."""
    ask(203, None, "Thanatos")
    ask(200, "Thanatos", "Doran")
    second = wishes()[1][0]
    moves.try_earlier(2, 200, second, TUESDAY, player("Thanatos"))
    before = everything()
    assert moves.cancel(2, 200, second, TUESDAY, player("Thanatos")) == "moved" and everything() == before
    assert moves.cancel(2, 200, second, TUESDAY, player("Duro")) == "cancelled"
    assert [name for _, name in wishes()] == ["Thanatos"]


def test_the_page_says_who_is_on_each_line(visit):
    ask(203, None, "Thanatos", MONDAY)
    ask(200, "Thanatos", "Doran", MONDAY)
    ask(204, None, "Kiin", MONDAY)
    ask(200, "Kiin", "Doran", MONDAY)
    second = wishes()[1][0]
    thanatos, kiin = moves.item_code(player("Thanatos")), moves.item_code(player("Kiin"))
    page = visit(ALEX, "/moves")[1]
    assert page.count(f'name="item" value="{kiin}"') == 2 and page.count(f'name="item" value="{thanatos}"') == 1
    visit(ALEX, f"/moves/{second}/earlier", {"item": kiin})
    assert "nothing was cancelled" in visit(ALEX, f"/moves/{second}/cancel", {"item": kiin})[1]
    assert [name for _, name in wishes()] == ["Kiin", "Thanatos"]


def test_with_first_come_nobody_gets_in_front_by_changing_their_list(friday, visit, set_clock):
    """Meera asks for Casting before Sam asks for Haetae. Only then Meera asks for Haetae too."""
    change_rules(waivers={"mode": "first_come"})
    assert ask(203, "Casting", "Thanatos", FRIDAY) == ask(205, "Haetae", "Siwoo", FRIDAY) == ask(203, "Haetae", "Thanatos", FRIDAY) == "queued"
    second = wishes(203)[1][0]
    moves.try_earlier(2, 203, second, FRIDAY)
    moves.run_queued(2, UNLOCK)
    assert owners(player("Haetae")) == [205] and "Casting" in team(203)


# ── Tapping twice ────────────────────────────────────────────────────────────

def test_dropping_twice_with_first_come(tuesday):
    change_rules(waivers={"mode": "first_come"})
    assert ask(204, None, "Kiin") == "done"
    before = everything()
    assert ask(204, None, "Kiin") == "done" and everything() == before


def test_what_did_not_happen_is_not_called_done(tuesday):
    """Duro was dropped by Tom, and Faker is on another team. Neither has "left" Meera's team."""
    assert ask(203, None, "Duro") == "not_on_roster"
    assert ask(203, "Canyon", "Faker") == "is_yours"


def test_the_last_objection_and_the_stop_twice(monday):
    trades.answer(2, 2000, 200, True, MONDAY)
    assert [trades.vote(2, 2000, team_id, True, MONDAY) for team_id in (201, 202, 204, 205, 205)] == ["accepted"] * 3 + ["vetoed"] * 2
    assert attempt(trades.vote, 2, 2000, 206, True, MONDAY) == "too_late"
    change_rules(trades={"veto": "commissioner"})
    other = make_offer(201, 202, "Faker", "Zeka")
    trades.answer(2, other, 202, True, MONDAY)
    trades.stop(2, other, 2, "Unfair", MONDAY)
    before = everything()
    trades.stop(2, other, 2, "Unfair", MONDAY)
    assert everything() == before


# ── A job that is a few minutes late ─────────────────────────────────────────

@pytest.mark.parametrize("who", ["job", "commissioner"])
def test_a_trade_due_just_before_the_lock_still_goes_through(season_tuesday, who):
    """Promised for 21:58. Rosters lock at 22:00, and nobody looks before 22:02. The first match is hours away."""
    trades.answer(2, 2000, 200, True, "2027-05-10T21:58:00Z")
    assert stored_trades.trade(2, 2000)["completes_at"] == "2027-05-11T21:58:00Z"
    late = "2027-05-11T22:02:00Z"
    if who == "job":
        trades.complete_due(2, late)
    else:
        assert trades.force(2, 2000, 2, "It was due", late) == "completed"
    assert status(2000) == "completed" and swapped()


def test_once_a_match_has_begun_it_waits_for_the_unlock(season_tuesday):
    trades.answer(2, 2000, 200, True, "2027-05-10T21:58:00Z")
    trades.complete_due(2, "2027-05-12T12:00:00Z")
    assert not swapped() and stored_trades.trade(2, 2000)["completes_at"] == UNLOCK
    trades.complete_due(2, UNLOCK)
    assert swapped()


def test_no_hours_to_object_means_nobody_can(monday, visit):
    change_rules(trades={"veto": "managers", "veto_hours": 0})
    page = visit(ALEX, "/trades/2000")[1]
    assert "can object" not in page and "to object" not in visit(PRIYA, "/trades/new?with=202")[1]
    assert trades.answer(2, 2000, 200, True, MONDAY) == "completed"


# ── What the pages say ───────────────────────────────────────────────────────

def test_a_name_is_never_changed(visit):
    db.query("UPDATE users SET display_name = 'Youssef' WHERE id = ?", (PRIYA,))
    ask(201, None, "Faker", MONDAY)
    change_rules(trades={"veto": "none"})
    trades.answer(2, make_offer(202, 201, "Oner", "Raptor"), 201, True, MONDAY)
    page = visit(ALEX, "/moves")[1]
    assert "Dropped by Youssef" in page and "to <b>Youssef</b>" in page and "youssef" not in page
    assert "Dropped by you." in visit(PRIYA, "/moves")[1]


def test_an_agreed_trade_is_not_called_a_wish(visit):
    trades.answer(2, 2000, 200, True, MONDAY)
    for user_id in (PRIYA, WATCHER):
        page = visit(user_id, "/trades/2000")[1]
        assert "Meera and Alex have agreed a trade" in page and "want to trade" not in page


def test_the_headline_speaks_of_later_weeks_when_they_go_the_other_way(visit, monkeypatch):
    def compare(*args):
        return {"each": {}, "weeks": [{"label": label, "kind": "regular", "change": change, "first": (1, 2), "second": (2, 1)}
                                      for label, change in (("Week 7", 15.2), ("Week 8", -22.5), ("Week 9", 1.0))]}
    monkeypatch.setattr(trades, "compare", compare)
    assert "Better for you in Week 7, worse after that" in visit(ALEX, "/trades/2000")[1]


def test_what_was_left_open_when_the_season_ended(visit):
    ask(201, None, "Zeus", MONDAY)
    trades.answer(2, 2000, 200, True, MONDAY)
    db.query("UPDATE leagues SET status = 'complete', completed_at = ? WHERE id = 2", (MONDAY,))
    page = visit(PRIYA, "/trades/2000")[1]
    assert "This trade never went through" in page and "It goes through" not in page
    assert "On waivers" not in visit(PRIYA, "/moves")[1]


def test_without_a_lock_the_page_says_from_which_day_it_counts(visit, set_clock):
    """Locks by day: a match of today has begun, so somebody who joins now scores from tomorrow."""
    change_rules(lock={"mode": "day"}, waivers={"mode": "rolling"})
    db.query("UPDATE fantasy_weeks SET locks_at = NULL, unlocks_at = NULL, claims_at = NULL WHERE league_id = 2 AND finalised_at IS NULL")
    set_clock(2027, 5, 14, 17, 40)
    address = f"/moves/new?add={moves.item_code(player('Haetae'))}"
    assert "It counts for matches from Sat 15 May." in visit(PRIYA, address)[1]


def test_numbers_that_are_too_big(visit):
    before = everything()
    assert visit(ALEX, f"/trades/new?answers={HUGE}")[0] == 200
    form = {"with": 201, "answers": HUGE, "give": moves.item_code(player("Doran")), "get": moves.item_code(player("Faker"))}
    assert visit(ALEX, "/trades", form)[0] == 400
    for address in (f"/trades/{HUGE}", f"/trades/new?with={HUGE}&give=player-{HUGE}", f"/moves?show={HUGE}"):
        assert visit(ALEX, address)[0] in (200, 404)
    assert everything() == before


# ── Worked out by hand ───────────────────────────────────────────────────────

def test_the_new_waiver_order_is_the_table_from_the_bottom(monday):
    """The table, added up here from the matchups: share of wins first, then points per matchup."""
    db.query("UPDATE fantasy_weeks SET finalised_at = '2027-05-17T08:00:00Z' WHERE league_id = 2 AND week_no = 6")
    won, played, points = ({team_id: 0 for team_id in range(200, 208)} for _ in range(3))
    for one in db.query("SELECT * FROM matchups WHERE league_id = 2 AND is_final = 1"):
        for mine, theirs in (("home", "away"), ("away", "home")):
            team_id = one[f"{mine}_team_id"]
            played[team_id] += 1
            points[team_id] += one[f"{mine}_points"]
            won[team_id] += one[f"{mine}_points"] > one[f"{theirs}_points"]
    from_the_bottom = sorted(won, key=lambda team_id: (won[team_id] / played[team_id], points[team_id] / played[team_id]))
    moves.run_queued(2, NEXT_DAY)
    assert stored.waiver_order(2) == from_the_bottom == [row["team_id"] for row in matchups.standings(2)][::-1]


def test_what_a_trade_does_is_the_difference_between_the_players(monday):
    gives, gets = [player("Canyon"), player("Thanatos")], [player("Kanavi"), player("Doran")]
    week = trades.compare(2, 203, 200, gives, gets, NEXT_DAY)["weeks"][0]
    each = projections.still_to_come(2, gives + gets, "2027-05-17", "2027-05-23")
    difference = each[gets[0]] + each[gets[1]] - each[gives[0]] - each[gives[1]]
    assert week["label"] == "Week 7" and week["change"] == pytest.approx(difference) and difference != 0
    assert week["first"][1] - week["first"][0] == pytest.approx(difference) == week["second"][0] - week["second"][1]
