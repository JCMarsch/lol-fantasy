"""Trades: services/trades.py and its pages. (tests/test_trades.py is about the code of the 2026 app.)

The season of tests/season_2027.py: trade 2000 is an offer from Meera (203) to Alex (200, who also runs the
league), Canyon and Thanatos for Kanavi and Doran. Four objections of the six other managers cancel a trade,
they have 24 hours, and week 7 is the last week for trades. On Tuesday rosters are open until 22:00.
"""

import re

import pytest

from database import connection as db
from database import trades as stored
from services import moves, rosters, rules, trades
from services.rosters import MoveError
from tests import helpers, website
from tests.helpers import player, pro_team
from tests.season_2027 import ROSTER
from tests.test_moves import FRIDAY, TUESDAY, UNLOCK, PowerCut, ask, at_once, change_rules, everything, make_league, owners, team

SATURDAY, SUNDAY = "2027-05-08T10:00:00Z", "2027-05-09T22:00:00Z"
MONDAY, NEXT_DAY = "2027-05-17T09:00:00Z", "2027-05-18T09:00:00Z"
ALEX, PRIYA, TOM, MEERA, BETH, WATCHER, NEWCOMER = 2, 3, 4, 5, 8, 90, 92


@pytest.fixture
def tuesday(season_tuesday):
    moves.catch_up(2, TUESDAY)


@pytest.fixture
def monday(season):
    """Week 6 is over, rosters are open, and the next lock is on Tuesday evening: there is time to object."""
    moves.catch_up(2, MONDAY)


def attempt(action, *args, **more):
    """What the function gives back, or the code of its MoveError."""
    try:
        return action(*args, **more)
    except MoveError as error:
        assert str(error) in trades.WORDS
        return str(error)


def make_offer(from_team, to_team, gives, gets, now=MONDAY, note="", answers=None):
    return attempt(trades.offer, 2, from_team, to_team, [player(name) for name in gives.split()],
                   [player(name) for name in gets.split()], note, now, answers)


def status(trade_id):
    return stored.trade(2, trade_id)["status"]


def swapped():
    """Has trade 2000 gone through? Both sides, or it is a mistake."""
    one = {"Canyon", "Thanatos"} <= team(200) and {"Kanavi", "Doran"} <= team(203)
    other = {"Kanavi", "Doran"} <= team(200) and {"Canyon", "Thanatos"} <= team(203)
    assert one != other
    return one


# ── Offers ───────────────────────────────────────────────────────────────────

def test_an_offer_and_the_same_one_again(monday):
    trade_id = make_offer(201, 202, "Faker", "Zeka", note="  Mid   for mid ")
    assert make_offer(201, 202, "Faker", "Zeka") == trade_id
    trade = stored.trade(2, trade_id)
    assert (trade["status"], trade["note"], trade["completes_at"]) == ("offered", "Mid for mid", None)
    assert "Faker" in team(201)


@pytest.mark.parametrize("from_team, to_team, gives, gets, code", [
    (201, 202, "Faker", "", "both_sides"), (201, 202, "", "Zeka", "both_sides"), (201, 201, "Faker", "Zeus", "own_team"),
    (201, 202, "Doran", "DuDu", "not_on_roster"), (201, 202, "Zeus", "Doran", "not_on_roster"),
    (201, 202, "Haetae", "DuDu", "not_on_roster"), (201, 202, "Faker Faker", "Zeka", "same_player"),
    (201, 202, "Faker", "DuDu", "does_not_fit"), (201, 202, "Faker Zeus", "Zeka", "does_not_fit"),
    (201, 999, "Faker", "Zeka", "not_on_roster")])
def test_offers_that_are_refused(monday, from_team, to_team, gives, gets, code):
    before = everything()
    assert make_offer(from_team, to_team, gives, gets) == code
    assert everything() == before


