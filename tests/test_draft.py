"""The draft engine by itself, on a fake clock. The same rules through the website: test_draft_http.py.

The numbers 34 to 41 are the owner's requirements in the draft plan.
"""

import inspect
import json
import os
import random
import re
import sqlite3
import threading

import pytest

from database import connection as db
from services import draft, draft_board, draft_mock, draft_text, rosters, rules
from services.draft_board import DraftError, can_finish
from tests import draft_helpers as h
from tests.draft_helpers import FULL, ROLES, SECOND, START, free, picks
from tests.helpers import league_tables, unsafe_sql

FLEX = {"slot": "Flex", "roles": ROLES}


@pytest.fixture
def kick_off(tmp_path, monkeypatch):
    """kick_off(teams=2, pick_seconds=30) builds the site and starts the real draft of league 1 at START."""
    def start(name="draft.db", **options):
        monkeypatch.setenv("DATABASE_PATH", str(tmp_path / name))
        h.build(tmp_path / name, **options)
        draft_id = draft.open_lobby(1)
        assert draft_id == 1
        draft.kick_off(1, 1, h.points(), now=START)
    return start


def state(team_id=None):
    return draft.state(1, 1, team_id, now=START)


def seat(team_id):
    return db.one("SELECT * FROM draft_teams WHERE draft_id = 1 AND team_id = ?", (team_id,))


def save_list(team_id, items, now=START):
    return draft.set_queue(1, 1, team_id, items, draft_board.get_list(1, 1, team_id), now)


def tick_until(end, start=START):
    """The server's clock, once a second."""
    for moment in range(start, end + 1, SECOND):
        draft.tick(1, 1, moment)


def alive(now):
    """As if the clock had ticked all the time until now."""
    db.query("UPDATE drafts SET tick_ms = ? WHERE id = 1", (now,))


def let_time_run_out():
    """Jump to just after the deadline. Returns the new time."""
    deadline = draft_board.get_draft(1, 1)["deadline_ms"]
    alive(deadline)
    assert draft.tick(1, 1, deadline + 2 * SECOND)
    return deadline + 2 * SECOND


def let_everything_run_out():
    while draft_board.get_draft(1, 1)["status"] == "running":
        let_time_run_out()


def refused(code, function, *args, **options):
    with pytest.raises(DraftError) as error:
        function(*args, **options)
    assert str(error.value) == code


# ── The owner's requirements ─────────────────────────────────────────────────

def test_34_an_absent_manager_gets_his_list_in_order(kick_off):
    kick_off(teams=2, misses_before_autopick=0)
    wishes = [free("Mid"), free("Mid", 1), free("Mid", 2), free("Top"), free("Support")]
    assert save_list(1, wishes) == []
    now = START
    while state()["status"] == "running":
        turn, order = state()["turn_no"], state()["order"]
        if order[turn - 1] == 1:
            now = let_time_run_out()
        else:
            now += SECOND
            alive(now)
            item = next(item for item in h.who_fits(2) if item not in wishes)
            draft.pick(1, 1, turn, 2, item, f"turn-{turn}", now=now)
    got = [(pick["item"], pick["source"]) for pick in state()["picks"] if pick["team"] == 1]
    # One mid for Mid, one for Flex. The third one does not fit any more, so he is passed over.
    assert got[:4] == [(wishes[0], "queue"), (wishes[1], "queue"), (wishes[3], "queue"), (wishes[4], "queue")]
    assert {source for _, source in got[4:]} == {"auto"}


def test_35_the_last_selection_before_zero_is_used(kick_off):
    kick_off()
    first, second = free("Top"), free("Mid")
    save_list(1, [free("ADC")])
    tick_until(START + 58 * SECOND)
    draft.choose(1, 1, 1, 1, first, START + 58 * SECOND)
    draft.choose(1, 1, 1, 1, second, START + 59 * SECOND)
    assert state(1)["suggested"] == {"item": second, "source": "chosen", "place": None}
    tick_until(START + 62 * SECOND, START + 59 * SECOND)
    pick = state()["picks"][0]
    assert (pick["item"], pick["source"]) == (second, "chosen")
    assert seat(1)["misses"] == 0 and seat(1)["chosen_player_id"] is None


def test_35_a_change_counts_until_one_and_a_half_seconds_after_zero(kick_off):
    kick_off()
    tick_until(START + 60 * SECOND)
    draft.choose(1, 1, 1, 1, free("Mid"), START + 61_500)
    refused("turn_passed", draft.choose, 1, 1, 1, 1, free("Top"), START + 61_501)
    refused("turn_passed", draft.pick, 1, 1, 1, 1, free("Top"), "late", now=START + 61_501)
    assert draft.tick(1, 1, START + 61_501)
    assert state()["picks"][0]["item"] == ("player", 3)


def test_36_a_player_on_the_list_goes_and_the_next_one_is_suggested(kick_off):
    kick_off()
    first, second = free("Mid"), free("Mid", 1)
    save_list(2, [first, second])
    assert state(2)["suggested"] == {"item": first, "source": "queue", "place": 1}
    tick_until(START + 20 * SECOND)
    draft.pick(1, 1, 1, 1, first, "tap", now=START + 20 * SECOND)
    answer = state(2)
    assert answer["queue"][0] == {"item": first, "problem": "taken", "taken_by": 1}
    assert answer["suggested"] == {"item": second, "source": "queue", "place": 1}
    assert answer["deadline_ms"] == START + 80 * SECOND                  # a full clock


