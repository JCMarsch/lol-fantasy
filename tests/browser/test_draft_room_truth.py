"""The draft room when things go wrong: it must never lie, and never lose or bring back a choice.

Each test here is one way in which it once did. Answers that overtake each other, two devices, a phone whose clock is
put right, a pick that is taken back while its owner has no signal.
"""

import json
import os
import random
import time

import pytest

from database import connection as db
from services import draft
from tests import draft_helpers as h
from tests.browser.test_draft_room import (BEST_FIRST, THREE, all_well, almost_over, begin, item_of_key, picks, saved_list,
                                           turn_no, until)

HOLD = "document.querySelector('#suggestion .hold').dataset.key"


def shows(room, key, seconds=10):
    room.wait_for(f"{HOLD} === '{key}'", seconds)


# ── Answers in the wrong order ───────────────────────────────────────────────

def test_a_second_lock_in_while_the_first_answer_is_still_missing(website, enter):
    """Ann has two picks in a row. The answer to the first Lock in is slow, but the room already shows her next turn."""
    site, tom, ann = begin(website, enter, pick_seconds=60)
    tom.do("lock")
    ann.wait_for("Draft.facts.myTurn() && !Draft.facts.tooSoon()")
    ann.network({"path": "/draft/pick", "what": "delay the answer", "ms": 4000, "times": 1})
    ann.do("lock")
    ann.wait_for("Draft.state.turn_no === 3 && !Draft.facts.tooSoon()", 3)
    second = ann.suggested()[0]
    ann.do("lock", second)
    ann.wait_for("Draft.state.turn_no === 4", 8)
    assert picks()[2][:3] == (2, second, "manual")
    all_well(tom, ann)


def test_an_old_tap_reaches_the_server_after_the_newer_one(website, enter):
    """The page has given up on A. B is saved, then A arrives after all, and only then comes the answer about B."""
    site, tom = begin(website, enter, users=[1], pick_seconds=60)
    a, b = BEST_FIRST[4], BEST_FIRST[7]
    tom.network({"path": "/draft/choose", "what": "arrive late", "ms": 1200, "times": 1},
                {"path": "/draft/choose", "what": "delay the answer", "ms": 3500, "times": 1})
    tom.run(f"Draft.choose('{a}')")
    tom.wait_for("Draft.tap.status === 'failed'")
    tom.run(f"Draft.choose('{b}')")
    until(lambda: turn_state()["chosen_player_id"] == item_of_key(b)[1], 5)
    ends = time.monotonic() + 3                          # meanwhile A arrives, and it must not count for one moment
    while time.monotonic() < ends:
        assert turn_state()["chosen_player_id"] == item_of_key(b)[1]
        time.sleep(0.02)
    assert turn_state()["choice_no"] == 1
    tom.wait_for("!Draft.tap", 8)
    tom.wait_to_see("Your choice Saved", where="#suggestion")
    assert tom.suggested()[0] == b and "another device" not in tom.sees()


def test_an_old_tap_in_the_last_second_is_not_drafted(website, enter):
    """Tom reads "Saved" beside B, with a second to go. A is still on its way, and arrives after 0:00."""
    site, tom = begin(website, enter, users=[1], pick_seconds=12)
    a, b = BEST_FIRST[4], BEST_FIRST[7]
    ends = tom.state("deadline_ms")
    until(lambda: ends - draft.now_ms() < 2200, 15)
    tom.network({"path": "/draft/choose", "what": "arrive late", "ms": 2800, "times": 1})
    tom.run(f"Draft.choose('{a}')")
    tom.run(f"Draft.choose('{b}')")
    tom.wait_to_see("Your choice Saved", 2, where="#suggestion")
    assert tom.suggested()[0] == b
    until(lambda: turn_no() == 2, 10)
    assert picks()[0][:3] == (1, b, "chosen")


def test_an_old_lock_in_arrives_after_a_change_of_mind(website, enter):
    """Lock in does not get through, so Tom selects somebody else and reads "Saved". Then the Lock in arrives."""
    site, tom = begin(website, enter, users=[1], pick_seconds=60)
    b = BEST_FIRST[7]
    tom.wait_for("!Draft.facts.tooSoon()")
    tom.network({"path": "/draft/pick", "what": "arrive late", "ms": 2500, "times": 1})
    tom.do("lock")
    tom.wait_to_see("Not locked in yet", where="#suggestion")
    tom.run(f"Draft.choose('{b}')")
    tom.wait_to_see("Your choice Saved", where="#suggestion")
    time.sleep(3.5)
    assert picks() == [] and tom.suggested()[0] == b