def test_a_pro_team_can_be_traded_too(monday):
    change_rules(trades={"veto": "none"})
    trade_id = trades.offer(2, 200, 201, [pro_team("Gen.G")], [pro_team("Kiwoom DRX")], "", MONDAY)
    assert trades.answer(2, trade_id, 201, True, MONDAY) == "completed"
    assert "Kiwoom DRX" in team(200) and "Gen.G" in team(201)


def test_two_for_one_when_there_is_a_free_place(monday):
    change_rules(trades={"veto": "none"})
    ask(201, None, "Zeus", MONDAY)
    trade_id = make_offer(201, 202, "Faker", "Zeka DuDu")
    assert trades.answer(2, trade_id, 202, True, MONDAY) == "completed"
    assert {"Zeka", "DuDu"} <= team(201) and len(team(201)) == 6 and len(team(202)) == 5


def test_no_trades_and_not_in_season(monday):
    change_rules(trades={"veto": "no_trades"})
    assert make_offer(201, 202, "Faker", "Zeka") == "no_trades"
    assert attempt(trades.answer, 2, 2000, 200, True, MONDAY) == "no_trades"
    db.query("UPDATE leagues SET status = 'drafting' WHERE id = 2")
    assert make_offer(201, 202, "Faker", "Zeka") == "not_open"
    assert attempt(trades.offer, 1, 100, 101, [player("Faker")], [player("Zeka")], "", MONDAY) == "not_open"


# ── Answers ──────────────────────────────────────────────────────────────────

def test_yes(monday):
    assert trades.answer(2, 2000, 200, True, MONDAY) == "accepted"
    assert stored.trade(2, 2000)["completes_at"] == NEXT_DAY and not swapped()
    before = everything()
    assert trades.answer(2, 2000, 200, True, MONDAY) == "accepted"        # tapped twice
    trades.complete_due(2, "2027-05-18T08:59:59Z")
    assert everything() == before
    trades.complete_due(2, NEXT_DAY)
    assert swapped() and status(2000) == "completed"
    after = everything()
    trades.complete_due(2, NEXT_DAY)
    assert everything() == after and trades.answer(2, 2000, 200, True, NEXT_DAY) == "completed"


def test_the_message_is_saved_together_with_the_trade(monday, monkeypatch):
    """The server stops while it tells the two managers. Then nothing has happened, and the next round does both."""
    from services import notify
    trades.answer(2, 2000, 200, True, MONDAY)
    before, last = everything(), db.one("SELECT MAX(id) FROM notifications")[0]

    def cut(*details):
        raise PowerCut
    with monkeypatch.context() as patch:
        patch.setattr(notify.messages, "add", cut)
        with pytest.raises(PowerCut):
            trades.complete_due(2, NEXT_DAY)
    assert everything() == before and not swapped()
    trades.complete_due(2, NEXT_DAY)
    told = db.query("SELECT * FROM notifications WHERE id > ? ORDER BY user_id", (last,))
    assert swapped() and [(row["user_id"], row["message"]) for row in told] == [
        (ALEX, "Your trade has gone through."), (MEERA, "Your trade has gone through.")]


def test_no(monday):
    assert trades.answer(2, 2000, 200, False, MONDAY) == "declined" == trades.answer(2, 2000, 200, False, MONDAY)
    assert attempt(trades.answer, 2, 2000, 200, True, MONDAY) == "answered" and not swapped()


def test_only_the_team_that_was_asked_can_answer(monday):
    for other in (203, 201, None):
        assert attempt(trades.answer, 2, 2000, other, True, MONDAY) == "not_yours"
        assert attempt(trades.answer, 2, 2000, other, False, MONDAY) == "not_yours"
    assert attempt(trades.answer, 3, 2000, 200, True, MONDAY) == "not_yours"                 # another league
    assert status(2000) == "offered"


