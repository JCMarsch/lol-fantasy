"""Adds, drops, moves that wait for the unlock, claims and the waiver order: services/moves.py and its pages.

Most tests use the season of tests/season_2027.py. On Tuesday week 6 has not locked yet: Duro is on waivers, and
Beth (206) and Alex (200) want him. The claims are settled at 20:00, rosters lock at 22:00. On Friday they are
locked until Sunday 22:00, and Alex has asked for Duro. The waiver order in both: 202, 203, 205, 207, 204, 206,
201, 200. Free players: Haetae and Casting (top), Roamer and VicLa (mid), Namgung (support), BNK FearX.
"""

import threading

import pytest

from database import connection as db
from database import moves as stored
from services import matchups, moves, rosters, rules
from services.rosters import MoveError
from tests import helpers, website
from tests.helpers import player, pro_team
from tests.season_2027 import ROSTER

TUESDAY, CLAIMS, LOCK = "2027-05-11T18:00:00Z", "2027-05-11T20:00:00Z", "2027-05-11T22:00:00Z"
FRIDAY, UNLOCK = "2027-05-14T17:40:00Z", "2027-05-16T22:00:00Z"
ORDER = [202, 203, 205, 207, 204, 206, 201, 200]


# ── Short ways to ask and to look ────────────────────────────────────────────

def ask(team_id, add=None, drop=None, now=TUESDAY, league_id=2):
    """Ask by name. Returns 'done', 'queued', 'waiting', or the code of the MoveError."""
    items = [player(name) if name else None for name in (add, drop)]
    try:
        return moves.request(league_id, team_id, *items, None, now)["status"]
    except MoveError as error:
        return str(error)


def team(team_id, league_id=2):
    return {row["name"] for row in stored.roster(league_id, team_id)}


def order(league_id=2):
    return stored.waiver_order(league_id)


def how(team_id, name, league_id=2):
    """[(status, reason)] of what this team asked for."""
    rows = db.query("""SELECT status, reason FROM roster_moves WHERE league_id = ? AND fantasy_team_id = ?
                       AND add_player_id = ? ORDER BY id""", (league_id, team_id, helpers.pid(name)))
    return [tuple(row) for row in rows]


def waiver(name, league_id=2):
    return db.one("SELECT * FROM waivers WHERE league_id = ? AND player_id = ? ORDER BY id DESC",
                  (league_id, helpers.pid(name)))


def change_rules(league_id=2, preset="Usual", **groups):
    if league_id == 2:
        groups = {"season": {"roster": ROSTER}, **groups}
    helpers.set_rules(league_id, rules.make(preset, **groups))


def everything(league_id=2):
    """All that moves and trades can change, to see that something has changed nothing."""
    tables = ("roster_spots", "roster_moves", "waivers", "trades", "trade_items", "trade_votes", "fantasy_teams",
              "fantasy_weeks", "league_log")
    return {table: [tuple(row) for row in db.query(f"SELECT * FROM {table} WHERE league_id = ? ORDER BY 1, 2, 3", (league_id,))]
            for table in tables}


def owners(item, league_id=2):
    return [row["fantasy_team_id"] for row in db.query("SELECT * FROM roster_now WHERE league_id = ?", (league_id,))
            if stored.item_in(row) == item]


@pytest.fixture
def tuesday(season_tuesday):
    """What was due before is done, as on a site where the job runs."""
    moves.catch_up(2, TUESDAY)


@pytest.fixture
def friday(season):
    moves.catch_up(2, FRIDAY)


# ── While rosters are open ───────────────────────────────────────────────────

def test_a_free_player_joins_at_once(tuesday):
    assert ask(203, "Haetae", "Thanatos") == "done"
    assert "Haetae" in team(203) and "Thanatos" not in team(203) and len(team(203)) == 6
    assert how(203, "Haetae") == [("done", None)]
    assert waiver("Thanatos")["clears_at"] == "2027-05-11T20:00:00Z"      # the claims of this evening
    assert order() == [202, 205, 207, 204, 206, 201, 200, 203]            # it cost Meera the second place