def turn_state(team_id=1):
    return db.one("SELECT * FROM draft_teams WHERE league_id = 1 AND team_id = ?", (team_id,))


def test_older_news_never_replaces_newer_news(website, enter):
    """The answer to a question for news is slow. When it comes, Tom has long chosen somebody and seen "Saved"."""
    site, tom = begin(website, enter, users=[1], pick_seconds=60)
    tom.network({"path": "/draft/state", "what": "delay the answer", "ms": 2500, "times": 1})
    with db.transaction():                               # something new, so the slow answer is a long one
        draft.autopick(1, draft.real_draft(1)["id"], 2, True)
    time.sleep(1.5)                                      # the slow question has been asked
    tom.run(f"Draft.choose('{BEST_FIRST[7]}')")
    tom.wait_to_see("Your choice Saved", where="#suggestion")
    tom.run("(() => { window.seen = []; Draft.on('change', () => window.seen.push(Draft.facts.shownPick().key)); })()")
    time.sleep(3)
    assert set(tom.run("window.seen")) == {BEST_FIRST[7]}


# ── Two devices of one person ────────────────────────────────────────────────

def test_a_tap_that_never_got_through_does_not_undo_what_the_laptop_chose_later(website, enter):
    site, phone = begin(website, enter, users=[1], pick_seconds=60)
    laptop = enter(site, 1, name="laptop", phone=False)
    phone.order("offline", on=True)
    phone.select(BEST_FIRST[4])
    phone.wait_to_see("Not saved", where="#suggestion")
    laptop.select(BEST_FIRST[7])
    laptop.wait_to_see("Your choice Saved", where="#suggestion")
    phone.order("offline", on=False)
    shows(phone, BEST_FIRST[7])
    time.sleep(3)                                        # long enough for another try
    assert turn_state()["chosen_player_id"] == item_of_key(BEST_FIRST[7])[1]
    phone.wait_to_see("on another device")
    assert phone.suggested()[0] == laptop.suggested()[0] == BEST_FIRST[7]


def test_two_devices_that_had_not_heard_of_each_other(website, enter):
    """Tom taps on the phone and right after it on the laptop. The first one is shown as saved, so it stays, and the
    laptop says what became of the other. One more tap there counts."""
    site, phone = begin(website, enter, users=[1], pick_seconds=60)
    laptop = enter(site, 1, name="laptop", phone=False)
    first, second = BEST_FIRST[4], BEST_FIRST[7]
    laptop.network({"path": "/draft/choose", "what": "delay", "ms": 1500, "times": 1})
    laptop.run(f"Draft.choose('{second}')")
    phone.run(f"Draft.choose('{first}')")
    phone.wait_to_see("Your choice Saved", where="#suggestion")
    laptop.wait_to_see("on another device")
    assert turn_state()["chosen_player_id"] == item_of_key(first)[1]
    assert phone.suggested()[0] == laptop.suggested()[0] == first
    laptop.run(f"Draft.choose('{second}')")
    shows(phone, second)
    laptop.wait_to_see("Your choice Saved", where="#suggestion")


def test_two_devices_with_the_same_player(website, enter):
    """The laptop's tap is refused, but it wanted what is saved anyway. So that is no trouble. A Lock in for them was not
    done, and the laptop says so."""
    site, phone = begin(website, enter, users=[1], pick_seconds=60)
    laptop = enter(site, 1, name="laptop", phone=False)
    both = BEST_FIRST[4]
    laptop.wait_for("!Draft.facts.tooSoon()")
    laptop.network({"path": "/draft/choose", "what": "delay", "ms": 1500, "times": 1})
    laptop.run(f"Draft.choose('{both}')")
    phone.run(f"Draft.choose('{both}')")
    laptop.wait_for("!Draft.tap")
    laptop.wait_to_see("Your choice Saved", where="#suggestion")
    assert "Not saved" not in laptop.sees() and "on another device" not in laptop.sees()
    laptop.network({"path": "/draft/pick", "what": "delay", "ms": 1500, "times": 1})
    laptop.run(f"Draft.lockIn('{both}')")
    phone.run(f"Draft.choose('{BEST_FIRST[7]}')")
    shows(phone, BEST_FIRST[7])
    phone.run(f"Draft.choose('{both}')")
    laptop.wait_to_see("Lock in once more to draft them")
    assert picks() == []