@pytest.mark.parametrize("seed", range(4))
def test_37_nothing_is_drafted_before_its_time(kick_off, seed):
    """People do things at random: lists, selections, autopick, leaving, coming back. Still every
    pick by the server comes after its deadline, nobody present gets less than the full clock, and
    what the page promised is what was drafted."""
    kick_off(teams=4, pick_seconds=24, misses_before_autopick=2, autopick_countdown=12)
    rnd, now = random.Random(seed), START
    turn_began = {1: START}
    while True:
        now += SECOND
        with db.reading():
            before = state()
            if before["status"] == "complete":
                break
            turn = before["turn_no"]
            team = before["order"][turn - 1]
            promised = state(team)["suggested"]
        if draft.tick(1, 1, now):
            turn_began[turn + 1] = now
            pick = state()["picks"][-1]
            assert (pick["item"], pick["source"]) == (promised["item"], promised["source"])
            continue

        somebody, dice = rnd.randint(1, 4), rnd.random()
        if dice < .05:
            save_list(somebody, rnd.sample(sorted(draft_board.pool(1)), 5), now)
        elif dice < .08:
            draft.autopick(1, 1, somebody, True, now=now)
        elif dice < .10:
            draft.i_am_here(1, 1, somebody, now)
        elif dice < .15:
            draft.choose(1, 1, turn, team, rnd.choice(h.who_fits(team)), now)
        elif dice < .17:
            draft.pick(1, 1, turn, team, rnd.choice(h.who_fits(team)), f"tap-{turn}", now=now)
            turn_began[turn + 1] = now
        elif dice > .60:
            draft.seen(1, 1, somebody, now)

    by_server = h.events("autopick")
    assert by_server
    for at, detail in by_server:
        assert at > detail["deadline"] and at - turn_began[detail["turn"]] > 12 * SECOND
    assert db.one("SELECT COUNT(*) FROM roster_now WHERE league_id = 1")[0] == 4 * 7


def test_38_autopick_has_a_visible_countdown_and_coming_in_stops_it(kick_off):
    kick_off(teams=2, autopick_countdown=20)
    draft.autopick(1, 1, 2, True, now=START)
    draft.pick(1, 1, 1, 1, free("Mid"), "tap", now=START)
    assert (state()["is_countdown"], state()["deadline_ms"]) == (1, START + 20 * SECOND)
    tick_until(START + 21 * SECOND)
    assert len(picks()) == 1
    version = state()["version"]
    draft.i_am_here(1, 1, 2, START + 21 * SECOND)
    assert (state()["is_countdown"], state()["deadline_ms"]) == (0, START + 81 * SECOND)
    assert state()["version"] > version and seat(2)["autopick"] == 0     # everybody sees the new time
    draft.autopick(1, 1, 2, True, now=START + 22 * SECOND)
    draft.i_am_here(1, 1, 2, START + 23 * SECOND)
    assert state()["deadline_ms"] == START + 81 * SECOND                 # not twice in one turn


@pytest.mark.parametrize("seconds_ago, is_countdown, length", [(60, 1, 15), (10, 0, 90)])
def test_38_the_first_pick_of_the_draft_when_that_manager_cannot_come(tmp_path, monkeypatch,
                                                                     seconds_ago, is_countdown, length):
    """Away: the short countdown from the very first pick. Still in the lobby a moment ago: the full clock."""
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "draft.db"))
    h.build(tmp_path / "draft.db", teams=2, pick_seconds=90)
    draft.open_lobby(1)
    draft.set_order(1, 1, [1, 2], now=START - 120 * SECOND)
    draft.autopick(1, 1, 1, True, now=START - 120 * SECOND)
    draft.i_am_here(1, 1, 1, now=START - seconds_ago * SECOND)
    draft.kick_off(1, 1, h.points(), now=START)
    now = draft_board.get_draft(1, 1)
    assert (now["is_countdown"], now["deadline_ms"] - START) == (is_countdown, length * SECOND)


def test_38_the_countdown_is_never_longer_than_the_normal_clock(kick_off):
    kick_off(teams=2, pick_seconds=12, autopick_countdown=60)
    draft.autopick(1, 1, 2, True, now=START)
    draft.pick(1, 1, 1, 1, free("Mid"), "tap", now=START)
    assert (state()["is_countdown"], state()["deadline_ms"]) == (1, START + 12 * SECOND)


def test_38_coming_back_while_paused(kick_off):
    kick_off(teams=2)
    draft.autopick(1, 1, 2, True, now=START)
    draft.pick(1, 1, 1, 1, free("Mid"), "tap", now=START)
    draft.pause(1, 1, now=START + SECOND)
    draft.i_am_here(1, 1, 2, START + 2 * SECOND)
    assert state()["paused_ms"] == 60 * SECOND and state()["deadline_ms"] is None
    draft.resume(1, 1, now=START + 9 * SECOND)
    assert state()["deadline_ms"] == START + 69 * SECOND


def test_38_i_cannot_make_it_survives_a_look_at_the_lobby(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "draft.db"))
    h.build(tmp_path / "draft.db", teams=2)
    draft.open_lobby(1)
    long_ago = START - 9000 * SECOND
    draft.autopick(1, 1, 1, True, now=long_ago)
    draft.seen(1, 1, 1, long_ago + 1000 * SECOND)
    wish = free("Mid", 3)
    save_list(1, [wish], long_ago + 2000 * SECOND)
    assert state(1)["queue"] == [{"item": wish, "problem": None, "taken_by": None}]
    assert seat(1)["autopick"] == 1
    draft.kick_off(1, 1, h.points(), now=START)
    assert (state()["is_countdown"], state()["deadline_ms"]) == (1, START + 15 * SECOND)
    tick_until(START + 17 * SECOND)
    assert (state()["picks"][0]["item"], state()["picks"][0]["source"]) == (wish, "queue")