def test_a_free_add_can_be_free_of_charge(tuesday):
    change_rules(waivers={"free_add_costs_place": False})
    assert ask(203, "Haetae", "Thanatos") == "done" and order() == ORDER


def test_tapping_twice_changes_nothing(tuesday):
    ask(203, "Haetae", "Thanatos")
    ask(202, "Roamer", "Zeka")
    ask(204, None, "Kiin")
    ask(200, "Duro", "Bluffing")
    before = everything()
    assert [ask(203, "Haetae", "Thanatos"), ask(204, None, "Kiin"), ask(200, "Duro", "Bluffing")] == ["done", "done", "waiting"]
    assert everything() == before


def test_dropping_leaves_an_empty_place_that_somebody_can_fill(tuesday):
    assert ask(204, None, "Kiin") == "done" and len(team(204)) == 5
    assert ask(204, "Casting") == "done" and len(team(204)) == 6


def test_a_pro_team_is_added_like_a_player(tuesday):
    result = moves.request(2, 200, pro_team("BNK FearX"), pro_team("Gen.G"), 2, TUESDAY)
    assert result["status"] == "done" and {"BNK FearX"} == team(200) & {"BNK FearX", "Gen.G"}
    assert stored.open_waiver(2, pro_team("Gen.G"))["dropped_by_team_id"] == 200


@pytest.mark.parametrize("team_id, add, drop, code", [
    (200, "Faker", "Calix", "already_owned"), (200, "Haetae", "Faker", "not_on_roster"), (200, None, "Haetae", "not_on_roster"),
    (200, "Haetae", "Calix", "no_slot"), (200, "Haetae", None, "no_slot"), (200, None, None, "nothing_chosen"),
    (200, "Haetae", "Haetae", "same_player")])
def test_what_is_refused_changes_nothing(tuesday, team_id, add, drop, code):
    before = everything()
    assert ask(team_id, add, drop) == code and code in moves.WORDS
    assert everything() == before


def test_somebody_who_is_not_in_the_pool_cannot_be_added(tuesday):
    db.query("UPDATE competition_players SET active = 0 WHERE player_id = ?", (helpers.pid("Haetae"),))
    assert ask(203, "Haetae", "Thanatos") == "not_available"


@pytest.mark.parametrize("status", ["setup", "drafting"])
def test_nothing_moves_before_the_season(site, status):
    db.query("UPDATE leagues SET status = ? WHERE id = 2", (status,))
    assert ask(200, "Faker", now="2027-04-06T10:00:00Z") == "not_open"
    moves.catch_up(2, "2027-04-06T10:00:00Z")


def test_nothing_moves_after_the_season_or_in_an_empty_league(friday):
    assert ask(101, "Faker", league_id=1) == "not_open"
    before = everything(1)
    for league_id in (1, 3):
        moves.run_queued(league_id, FRIDAY)
        moves.run_claims(league_id, FRIDAY)
        assert moves.situation(league_id, FRIDAY) is None
    assert everything(1) == before


def test_the_other_league_is_left_alone(site):
    """The same player can be on a team in both leagues, and a move in one is not seen in the other."""
    now = "2027-04-06T10:00:00Z"
    before = everything(3)
    helpers.roster(2, 200, Mid="Faker")
    assert ask(200, "Chovy", "Faker", now) == "done"
    assert everything(3) == before
    assert ask(300, "Chovy", None, now, league_id=3) == "done"
    assert ask(301, "Faker", None, now, league_id=3) == "done"            # free there, on waivers in league 2
    assert ask(201, "Faker", None, now) == "waiting"


# ── Claims ───────────────────────────────────────────────────────────────────

def test_the_first_in_the_order_wins_the_claim(tuesday):
    moves.run_claims(2, CLAIMS)
    assert "Duro" in team(206) and "Kellin" not in team(206) and "Bluffing" in team(200)
    assert how(206, "Duro") == [("done", None)]
    assert how(200, "Duro") == [("failed", "Beth got Duro first. You still have Bluffing.")]
    assert order() == [202, 203, 205, 207, 204, 201, 200, 206]
    assert waiver("Duro")["status"] == "claimed" and waiver("Kellin")["clears_at"] == "2027-05-18T20:00:00Z"