def test_a_list_that_comes_back_to_what_it_was(website, enter):
    """Tom moves somebody down. The first try hangs, the second gets through, and he moves them up again. Now the first
    one arrives after all."""
    site, tom = begin(website, enter, users=[1], pick_seconds=60)
    a, b = BEST_FIRST[5:7]
    tom.run(f"Draft.setList(['{a}', '{b}'])")
    tom.wait_for("!Draft.list")
    tom.network({"path": "/draft/queue", "what": "arrive late", "ms": 5000, "times": 1})
    tom.run(f"Draft.setList(['{b}', '{a}'])")
    tom.wait_for("!Draft.list && Draft.myList()[0] === '%s'" % b, 4.5)
    tom.run(f"Draft.setList(['{a}', '{b}'])")
    tom.wait_for("!Draft.list && Draft.myList()[0] === '%s'" % a)
    time.sleep(4)
    assert tom.run("Draft.myList()") == [a, b] and tom.suggested()[0] == a


# Writes down in this browser when each player was tapped, and whom the page has called "Saved".
WRITE_DOWN = """(() => {
  const write = (what, key) => {
    const known = JSON.parse(localStorage[what] || '{}');
    if (!known[key]) { known[key] = Date.now(); localStorage[what] = JSON.stringify(known); }
  };
  Draft.on('change', () => {
    if (!Draft.tap && !Draft.lock && Draft.state.chosen) write('shown', Draft.keyOf(Draft.state.chosen));
  });
  window.tapOn = (key) => { write('tapped', key); Draft.choose(key); };
})()"""


@pytest.mark.parametrize("seed", range(int(os.environ.get("DRAFT_ORDERS_IN_BROWSERS", 2))))
def test_taps_at_random_on_a_bad_network(website, enter, seed):
    """Tom taps on two devices until the clock is at 0:00, and messages are late, lost or in the wrong order. Nobody is
    tapped twice, so every player stands for one tap. Whoever is drafted was tapped no earlier than anybody whom a page
    has called "Saved"."""
    dice = random.Random(seed)
    site, phone = begin(website, enter, users=[1], pick_seconds=12)
    laptop = enter(site, 1, name="laptop", phone=False)
    ends = phone.state("deadline_ms")
    for room in (phone, laptop):
        room.run(WRITE_DOWN)
    whom = dice.sample(BEST_FIRST, len(BEST_FIRST))
    reload_at = dice.randint(2, 8)
    while ends - draft.now_ms() > 300 and turn_no() == 1:
        room = dice.choice([phone, phone, laptop])
        trouble = dice.choice(["delay", "delay", "delay the answer", "lose the answer", "lose the question", "arrive late", None])
        room.network(*[{"path": "/draft/choose", "what": trouble, "ms": dice.randint(50, 3500), "times": 1}] if trouble else [])
        room.run(f"tapOn('{whom.pop()}')")
        time.sleep(dice.choice([0, 0.1, 0.4, 0.9]))
        reload_at -= 1
        if reload_at == 0:
            laptop.order("reload")
            laptop.wait_for("window.Draft && Draft.facts && Draft.state.status === 'running'")
            laptop.run(WRITE_DOWN)
    until(lambda: turn_no() == 2, 10)
    written = {what: [json.loads(room.run(f"localStorage.{what} || '{{}}'")) for room in (phone, laptop)]
               for what in ("tapped", "shown")}
    tapped = {**written["tapped"][0], **written["tapped"][1]}
    shown = {key for one in written["shown"] for key in one}
    _, drafted, how, _ = picks()[0]
    assert how == "chosen" and shown
    assert tapped[drafted] >= max(tapped[key] for key in shown), (drafted, tapped, shown)
    all_well(phone, laptop)