def test_taking_an_offer_back(monday):
    assert attempt(trades.withdraw, 2, 2000, 200, MONDAY) == "not_yours"
    trades.withdraw(2, 2000, 203, MONDAY)
    trades.withdraw(2, 2000, 203, MONDAY)
    assert status(2000) == "withdrawn" and attempt(trades.answer, 2, 2000, 200, True, MONDAY) == "answered"


def test_a_counter_offer_declines_the_first_in_the_same_step(monday, monkeypatch):
    assert make_offer(201, 203, "Zeus", "Thanatos", answers=2000) == "not_yours"
    assert make_offer(200, 203, "Kanavi", "Thanatos", answers=2000) == "does_not_fit" and status(2000) == "offered"
    before = everything()
    with monkeypatch.context() as broken, pytest.raises(ZeroDivisionError):
        broken.setattr(stored, "add_trade", lambda *args: 1 / 0)
        make_offer(200, 203, "Kanavi", "Canyon", answers=2000)
    assert everything() == before
    new = make_offer(200, 203, "Kanavi", "Canyon", answers=2000)
    assert status(2000) == "declined" and status(new) == "offered"
    assert make_offer(200, 203, "Kanavi", "Canyon", answers=2000) == new


def test_an_offer_that_has_become_impossible(monday):
    assert ask(203, "Haetae", "Thanatos", MONDAY) == "done"
    assert attempt(trades.answer, 2, 2000, 200, True, MONDAY) == "not_on_roster"
    trades.complete_due(2, MONDAY)
    assert (status(2000), stored.trade(2, 2000)["reason"]) == ("failed", trades.WORDS["not_on_roster"])


# ── The time in between ──────────────────────────────────────────────────────

def test_somebody_in_an_agreed_trade_can_go_nowhere_else(monday):
    trades.answer(2, 2000, 200, True, MONDAY)
    assert ask(200, "Haetae", "Doran", MONDAY) == "in_trade" == ask(203, None, "Canyon", MONDAY)
    assert make_offer(200, 201, "Doran", "Zeus") == "in_trade"
    assert make_offer(201, 200, "Zeus", "Doran") == "in_trade"


def test_a_trade_waits_for_the_unlock(season):
    trades.answer(2, 2000, 200, True, FRIDAY)
    assert stored.trade(2, 2000)["completes_at"] == UNLOCK
    trades.complete_due(2, "2027-05-16T21:59:00Z")
    assert not swapped()
    trades.complete_due(2, UNLOCK)
    assert swapped()
    first = db.one("SELECT from_date FROM roster_now WHERE league_id = 2 AND player_id = ?", (helpers.pid("Canyon"),))[0]
    assert first == "2027-05-17"                         # nothing of week 6 changes hands


def test_a_lock_that_has_moved_since(monday):
    trades.answer(2, 2000, 200, True, MONDAY)
    db.query("UPDATE fantasy_weeks SET claims_at = '2027-05-18T06:00:00Z', locks_at = '2027-05-18T08:00:00Z' WHERE league_id = 2 AND week_no = 7")
    trades.complete_due(2, NEXT_DAY)
    assert not swapped() and status(2000) == "accepted"
    assert stored.trade(2, 2000)["completes_at"] == "2027-05-23T22:00:00Z"
    trades.complete_due(2, "2027-05-23T22:00:00Z")
    assert swapped()


def test_the_deadline(monday):
    """Week 7 is the last one: a trade can go through until rosters open after it."""
    db.query("UPDATE fantasy_weeks SET kind = 'regular' WHERE league_id = 2")
    assert trades.deadline(2, rules.for_day(2, "2027-05-17")) == "2027-05-23T22:00:00Z"
    assert make_offer(201, 202, "Faker", "Zeka", "2027-05-22T10:00:00Z") > 2001              # goes through at that very moment
    assert make_offer(201, 204, "Faker", "Chovy", "2027-05-23T22:30:00Z") == "deadline"
    assert attempt(trades.answer, 2, 2000, 200, True, "2027-05-23T22:30:00Z") == "deadline"
    trades.complete_due(2, "2027-05-23T22:30:00Z")
    assert status(2000) == "failed"
    change_rules(trades={"deadline_week": 0})
    assert make_offer(201, 204, "Faker", "Chovy", "2027-05-23T22:30:00Z") > 2001