def test_claims_are_settled_once_and_not_too_early(tuesday):
    before = everything()
    moves.run_claims(2, "2027-05-11T19:59:59Z")
    assert everything() == before
    moves.run_claims(2, CLAIMS)
    after = everything()
    moves.run_claims(2, CLAIMS)
    moves.catch_up(2, "2027-05-11T21:00:00Z")
    assert everything() == after


def test_a_click_after_the_run_was_due_settles_the_claims_first(tuesday):
    """The job may be a few minutes late. Nobody can use that."""
    assert ask(200, "Duro", "Bluffing", "2027-05-11T20:01:00Z") == "already_owned"
    assert "Duro" in team(206)


def test_after_a_win_it_is_somebody_elses_turn(tuesday):
    """Tom is first and wants two players. He gets the one he wants most, then he is last."""
    for name, drop in (("Thanatos", 203), ("Kiin", 204)):
        ask(drop, None, name)
    ask(202, "Kiin", "DuDu")
    ask(202, "Thanatos", "DuDu")
    ask(200, "Kiin", "Doran")
    ask(200, "Thanatos", "Doran")
    moves.run_claims(2, CLAIMS)
    assert "Kiin" in team(202) and "Thanatos" in team(200)
    assert how(202, "Thanatos") == [("failed", "Alex got Thanatos first.")]
    assert how(200, "Kiin") == [("failed", "Tom got Kiin first. You still have Doran.")]


def test_a_claim_ends_with_its_waiver(tuesday):
    """A claim that was lost can never come back when the player is dropped again."""
    moves.run_claims(2, CLAIMS)
    assert ask(206, "Namgung", "Duro", "2027-05-11T20:30:00Z") == "done"
    moves.run_claims(2, "2027-05-18T20:00:00Z")
    assert owners(player("Duro")) == [] and how(200, "Duro") == [("failed", "Beth got Duro first. You still have Bluffing.")]


def test_a_player_nobody_claims_is_free_afterwards(tuesday):
    ask(203, None, "Thanatos")
    moves.run_claims(2, CLAIMS)
    assert waiver("Thanatos")["status"] == "cleared"
    assert ask(202, "Thanatos", "DuDu", "2027-05-11T20:05:00Z") == "done"


def test_a_claim_cannot_be_kept_when_the_player_who_goes_has_gone(tuesday):
    change_rules(waivers={"free_add_costs_place": False})
    assert ask(206, "Namgung", "Kellin") == "done"
    moves.run_claims(2, CLAIMS)
    assert how(206, "Duro") == [("failed", "Kellin wasn't on your team any more.")] and "Duro" in team(200)


def test_asking_again_changes_who_goes(tuesday):
    ask(200, None, "Bluffing")
    assert ask(200, "Duro") == "waiting"
    assert [tuple(row) for row in db.query("SELECT drop_player_id FROM roster_moves WHERE id = 2000")] == [(None,)]
    assert len(how(200, "Duro")) == 1


def test_your_own_order_of_claims(tuesday):
    ask(203, None, "Thanatos")
    ask(200, "Thanatos", "Doran")
    first, second = [row["id"] for row in stored.open_moves_of(2, 200)]
    assert moves.try_earlier(2, 200, second, TUESDAY) is True
    wanted = [(stored.item_in(row, "add_"), stored.item_in(row, "drop_"), row["status"]) for row in stored.open_moves_of(2, 200)]
    assert wanted == [(player("Thanatos"), player("Doran"), "waiting"), (player("Duro"), player("Bluffing"), "waiting")]
    assert moves.try_earlier(2, 200, first, TUESDAY) is True              # first already: nothing happens
    assert moves.try_earlier(2, 203, second, TUESDAY) is False            # somebody else's
    moves.run_claims(2, CLAIMS)
    assert {"Thanatos", "Bluffing"} <= team(200)