def test_40_in_the_room_it_is_always_the_full_clock(kick_off):
    """Both managers sit there and never lock anything in, four turns each."""
    kick_off(teams=2)
    now = START
    for number in range(8):
        before = state()
        assert before["is_countdown"] == 0 and before["deadline_ms"] == now + 60 * SECOND
        promised = state(before["order"][number])["suggested"]
        while len(picks()) == number:
            now += SECOND
            draft.seen(1, 1, 1, now)
            draft.seen(1, 1, 2, now)
            draft.tick(1, 1, now)
        assert now > before["deadline_ms"]
        assert state()["picks"][number]["item"] == promised["item"]
    assert seat(1)["misses"] == seat(1)["autopick"] == 0


def test_40_a_lost_connection_changes_nothing(kick_off):
    kick_off(teams=2)
    tick_until(START + 9 * SECOND)
    draft.seen(1, 1, 1, START + 9 * SECOND)                              # and then he is gone
    tick_until(START + 60 * SECOND, START + 10 * SECOND)
    assert len(picks()) == 0 and state()["is_countdown"] == 0
    draft.autopick(1, 1, 2, True, now=START)
    tick_until(START + 62 * SECOND, START + 61 * SECOND)
    assert state()["is_countdown"] == 1
    draft.seen(1, 1, 2, START + 70 * SECOND)                             # one request for news is enough
    assert (state()["is_countdown"], state()["deadline_ms"]) == (0, START + 130 * SECOND)


def test_41_with_every_page_closed_the_draft_finishes_from_the_lists(kick_off):
    kick_off(teams=3)
    wishes = {team: [free(role, team) for role in ROLES] for team in (1, 2, 3)}
    for team, items in wishes.items():
        save_list(team, items, START - 100 * SECOND)
    let_everything_run_out()
    for team, items in wishes.items():
        assert [pick["item"] for pick in state()["picks"] if pick["team"] == team][:5] == items


# ── Lists ────────────────────────────────────────────────────────────────────

def test_39_an_old_list_is_not_saved_over_a_newer_one(kick_off):
    kick_off()
    old = []
    draft.set_queue(1, 1, 1, [free("Mid")], old, START)
    refused("changed_on_another_device", draft.set_queue, 1, 1, 1, [free("Top")], old, START)
    assert draft_board.get_list(1, 1, 1) == [free("Mid")]


def test_the_same_list_sent_twice_is_not_a_conflict(kick_off):
    """The answer to the first one got lost, so the page sends it again."""
    kick_off()
    assert draft.set_queue(1, 1, 1, [free("Mid")], [], START) == []
    assert draft.set_queue(1, 1, 1, [free("Mid")], [], START) == []


def test_a_pick_does_not_get_in_the_way_of_the_list(kick_off):
    """He is dragging a player in his list at the moment his own turn ends."""
    kick_off(teams=2)
    save_list(1, [free("Mid"), free("Top")])
    before = draft_board.get_list(1, 1, 1)
    let_time_run_out()
    draft.set_queue(1, 1, 1, before[::-1], before, START + 62 * SECOND)
    assert draft_board.get_list(1, 1, 1) == before[::-1]


def test_problems_in_a_list_are_reported(kick_off):
    kick_off()
    mid, stranger = free("Mid"), ("player", 9999)
    assert save_list(1, [mid, mid, stranger]) == [(mid, "twice"), (stranger, "not_available")]
    assert draft_board.get_list(1, 1, 1) == [mid]


def test_other_devices_are_told_and_an_unchanged_page_gets_a_short_answer(kick_off):
    kick_off()
    first = state(1)
    short = draft.state(1, 1, 1, first["version"], first["mine"])
    assert set(short) == {"now", "version", "mine", "here"}
    save_list(1, [free("Mid")])
    assert draft.state(1, 1, 1, first["version"], first["mine"])["queue"][0]["item"] == free("Mid")


# ── What others may see, and the feed ────────────────────────────────────────

def test_nobody_reads_another_managers_list_or_selection(kick_off):
    kick_off()
    # The two best projected would be named in anybody's suggestion, so take two others.
    listed, chosen = h.who_fits(1)[-1], h.who_fits(1)[-2]
    save_list(2, [listed])
    draft.choose(1, 1, 1, 1, chosen, START)
    for reader in (None, 3):
        text = json.dumps(state(reader))
        assert json.dumps(listed) not in text and json.dumps(chosen) not in text and "chosen_player_id" not in text
    assert state(2)["chosen"] is None and state(1)["queue"] == []
    assert not h.events("choose") and not h.events("queue")
    refused("no_such_draft", draft.state, 2, 1)


def test_the_feed_says_why_the_server_drafted(kick_off):
    kick_off(teams=2)
    mid = free("Mid")
    save_list(1, [free("Top"), mid])
    save_list(2, [free("Top")])
    draft.choose(1, 1, 1, 1, mid, START)
    for _ in range(4):
        let_time_run_out()
    texts = [line["text"] for line in draft_text.feed(1, 1) if line["kind"] == "autopick"]
    best = [db.one("SELECT name FROM players WHERE id = ?", (row["player_id"],))["name"] for row in picks()[2:3]]
    assert texts[:3] == ["Time ran out for Team1. Drafted Mid1, the player they had selected.",
                         "Time ran out for Team2. Drafted Top1, 1st on their list.",
                         f"Time ran out for Team2. Drafted {best[0]}, best projected. Nobody on their list was left."]