def test_a_reload_starts_to_count_again(website, enter):
    site, tom = begin(website, enter, users=[1], pick_seconds=60)
    for key in BEST_FIRST[4:7]:
        tom.run(f"Draft.choose('{key}')")
        tom.wait_for(f"!Draft.tap && Draft.keyOf(Draft.state.chosen) === '{key}'")
    tom.order("reload")
    tom.wait_for("window.Draft && Draft.facts && Draft.facts.myTurn()")
    tom.run(f"Draft.choose('{BEST_FIRST[8]}')")
    tom.wait_for(f"!Draft.tap && Draft.keyOf(Draft.state.chosen) === '{BEST_FIRST[8]}'")


def test_a_lock_in_that_never_got_through_is_dropped_too(website, enter):
    site, phone = begin(website, enter, users=[1], pick_seconds=60)
    laptop = enter(site, 1, name="laptop", phone=False)
    phone.order("offline", on=True)
    phone.do("lock")
    phone.wait_to_see("Not locked in yet", where="#suggestion")
    laptop.select(BEST_FIRST[7])
    laptop.wait_to_see("Your choice Saved", where="#suggestion")
    phone.order("offline", on=False)
    shows(phone, BEST_FIRST[7])
    time.sleep(3)
    assert picks() == []
    phone.wait_to_see("on another device")


# ── Undo ─────────────────────────────────────────────────────────────────────

def test_a_pick_that_was_taken_back_does_not_come_back_by_itself(website, enter):
    """Ann locks in and loses the signal before she hears that it worked. The commissioner takes the pick back."""
    site, boss, ann = begin(website, enter, pick_seconds=60)
    boss.do("lock")
    ann.wait_for("Draft.facts.myTurn() && !Draft.facts.tooSoon()")
    ann.network({"path": "/draft/pick", "what": "lose the answer", "times": 1},
                {"path": "/draft/state", "what": "lose the question"})
    ann.do("lock")
    until(lambda: turn_no() == 3)
    found = draft.real_draft(1)["id"]
    with db.transaction():
        draft.undo_to(1, found, 2, 1)
        draft.resume(1, found, 1)
    ann.network()
    ann.wait_to_see("took that pick back", 10)
    time.sleep(3)
    assert turn_no() == 2 and len(picks()) == 1
    ann.do("lock")                                       # and she can pick again
    until(lambda: turn_no() == 3)


def test_picking_for_somebody_ends_with_their_turn(website, enter):
    """Undo brings the same turn number back. The commissioner has to ask for it again to pick for somebody."""
    site, boss, ann = begin(website, enter, pick_seconds=60)
    boss.do("lock")
    boss.wait_for("Draft.state.turn_no === 2")
    boss.do("admin")
    boss.do("help")
    boss.wait_to_see("Picking for User 2")
    with db.transaction():
        draft.undo_to(1, draft.real_draft(1)["id"], 1, 1)
        draft.resume(1, draft.real_draft(1)["id"], 1)
    boss.wait_for("Draft.state.turn_no === 1 && Draft.state.status === 'running' && !Draft.facts.tooSoon()")
    boss.do("lock")
    boss.wait_for("Draft.state.turn_no === 2")
    assert "Picking for" not in boss.sees()


# ── Contact ──────────────────────────────────────────────────────────────────

def test_a_strange_404_during_a_restart_is_not_the_end(website, enter):
    """While a new version of the site starts, its host answers instead, and says that there is nothing here."""
    site, tom, ann = begin(website, enter, pick_seconds=60)
    ann.network({"path": "/draft/state", "what": "answer", "status": 404,
                 "json": {"status": "error", "code": 404, "message": "Application not found"}})
    ann.wait_to_see("Reconnecting", 12)
    assert "was ended" not in ann.sees()
    tom.do("lock")
    ann.network()
    ann.wait_for("Draft.facts.myTurn()", 8)


def test_the_clock_of_the_phone_is_put_right_in_the_middle_of_my_turn(website, enter):
    """It was ten minutes fast. Lock in still listens, and a lost connection is still noticed."""
    site, tom, ann = begin(website, enter, pick_seconds=60)
    tom.do("lock")
    ann.wait_for("Draft.facts.myTurn()")
    ann.run("(() => { const real = Date.now; Date.now = () => real() - 600000; })()")
    time.sleep(2.5)
    assert ann.run("document.querySelector('[data-do=lock]').getAttribute('aria-disabled')") is None
    ann.do("lock")
    until(lambda: turn_no() == 3, 3)
    ann.run("(() => { const real = Date.now; Date.now = () => real() - 600000; })()")
    ann.order("offline", on=True)
    ann.wait_to_see("Reconnecting", 12)