# ── Objections ───────────────────────────────────────────────────────────────

def object_to(trade_id, *team_ids, now=MONDAY, objects=True):
    return [attempt(trades.vote, 2, trade_id, team_id, objects, now) for team_id in team_ids]


def test_four_objections_cancel_it(monday):
    trades.answer(2, 2000, 200, True, MONDAY)
    assert object_to(2000, 201, 202, 202, 204) == ["accepted"] * 4        # 202 twice counts once
    assert object_to(2000, 202, objects=False) == ["accepted"]
    assert object_to(2000, 205, 202) == ["accepted", "vetoed"]
    assert object_to(2000, 206) == ["too_late"]
    trades.complete_due(2, NEXT_DAY)
    assert not swapped() and status(2000) == "vetoed"


def test_who_can_object_and_when(monday):
    assert object_to(2000, 201) == ["too_late"]          # not agreed yet
    trades.answer(2, 2000, 200, True, MONDAY)
    assert object_to(2000, 200, 203) == ["not_yours"] * 2
    assert object_to(2000, 201, now=NEXT_DAY) == ["too_late"]             # the job is a little late: it counts as done
    assert object_to(9999, 201) == ["too_late"]


@pytest.mark.parametrize("veto", ["none", "commissioner"])
def test_leagues_without_a_vote(monday, veto):
    change_rules(trades={"veto": veto, "veto_hours": 24})
    assert trades.answer(2, 2000, 200, True, MONDAY) == ("completed" if veto == "none" else "accepted")
    assert object_to(2000, 201) == ["too_late" if veto == "none" else "no_objections"]


def test_the_commissioner_stops_it(monday):
    trades.answer(2, 2000, 200, True, MONDAY)
    assert attempt(trades.stop, 2, 2000, 2, "Unfair", MONDAY) == "no_objections"             # not the rule here
    change_rules(trades={"veto": "commissioner"})
    assert attempt(trades.stop, 2, 2000, 2, "  ", MONDAY) == "say_why"
    trades.stop(2, 2000, 2, "Unfair", MONDAY)
    assert (status(2000), stored.trade(2, 2000)["reason"]) == ("vetoed", "Unfair") and not swapped()
    assert db.one("SELECT message FROM league_log WHERE league_id = 2 AND action = 'trade_stopped'")[0] == \
        "Trade stopped: Meera gives Canyon and Thanatos, Alex gives Kanavi and Doran. Unfair"


@pytest.mark.parametrize("size, needed", [(2, None), (3, 1), (5, 2), (8, 4)])
def test_objections_in_leagues_of_every_size(site, size, needed):
    """More than half of the managers who are not in the trade. In a league of two it goes through at once."""
    make_league(size, season={"roster": rules.SHAPES["Any three players"]}, trades={"veto": "managers", "veto_votes": 0})
    now = "2027-04-06T10:00:00Z"
    moves.request(7, 700, player("Faker"), None, None, now)
    moves.request(7, 701, player("Chovy"), None, None, now)
    trade_id = trades.offer(7, 700, 701, [player("Faker")], [player("Chovy")], "", now)
    assert trades.answer(7, trade_id, 701, True, now) == ("completed" if needed is None else "accepted")
    assert trades.votes_needed(7, rules.for_day(7, "2027-04-06")) == needed
    results = [trades.vote(7, trade_id, 702 + number, True, now) for number in range(needed or 0)]
    assert results == ["accepted"] * ((needed or 0) - 1) + ["vetoed"] * bool(needed)


# ── The commissioner puts it through ─────────────────────────────────────────