def test_the_feed_counts_the_list_as_the_room_does(kick_off):
    """The first two on the list are gone. The room calls the third "1st on your list", so the feed must not say 3rd."""
    kick_off(teams=2)
    one, two, three = free("Mid"), free("Mid", 1), free("Mid", 2)
    save_list(2, [one, two, three])
    draft.assign(1, 1, 1, 1, one, 1, "first")
    draft.assign(1, 1, 2, 2, free("Top"), 1, "second")
    draft.assign(1, 1, 3, 2, free("ADC"), 1, "third")
    draft.assign(1, 1, 4, 1, two, 1, "fourth")
    draft.assign(1, 1, 5, 1, free("Support"), 1, "fifth")
    assert state(2)["suggested"] == {"item": three, "source": "queue", "place": 1}
    let_time_run_out()
    assert draft_text.feed(1, 1)[-1]["text"] == "Time ran out for Team2. Drafted Mid3, 1st on their list."


def test_every_error_code_has_a_sentence():
    folder = os.path.join(os.path.dirname(__file__), "..")
    for path in ("services/draft.py", "services/draft_board.py", "services/draft_mock.py", "blueprints/draft.py"):
        with open(os.path.join(folder, path), encoding="utf-8") as f:
            source = f.read()
        codes = set(re.findall(r'DraftError\("(\w+)"\)', source)) | set(re.findall(r'return "([a-z]+_[a-z_]+)"', source))
        assert codes - set(draft_text.REFUSED) - {"already_done"} == set(), path


@pytest.mark.parametrize("number, text", [(1, "1st"), (2, "2nd"), (3, "3rd"), (4, "4th"), (11, "11th"), (12, "12th"),
                                          (13, "13th"), (21, "21st"), (112, "112th")])
def test_ordinals(number, text):
    assert draft_text.ordinal(number) == text


# ── The clock ────────────────────────────────────────────────────────────────