def test_a_practice_draft_never_shows_in_the_real_room(website, enter):
    """Practise answers with another draft. On a slow phone the real room stays open for a while after that."""
    site = website(teams=2, roster=THREE)
    tom = enter(site, 1)
    tom.run("Draft.ask('/mock', {}).then(function () { window.answered = true; })")
    tom.wait_for("window.answered")
    assert tom.state("kind") == "real"
    assert "The draft" in tom.sees("#bar h1")


# ── My list ──────────────────────────────────────────────────────────────────

def test_two_quick_changes_when_somebody_on_the_list_has_left(website, enter):
    """The server takes them off the list with the first change. That is no reason to refuse the second one."""
    site = website(teams=2, roster=THREE)
    a, b, c, gone = BEST_FIRST[:4]
    saved_list(1, a, b, c, gone)
    tom = enter(site, 1)
    db.query("DELETE FROM competition_players WHERE player_id = ?", (item_of_key(gone)[1],))
    tom.network({"path": "/draft/queue", "what": "delay the answer", "ms": 1500, "times": 1})
    tom.do("down", a)
    tom.do("down", a)
    tom.wait_for("Draft.list === null && Draft.list_status === 'saved'", 8)
    assert tom.run("Draft.myList()") == [b, c, a]
    assert "another device" not in tom.sees()


def test_a_list_that_is_refused_says_why(website, enter):
    """Tom has signed in again in another tab, so this page's form token is an old one."""
    site = website(teams=2, roster=THREE)
    saved_list(1, *BEST_FIRST[:2])
    tom = enter(site, 1)
    tom.run("document.querySelector('meta[name=csrf-token]').content = 'old'")
    tom.do("down", BEST_FIRST[0])
    tom.wait_to_see("Not saved", where="#lobby-list")
    assert "signed in or out" in tom.sees("#lobby-list")
    assert "as soon as there is a connection" not in tom.sees("#lobby-list")


def test_nobody_locks_in_for_another_team(website, enter):
    """Ann sends what Tom's page would send. Her own team is always the one that counts, so it is refused."""
    site, tom, ann = begin(website, enter, pick_seconds=60)
    ann.run("Draft.lockIn(Draft.best_first[0])")
    ann.wait_to_see("It is not your turn.")
    ann.run("Draft.choose(Draft.best_first[3])")
    time.sleep(1)
    assert picks() == [] and turn_state(1)["chosen_player_id"] is None and turn_state(2)["chosen_player_id"] is None
    assert tom.suggested()[0] == BEST_FIRST[0]


# ── The last seconds, and the commissioner in between ────────────────────────

def test_the_last_change_does_not_wait_for_a_slow_answer(website, enter):
    """The answer about A takes five seconds, and Tom has less than three left when he changes to B."""
    site, tom = begin(website, enter, users=[1], pick_seconds=12)
    a, b = BEST_FIRST[4], BEST_FIRST[7]
    ends = tom.state("deadline_ms")
    until(lambda: ends - draft.now_ms() < 3000, 15)
    tom.network({"path": "/draft/choose", "what": "delay the answer", "ms": 6000, "times": 1})
    tom.run(f"Draft.choose('{a}')")
    time.sleep(0.5)
    tom.run(f"Draft.choose('{b}')")
    until(lambda: turn_no() == 2, 10)
    assert picks()[0][:3] == (1, b, "chosen")


def test_a_pause_while_a_change_is_being_saved(website, enter):
    """The pause is faster. So it is not saved, the room says so, and it is saved by itself when the draft goes on."""
    site, boss, ann = begin(website, enter, pick_seconds=60)
    boss.do("lock")
    ann.wait_for("Draft.facts.myTurn()")
    usual, wish = ann.suggested()[0], BEST_FIRST[7]
    ann.network({"path": "/draft/choose", "what": "delay", "ms": 900, "times": 1})
    ann.run(f"Draft.choose('{wish}')")
    boss.do("admin")
    boss.do("pause")
    ann.wait_to_see("Not saved. The draft is paused.", where="#suggestion")
    assert turn_state(2)["chosen_player_id"] is None and usual != wish
    boss.do("resume")
    ann.wait_to_see("Your choice Saved", 8, where="#suggestion")
    assert turn_state(2)["chosen_player_id"] == item_of_key(wish)[1]


