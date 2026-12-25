"""Faults that a second pair of eyes found in the draft, and attacks that it has to survive."""

import itertools
import logging
import random
import sqlite3
import threading

import pytest

from database import connection as db
from services import draft, draft_clock
from services.draft_board import can_finish
from tests import draft_helpers as h
from tests.draft_helpers import NO_TEAM, SECOND, Browser, free
from tests.test_draft import state
from tests.test_draft_http import app, lobby, made, start, time  # noqa: F401  (fixtures)

SEASON_OVER = "UPDATE leagues SET status = 'complete', completed_at = 'x' WHERE id = 1"


# ── The wrong draft, the wrong team ──────────────────────────────────────────

@pytest.mark.parametrize("wanted", ["undefined", "null", "", "1.5", "-1", str(10**30)])
def test_a_broken_draft_number_never_means_the_real_draft(start, wanted):
    """A mistake in a script must not turn a practice tap into a real pick."""
    tom, _ = start(teams=2)
    tom.query = {"draft": wanted}
    assert not tom.lock_in(free("Mid")) and tom.status == 404 and tom.answer["error"] == "no_such_draft"
    assert not tom.post("admin/undo", turn=1, current_turn=1) and tom.status == 404
    assert tom.client.get("/l/1/draft", headers=tom.headers, query_string=tom.query).status_code == 404
    assert made() == []


def test_a_team_that_joined_after_kick_off_only_watches(start, app):
    start(teams=2)
    h.join(1, 3, 3)
    late = Browser(app, 3)
    late.poll()
    tap = {"turn": 1, "item": ["player", 3], "page": "her-page", "tap": 1, "knows": 0}
    for path, body in [("queue", {"items": [["player", 3]], "before": [], "list_no": 0}), ("autopick", {"on": True}), ("here", {}),
                       ("ready", {"on": True}), ("choose", tap), ("pick", {**tap, "token": "x" * 8})]:
        assert not late.post(path, **body) and late.status == 409, path
    assert made() == []


def test_kick_off_leaves_nobody_out(lobby, app, time):
    """Somebody accepts his invitation just before the commissioner, whose page names the draft, starts it."""
    lobby(teams=2)
    tom = Browser(app, 1)
    tom.query = {"draft": tom.poll()["id"]}
    h.join(1, 3, 3)
    assert tom.post("admin/start") and set(tom.state["order"]) == {1, 2, 3}


def test_a_token_that_cannot_be_stored(start):
    tom, _ = start(teams=2)
    response = tom.client.post("/l/1/draft/pick", headers=tom.headers, content_type="application/json",
                               data=b'{"turn": 1, "item": ["player", 3], "page": "his-page", "tap": 1, "knows": 0,'
                                    b' "token": "\\ud800\\ud800\\ud800aaaaa"}')
    assert response.status_code == 400 and made() == []


# ── In the room means heard from within the last 30 seconds ──────────────────

def test_thirty_seconds_count_from_the_last_question(start, time):
    """`last_seen_ms` is written only every five seconds. That must not cost him any of the thirty."""
    tom, priya = start(teams=2)
    time.wait(10, tom, priya)                            # the last one that is written down is the sixth
    time.wait(30, tom)
    assert 2 in tom.poll()["here"]
    time.wait(6, tom)
    assert 2 not in tom.poll()["here"]


# ── A league that is over ────────────────────────────────────────────────────

def test_a_practice_draft_left_open_in_a_finished_league(lobby, app, time, caplog):
    """The database refuses every change there. The clock must not trip over it each second for ever,
    and the health page must not stay red because of it."""
    lobby(teams=2)
    tom = Browser(app, 1)
    tom.poll()
    assert tom.post("mock")
    practice = Browser(app, 1, draft_id=tom.answer["draft"])
    db.query(SEASON_OVER)
    with caplog.at_level(logging.ERROR):
        time.wait(40)
    assert not caplog.records and draft_clock.problem() is None
    assert practice.poll()["kind"] == "mock"             # looking at it is allowed


def test_a_finished_league_that_never_drafted(lobby, app, time):
    lobby(teams=2)
    tom = Browser(app, 1)
    tom.poll()
    h.join(1, 3, 3)
    db.query(SEASON_OVER)
    time.wait(60)
    assert tom.poll()["status"] == "lobby"


# ── Rehearsals ───────────────────────────────────────────────────────────────

def test_a_commissioner_without_a_team_can_end_his_rehearsal(lobby, app, time):
    lobby(teams=2)
    boss, tom = Browser(app, NO_TEAM), Browser(app, 1)
    assert boss.post("admin/mock") and tom.poll()["practice"] == boss.answer["draft"]
    assert Browser(app, 2).post("admin/mock/end") is False
    assert boss.post("admin/mock/end")
    time.wait(1, tom)
    assert Browser(app, 1).poll()["practice"] is None and state()["status"] == "lobby"


def test_a_practice_draft_that_is_ended_while_somebody_taps(lobby, app, time, monkeypatch):
    lobby(teams=2)
    boss = Browser(app, 1)
    assert boss.post("admin/mock")
    tom = Browser(app, 2, draft_id=boss.answer["draft"])
    tom.poll()

    def ended_just_now(league_id, draft_id, *args, **more):
        db.query("DELETE FROM drafts WHERE league_id = ? AND id = ?", (league_id, draft_id))
        draft.get_draft(league_id, draft_id)

    monkeypatch.setattr(draft, "choose", ended_just_now)
    assert not tom.choose(["player", 3]) and tom.status == 404 and tom.answer["error"] == "no_such_draft"