def test_twenty_clocks_at_once_make_one_pick(kick_off):
    kick_off()
    tick_until(START + 60 * SECOND)
    barrier = threading.Barrier(20)

    def one_clock():
        barrier.wait()
        draft.tick(1, 1, START + 62 * SECOND)

    threads = [threading.Thread(target=one_clock) for _ in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(picks()) == 1 and state()["turn_no"] == 2
    assert state()["deadline_ms"] == START + 122 * SECOND


def test_pause_and_a_server_that_was_down_do_not_use_up_the_clock(kick_off):
    kick_off()
    tick_until(START + 40 * SECOND)
    draft.pause(1, 1, now=START + 40 * SECOND)
    draft.tick(1, 1, START + 999 * SECOND)
    assert len(picks()) == 0
    draft.resume(1, 1, now=START + 500 * SECOND)
    assert state()["deadline_ms"] == START + 520 * SECOND
    tick_until(START + 505 * SECOND, START + 500 * SECOND)
    # Five minutes without a server. His tap arrives before the clock ticks for the first time.
    assert draft.pick(1, 1, 1, 1, free("Mid"), "tap", now=START + 805 * SECOND) == "ok"
    draft.tick(1, 1, START + 806 * SECOND)
    draft.tick(1, 1, START + 2000 * SECOND)
    assert len(picks()) == 1


def test_coming_back_after_the_server_was_down_still_stops_the_countdown(kick_off):
    kick_off(teams=2)
    draft.autopick(1, 1, 2, True, now=START)
    draft.pick(1, 1, 1, 1, free("Mid"), "tap", now=START)                # his countdown would end at 15 seconds
    draft.seen(1, 1, 2, START + 300 * SECOND)
    assert (state()["is_countdown"], state()["deadline_ms"]) == (0, START + 360 * SECOND)


def test_two_missed_turns_start_the_countdown_and_a_pick_by_hand_ends_it(kick_off):
    kick_off(teams=2)
    for _ in range(4):
        let_time_run_out()
    assert seat(1)["autopick"] == seat(2)["autopick"] == 1 and seat(1)["misses"] == 2
    assert state()["is_countdown"] == 1
    draft.pick(1, 1, 5, 1, h.who_fits(1)[0], "back", now=state()["deadline_ms"] - SECOND)
    assert seat(1)["autopick"] == 0


def test_a_draft_without_a_clock(kick_off):
    kick_off(teams=2, pick_seconds=0)
    draft.tick(1, 1, START + SECOND)
    assert state()["deadline_ms"] is None and state()["pick_seconds"] is None
    draft.autopick(1, 1, 2, True, now=START)
    draft.pick(1, 1, 1, 1, free("Mid"), "tap", now=START + SECOND)
    assert state()["deadline_ms"] == START + 16 * SECOND                 # somebody who is away still gets the countdown
    draft.i_am_here(1, 1, 2, START + 2 * SECOND)
    assert state()["deadline_ms"] is None
    draft.pause(1, 1, now=START + 3 * SECOND)
    draft.resume(1, 1, now=START + 4 * SECOND)
    assert state()["deadline_ms"] is None
    draft.add_time(1, 1, 30, now=START + 5 * SECOND)                     # the commissioner sets one for this pick
    assert state()["deadline_ms"] == START + 35 * SECOND


def test_one_broken_draft_does_not_stop_the_other_clocks(kick_off, monkeypatch):
    kick_off(teams=2)
    other = draft.open_lobby(2)
    draft.kick_off(2, other, h.points(), now=START)
    real_tick = draft.tick

    def tick(league_id, draft_id, now=None):
        if league_id == 1:
            raise RuntimeError("broken")
        return real_tick(league_id, draft_id, now)

    monkeypatch.setattr(draft, "tick", tick)
    db.query("UPDATE drafts SET tick_ms = ?", (START + 60 * SECOND,))
    draft.tick_all(START + 62 * SECOND)
    assert len(picks(1)) == 0 and len(picks(2)) == 1


# ── Picks ────────────────────────────────────────────────────────────────────

def test_two_taps_for_one_turn_make_one_pick(kick_off):
    for number in range(40):
        kick_off(f"{number}.db", teams=2)
        barrier, answers = threading.Barrier(2), []

        def tap(item, token):
            barrier.wait()
            try:
                answers.append(draft.pick(1, 1, 1, 1, item, token, now=START))
            except DraftError as error:
                answers.append(str(error))

        threads = [threading.Thread(target=tap, args=args) for args in ((free("Top"), "a"), (free("Mid"), "b"))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert sorted(answers) == ["ok", "turn_passed"] and len(picks()) == 1


def test_a_repeated_tap_the_wrong_team_a_taken_player_and_a_pause(kick_off):
    kick_off()
    top = free("Top")
    refused("not_your_turn", draft.pick, 1, 1, 1, 2, top, "a", now=START)
    assert draft.pick(1, 1, 1, 1, top, "b", now=START) == "ok"
    assert draft.pick(1, 1, 1, 1, top, "b", now=START) == "already_done" and len(picks()) == 1
    refused("taken", draft.pick, 1, 1, 2, 2, top, "b", now=START)        # another team may use the same token
    draft.pause(1, 1, now=START)
    refused("paused", draft.pick, 1, 1, 2, 2, free("Mid"), "c", now=START)


def test_undo_gives_the_player_and_the_place_on_the_list_back(kick_off):
    kick_off()
    top = free("Top")
    save_list(2, [top])
    draft.pick(1, 1, 1, 1, top, "a", now=START)
    draft.pick(1, 1, 2, 2, free("Mid"), "b", now=START)
    refused("turn_passed", draft.undo_to, 1, 1, 1, expected_turn=2, now=START)       # another pick came in between
    draft.undo_to(1, 1, 1, expected_turn=3, now=START)
    assert state()["status"] == "paused" and len(picks()) == 0
    draft.resume(1, 1, now=START)
    draft.pick(1, 1, 1, 1, free("ADC"), "c", now=START)
    let_time_run_out()
    assert state()["picks"][1]["item"] == top
    draft.pause(1, 1, now=START)
    draft.undo_to(1, 1, 1, now=START)
    refused("nothing_to_undo", draft.undo_to, 1, 1, 1, now=START)


def test_assign_while_paused(kick_off):
    kick_off(teams=2)
    draft.pick(1, 1, 1, 1, free("Mid"), "a", now=START)
    draft.undo_to(1, 1, 1, now=START)
    other = free("Mid", 1)
    refused("not_their_turn", draft.assign, 1, 1, 1, 2, other, None, "b", now=START)
    assert draft.assign(1, 1, 1, 1, other, None, "b", now=START) == "ok"
    assert draft.assign(1, 1, 1, 1, other, None, "b", now=START) == "already_done"
    assert (state()["status"], state()["turn_no"], state()["picks"][0]["source"]) == ("paused", 2, "commissioner")
    draft.resume(1, 1, now=START + 100 * SECOND)
    assert state()["deadline_ms"] == START + 160 * SECOND and len(h.events("assigned")) == 1


def test_the_commissioner_changes_time_and_clock(kick_off):
    kick_off(teams=2)
    draft.add_time(1, 1, 30, now=START)
    draft.set_pick_seconds(1, 1, 20, now=START)
    assert state()["deadline_ms"] == START + 90 * SECOND                 # this pick keeps its time
    alive(START + 50 * SECOND)
    draft.pause(1, 1, now=START + 50 * SECOND)
    draft.add_time(1, 1, 60, now=START + 50 * SECOND)
    assert state()["paused_ms"] == 100 * SECOND
    draft.resume(1, 1, now=START + 50 * SECOND)
    draft.pick(1, 1, 1, 1, free("Mid"), "a", now=START + 50 * SECOND)
    assert state()["deadline_ms"] == START + 70 * SECOND
    for seconds in (-1, 5, 100_000):
        refused("bad_request", draft.set_pick_seconds, 1, 1, seconds)


# ── The end ──────────────────────────────────────────────────────────────────

def test_the_last_pick_writes_everything_or_nothing(kick_off, monkeypatch):
    kick_off(teams=3)
    while state()["turn_no"] < 21:
        let_time_run_out()
    with monkeypatch.context() as patch:
        patch.setattr(rosters, "_save", lambda *args: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            let_time_run_out()
    assert len(picks()) == 20 and state()["status"] == "running"
    assert db.one("SELECT COUNT(*) FROM roster_spots")[0] == 0

    let_time_run_out()
    assert state()["status"] == "complete"
    assert db.one("SELECT COUNT(*) FROM roster_now WHERE league_id = 1")[0] == 21
    ranks = [row["waiver_rank"] for row in db.query("SELECT waiver_rank FROM fantasy_teams WHERE league_id = 1 ORDER BY id")]
    assert ranks == [3, 2, 1]
    leagues = [row["status"] for row in db.query("SELECT status FROM leagues ORDER BY id")]
    assert leagues == ["active", "drafting"]                             # the other league is not touched


def test_a_finished_draft_stays_finished(kick_off):
    kick_off(teams=2)
    let_everything_run_out()
    refused("complete", draft.undo_to, 1, 1, 14)
    refused("complete", draft.assign, 1, 1, 14, 1, free("Top"), None, "a")
    refused("complete", draft.set_queue, 1, 1, 1, [], [])
    refused("complete", draft.resume, 1, 1)
    refused("already_started", draft.kick_off, 1, 1, {})
    for change in ("DELETE FROM drafts", "UPDATE drafts SET status = 'cancelled'", "UPDATE drafts SET status = 'paused'"):
        with pytest.raises(sqlite3.IntegrityError, match="finished"):
            db.query(change)


def play_until_the_last_pick(gone):
    """Two teams, 14 picks. Team 1 takes `gone` first, then the clock drafts until one pick is left."""
    draft.pick(1, 1, 1, 1, gone, "a", now=START)
    while state()["turn_no"] < 14:
        now = let_time_run_out()
    return now


def spot_of(item):
    return db.one("SELECT * FROM roster_now WHERE league_id = 1 AND (player_id = ? OR pro_team_id = ?)",
                  draft_board.columns(item))


def test_a_player_who_leaves_the_league_during_the_draft_does_not_block_the_last_pick(kick_off):
    """A new team sheet arrives during the draft and somebody who was drafted is no longer in it."""
    kick_off(teams=2)
    gone = free("Mid")
    play_until_the_last_pick(gone)
    db.query("UPDATE competition_players SET active = 0 WHERE player_id = ?", (gone[1],))
    let_time_run_out()
    assert state()["status"] == "complete" and h.events("stopped") == []
    assert spot_of(gone)["fantasy_team_id"] == 1 and spot_of(gone)["role"] == "Mid"


def test_a_last_pick_by_hand_works_after_somebody_left_the_league(kick_off):
    kick_off(teams=2)
    gone = free("Mid")
    now = play_until_the_last_pick(gone)
    db.query("UPDATE competition_players SET active = 0 WHERE player_id = ?", (gone[1],))
    last = state()["order"][13]
    assert draft.pick(1, 1, 14, last, h.who_fits(last)[0], "b", now=now) == "ok"
    assert state()["status"] == "complete" and spot_of(gone)["role"] == "Mid"


def test_a_player_who_changes_role_during_the_draft_keeps_the_role_he_was_drafted_for(kick_off):
    """With his new role the team would have two supports and no mid, and could not be saved."""
    kick_off(teams=2)
    moved = free("Mid")
    play_until_the_last_pick(moved)
    db.query("UPDATE competition_players SET role = 'Support' WHERE player_id = ?", (moved[1],))
    let_time_run_out()
    assert state()["status"] == "complete"
    assert spot_of(moved)["role"] == "Mid" and spot_of(moved)["slot"] in ("Mid", "Flex")


def test_a_pro_team_that_is_knocked_out_during_the_draft_stays_drafted(kick_off):
    kick_off(teams=2)
    play_until_the_last_pick(("team", 3))
    db.query("UPDATE competition_teams SET out_since = '2027-01-01' WHERE pro_team_id = 3")
    let_time_run_out()
    assert state()["status"] == "complete" and spot_of(("team", 3))["slot"] == "Team"


def test_an_empty_pool_stops_the_draft(kick_off):
    kick_off(teams=2)
    db.query("UPDATE competition_players SET active = 0")
    db.query("UPDATE competition_teams SET out_since = '2027-01-01'")
    alive(START + 60 * SECOND)
    assert draft.tick(1, 1, START + 62 * SECOND) is False
    assert state()["status"] == "paused" and h.events("stopped")[0][1] == {"reason": "nobody_fits"}


# ── The lobby ────────────────────────────────────────────────────────────────

@pytest.fixture
def lobby(tmp_path, monkeypatch):
    def make(**options):
        monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "draft.db"))
        h.build(tmp_path / "draft.db", **options)
        return draft.open_lobby(1)
    return make


def seat_order():
    return [row["team_id"] for row in draft_board.get_seats(1, 1)]


def test_a_team_that_joins_later_gets_a_seat(lobby):
    lobby(teams=2)
    h.join(1, 3, 3)
    assert draft.open_lobby(1) == draft.open_lobby(1) == 1
    assert seat_order() == [1, 2, 3]
    assert draft.open_lobby(2) == 2 and [row["team_id"] for row in draft_board.get_seats(2, 2)] == [201, 202]


def test_the_order_is_set_in_the_lobby_and_everybody_sees_it(lobby):
    lobby(teams=3)
    draft.set_order(1, 1, [3, 1, 2], now=START)
    draft.kick_off(1, 1, {}, now=START)
    assert state()["order"][:6] == [3, 1, 2, 2, 1, 3]
    refused("pause_first", draft.set_order, 1, 1, [1, 2, 3])


@pytest.mark.parametrize("wrong", [[1, 2], [1, 2, 2], [1, 2, 3, 3], [1, 2, 4], []])
def test_an_order_with_the_wrong_teams_is_refused(lobby, wrong):
    lobby(teams=3)
    refused("wrong_teams", draft.set_order, 1, 1, wrong)
    assert seat_order() == [1, 2, 3]


def test_a_random_order_is_drawn_once(lobby):
    lobby(teams=6, first_pick="random")
    drawn = draft.draw_order(1, 1, "random", now=START)
    assert sorted(drawn) == [1, 2, 3, 4, 5, 6]
    draft.kick_off(1, 1, {}, now=START)
    assert state()["order"][:6] == drawn                                 # what people saw in the lobby is what counts


def test_a_random_order_is_drawn_at_kick_off_if_nobody_did(lobby, monkeypatch):
    lobby(teams=3, first_pick="random")
    monkeypatch.setattr(random, "shuffle", lambda teams: teams.reverse())
    draft.kick_off(1, 1, {}, now=START)
    assert state()["order"][:3] == [3, 2, 1]


def test_last_season_reversed(lobby, monkeypatch):
    lobby(teams=3)
    refused("no_last_season", draft.draw_order, 1, 1, "reverse_last_season")
    # League 2 was last season. There user 2 came first and user 1 second, and user 3 was not in it.
    db.query("UPDATE leagues SET previous_league_id = 2 WHERE id = 1")
    db.query("DELETE FROM league_members WHERE league_id = 2")
    for user_id, team_id in ((1, 201), (2, 202)):
        db.query("""INSERT INTO league_members (league_id, user_id, fantasy_team_id, joined_at)
                    VALUES (2, ?, ?, 'x')""", (user_id, team_id))
    monkeypatch.setattr(draft.matchups, "standings", lambda league_id: [{"team_id": 202}, {"team_id": 201}])
    assert draft.draw_order(1, 1, "reverse_last_season") == [1, 2, 3]


@pytest.mark.parametrize("order, first_nine", [("snake", [1, 2, 3, 3, 2, 1, 1, 2, 3]), ("linear", [1, 2, 3] * 3)])
def test_snake_and_linear(kick_off, order, first_nine):
    kick_off(teams=3, order=order)
    assert state()["order"][:9] == first_nine
    assert len(state()["order"]) == 3 * len(FULL)                        # every team once in each round


def test_the_order_of_coming_turns_can_change_while_paused(kick_off):
    kick_off(teams=3)
    draft.pick(1, 1, 1, 1, free("Mid"), "a", now=START)
    draft.choose(1, 1, 2, 2, free("Mid"), START + 30 * SECOND)
    draft.pause(1, 1, now=START + 30 * SECOND)
    turns = state()["order"][1:]
    refused("wrong_teams", draft.set_order, 1, 1, turns[1:])
    refused("wrong_teams", draft.set_order, 1, 1, [1] + turns[1:])
    assert turns[:2] == [2, 3]
    draft.set_order(1, 1, [3, 2] + turns[2:], now=START)
    assert state()["order"][:3] == [1, 3, 2] and len(state()["order"]) == 21
    assert state()["paused_ms"] == 60 * SECOND                           # somebody else is up, so a full clock
    assert state(2)["chosen"] is None
    draft.resume(1, 1, now=START + 30 * SECOND)
    let_everything_run_out()


def test_kick_off_is_refused_when_it_cannot_work(lobby):
    lobby(teams=10)
    refused("not_enough_players", draft.kick_off, 1, 1, {})
    assert state()["status"] == "lobby"
    db.query("UPDATE leagues SET status = 'active' WHERE id = 1")
    refused("not_enough_players", draft.kick_off, 1, 1, {})


def test_no_draft_in_a_running_season(lobby):
    lobby(teams=2)
    db.query("UPDATE leagues SET status = 'active'")
    refused("season_started", draft.kick_off, 1, 1, {})
    refused("season_started", draft.open_lobby, 2)


def test_one_team_alone_cannot_draft(lobby):
    lobby(teams=1)
    refused("not_enough_teams", draft.kick_off, 1, 1, {})


def test_kick_off_moves_the_league_on(lobby):
    lobby(teams=2)
    db.query("UPDATE leagues SET status = 'setup' WHERE id = 1")
    draft.kick_off(1, 1, {}, now=START)
    assert db.one("SELECT status FROM leagues WHERE id = 1")["status"] == "drafting"


def test_the_date_and_the_ready_marks(lobby):
    lobby(teams=2)
    draft.schedule(1, "2027-01-10T19:00:00Z", now=START)
    version = state()["version"]
    draft.ready(1, 1, 2, True, START)
    assert state()["scheduled_at"] == "2027-01-10T19:00:00Z" and state()["version"] > version
    assert [team["ready"] for team in state()["teams"]] == [0, 1]
    draft.kick_off(1, 1, {}, now=START)
    refused("already_started", draft.ready, 1, 1, 2, False)
    refused("already_started", draft.schedule, 1, None)


def test_projections_are_frozen_at_kick_off(lobby, monkeypatch):
    lobby(teams=2)
    best = ("player", 7)
    monkeypatch.setattr(draft.projections, "for_items",
                        lambda league_id, items, day: {item: 50.0 if item == best else 1.0 for item in items})
    points = draft.projected_points(1, START)
    draft.kick_off(1, 1, points, now=START)
    monkeypatch.setattr(draft.projections, "for_items", lambda *args: 1 / 0)
    assert state(1)["suggested"] == {"item": best, "source": "auto", "place": None}
    listed = draft.pool_list(1, 1)
    assert len(listed) == 60 and listed[0] == {"item": best, "name": "Jungle2", "role": "Jungle", "pro_team": "P2",
                                               "image_url": None, "points": 50.0}


# ── Any number of teams, any roster ──────────────────────────────────────────

ODD = [{"slot": "Solo", "roles": ["Top", "Mid"]}, {"slot": "Early", "roles": ["Top", "Jungle"]},
       {"slot": "Bot", "roles": ["ADC", "Support"]}, FLEX, {**FLEX, "slot": "Flex 2"}]
BENCH = FULL + [{"slot": f"Bench {number}", "roles": ROLES} for number in range(4)]


@pytest.mark.parametrize("teams, roster, pro_teams", [
    (2, FULL, 10), (3, FULL, 10), (8, FULL, 10), (12, FULL[:5], 14), (5, FULL[:5], 5),
    (12, rules.SHAPES["Any four players"], 10), (4, BENCH, 10), (5, ODD, 5)])
@pytest.mark.parametrize("seed", range(2))
def test_any_roster_shape_ends_with_every_place_filled(kick_off, teams, roster, pro_teams, seed):
    """Everybody is greedy for mids, and one pick in three is left to the clock."""
    kick_off(teams=teams, roster=roster, pro_teams=pro_teams, misses_before_autopick=0)
    rnd, now = random.Random(seed), START
    while (now_state := state())["status"] == "running":
        if rnd.random() < .3:
            now = let_time_run_out()
            continue
        turn = now_state["turn_no"]
        team = now_state["order"][turn - 1]
        fits = h.who_fits(team)
        mids = [item for item in fits if draft_board.pool(1)[item] == "Mid"]
        now += SECOND
        alive(now)
        draft.pick(1, 1, turn, team, rnd.choice(mids or fits), f"turn-{turn}", now=now)
    assert db.one("SELECT COUNT(*) FROM roster_now WHERE league_id = 1")[0] == teams * len(roster)


def test_can_finish():
    mid, top = {"slot": "Mid", "roles": ["Mid"]}, {"slot": "Top", "roles": ["Top"]}
    assert can_finish([[], []], {"Mid": 2, "Top": 2}, [mid, top])
    assert not can_finish([[], []], {"Mid": 1, "Top": 2}, [mid, top])
    assert can_finish([["Mid"], []], {"Mid": 1, "Top": 2}, [mid, top])
    assert not can_finish([["Mid", "Mid"], []], {"Mid": 1, "Top": 2}, [mid, top])      # his second mid has no place
    assert can_finish([["Mid", "Mid"], []], {"Mid": 1, "Top": 3}, [mid, top, FLEX])


# ── Practice drafts ──────────────────────────────────────────────────────────

def test_a_practice_draft_alone(kick_off):
    kick_off(teams=4, first_pick="random")
    wish = free("Top", 5)
    save_list(2, [wish])
    before = [tuple(row) for row in db.query("SELECT * FROM fantasy_teams")]
    mock_id = draft_mock.start_alone(1, 2, 2, h.points(), START)
    seats = draft_board.get_seats(1, mock_id)
    assert {row["team_id"]: row["is_bot"] for row in seats} == {1: 1, 2: 0, 3: 1, 4: 1}
    now = START
    while draft_board.get_draft(1, mock_id)["status"] == "running":
        now += SECOND
        draft.tick(1, mock_id, now)
    made = [row for row in picks() if row["draft_id"] == mock_id]
    assert len(made) == 28 and {row["source"] for row in made if row["team_id"] != 2} == {"bot"}
    assert next(row for row in made if row["team_id"] == 2)["player_id"] == wish[1]                  # his real list
    # Nothing outside the draft tables has changed, and the real draft goes on.
    assert db.one("SELECT COUNT(*) FROM roster_spots")[0] == 0
    assert [tuple(row) for row in db.query("SELECT * FROM fantasy_teams")] == before
    assert state()["status"] == "running" and len(state()["picks"]) == 0


def test_everybody_has_at_most_one_practice_draft(kick_off):
    kick_off(teams=2)
    draft_mock.start_alone(1, 1, 1, {}, START)
    second = draft_mock.start_alone(1, 1, 1, {}, START)
    other = draft_mock.start_alone(1, 2, 2, {}, START)
    assert {row["id"] for row in db.query("SELECT id FROM drafts")} == {1, second, other}
    draft_mock.end(1, 1)
    assert {row["id"] for row in db.query("SELECT id FROM drafts")} == {1, other}


def test_a_rehearsal_for_everybody(lobby):
    lobby(teams=3)
    draft.set_order(1, 1, [3, 1, 2], now=START)
    mock_id = draft_mock.open_for_everyone(1, 1)
    assert [draft_mock.playing_in(1, team) for team in (1, 2, 3)] == [mock_id] * 3
    draft.kick_off(1, mock_id, {}, now=START)
    answer = draft.state(1, mock_id)
    assert answer["kind"] == "mock" and answer["order"][:3] == [3, 1, 2]
    assert not any(team["is_bot"] for team in answer["teams"])
    assert state()["status"] == "lobby"


# ── The checks that read the code ────────────────────────────────────────────

@pytest.mark.parametrize("name, arguments", [
    ("tick_all", "(now=None)"),
    ("state", "(league_id, draft_id, team_id=None, seen=None, seen_mine=None, now=None)"),
    ("kick_off", "(league_id, draft_id, points, user_id=None, now=None)"),
    ("open_lobby", "(league_id, user_id=None)"),
    ("schedule", "(league_id, starts_at, user_id=None, now=None)")])
def test_what_other_packages_call(name, arguments):
    assert str(inspect.signature(getattr(draft, name))) == arguments


@pytest.mark.parametrize("path", ["services/draft.py", "services/draft_board.py", "services/draft_mock.py",
                                  "services/draft_text.py", "services/draft_clock.py", "blueprints/draft.py"])
def test_the_draft_always_names_the_league(kick_off, path):
    kick_off(teams=2)
    with open(os.path.join(os.path.dirname(__file__), "..", path), encoding="utf-8") as f:
        assert unsafe_sql(f.read(), league_tables()) == []