def test_forcing_skips_the_wait_and_is_logged(monday):
    assert attempt(trades.force, 2, 2000, 2, "Because", MONDAY) == "answered"                # not agreed yet
    trades.answer(2, 2000, 200, True, MONDAY)
    assert attempt(trades.force, 2, 2000, 2, None, MONDAY) == "say_why"
    assert trades.force(2, 2000, 2, "Everybody agrees", MONDAY) == "completed" and swapped()
    after = everything()
    assert trades.force(2, 2000, 2, "Everybody agrees", MONDAY) == "completed"
    assert everything() == after
    log = db.query("SELECT user_id, message FROM league_log WHERE league_id = 2 AND action = 'trade_forced'")
    assert [tuple(row) for row in log] == [
        (2, "Trade put through: Meera gives Canyon and Thanatos, Alex gives Kanavi and Doran. Everybody agrees")]


def test_forcing_does_not_break_the_lock(season):
    trades.answer(2, 2000, 200, True, FRIDAY)
    object_to(2000, 201, 202, 204, now=FRIDAY)
    assert trades.force(2, 2000, 2, "Fine", FRIDAY) == "accepted" and not swapped()
    assert object_to(2000, 205, now=FRIDAY) == ["no_objections"]
    assert attempt(trades.force, 2, 2000, 2, "Fine", FRIDAY) == "accepted"
    trades.complete_due(2, UNLOCK)
    assert swapped()


def test_forcing_checks_who_holds_whom(monday):
    """The commissioner took a player away in between. The trade cannot be forced, and nothing changes."""
    trades.answer(2, 2000, 200, True, MONDAY)
    rosters.change(2, ROSTER, {203: ([player("Canyon")], [])}, "2027-05-18", "commissioner")
    before = everything()
    assert attempt(trades.force, 2, 2000, 2, "Do it", MONDAY) == "not_on_roster"
    assert everything() == before


# ── When something goes wrong ────────────────────────────────────────────────

def test_one_bad_trade_does_not_stop_the_next(monday):
    trades.answer(2, 2000, 200, True, MONDAY)
    good = make_offer(201, 202, "Faker", "Zeka")
    trades.answer(2, good, 202, True, MONDAY)
    rosters.change(2, ROSTER, {203: ([player("Canyon")], [])}, "2027-05-18", "commissioner")
    trades.complete_due(2, NEXT_DAY)
    assert (status(2000), stored.trade(2, 2000)["reason"]) == ("failed", "One of the players had already moved on.")
    assert status(good) == "completed" and "Zeka" in team(201) and {"Kanavi", "Doran"} <= team(200)


def test_a_crash_in_one_trade_does_not_stop_the_next(monday, monkeypatch):
    trades.answer(2, 2000, 200, True, MONDAY)
    good = make_offer(201, 202, "Faker", "Zeka")
    trades.answer(2, good, 202, True, MONDAY)
    real = stored.resolve

    def breaks(league_id, trade_id, new_status, *rest):
        if (trade_id, new_status) == (2000, "completed"):
            raise ZeroDivisionError("on purpose, after the players have swapped")
        real(league_id, trade_id, new_status, *rest)
    monkeypatch.setattr(stored, "resolve", breaks)
    trades.complete_due(2, NEXT_DAY)
    assert not swapped() and status(2000) == "failed" and status(good) == "completed"


def test_accepting_is_all_or_nothing(monday, monkeypatch):
    change_rules(trades={"veto": "none"})
    before = everything()
    with monkeypatch.context() as broken, pytest.raises(ZeroDivisionError):
        broken.setattr(stored, "resolve", lambda *args: 1 / 0)
        trades.answer(2, 2000, 200, True, MONDAY)
    assert everything() == before


def test_nothing_happens_in_finished_and_empty_leagues(season):
    before = everything(1)
    trades.complete_due(1, FRIDAY)
    trades.complete_due(3, FRIDAY)
    assert everything(1) == before