def test_the_commissioner_picks_while_a_change_is_being_saved(website, enter):
    """The change comes too late. It must not count for the next turn, which is Ann's as well."""
    site, boss, ann = begin(website, enter, pick_seconds=60)
    boss.do("lock")
    ann.wait_for("Draft.facts.myTurn()")
    wish, theirs = BEST_FIRST[7], BEST_FIRST[9]
    ann.network({"path": "/draft/choose", "what": "delay", "ms": 900, "times": 1})
    ann.run(f"Draft.choose('{wish}')")
    with db.transaction():
        draft.assign(1, draft.real_draft(1)["id"], 2, 2, item_of_key(theirs), 1, "a-token-of-theirs")
    ann.wait_for("Draft.state.turn_no === 3")
    ann.wait_to_see("The commissioner picked")
    time.sleep(1.5)
    assert turn_state(2)["chosen_player_id"] is None
    assert ann.suggested()[0] not in (wish, theirs)
    assert "Saved" not in ann.sees("#suggestion")


def test_undo_while_a_change_is_being_saved(website, enter):
    """Tom's pick is taken back while Ann changes hers. It is Tom's turn again, and Ann's change is gone."""
    site, tom, ann = begin(website, enter, pick_seconds=60)
    tom.do("lock")
    ann.wait_for("Draft.facts.myTurn()")
    ann.network({"path": "/draft/choose", "what": "delay", "ms": 900, "times": 1})
    ann.run(f"Draft.choose('{BEST_FIRST[7]}')")
    with db.transaction():
        draft.undo_to(1, draft.real_draft(1)["id"], 1, 1)
        draft.resume(1, draft.real_draft(1)["id"], 1)
    ann.wait_for("Draft.state.turn_no === 1")
    time.sleep(1.5)
    assert ann.run("Draft.tap") is None and picks() == []
    assert "Your choice" not in ann.sees("#suggestion")
    tom.wait_for("Draft.facts.myTurn() && !Draft.facts.tooSoon()")
    tom.do("lock")
    ann.wait_for("Draft.facts.myTurn()")
    assert ann.suggested()[1].startswith("Suggested")


def test_the_feed_and_the_room_count_the_list_in_the_same_way(website, enter):
    """Two of Ann's three are gone. Her room calls the third the 1st on her list, and so does the feed for everybody."""
    site = website(teams=2, roster=THREE, pick_seconds=60)
    saved_list(2, *BEST_FIRST[:3])
    boss, ann = enter(site, 1, 2)
    with db.transaction():
        found = draft.open_lobby(1)
        draft.kick_off(1, found, h.points(), 1)
        for turn, team, key in ((1, 1, BEST_FIRST[0]), (2, 2, BEST_FIRST[6]), (3, 2, BEST_FIRST[7]), (4, 1, BEST_FIRST[1]),
                                (5, 1, BEST_FIRST[8])):
            draft.assign(1, found, turn, team, item_of_key(key), 1, f"assign-{turn}")
    ann.wait_for("Draft.facts.myTurn()")
    assert ann.suggested()[0] == BEST_FIRST[2] and "1st on your list" in ann.sees("#suggestion")
    almost_over()
    until(lambda: db.one("SELECT status FROM drafts WHERE league_id = 1")["status"] == "complete")
    boss.wait_for("Draft.state.feed.some((line) => line.text.endsWith(', 1st on their list.'))")


# ── When the room has to stand still ─────────────────────────────────────────

def test_a_practice_draft_that_was_ended_and_a_person_who_signed_out(website, enter):
    """These two really are the end, so the room says so and stops asking."""
    site = website(teams=2, roster=THREE)
    tom, ann = enter(site, 1, 2)
    tom.do("practise")
    tom.wait_to_see("This is a practice draft.", 15)
    db.query("DELETE FROM drafts WHERE kind = 'mock'")
    tom.wait_to_see("This practice draft was ended.")
    db.query("UPDATE users SET session_version = 2 WHERE id = 2")
    ann.wait_to_see("You're signed out, so the room stands still.")