def test_rolling_waivers(tuesday):
    change_rules(waivers={"mode": "rolling", "hours": 24})
    assert ask(203, None, "Thanatos", "2027-05-10T12:00:00Z") == "done"
    assert ask(200, "Thanatos", "Doran", "2027-05-10T13:00:00Z") == "waiting"
    moves.run_claims(2, "2027-05-11T11:59:00Z")
    assert "Thanatos" not in team(200)
    moves.run_claims(2, "2027-05-11T12:00:00Z")
    assert "Thanatos" in team(200)


def test_first_come_has_no_waivers(tuesday):
    change_rules(waivers={"mode": "first_come"})
    ask(203, None, "Thanatos")
    assert waiver("Thanatos") is None and ask(200, "Thanatos", "Doran") == "done"
    assert order() == ORDER


def test_claims_wait_while_rosters_are_locked(friday):
    """Rolling: he was dropped before the lock, and his time ends in the middle of it."""
    change_rules(waivers={"mode": "rolling", "hours": 24})
    stored.start_waiver(2, player("Duro"), 202, "2027-05-11T21:00:00Z", "2027-05-12T21:00:00Z")
    db.query("DELETE FROM roster_moves WHERE id = 2000")
    assert ask(200, "Duro", "Bluffing", FRIDAY) == "waiting"
    assert moves.settled_at(2, "2027-05-12T21:00:00Z", FRIDAY) == UNLOCK
    moves.run_claims(2, FRIDAY)
    assert "Duro" not in team(200)
    moves.run_claims(2, UNLOCK)
    assert "Duro" in team(200)


def test_claims_the_job_missed_are_settled_until_the_first_match(tuesday):
    """The site was down from before the claims until after the lock."""
    moves.run_claims(2, "2027-05-11T23:30:00Z")
    assert "Duro" in team(206)
    from_day = db.one("SELECT from_date FROM roster_now WHERE league_id = 2 AND player_id = ?", (helpers.pid("Duro"),))[0]
    assert from_day == rosters.effective_day(2, "2027-05-11T23:30:00Z")


def test_after_the_first_match_they_wait_for_the_unlock(tuesday):
    moves.run_claims(2, "2027-05-12T12:00:00Z")
    assert owners(player("Duro")) == []
    moves.run_claims(2, UNLOCK)
    assert "Duro" in team(206)


def test_the_page_of_a_missed_claim_says_when_it_is_settled_after_all(season_app, season_tuesday, set_clock):
    """Not a time that has gone by: the week began before the site was back, so it is the unlock."""
    moves.catch_up(2, TUESDAY)
    set_clock(2027, 5, 12, 12, 0)
    browser = season_app.test_client()
    website.sign_in(browser, 8)
    page = " ".join(browser.get("/l/2/moves").text.split())
    assert "Claim, settled Sun 16 May, 23:00" in page and "Claims are settled Sun 16 May, 23:00" in page
    assert "Tue 11 May, 21:00" not in page
    set_clock(2027, 5, 11, 23, 30)                       # no match yet: the next round of the jobs does it
    assert "Claim, settled Tue 11 May, 21:00" in " ".join(browser.get("/l/2/moves").text.split())


def test_claims_follow_a_run_that_moves(tuesday):
    db.query("UPDATE fantasy_weeks SET claims_at = '2027-05-11T19:00:00Z' WHERE league_id = 2 AND week_no = 6")
    moves.run_claims(2, "2027-05-11T19:00:00Z")
    assert "Duro" in team(206)


# ── During the lock ──────────────────────────────────────────────────────────

def test_a_move_during_the_lock_waits(friday):
    before = team(200)
    assert ask(203, "Haetae", "Thanatos", FRIDAY) == "queued" and ask(204, None, "Kiin", FRIDAY) == "queued"
    moves.run_queued(2, FRIDAY)
    assert team(200) == before and "Thanatos" in team(203)
    moves.run_queued(2, UNLOCK)
    assert "Duro" in team(200) and "Haetae" in team(203) and "Kiin" not in team(204)
    after = everything()
    moves.run_queued(2, UNLOCK)
    assert everything() == after