# ── Cut off half-way ─────────────────────────────────────────────────────────

TABLES = ("drafts", "draft_teams", "draft_turns", "draft_selections", "draft_queue_items", "draft_events", "leagues",
          "roster_spots")
ACTIONS = {
    "undo": lambda tom: tom.post("admin/undo", turn=1, current_turn=2),
    "start": lambda tom: tom.post("admin/start"),
    "order": lambda tom: tom.post("admin/order", teams=[3, 2, 1]),
    "turns": lambda tom: tom.post("admin/order", teams=tom.state["order"][:0:-1]),
    "list": lambda tom: tom.save_list([free("Mid"), free("Support")]),
    "mock": lambda tom: tom.post("mock"),
}


@pytest.mark.parametrize("name", ACTIONS)
def test_cut_off_at_every_single_write(lobby, app, time, monkeypatch, name):
    lobby(teams=3)
    tom = Browser(app, 1)
    tom.poll()
    if name in ("undo", "turns"):
        assert tom.post("admin/start") and tom.lock_in(free("Mid"))
    if name == "turns":
        assert tom.post("admin/pause")
    assert tom.save_list([free("Top"), free("ADC")])

    def everything():
        return [[tuple(row) for row in db.query(f"SELECT * FROM {table} ORDER BY 1, 2, 3, 4")] for table in TABLES]

    before, real_query = everything(), db.query
    for stop_at in itertools.count(1):
        writes = itertools.count(1)

        def query(sql, args=()):
            if sql.split()[0] in ("INSERT", "UPDATE", "DELETE") and next(writes) == stop_at:
                raise sqlite3.OperationalError("the disk is full")
            return real_query(sql, args)

        with monkeypatch.context() as patch:
            patch.setattr(db, "query", query)
            done = ACTIONS[name](tom)
        if done:
            break
        assert everything() == before, f"write {stop_at}"
    assert stop_at > 2


# ── The last moment ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("tap", ["choose", "lock_in"])
def test_a_tap_does_not_become_late_by_waiting_for_the_database(start, time, monkeypatch, tap):
    """He taps half a second before zero, but somebody else is just writing and he has to wait three seconds."""
    tom, _ = start(teams=2)
    tom.poll()
    wish = h.who_fits(1)[9]
    time.wait(59, tom)
    time.ms += 500
    real_transaction, waited = db.transaction, []

    def transaction():
        if not waited:
            waited.append(True)
            time.ms += 3000
        return real_transaction()

    monkeypatch.setattr(db, "transaction", transaction)
    assert getattr(tom, tap)(wish), tom.answer
    if tap == "choose":
        time.wait(1, tom)
    assert made() == [(wish, "chosen" if tap == "choose" else "manual")]
    assert tom.poll()["deadline_ms"] == time.ms + 60 * SECOND        # and the next one still gets all of his time


def test_the_clock_and_a_tap_in_the_very_last_moment(start, time):
    """Fourteen times: the tap comes with the last millisecond that counts, together with two clocks."""
    browsers = start(teams=2)
    for turn in range(1, 15):
        now_state = state()
        up = browsers[now_state["order"][turn - 1] - 1]
        up.poll()
        wish = h.who_fits(up.state["order"][turn - 1])[-1]
        time.ms = now_state["deadline_ms"] + draft.GRACE_MS
        barrier = threading.Barrier(3)

        def one_clock():
            barrier.wait()
            time.ms += 1
            draft.tick_all()

        def tap():
            barrier.wait()
            up.lock_in(wish)

        threads = [threading.Thread(target=job) for job in (one_clock, tap, one_clock)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert len(made()) == turn
        if up.status == 200:
            assert made()[-1] == (wish, "manual")
        else:
            assert up.answer["error"] == "turn_passed" and made()[-1][1] == "auto"


# ── can_finish() against a slower way that is easier to trust ────────────────

def _can_match(everybody, choices, allowed):
    """Can each of `everybody` get a choice of his own?"""
    taken = {}

    def place(one, tried):
        for number, choice in enumerate(choices):
            if number not in tried and allowed(one, choice):
                tried.add(number)
                if number not in taken or place(taken[number], tried):
                    taken[number] = one
                    return True
        return False

    return all(place(one, set()) for one in everybody)


def test_can_finish_is_right_for_thousands_of_odd_drafts():
    rnd, roles, answers = random.Random(5), ["Top", "Mid", "ADC", "Team"], []
    for _ in range(3000):
        slots = [{"slot": str(number), "roles": rnd.sample(roles, rnd.randint(1, 3))} for number in range(rnd.randint(1, 4))]
        teams = [[rnd.choice(roles) for _ in range(rnd.randint(0, len(slots)))] for _ in range(rnd.randint(1, 4))]
        left = {role: rnd.randint(0, 4) for role in roles}

        owned = [(team, role) for team, drafted in enumerate(teams) for role in drafted]
        nobodys = [("free", role) for role in roles for _ in range(left[role])]
        places = [(team, tuple(slot["roles"])) for team in range(len(teams)) for slot in slots]
        right = (_can_match(owned, places, lambda man, place: man[0] == place[0] and man[1] in place[1])
                 and _can_match(places, owned + nobodys,
                                lambda place, man: man[0] in (place[0], "free") and man[1] in place[1]))
        assert can_finish(teams, left, slots) == right, (teams, left, slots)
        answers.append(right)
    assert 300 < sum(answers) < 2700                     # both answers happen often