# ── At the same moment ───────────────────────────────────────────────────────

def test_two_trades_for_the_same_player_accepted_at_the_same_moment(monday):
    """Priya offered Faker to two managers. Both say yes."""
    change_rules(trades={"veto": "none"})
    first, second = make_offer(201, 202, "Faker", "Zeka"), make_offer(201, 204, "Faker", "Chovy")
    results = at_once(lambda: attempt(trades.answer, 2, first, 202, True, MONDAY),
                      lambda: attempt(trades.answer, 2, second, 204, True, MONDAY))
    assert sorted(results) == ["completed", "not_on_roster"]
    assert len(owners(player("Faker"))) == 1 and len(team(201)) == 6


def test_the_same_trade_accepted_four_times_at_the_same_moment(monday):
    change_rules(trades={"veto": "none"})
    assert at_once(*[lambda: attempt(trades.answer, 2, 2000, 200, True, MONDAY)] * 4) == ["completed"] * 4
    assert swapped()


@pytest.mark.parametrize("attempt_no", range(5))
def test_a_trade_and_a_drop_at_the_same_moment(monday, attempt_no):
    """Either Alex still has Doran and the trade goes through, or Doran is gone and it does not."""
    change_rules(trades={"veto": "none"})
    accepted, dropped = at_once(lambda: attempt(trades.answer, 2, 2000, 200, True, MONDAY), lambda: ask(200, None, "Doran", MONDAY))
    assert (accepted, dropped) in (("completed", "not_on_roster"), ("not_on_roster", "done"))
    assert owners(player("Doran")) == ([203] if accepted == "completed" else [])
    for name in ("Canyon", "Thanatos", "Kanavi"):
        assert len(owners(player(name))) == 1


def test_the_job_and_the_commissioner_at_the_same_moment(monday):
    trades.answer(2, 2000, 200, True, MONDAY)
    results = at_once(lambda: trades.complete_due(2, NEXT_DAY), lambda: trades.complete_due(2, NEXT_DAY),
                      lambda: attempt(trades.force, 2, 2000, 2, "Go", NEXT_DAY))
    assert results == [None, None, "completed"] and swapped()


# ── The pages ────────────────────────────────────────────────────────────────

@pytest.fixture
def visit(season_app, set_clock):
    """visit(user, address) opens a page of league 2, visit(user, address, {...}) sends a form. It is Monday."""
    set_clock(2027, 5, 17, 9, 0)
    moves.catch_up(2, MONDAY)
    client = season_app.test_client()

    def go(user_id, address, form=None, league_id=2):
        website.sign_in(client, user_id)
        address = f"/l/{league_id}{address}"
        answer = client.get(address) if form is None else client.post(address, data=form, follow_redirects=True)
        return answer.status_code, answer.get_data(as_text=True)
    return go


def code(name):
    return moves.item_code(player(name))


def test_an_offer_is_between_two_people(visit):
    for user_id in (ALEX, MEERA):
        status_code, page = visit(user_id, "/trades/2000")
        assert status_code == 200 and "No refunds" in page and "What it does to both teams" in page
    assert "Accept trade" in visit(ALEX, "/trades/2000")[1] and "Withdraw offer" in visit(MEERA, "/trades/2000")[1]
    for user_id in (PRIYA, WATCHER, 91):
        assert visit(user_id, "/trades/2000")[0] == 404
        assert "Canyon and Thanatos" not in visit(user_id, "/moves")[1]
    assert "Canyon and Thanatos for Kanavi and Doran" in visit(ALEX, "/moves")[1]
    db.query("UPDATE trades SET from_team_id = 203, to_team_id = 201 WHERE id = 2001")
    assert visit(WATCHER, "/trades/2001")[0] == 200


def test_the_commissioner_cannot_read_offers_of_others(visit):
    trade_id = make_offer(201, 202, "Faker", "Zeka")
    assert visit(ALEX, f"/trades/{trade_id}")[0] == 404
    assert visit(ALEX, f"/trades/{trade_id}/force", {"why": "x"})[0] == 404
    assert visit(TOM, f"/trades/{trade_id}")[0] == 200