@pytest.mark.parametrize("mode, winner", [("weekly_run", 203), ("rolling", 203), ("first_come", 200)])
def test_who_gets_him_when_two_asked_during_the_lock(friday, mode, winner):
    """Alex asked first, Meera is higher in the waiver order."""
    change_rules(waivers={"mode": mode})
    assert ask(203, "Duro", "Career", FRIDAY) == "queued"
    moves.run_queued(2, UNLOCK)
    assert owners(player("Duro")) == [winner]
    loser = 403 - winner
    assert how(loser, "Duro")[0][0] == "failed" and " got Duro first." in how(loser, "Duro")[0][1]


def test_queued_moves_that_no_longer_work_say_why(friday):
    rosters.change(2, ROSTER, {200: ([player("Bluffing")], [])}, "2027-05-17", "commissioner")
    moves.run_queued(2, UNLOCK)
    assert how(200, "Duro") == [("failed", "Bluffing wasn't on your team any more.")]


def test_taking_a_move_back(friday):
    assert moves.cancel(2, 203, 2000, FRIDAY) is None    # not theirs
    assert moves.cancel(2, 200, 2000, FRIDAY) == "cancelled" == moves.cancel(2, 200, 2000, FRIDAY)
    moves.run_queued(2, UNLOCK)
    assert "Duro" not in team(200)


def test_too_late_to_take_it_back(friday):
    assert moves.cancel(2, 200, 2000, UNLOCK) == "done" and "Duro" in team(200)


# ── The order starts again after each week ───────────────────────────────────

def finish_week_6():
    db.query("UPDATE fantasy_weeks SET finalised_at = '2027-05-17T01:00:00Z' WHERE league_id = 2 AND week_no = 6")


def test_the_bottom_team_is_first_again_once_the_week_is_final(friday):
    db.query("UPDATE fantasy_teams SET waiver_rank = 9 - waiver_rank WHERE league_id = 2")
    moves.run_queued(2, UNLOCK)
    assert order() == [201, 206, 204, 207, 205, 203, 202, 200]            # not final yet, but Alex got Duro
    finish_week_6()
    moves.run_queued(2, "2027-05-17T01:05:00Z")
    table = [row["team_id"] for row in matchups.standings(2)]
    assert order() == table[::-1]
    # Once a week. What somebody uses after that stays used.
    top = next(row["name"] for row in stored.roster(2, table[-1]) if row["role"] == "Top")
    assert ask(table[-1], "Haetae", top, "2027-05-17T09:00:00Z") == "done"
    moves.run_queued(2, "2027-05-17T10:00:00Z")
    assert order()[-1] == table[-1]


def test_a_late_result_does_not_hold_up_the_next_week(friday):
    db.query("UPDATE fantasy_teams SET waiver_rank = 9 - waiver_rank WHERE league_id = 2")
    moves.run_queued(2, "2027-05-18T19:00:00Z")
    assert order() == [201, 206, 204, 207, 205, 203, 202, 200]            # turned round, and Alex got Duro
    moves.run_claims(2, "2027-05-18T20:00:00Z")          # the next claims are due: now it has to be done
    assert order() == [row["team_id"] for row in matchups.standings(2)][::-1]


@pytest.mark.parametrize("waivers", [{"reset_weekly": False}, {"mode": "first_come"}])
def test_leagues_whose_order_never_starts_again(friday, waivers):
    change_rules(waivers=waivers)
    db.query("UPDATE roster_moves SET status = 'cancelled', resolved_at = ? WHERE id = 2000", (FRIDAY,))
    db.query("UPDATE fantasy_teams SET waiver_rank = 9 - waiver_rank WHERE league_id = 2")
    finish_week_6()
    moves.run_queued(2, "2027-05-17T01:05:00Z")
    assert order() == ORDER[::-1]


# ── When something goes wrong ────────────────────────────────────────────────