def test_from_the_offer_to_the_objections_in_the_browser(visit):
    status_code, page = visit(ALEX, "/trades/2000/answer", {"yes": "1"})
    assert status_code == 200 and "Accepted." in page and "Objections: 0 of 4" in page
    assert "Object</button>" in visit(PRIYA, "/trades/2000")[1] and "Object</button>" not in visit(WATCHER, "/trades/2000")[1]
    assert "Take it back" in visit(PRIYA, "/trades/2000/vote", {"objects": "1"})[1]
    assert "Object</button>" in visit(PRIYA, "/trades/2000/vote", {"objects": "0"})[1]
    assert visit(MEERA, "/trades/2000/vote", {"objects": "1"})[0] == 400
    assert visit(PRIYA, "/trades/2000/force", {"why": "x"})[0] == 403 and "For the admin" not in visit(PRIYA, "/trades/2000")[1]
    assert "For the admin" in visit(ALEX, "/trades/2000")[1]
    assert visit(ALEX, "/trades/2000/force", {"why": ""})[0] == 400
    page = visit(ALEX, "/trades/2000/force", {"why": "All fine"})[1]
    assert "This trade went through" in page and "All fine" in page and swapped()


def test_building_an_offer_in_the_browser(visit):
    assert visit(PRIYA, "/trades/new")[0] == 200
    status_code, page = visit(PRIYA, f"/trades/new?with=202&give={code('Faker')}&get={code('Zeka')}")
    assert status_code == 200 and "It fits both teams" in page and page.count(" checked>") == 2
    form = {"with": 202, "give": code("Faker"), "get": code("Zeka"), "note": "<b>Hi</b>"}
    page = visit(PRIYA, "/trades", form)[1]
    assert "Offer sent." in page and "&lt;b&gt;Hi&lt;/b&gt;" in page
    status_code, page = visit(PRIYA, "/trades", {**form, "get": code("DuDu"), "note": "Kept"})
    assert status_code == 400 and "doesn&#39;t fit both teams" in page and 'value="Kept"' in page


def test_a_counter_offer_in_the_browser(visit):
    page = visit(ALEX, "/trades/new?answers=2000")[1]
    assert "Counter offer" in page and page.count(" checked>") == 4
    assert visit(PRIYA, "/trades/new?answers=2000")[0] == 404 == visit(MEERA, "/trades/new?answers=2000")[0]
    form = {"with": 203, "answers": 2000, "give": code("Kanavi"), "get": code("Canyon")}
    assert "Your offer to Meera" in visit(ALEX, "/trades", form)[1] and status(2000) == "declined"


def test_the_check_for_the_script(visit, season_app):
    client = season_app.test_client()
    website.sign_in(client, PRIYA)
    before = everything()

    def check(**asked):
        answer = client.post("/l/2/trades/check", json=asked)
        return answer.status_code, answer.get_json()
    assert check(**{"with": 202}, give=[], get=[])[1]["title"] == "Nobody chosen yet"
    assert check(**{"with": 202}, give=[code("Faker")], get=[code("Zeka")])[1]["ok"] is True
    assert check(**{"with": "202"}, give=[code("Faker")], get=[code("DuDu")])[1]["ok"] is False
    for wrong in ({"with": 201, "give": [], "get": []}, {"with": 202}, {"with": 202, "give": "x", "get": []}, {"with": None, "give": [None, 3, {}], "get": [[]]}):
        assert check(**wrong)[0] == 400, wrong
    assert client.post("/l/2/trades/check", data="[1]", content_type="application/json").status_code == 400
    assert everything() == before