def test_one_bad_move_does_not_stop_the_others(friday, monkeypatch):
    ask(203, "Haetae", "Thanatos", FRIDAY)
    ask(204, None, "Kiin", FRIDAY)
    real = rosters.change

    def breaks_for_meera(league_id, slots, changes, *rest):
        real(league_id, slots, changes, *rest)
        if 203 in changes:
            raise ZeroDivisionError("on purpose, after the roster has changed")
    monkeypatch.setattr(rosters, "change", breaks_for_meera)
    moves.run_queued(2, UNLOCK)
    assert "Duro" in team(200) and "Kiin" not in team(204) and "Thanatos" in team(203)
    assert how(203, "Haetae") == [("failed", moves.WORDS["our_fault"])]


@pytest.mark.parametrize("breaks", ["add_move", "start_waiver", "save_waiver_order"])
def test_a_move_that_is_cut_off_half_way_leaves_nothing_behind(tuesday, monkeypatch, breaks):
    def broken(*args):
        raise RuntimeError("the machine stops here")
    before = everything()
    monkeypatch.setattr(stored, breaks, broken)
    with pytest.raises(RuntimeError):
        ask(203, "Haetae", "Thanatos")
    assert everything() == before


def test_claims_that_are_cut_off_leave_nothing_behind_and_run_again(tuesday, monkeypatch):
    before = everything()
    with monkeypatch.context() as broken, pytest.raises(ZeroDivisionError):
        broken.setattr(stored, "claim_runs_done", lambda *args: 1 / 0)
        moves.run_claims(2, CLAIMS)
    assert everything() == before
    moves.run_claims(2, CLAIMS)
    assert "Duro" in team(206)


def test_messages_are_sent_afterwards_and_cannot_stop_anything(tuesday, monkeypatch):
    sent = []

    def notify(people, league_id, kind, text, url):
        sent.append((people, text, "Duro" in team(206)))
        raise OSError("no connection")
    monkeypatch.setattr("services.notify.send", notify)
    moves.run_claims(2, CLAIMS)
    assert sent == [([8], "Duro is on your team now. Kellin has left it.", True),
                    ([2], "Your claim for Duro failed. Beth got Duro first. You still have Bluffing.", True)]


class PowerCut(BaseException):
    """The server stops. Nothing in the app can catch it."""


@pytest.mark.parametrize("told_before", [0, 1])
def test_nobody_misses_a_message_when_the_server_stops_in_the_middle(tuesday, monkeypatch, told_before):
    """The claims and the messages about them are saved together, or neither is."""
    from services import notify
    store, calls = notify.messages.add, []

    def add(*details):
        calls.append(details)
        if len(calls) > told_before:
            raise PowerCut
        return store(*details)

    last = db.one("SELECT MAX(id) FROM notifications")[0]

    def told():
        return [(row["user_id"], row["message"]) for row in db.query("SELECT * FROM notifications WHERE id > ? ORDER BY id", (last,))]
    before = everything()
    with monkeypatch.context() as patch:
        patch.setattr(notify.messages, "add", add)
        with pytest.raises(PowerCut):
            moves.run_claims(2, CLAIMS)
    assert everything() == before and told() == []
    moves.run_claims(2, CLAIMS)
    moves.run_claims(2, CLAIMS)
    assert told() == [(8, "Duro is on your team now. Kellin has left it."),
                      (2, "Your claim for Duro failed. Beth got Duro first. You still have Bluffing.")]


# ── Leagues of every size, and another competition ───────────────────────────

def make_league(size, **groups):
    """League 7 with this many teams, 700 and up, in a competition of its own in Los Angeles."""
    db.query("""INSERT INTO competitions (id, code, year, split, name, region, time_zone)
                VALUES (7, 'LCS', 2027, 'Spring', 'LCS 2027 Spring', 'North America', 'America/Los_Angeles')""")
    for table, columns in (("competition_teams", "pro_team_id"), ("competition_players", "player_id, pro_team_id, role")):
        db.query(f"INSERT INTO {table} (competition_id, {columns}) SELECT 7, {columns} FROM {table} WHERE competition_id = 2")
    for number in range(size):
        db.query("INSERT INTO users (id, username, display_name, password_hash, created_at) VALUES (?, ?, ?, 'x', ?)",
                 (700 + number, f"person{number}", f"Person {number}", helpers.NOW))
    helpers.make_league(7, users=range(700, 700 + size))
    db.query("UPDATE league_competitions SET competition_id = 7 WHERE league_id = 7")
    change_rules(7, **groups)


@pytest.mark.parametrize("size", [2, 3, 5, 8])
@pytest.mark.parametrize("shape", ["Five roles", "Any four players", "Any three players"])
def test_everybody_wants_the_same_player(site, size, shape):
    make_league(size, season={"roster": rules.SHAPES[shape]}, waivers={"mode": "rolling", "hours": 24})
    stored.start_waiver(7, player("Faker"), 700, "2027-04-06T10:00:00Z", "2027-04-07T10:00:00Z")
    for number in reversed(range(size)):                 # the last in the order asks first
        assert ask(700 + number, "Faker", None, "2027-04-06T11:00:00Z", 7) == "waiting"
    moves.run_claims(7, "2027-04-07T10:00:00Z")
    assert owners(player("Faker"), 7) == [700] and order(7) == [*range(701, 700 + size), 700]
    assert all(how(700 + number, "Faker", 7)[0][0] == "failed" for number in range(1, size))


# ── At the same moment ───────────────────────────────────────────────────────

def at_once(*actions):
    """Start all of these at the same moment, each in its own thread. Returns what each gave back or raised."""
    start, results = threading.Barrier(len(actions)), [None] * len(actions)

    def run(number, action):
        start.wait()
        try:
            results[number] = action()
        except Exception as error:
            results[number] = error
    threads = [threading.Thread(target=run, args=pair) for pair in enumerate(actions)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return results


def test_eight_managers_add_one_free_player_at_the_same_moment(tuesday):
    supports = {200: "Bluffing", 201: "Cloud", 202: "Quantum", 203: "Career", 204: "Delight", 205: "Keria", 206: "Kellin", 207: "Andil"}
    results = at_once(*[lambda team_id=team_id, drop=drop: ask(team_id, "Namgung", drop) for team_id, drop in supports.items()])
    assert sorted(results) == ["already_owned"] * 7 + ["done"]
    assert len(owners(player("Namgung"))) == 1 and all(len(team(team_id)) == 6 for team_id in supports)


def test_the_claims_run_twice_at_the_same_moment(tuesday):
    results = at_once(*[lambda: moves.run_claims(2, CLAIMS)] * 4, lambda: ask(200, "Duro", "Bluffing", CLAIMS))
    assert results == [None] * 4 + ["already_owned"]
    assert owners(player("Duro")) == [206]
    assert db.one("SELECT COUNT(*) FROM roster_moves WHERE league_id = 2 AND add_player_id = ? AND status = 'done'",
                  (helpers.pid("Duro"),))[0] == 1


def test_one_manager_taps_twice_at_the_same_moment(tuesday):
    assert at_once(*[lambda: ask(203, "Haetae", "Thanatos")] * 4) == ["done"] * 4
    assert how(203, "Haetae") == [("done", None)]


# ── The pages ────────────────────────────────────────────────────────────────

ALEX, PRIYA, BETH, WATCHER, NEWCOMER = 2, 3, 8, 90, 92


@pytest.fixture
def visit(season_app, set_clock):
    """visit(user, address) opens a page of league 2, visit(user, address, {...}) sends a form. Returns (status, text)."""
    moves.catch_up(2, FRIDAY)
    client = season_app.test_client()

    def go(user_id, address, form=None, league_id=2):
        website.sign_in(client, user_id)
        address = f"/l/{league_id}{address}"
        answer = client.get(address) if form is None else client.post(address, data=form, follow_redirects=True)
        return answer.status_code, answer.get_data(as_text=True)
    return go


def code(name):
    return moves.item_code(player(name))


def test_everybody_can_open_the_list(visit):
    for user_id, league_id in ((ALEX, 2), (PRIYA, 2), (WATCHER, 2), (ALEX, 1), (WATCHER, 1), (NEWCOMER, 3)):
        status, page = visit(user_id, "/moves", league_id=league_id)
        assert status == 200 and "Moves" in page
    assert visit(91, "/moves")[0] == 404
    assert "The season is over" in visit(ALEX, "/moves", league_id=1)[1]
    assert "Moves open when the draft is over" in visit(NEWCOMER, "/moves", league_id=3)[1]


def test_only_you_see_what_you_asked_for(visit):
    assert "Duro for Bluffing" in visit(ALEX, "/moves")[1]
    for user_id in (PRIYA, WATCHER):
        assert "Duro for Bluffing" not in visit(user_id, "/moves")[1]
    page = visit(PRIYA, "/moves")[1]
    assert "added Quantum and dropped Duro" in page and "traded Viper to" in page


def test_ask_and_take_back_in_the_browser(visit):
    status, page = visit(PRIYA, f"/moves/new?add={code('Haetae')}")
    assert status == 200 and "Who goes?" in page and "Zeus" in page and "Faker" not in page
    status, page = visit(PRIYA, "/moves", {"add": code("Haetae"), "drop": code("Zeus")})
    assert status == 200 and "Saved." in page and "Haetae for Zeus" in page
    move_id = stored.open_moves_of(2, 201)[0]["id"]
    assert visit(ALEX, f"/moves/{move_id}/cancel", {})[0] == 404
    assert "Cancelled" in visit(PRIYA, f"/moves/{move_id}/cancel", {})[1]
    assert visit(PRIYA, f"/moves/{move_id}/earlier", {})[0] == 200


def test_the_list_says_why_something_failed(visit, set_clock):
    ask(203, "Duro", "Career", FRIDAY)
    set_clock(2027, 5, 17, 9, 0)
    moves.catch_up(2, "2027-05-17T09:00:00Z")
    assert "Meera got Duro first. You still have Bluffing." in visit(ALEX, "/moves")[1]
    assert "Meera got Duro first" not in visit(PRIYA, "/moves")[1]


def test_what_the_browser_sends_is_not_trusted(visit):
    """It names a player and never a slot, a team or an owner."""
    before = everything()
    for form in ({}, {"add": "Haetae"}, {"add": "player-999999", "drop": code("Zeus")}, {"add": "player-" + "9" * 40},
                 {"add": code("Haetae"), "drop": code("Doran")}, {"add": code("Doran"), "drop": code("Zeus")},
                 {"add": code("Haetae"), "slot": "Flex", "fantasy_team_id": "200"}):
        status, _ = visit(PRIYA, "/moves", form)
        assert status in (200, 400, 404), form
    assert visit(PRIYA, "/moves/new?add=player-999999")[0] == 404
    assert visit(PRIYA, "/moves/new?add=nonsense")[0] in (200, 302)
    assert everything() == before


def test_who_may_not_move_anybody(visit):
    form = {"add": code("Haetae"), "drop": code("Zeus")}
    assert visit(WATCHER, "/moves", form)[0] == 403      # no team
    assert visit(91, "/moves", form)[0] == 404           # not in the league
    assert visit(ALEX, "/moves", form, league_id=1)[0] == 409             # the season is over
    assert visit(NEWCOMER, "/moves", form, league_id=3)[0] == 403


def test_the_add_page_in_every_situation(visit, set_clock):
    assert "is on Alex&#39;s team" in visit(PRIYA, f"/moves/new?add={code('Doran')}")[1]
    assert "is on your team" in visit(ALEX, f"/moves/new?add={code('Doran')}")[1]
    assert "isn&#39;t on your team" in visit(PRIYA, f"/moves/new?drop={code('Doran')}")[1]
    assert "Rosters are locked, so this is tried when they open" in visit(ALEX, f"/moves/new?drop={code('Doran')}")[1]
    assert "The season is over" in visit(ALEX, f"/moves/new?add={code('Doran')}", league_id=1)[1]
    set_clock(2027, 5, 17, 9, 0)
    moves.catch_up(2, "2027-05-17T09:00:00Z")
    assert "At once" in visit(PRIYA, f"/moves/new?add={code('Haetae')}")[1]
    assert "is on waivers" in visit(PRIYA, f"/moves/new?add={code('Bluffing')}")[1]