def test_every_way_a_trade_can_end_has_a_page(visit):
    for new_status in ("declined", "withdrawn", "vetoed", "failed", "completed", "accepted"):
        db.query("UPDATE trades SET status = ?, completes_at = ?, resolved_at = ?, reason = 'A reason' WHERE id = 2000",
                 (new_status, NEXT_DAY, None if new_status == "accepted" else MONDAY))
        for user_id in (ALEX, MEERA, PRIYA, WATCHER):
            status_code, page = visit(user_id, "/trades/2000")
            assert status_code == 200 and "A reason" in page and "Accept trade" not in page
    db.query("UPDATE trades SET status = 'accepted', reason = NULL, resolved_at = NULL WHERE id = 2000")
    for veto in ("managers", "commissioner", "none", "no_trades"):
        change_rules(trades={"veto": veto})
        for user_id in (ALEX, MEERA, PRIYA, WATCHER):
            assert visit(user_id, "/trades/2000")[0] == 200 == visit(user_id, "/moves")[0]
        assert visit(PRIYA, "/trades/new?with=202")[0] == 200


def test_the_finished_and_the_empty_league(visit):
    done = db.query("SELECT id FROM trades WHERE league_id = 1")
    for row in done:
        assert visit(WATCHER, f"/trades/{row['id']}", league_id=1)[0] == 200
    assert "No trades now" in visit(ALEX, "/trades/new", league_id=1)[1]
    assert visit(ALEX, "/trades", {"with": 101}, league_id=1)[0] == 409
    assert visit(NEWCOMER, "/trades/new", league_id=3)[0] == 403 == visit(NEWCOMER, "/trades", {}, league_id=3)[0]
    assert visit(NEWCOMER, "/trades/1", league_id=3)[0] == 404
    assert visit(WATCHER, "/trades/new")[0] == 403 and visit(91, "/trades/new")[0] == 404



def test_the_cards_of_a_trade_add_up(visit):
    """You give and You get are the sums of the cards, the number between two cards is their difference, and all of
    them are what the players are projected in the first week the trade would count for."""
    page = visit(ALEX, "/trades/2000")[1]
    cards = [float(number) for number in re.findall(r'<strong class="card-num">([\d.]+)', page)]
    totals = [float(number) for number in re.findall(r'<p class="total">([\d.]+)', page)]
    assert len(cards) == 4 and totals == [pytest.approx(cards[0] + cards[2], abs=.1), pytest.approx(cards[1] + cards[3], abs=.1)]
    between = [float(number.replace("−", "-")) for number in
               re.findall(r'<span class="swap-by">.*?([+−][\d.]+)', page, re.S)]
    assert between == [pytest.approx(cards[1] - cards[0], abs=.11), pytest.approx(cards[3] - cards[2], abs=.11)]
    at = trades.would_complete_at(2, moves.rules_now(2, MONDAY), MONDAY)
    each = trades.compare(2, 200, 203, [player("Kanavi")], [player("Canyon")], at)["each"]
    assert f"{each[player('Kanavi')]:.1f}" in page and cards[0] in (round(each[player(name)], 1) for name in ("Kanavi", "Doran"))


def test_the_picture_shows_the_pair_with_the_widest_gap(visit, monkeypatch):
    for wide, narrow in (("Kanavi", "Doran"), ("Doran", "Kanavi")):
        each = {player("Kanavi"): 100, player("Canyon"): 100, player("Doran"): 100, player("Thanatos"): 100, player(wide): 150}
        monkeypatch.setattr(trades, "compare", lambda *args, each=each: {"weeks": [
            {"label": "Week 7", "kind": "regular", "change": -50, "first": (1, 2), "second": (2, 1)}], "each": each})
        assert f">{wide} <b>150.0</b>" in visit(ALEX, "/trades/2000")[1], narrow


def test_a_trade_of_others_shows_no_difference_to_you(visit):
    page = visit(PRIYA, "/trades/2001")[1]
    assert "Callum gives" in page and "Meera gives" in page and "You get" not in page
