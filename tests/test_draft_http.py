"""The draft through the website: every rule once more, but with browsers, lost answers and several devices.

`time` is a fake clock. time.wait(10, tom) lets ten seconds go by, with the server's clock ticking and
Tom's page asking for news every second. The numbers 34 to 41 are the owner's requirements.
"""

import re
import threading

import pytest

from database import connection as db
from services import draft, draft_board, draft_mock, projections
from tests import draft_helpers as h
from tests.draft_helpers import NO_TEAM, OUTSIDER, SECOND, Browser, free, picks
from tests.test_draft import state


@pytest.fixture
def time(monkeypatch):
    return h.FakeTime(monkeypatch)


@pytest.fixture
def app():
    return h.make_app()


@pytest.fixture
def lobby(tmp_path, monkeypatch, time):
    """lobby(teams=2) builds the site. Nobody has opened the draft yet."""
    def make(**options):
        monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "draft.db"))
        h.build(tmp_path / "draft.db", **options)
        best = h.points()
        monkeypatch.setattr(projections, "for_items", lambda league_id, items, day: {
            item: best[draft_board.key_of(item)] for item in items})
    return make


@pytest.fixture
def start(lobby, app):
    """start(teams=2) also kicks off, and returns one browser per manager. Nobody counts as in the
    room yet; that begins with the first poll()."""
    def make(**options):
        lobby(**options)
        boss = Browser(app, NO_TEAM)
        assert boss.post("admin/start"), boss.answer
        browsers = [Browser(app, user_id) for user_id in range(1, options.get("teams", 6) + 1)]
        for browser in browsers:
            browser.state = dict(boss.state, mine=0, queue=[])
        return browsers
    return make


def made():
    """[(item, source), ...] of all picks so far."""
    return [(draft_board.item_of(row["player_id"], row["pro_team_id"]), row["source"]) for row in picks()]


# ── The owner's requirements ─────────────────────────────────────────────────

def test_34_and_41_nobody_is_there_and_every_list_is_followed(start, time):
    """All lists are saved, everybody closes his page, and the draft plays itself."""
    browsers = start(teams=3)
    wishes = {}
    for number, browser in enumerate(browsers):
        browser.poll()
        wishes[number + 1] = [free(role, number) for role in ("Mid", "Top", "ADC", "Support", "Jungle")]
        assert browser.save_list(wishes[number + 1])
    while state()["status"] == "running":
        time.wait(1)
    for team, wanted in wishes.items():
        got = [(pick["item"], pick["source"]) for pick in state()["picks"] if pick["team"] == team]
        assert got[:5] == [(item, "queue") for item in wanted]
        assert [source for _, source in got[5:]] == ["auto", "auto"]
    assert db.one("SELECT COUNT(*) FROM roster_now WHERE league_id = 1")[0] == 21


def test_35_saved_means_saved(start, time, app):
    """When the page may write "Saved", the choice is in the database: a server that starts now knows it."""
    tom, _ = start(teams=2)
    tom.poll()
    mid = free("Mid", 4)
    assert tom.choose(mid) and tuple(tom.answer["saved"]) == mid
    assert draft_board.get_seat(1, 1, 1)["chosen_player_id"] == mid[1]
    phone = Browser(h.make_app(), 1)                     # another server process, another device
    phone.poll()
    assert phone.suggested() == (mid, "chosen")


def test_35_a_change_one_second_before_zero_is_used(start, time):
    tom, _ = start(teams=2)
    time.wait(20, tom)
    assert tom.choose(free("Top"))
    time.wait(39, tom)
    assert tom.seconds_left() == 1
    assert tom.choose(free("Mid"))
    assert made() == []
    time.wait(3, tom)
    assert made() == [(("player", 3), "chosen")]
    assert tom.state["feed"][-1]["text"] == "Time ran out for User 1. Drafted Mid1, the player they had selected."


@pytest.mark.parametrize("late_by, counts", [(1.5, True), (1.6, False)])
def test_35_a_late_change(start, time, late_by, counts):
    tom, _ = start(teams=2)
    time.wait(60, tom)
    first = tom.suggested()
    time.ms += int(late_by * SECOND)
    assert tom.choose(("player", 3)) is counts
    if not counts:
        assert tom.answer["error"] == "turn_passed" and tom.status == 409
    time.wait(1, tom)
    assert made() == [(("player", 3), "chosen") if counts else first]


def test_a_selection_can_be_taken_back(start, time):
    tom, _ = start(teams=2)
    tom.poll()
    first = tom.suggested()
    tom.choose(free("Support", 5))
    assert tom.suggested() == (free("Support", 5), "chosen")
    assert tom.choose(None) and tom.suggested() == first


def test_36_two_managers_want_the_same_player(start, time):
    tom, priya = start(teams=2)
    wish, second = free("Mid"), free("Mid", 1)
    tom.poll(), priya.poll()
    assert priya.save_list([wish, second]) and priya.suggested() == (wish, "queue")
    time.wait(25, tom, priya)
    assert tom.lock_in(wish)
    time.wait(1, priya)                                  # within two seconds: at her next question
    assert priya.suggested() == (second, "queue") and priya.state["suggested"]["place"] == 1
    assert priya.state["queue"][0]["problem"] == "taken" and priya.state["queue"][0]["taken_by"] == 1
    assert priya.seconds_left() == 59
    time.wait(1, tom, priya)
    assert not priya.lock_in(wish)
    assert priya.answer["error"] == "taken" and priya.answer["message"] == "User 1 got Mid1 2 seconds ago."
    assert len(made()) == 1 and priya.lock_in(second)


def test_36_both_tap_at_the_same_moment(start, app):
    """Two managers and two devices each, all for one player. He goes to the one whose turn it is, once."""
    start(teams=2)
    wish, answers = free("Mid"), []
    everybody = [Browser(app, user_id) for user_id in (1, 1, 2, 2)]
    for browser in everybody:
        browser.poll()
    barrier = threading.Barrier(4)

    def tap(browser):
        barrier.wait()
        browser.lock_in(wish)
        answers.append(browser.answer.get("error", "ok"))

    threads = [threading.Thread(target=tap, args=(browser,)) for browser in everybody]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    # The second device of the winner may hear "turn passed" or, if it comes last, that it is not his turn.
    assert answers.count("ok") == 1 and set(answers) <= {"ok", "turn_passed", "not_your_turn", "taken"}
    assert made() == [(wish, "manual")] and picks()[0]["team_id"] == 1


def test_37_and_40_everybody_is_there_and_nobody_locks_in(start, time):
    """A whole draft. Each turn takes the full clock, and then the suggested pick goes in."""
    browsers = start(teams=3, roster=h.FULL[:5], pick_seconds=12)
    for browser in browsers:
        browser.poll()
    began, turn = time.ms, 1
    while True:
        up = browsers[browsers[0].state["order"][turn - 1] - 1]
        assert up.state["is_countdown"] == 0 and up.state["deadline_ms"] == began + 12 * SECOND
        promised = up.suggested()
        while len(made()) < turn:
            assert up.suggested() == promised
            time.wait(1, *browsers)
        assert time.ms > began + 12 * SECOND
        assert made()[-1] == promised
        began, turn = time.ms, turn + 1
        if turn > 15:
            break
    assert browsers[0].state["status"] == "complete"
    assert all(row["misses"] == 0 and row["autopick"] == 0 for row in draft_board.get_seats(1, 1))


def test_38_opening_the_room_stops_the_countdown(start, time, app):
    tom, priya = start(teams=2)
    priya.poll()
    assert priya.post("autopick", on=True)
    time.wait(40, tom)                                   # she has closed her page
    assert tom.lock_in(free("Mid"))
    assert tom.state["is_countdown"] == 1 and tom.seconds_left() == 15
    time.wait(14, tom)
    assert len(made()) == 1                              # the countdown is shown in full
    phone = Browser(app, 2)
    phone.poll()
    assert phone.state["is_countdown"] == 0 and phone.seconds_left() == 60
    time.wait(1, tom)
    assert tom.seconds_left() == 59 and tom.state["feed"][-1]["text"] == "User 2 is back in the room."


def test_38_whoever_is_still_in_the_room_gets_the_full_clock_even_with_autopick_on(start, time):
    """She says that she has to go, but has not gone yet when her turn comes."""
    tom, priya = start(teams=2)
    time.wait(1, tom, priya)
    assert priya.post("autopick", on=True)
    time.wait(5, tom, priya)
    assert tom.lock_in(free("Mid"))
    assert tom.state["is_countdown"] == 0 and tom.seconds_left() == 60


def test_38_two_missed_turns_and_then_the_short_countdown(start, time):
    """Turns that are missed in the room do not count. Turns that are missed while away do."""
    tom, priya = start(teams=2, roster=h.FULL[:5], pick_seconds=30)
    lengths = {}
    while state()["status"] == "running":
        turn = state()["turn_no"]
        before = state()
        lengths[turn] = (before["order"][turn - 1], (before["deadline_ms"] - time.ms) // SECOND)
        while state()["turn_no"] == turn and state()["status"] == "running":
            time.wait(1, tom)
    assert [seconds for team, seconds in lengths.values() if team == 1] == [30] * 5
    assert [seconds for team, seconds in lengths.values() if team == 2] == [30, 30, 15, 15, 15]


def test_38_the_players_page_is_not_the_room(start, time):
    """She said that she can't make it. On the train she puts somebody on her list, on the Players page. The list
    counts at once, but she is not in the room, so the countdown goes on and the others don't wait."""
    tom, priya = start(teams=2)
    priya.poll()
    assert priya.post("autopick", on=True)
    time.wait(40, tom)
    assert tom.lock_in(free("Mid")) and tom.seconds_left() == 15
    time.wait(5, tom)
    wish = free("Support", 3)
    press = {"item": f"player-{wish[1]}", "do": "add", "before": ""}
    assert priya.client.post("/l/1/players/list", data=press).status_code == 302
    time.wait(1, tom)
    assert (tom.state["is_countdown"], tom.seconds_left(), tom.state["here"]) == (1, 9, [1])
    seat = draft_board.get_seat(1, 1, 2)
    assert seat["autopick"] == 1 and draft_board.get_list(1, 1, 2) == [wish]
    time.wait(11, tom)
    assert made()[1] == (wish, "queue")


def test_38_a_change_to_the_list_in_the_room_is_being_in_the_room(start, time):
    tom, priya = start(teams=2)
    priya.poll()
    assert priya.post("autopick", on=True)
    time.wait(40, tom)
    assert tom.lock_in(free("Mid"))
    assert priya.save_list([free("Top")]) and priya.state["is_countdown"] == 0 and priya.seconds_left() == 60


def test_39_a_list_changed_on_the_phone_changes_the_suggestion_on_the_laptop(start, time, app):
    laptop, _ = start(teams=2)
    phone = Browser(app, 1)
    laptop.poll(), phone.poll()
    assert laptop.save_list([free("Mid"), free("Top")])
    phone.poll()
    assert phone.my_list() == [list(free("Mid")), list(free("Top"))]
    assert phone.save_list([free("ADC")])
    time.wait(1, laptop)
    assert laptop.suggested() == (free("ADC"), "queue")


def test_39_a_device_that_was_asleep_cannot_overwrite_the_list(start, time, app):
    laptop, _ = start(teams=2)
    phone = Browser(app, 1)
    laptop.poll(), phone.poll()
    assert laptop.save_list([free("Mid"), free("Top")])
    assert not phone.save_list([free("Support")])        # the phone still showed the empty list
    assert phone.answer["error"] == "changed_on_another_device"
    assert phone.my_list() == [list(free("Mid")), list(free("Top"))]                                 # and shows it now
    assert phone.save_list([free("Support")])


# ── Two devices, and lost connections ────────────────────────────────────────

def test_a_selection_on_one_device_shows_on_the_other(start, time, app):
    laptop, _ = start(teams=2)
    phone = Browser(app, 1)
    laptop.poll(), phone.poll()
    phone.choose(free("Jungle"))
    time.wait(1, laptop)
    assert laptop.suggested() == (free("Jungle"), "chosen")
    laptop.choose(free("Top"))
    time.wait(1, phone)
    assert phone.suggested() == (free("Top"), "chosen")


# ── An older tap that comes after a newer one ────────────────────────────────

@pytest.fixture
def mine(start, app, time):
    """mine() is Tom's own turn. He has the room open on a laptop and on a phone, and both are up to date."""
    def make():
        laptop, _ = start(teams=2)
        phone = Browser(app, 1)
        laptop.poll(), phone.poll()
        return laptop, phone
    return make


def refused_as_older(browser, path, tap, still):
    """The old tap changes nothing, and the answer says what counts now."""
    assert not browser.post(path, **tap) and (browser.status, browser.answer["error"]) == (409, "older_choice")
    assert browser.answer["message"] and tuple(browser.answer["state"]["suggested"]["item"]) == still


def test_an_older_tap_that_arrives_in_the_last_second_is_not_drafted(mine, time):
    """He taps Top, the network holds it back, he taps Mid and reads "Saved". Then Top arrives after all."""
    laptop, _ = mine()
    time.wait(58, laptop)
    old = laptop.tap_on(free("Top"))
    assert laptop.choose(free("Mid")) and laptop.suggested() == (free("Mid"), "chosen")
    time.wait(3, laptop)
    refused_as_older(laptop, "choose", old, still=free("Mid"))
    time.wait(1, laptop)
    assert made() == [(("player", 3), "chosen")]


def test_the_newer_of_two_taps_wins_in_either_order(mine):
    laptop, _ = mine()
    first, second = laptop.tap_on(free("Top")), laptop.tap_on(free("Mid"))
    assert laptop.post("choose", **first) and laptop.post("choose", **second)
    assert laptop.suggested() == (free("Mid"), "chosen")


def test_a_tap_that_did_not_know_of_the_other_device_is_refused(mine):
    """The phone had no signal while he tapped there three times. Meanwhile he has read "Saved" on the laptop."""
    laptop, phone = mine()
    taps = [phone.tap_on(free(role)) for role in ("Top", "ADC", "Support")]
    assert laptop.choose(free("Mid"))
    for tap in reversed(taps):
        refused_as_older(phone, "choose", tap, still=free("Mid"))
    assert phone.choose(free("Top"))                     # now the phone knows, so this one is newer
    assert laptop.poll() and laptop.suggested() == (free("Top"), "chosen")
    assert laptop.choose(free("Mid"))


def test_an_old_tap_from_this_page_after_the_other_device_had_its_say(mine):
    laptop, phone = mine()
    old = laptop.tap_on(free("Top"))
    assert phone.choose(free("ADC"))
    laptop.poll()
    assert laptop.choose(free("Mid"))
    refused_as_older(laptop, "choose", old, still=free("Mid"))


def test_an_old_tap_from_before_a_reload(mine, app):
    """After a reload the page starts to count again. It is another page now, and it knows what the server knows."""
    laptop, _ = mine()
    for role in ("Support", "ADC", "Jungle"):
        assert laptop.choose(free(role))
    old = laptop.tap_on(free("Top"))
    reloaded = Browser(app, 1)
    reloaded.poll()
    assert reloaded.choose(free("Mid"))                  # its first tap, against the fourth of the page before
    refused_as_older(laptop, "choose", old, still=free("Mid"))


def test_the_same_tap_sent_again_is_no_conflict(mine):
    """Only the answer got lost. The other device hears of one change, not of two."""
    laptop, phone = mine()
    tap = laptop.tap_on(free("Mid"))
    assert laptop.post("choose", **tap)
    phone.poll()
    assert laptop.post("choose", **tap) and laptop.suggested() == (free("Mid"), "chosen")
    assert phone.choose(free("Top"))
    refused_as_older(laptop, "choose", tap, still=free("Top"))


def test_an_old_lock_in_is_not_drafted_either(mine):
    """He taps Lock in for Top, nothing happens, and he changes his mind. Mid is saved. Then the Lock in arrives."""
    laptop, phone = mine()
    old = {**laptop.tap_on(free("Top")), "token": "a-lock-in"}
    assert laptop.choose(free("Mid"))
    refused_as_older(laptop, "pick", old, still=free("Mid"))
    assert made() == [] and laptop.lock_in(free("Mid"))


def test_a_lock_in_that_is_faster_than_the_tap_before_it(mine):
    laptop, _ = mine()
    tap = laptop.tap_on(free("Mid"))
    assert laptop.lock_in(free("Mid"))
    laptop.post("choose", **tap)
    assert laptop.answer["error"] == "turn_passed" and made() == [(("player", 3), "manual")]


def test_taps_from_before_an_undo_are_old(mine):
    """The pick is taken back, so it is the same turn of the same manager once more. Nothing from before counts."""
    laptop, phone = mine()
    assert laptop.choose(free("ADC"))
    taps = [laptop.tap_on(free("Top")) for _ in range(5)]
    lock = {**laptop.tap_on(free("Top")), "token": "a-lock-in"}
    assert laptop.lock_in(free("Mid"))
    assert phone.poll() and phone.post("admin/undo", turn=1, current_turn=2)
    usual = phone.suggested()[0]
    refused_as_older(laptop, "pick", lock, still=usual)  # while it is paused
    assert phone.post("admin/resume")
    for tap in taps:
        refused_as_older(laptop, "choose", tap, still=usual)
    refused_as_older(laptop, "pick", lock, still=usual)
    assert laptop.choose(free("Support")) and laptop.suggested() == (free("Support"), "chosen")


def test_a_tap_from_before_the_commissioner_picked_and_took_it_back(mine):
    laptop, phone = mine()
    old = laptop.tap_on(free("Top"))
    assert phone.post("admin/assign", turn=1, team=1, item=free("Mid"), token="one-of-theirs")
    assert not laptop.post("choose", **old) and laptop.answer["error"] == "turn_passed"
    assert phone.post("admin/undo", turn=1, current_turn=2) and phone.post("admin/resume")
    refused_as_older(laptop, "choose", old, still=phone.suggested()[0])


def test_an_order_of_the_commissioner_from_before_an_undo_is_old(mine):
    """No answer came to "Pick for Tom" and to "Undo", so each was sent twice. The second copy arrives much later, when
    the same turn has come back and Tom has chosen for himself."""
    laptop, phone = mine()
    assign = {"turn": 1, "team": 1, "item": free("Top"), "token": "one-of-theirs", "version": phone.state["version"]}
    assert phone.post("admin/assign", **assign)
    undo = {"turn": 1, "current_turn": 2, "version": phone.state["version"]}
    assert phone.post("admin/undo", **undo) and phone.post("admin/resume")
    laptop.poll()
    assert laptop.choose(free("Mid"))
    assert not phone.post("admin/assign", **assign) and phone.answer["error"] == "changed_since"
    assert made() == [] and laptop.suggested() == (free("Mid"), "chosen")
    assert laptop.lock_in(free("Mid"))
    assert not phone.post("admin/undo", **undo) and phone.answer["error"] == "changed_since"
    assert made() == [(("player", 3), "manual")]
    assert phone.post("admin/undo", turn=1, current_turn=2)                      # pressed anew, by somebody who knows


def test_an_old_order_that_arrives_late_does_not_count(lobby, app):
    """In the lobby a second copy of "Draw the order" would draw once more, after everybody has seen the result. In a
    paused draft an old order would take the turn, and what was chosen in it, away from whoever has it now."""
    lobby(teams=2, first_pick="manual")
    tom = Browser(app, 1)
    tom.poll()
    draw = {"how": "random", "version": tom.state["version"]}
    assert tom.post("admin/order", **draw)
    drawn = [team["team_id"] for team in tom.state["teams"]]
    for _ in range(6):
        assert not tom.post("admin/order", **draw) and tom.answer["error"] == "changed_since"
        assert [team["team_id"] for team in tom.state["teams"]] == drawn
    assert tom.post("admin/order", teams=[1, 2]) and tom.post("admin/start") and tom.post("admin/pause")
    others_first = {"teams": [2, 1] + tom.state["order"][2:], "version": tom.state["version"]}
    assert tom.post("admin/order", **others_first) and tom.post("admin/order", teams=[1, 2] + tom.state["order"][2:])
    assert tom.post("admin/resume") and tom.choose(free("Mid")) and tom.post("admin/pause")
    assert not tom.post("admin/order", **others_first)
    assert tom.suggested() == (free("Mid"), "chosen")


def test_an_old_list_that_arrives_late_is_not_saved(mine):
    """He puts Top on his list and takes him off again. The first message comes once more, when the list looks as it did
    at first. Without the number it would fit, and Top would be drafted for him."""
    laptop, _ = mine()
    first = {"items": [free("Top")], "before": [], "list_no": laptop.state["list_no"]}
    assert laptop.post("queue", **first) and laptop.save_list([])
    assert not laptop.post("queue", **first) and laptop.answer["error"] == "changed_on_another_device"
    assert laptop.my_list() == [] and laptop.save_list([free("Mid")])


def test_a_pause_keeps_the_choice_and_the_order_of_the_taps(mine, time):
    laptop, phone = mine()
    old = laptop.tap_on(free("Top"))
    assert laptop.choose(free("Mid"))
    assert phone.post("admin/pause") and phone.poll()["suggested"]["source"] == "chosen"
    late = laptop.tap_on(free("ADC"))
    assert not laptop.post("choose", **late) and laptop.answer["error"] == "paused"
    assert phone.post("admin/resume")
    refused_as_older(laptop, "choose", old, still=free("Mid"))
    assert laptop.post("choose", **late)                 # the page sends it once more, and nothing newer has come
    time.wait(62, laptop)
    assert made()[0] == (("player", 4), "chosen")


def test_an_old_page_cannot_pick_for_the_next_turn(start, time, app):
    """At a snake turn one manager has two picks in a row. His second device still shows the first."""
    tom, priya = start(teams=2)
    old_page = Browser(app, 2)
    time.wait(1, tom, priya)
    tom.lock_in(free("Mid"))
    priya.poll(), old_page.poll()
    assert priya.lock_in(free("Mid"))
    assert not old_page.lock_in(free("Top"))
    assert old_page.answer["error"] == "turn_passed" and len(made()) == 2
    assert old_page.state["turn_no"] == 3                # the answer brings the page up to date


def test_the_answer_to_a_pick_got_lost(start, time):
    tom, priya = start(teams=2)
    tom.poll()
    tom.lock_in(free("Mid"), token="one-tap-of-tom")
    tom.state["turn_no"] = 1                             # his page never heard of it
    assert tom.lock_in(("player", 3), token="one-tap-of-tom")
    assert tom.answer["result"] == "already_done" and len(made()) == 1


def test_the_answer_to_a_list_change_got_lost(start, time):
    tom, _ = start(teams=2)
    tom.poll()
    tom.save_list([free("Mid")])
    tom.state["queue"] = []
    assert tom.save_list([free("Mid")])


def test_a_lost_connection_changes_nothing(start, time):
    """Gone for the last 50 seconds of his turn: the full clock, then the suggested pick, and a miss."""
    tom, priya = start(teams=2)
    time.wait(10, tom, priya)
    promised = tom.suggested()
    time.wait(50, priya)
    assert made() == [] and priya.state["is_countdown"] == 0 and priya.state["here"] == [2]
    time.wait(2, priya)
    assert made() == [promised]
    tom.poll()                                           # back again
    assert sorted(tom.state["here"]) == [1, 2] and draft_board.get_seat(1, 1, 1)["misses"] == 0


def test_a_page_without_news_gets_a_short_answer(start, time):
    tom, _ = start(teams=2)
    tom.poll()
    known = {"v": tom.state["version"], "mine": tom.state["mine"]}
    response = tom.client.get("/l/1/draft/state", headers=tom.headers, query_string=known)
    assert set(response.get_json()) == {"now", "version", "mine", "here"} and len(response.data) < 100
    assert response.headers["Cache-Control"] == "no-store"


# ── The server restarts ──────────────────────────────────────────────────────

def test_a_restart_in_the_middle_of_a_draft(start, time):
    tom, priya = start(teams=2)
    time.wait(10, tom, priya)
    tom.lock_in(free("Mid"))
    time.wait(30, tom, priya)
    priya.choose(free("Top"))
    time.server_down(300)
    new_app = h.make_app()                               # nothing is left of the old process but the database
    tom, priya = Browser(new_app, 1), Browser(new_app, 2)
    priya.poll()                                         # her page is quicker than the clock
    time.wait(1, tom, priya)
    assert priya.suggested() == (free("Top"), "chosen")
    assert priya.seconds_left() == 29                    # 30 were left when it went down, and one second has gone since
    assert "The clock did not run." in " ".join(line["text"] for line in priya.state["feed"])
    time.wait(33, tom, priya)
    assert [source for _, source in made()] == ["manual", "chosen"]


def test_a_tap_that_comes_before_the_clock_is_back(start, time):
    tom, _ = start(teams=2)
    time.wait(50, tom)
    time.server_down(120)
    assert tom.lock_in(free("ADC"))


# ── Teams that nobody runs, and a league without fixtures ───────────────────

@pytest.mark.parametrize("pick_seconds", [60, 0])
def test_a_team_that_nobody_runs_keeps_nobody_waiting(lobby, app, time, pick_seconds):
    lobby(teams=3, pick_seconds=pick_seconds)
    db.query("DELETE FROM league_members WHERE league_id = 1 AND user_id IN (2, 3)")
    boss, tom = Browser(app, NO_TEAM), Browser(app, 1)
    tom.poll()
    assert boss.post("admin/start"), boss.answer
    assert tom.lock_in(free("Mid"))
    for turn in (2, 3, 4, 5):                            # a snake: both of them, there and back
        assert boss.poll()["turn_no"] == turn and boss.seconds_left() <= 5
        time.wait(7, boss)
    assert boss.state["turn_no"] == 6 and [source for _, source in made()[1:]] == ["auto"] * 4
    assert any("has no manager. Drafted" in line["text"] for line in boss.state["feed"])
    # Whoever takes such a team over later has not missed anything, so they get the full clock.
    assert [row["misses"] + row["autopick"] for row in db.query("SELECT * FROM draft_teams WHERE team_id IN (2, 3)")] == [0, 0]


def test_somebody_who_takes_the_team_over_gets_the_full_clock(lobby, app, time):
    lobby(teams=2)
    db.query("DELETE FROM league_members WHERE league_id = 1 AND user_id = 2")
    boss, tom = Browser(app, NO_TEAM), Browser(app, 1)
    assert boss.post("admin/start")
    tom.poll()
    assert tom.lock_in(free("Mid"))
    db.query("INSERT INTO league_members (league_id, user_id, role, fantasy_team_id, joined_at) VALUES (1, 2, 'manager', 2, 'x')")
    time.wait(7, tom)
    assert tom.state["turn_no"] == 3 and tom.seconds_left() > 50


def test_starting_without_fixtures_offers_test_weeks(lobby, app, time):
    lobby(teams=2)
    db.query("UPDATE leagues SET status = 'setup' WHERE id = 1")
    boss = Browser(app, NO_TEAM)
    assert not boss.post("admin/start") and boss.answer["error"] == "setup" and boss.answer["test_weeks"] is True
    assert db.one("SELECT COUNT(*) FROM fantasy_weeks WHERE league_id = 1")[0] == 0
    assert boss.post("admin/start", test_weeks=True), boss.answer
    assert boss.state["status"] == "running" and db.one("SELECT COUNT(*) FROM fantasy_weeks WHERE league_id = 1")[0] == 3
    assert not boss.post("admin/start", test_weeks=True)                                     # a second tap
    assert db.one("SELECT COUNT(*) FROM fantasy_weeks WHERE league_id = 1")[0] == 3


def test_if_the_start_is_refused_there_are_no_test_weeks_either(lobby, app, time):
    lobby(teams=1)
    db.query("UPDATE leagues SET status = 'setup' WHERE id = 1")
    boss = Browser(app, NO_TEAM)
    assert not boss.post("admin/start", test_weeks=True)
    assert db.one("SELECT COUNT(*) FROM fantasy_weeks WHERE league_id = 1")[0] == 0


# ── Who may do what ──────────────────────────────────────────────────────────

GET = ["", "/state", "/players", "/mock"]
MANAGER = ["choose", "pick", "queue", "here", "ready", "autopick", "mock", "mock/end"]
COMMISSIONER = ["start", "pause", "resume", "undo", "assign", "order", "clock", "autopick", "mock", "mock/end"]


def test_every_address_is_tested_here(app):
    rules = {str(rule)[len("/l/<int:league_id>/draft"):] for rule in app.url_map.iter_rules() if "draft" in str(rule)}
    assert rules == set(GET) | {f"/{name}" for name in MANAGER} | {f"/admin/{name}" for name in COMMISSIONER}


def test_outsiders_find_nothing(start, app):
    start(teams=2)
    for user_id in (OUTSIDER, 21):                       # 21 runs the other league
        stranger = Browser(app, user_id)
        for path in GET:
            assert stranger.client.get(f"/l/1/draft{path}", headers=stranger.headers).status_code == 404
        for path in MANAGER + [f"admin/{name}" for name in COMMISSIONER]:
            stranger.post(path)
            assert stranger.status == 404


def test_a_manager_is_not_the_commissioner(start, app):
    _, priya = start(teams=2)
    for name in COMMISSIONER:
        priya.post(f"admin/{name}", turn=1, team=2, on=True)
        assert priya.status == 403, name
    assert state()["status"] == "running"


def test_a_commissioner_without_a_team_watches_and_leads(start, app, time):
    start(teams=2)
    boss = Browser(app, NO_TEAM)
    boss.poll()
    assert "queue" not in boss.state and "suggested" not in boss.state and boss.state["here"] == []
    for name in MANAGER:
        boss.post(name)
        assert boss.status == 403, name
    assert boss.post("admin/pause") and boss.state["status"] == "paused"


def test_the_commissioner_cannot_pick_for_somebody_with_the_normal_button(start, app):
    tom, priya = start(teams=2)                          # Tom is the commissioner and has team 1
    tom.poll()
    tom.lock_in(free("Mid"))
    assert not tom.lock_in(free("Top")) and tom.answer["error"] == "not_your_turn"
    assert not tom.choose(free("Top")) and tom.answer["error"] == "not_your_turn"
    assert len(made()) == 1


def test_a_finished_or_foreign_draft_id(start, app):
    start(teams=2)
    other_league = draft.open_lobby(2)
    for draft_id in (other_league, 12345):
        tom = Browser(app, 1, draft_id=draft_id)
        response = tom.client.get("/l/1/draft/state", headers=tom.headers, query_string=tom.query)
        assert response.status_code == 404 and response.get_json()["error"] == "no_such_draft"
        assert tom.client.get("/l/1/draft", headers=tom.headers, query_string=tom.query).status_code == 404


def test_nobody_sees_another_managers_list(start, app):
    tom, priya = start(teams=2)
    tom.poll(), priya.poll()
    secret = h.who_fits(2)[-1]
    priya.save_list([secret])
    for user_id in (1, NO_TEAM):
        answer = Browser(app, user_id).client.get("/l/1/draft/state")
        assert f'["{secret[0]}",{secret[1]}]' not in answer.get_data(as_text=True).replace(" ", "")
        page = Browser(app, user_id).client.get("/l/1/draft")
        assert f'["{secret[0]}",{secret[1]}]' not in page.get_data(as_text=True).replace(" ", "")


@pytest.mark.parametrize("path, body", [
    ("pick", {}), ("pick", {"turn": 1, "item": ["player", 3]}), ("pick", {"turn": "1", "item": ["player", 3], "token": "x" * 8}),
    ("pick", {"turn": 1, "item": "player:3", "token": "x" * 8}), ("pick", {"turn": 1, "item": ["coach", 3], "token": "x" * 8}),
    ("pick", {"turn": 1, "item": ["player", 3], "token": "x" * 65}), ("pick", {"turn": True, "item": ["player", 3], "token": "x" * 8}),
    ("choose", {"turn": 1, "item": ["player", 10**30]}), ("choose", {"turn": 1, "item": ["player", None]}),
    ("queue", {"items": [["player", 3]]}), ("queue", {"items": "all", "before": []}), ("queue", {"items": [3], "before": []}),
    ("queue", {"items": [["player", 3]] * 501, "before": []}),
    ("autopick", {}), ("autopick", {"on": "no"}), ("ready", {"on": 1}),
    ("admin/clock", {}), ("admin/clock", {"pick_seconds": -5}), ("admin/clock", {"add_seconds": 0}),
    ("admin/order", {"teams": None}), ("admin/undo", {"turn": 1}),
    ("admin/assign", {"turn": 1, "item": ["player", 3], "token": "x" * 8}),
    ("admin/assign", {"turn": 1, "team": 1, "item": ["player", 3], "token": "x" * 8, "version": None}),
    ("admin/undo", {"turn": 1, "current_turn": 1, "version": "2"}), ("queue", {"items": [], "before": [], "list_no": None}),
    ("choose", {"turn": 1, "item": ["player", 3], "page": None}), ("choose", {"turn": 1, "item": ["player", 3], "page": "x"}),
    ("choose", {"turn": 1, "item": ["player", 3], "tap": "2"}), ("choose", {"turn": 1, "item": ["player", 3], "knows": None}),
    ("pick", {"turn": 1, "item": ["player", 3], "token": "x" * 8, "tap": None}),
    ("pick", {"turn": 1, "item": ["player", 3], "token": "x" * 8, "knows": -1})])
def test_nonsense_is_refused_politely(start, path, body):
    tom, _ = start(teams=2)
    if path in ("choose", "pick"):                       # everything else is right, so each is refused for its own fault
        body = {"page": tom.page, "tap": 1, "knows": 0, **body}
    if path == "queue":
        body = {"list_no": 0, **body}
    assert not tom.post(path, **body) and tom.status == 400
    assert tom.answer["error"] == "bad_request" and tom.answer["message"]
    assert made() == [] and state()["status"] == "running"


def test_a_request_that_is_not_json(start):
    tom, _ = start(teams=2)
    for data in (b"", b"not json", b"[1, 2]"):
        response = tom.client.post("/l/1/draft/pick", data=data, headers=tom.headers)
        assert response.status_code == 400 and response.get_json()["error"] == "bad_request"


def test_a_tap_needs_the_token_of_the_page(start, app):
    """Another website that makes his browser send a pick does not know this token."""
    tom, _ = start(teams=2)
    app.config["WTF_CSRF_ENABLED"] = True
    tom.poll()
    assert not tom.lock_in(free("Mid")) and tom.status == 400 and made() == []
    page = tom.client.get("/l/1/draft").get_data(as_text=True)
    tom.headers["X-CSRFToken"] = re.search(r'name="csrf-token" content="([^"]+)"', page)[1]
    assert tom.lock_in(free("Mid")) and len(made()) == 1


def test_a_page_of_somebody_who_was_signed_out(start):
    """Its next question gets an answer the script can read, not the login page."""
    tom, _ = start(teams=2)
    with tom.client.session_transaction() as cookie:
        cookie.clear()
    response = tom.client.get("/l/1/draft/state", headers=tom.headers)
    assert response.status_code == 401 and response.get_json()["error"]


# ── The lobby ────────────────────────────────────────────────────────────────

def test_the_lobby(lobby, app, time):
    lobby(teams=2, first_pick="random")
    tom, priya = Browser(app, 1), Browser(app, 2)
    tom.poll(), priya.poll()
    assert tom.state["status"] == "lobby" and tom.state["here"] == [1] and not tom.state["order_is_set"]
    assert priya.save_list([free("Mid")]) and priya.post("ready", on=True) and priya.post("autopick", on=True)
    assert not tom.post("admin/order", how="alphabet") and tom.status == 400
    assert tom.post("admin/order", how="random") and tom.state["order_is_set"]
    time.wait(1, tom, priya)
    drawn = [team["team_id"] for team in priya.state["teams"]]
    assert [(team["team_id"], team["ready"], team["autopick"]) for team in sorted(
        tom.state["teams"], key=lambda team: team["team_id"])] == [(1, 0, 0), (2, 1, 1)]
    h.join(1, 3, 3)                                      # a third manager accepts his invitation now
    late = Browser(app, 3)
    late.poll()
    assert [team["team_id"] for team in late.state["teams"]] == drawn + [3]
    assert tom.post("admin/start") and tom.state["order"][:3] == drawn + [3]
    assert not tom.post("admin/start") and tom.answer["error"] == "already_started"
    assert Browser(app, 21, league_id=2).poll()["status"] == "lobby"     # the other league has its own draft


def test_kick_off_says_what_is_wrong(lobby, app, time):
    lobby(teams=9)
    tom = Browser(app, 1)
    assert not tom.post("admin/start") and tom.answer["error"] == "not_enough_players"
    lobby_rules = draft.rules.for_day(1, "9999-12-31")
    lobby_rules["season"]["format"], lobby_rules["playoffs"]["teams"] = "points", 4
    db.query("UPDATE league_rules SET rules_json = ? WHERE league_id = 1", (draft.json.dumps(lobby_rules),))
    assert not tom.post("admin/start") and tom.answer["message"] == "a running table has no playoffs"


def test_the_player_list(lobby, app, time):
    lobby(teams=2)
    tom = Browser(app, 1)
    listed = tom.client.get("/l/1/draft/players", headers=tom.headers).get_json()["players"]
    assert len(listed) == 60 and listed[0]["points"] > listed[1]["points"] > 0
    assert {entry["role"] for entry in listed} == {"Top", "Jungle", "Mid", "ADC", "Support", "Team"}


# ── The commissioner's panel ─────────────────────────────────────────────────

def test_pause_time_undo_assign_and_resume(start, time, app):
    tom, priya = start(teams=2)
    time.wait(20, tom, priya)
    assert tom.post("admin/pause")
    time.wait(100, priya)
    assert priya.state["status"] == "paused" and priya.state["paused_ms"] == 40 * SECOND and made() == []
    assert not tom.lock_in(free("Mid")) and tom.answer["message"] == "The draft is paused."
    assert tom.post("admin/clock", add_seconds=20) and tom.post("admin/clock", pick_seconds=45)
    assert tom.post("admin/resume") and tom.seconds_left() == 60
    wrong = free("Mid")
    tom.lock_in(wrong)
    assert tom.seconds_left() == 45

    assert not tom.post("admin/undo", turn=1, current_turn=1) and tom.answer["error"] == "turn_passed"
    assert tom.post("admin/undo", turn=1, current_turn=2) and tom.state["status"] == "paused" and made() == []
    right = free("Mid", 1)
    assert tom.post("admin/assign", turn=1, team=1, item=right, token="assign-1")
    assert tom.post("admin/resume")
    time.wait(1, priya)
    assert made() == [(right, "commissioner")] and priya.seconds_left() == 44
    texts = [line["text"] for line in priya.state["feed"]]
    assert "The commissioner took back Mid1. The draft is paused." in texts
    assert "The commissioner drafted Mid2 for User 1." in texts


def test_the_commissioner_says_that_somebody_cannot_come(start, time):
    tom, priya = start(teams=2)
    assert tom.post("admin/autopick", team=2, on=True)
    assert tom.lock_in(free("Mid")) and tom.state["is_countdown"] == 1
    assert tom.post("admin/autopick", team=2, on=False) and tom.state["is_countdown"] == 0
    assert tom.seconds_left() == 60
    assert not tom.post("admin/autopick", team=7, on=True) and tom.answer["error"] == "not_in_this_draft"


def test_change_the_coming_turns(start, time):
    tom, priya = start(teams=2)
    tom.lock_in(free("Mid"))
    turns = tom.state["order"][1:]
    assert not tom.post("admin/order", teams=turns) and tom.answer["error"] == "pause_first"
    tom.post("admin/pause")
    assert tom.post("admin/order", teams=turns[::-1]) and tom.state["order"][1:] == turns[::-1]


# ── Practice drafts ──────────────────────────────────────────────────────────

def test_practise_alone(lobby, app, time):
    lobby(teams=4)
    priya = Browser(app, 2)
    priya.poll()
    wish = free("Support", 6)
    priya.save_list([wish])
    assert priya.post("mock")
    mock_id = priya.answer["draft"]
    practice = Browser(app, 2, draft_id=mock_id)
    practice.poll()
    assert practice.state["kind"] == "mock" and practice.state["status"] == "running"
    assert practice.suggested()[0] == wish and priya.poll()["practice"] == mock_id
    time.wait(5, practice)                               # the bot in seat 1 picks after a moment
    assert practice.state["turn_no"] == 2 and practice.lock_in(wish)
    # It is hers alone. Not even the commissioner sees it, and nobody can play for a bot.
    for user_id in (1, 3, NO_TEAM):
        stranger = Browser(app, user_id, draft_id=mock_id)
        assert not stranger.post("here") and stranger.status in (403, 404)
        assert stranger.client.get("/l/1/draft/state", headers=stranger.headers, query_string=stranger.query).status_code == 404
    page = priya.client.get("/l/1/draft/mock", headers=priya.headers)
    assert page.status_code == 302 and page.headers["Location"].endswith(f"/l/1/draft?draft={mock_id}")
    assert b"Practice draft" in priya.client.get(page.headers["Location"], headers=priya.headers).data
    assert priya.post("mock/end") and draft_mock.mine(1, 2) is None
    assert priya.client.get("/l/1/draft/mock", headers=priya.headers).headers["Location"].endswith("/l/1/draft")
    assert state()["status"] == "lobby" and db.one("SELECT COUNT(*) FROM roster_spots")[0] == 0


def test_rehearse_together(lobby, app, time):
    lobby(teams=2)
    tom, priya = Browser(app, 1), Browser(app, 2)
    tom.poll(), priya.poll()
    assert tom.post("admin/mock")
    time.wait(1, priya)
    mock_id = priya.state["practice"]                    # her lobby shows the way
    tom, priya = Browser(app, 1, draft_id=mock_id), Browser(app, 2, draft_id=mock_id)
    assert tom.post("admin/start") and tom.lock_in(free("Mid"))
    priya.poll()
    assert priya.lock_in(free("Mid", 1)) and tom.post("admin/pause")
    assert state()["status"] == "lobby"


# ── Pages, and after the draft ───────────────────────────────────────────────

def test_the_room_opens_in_every_state(start, app, time):
    tom, _ = start(teams=2, pick_seconds=10)
    page = tom.client.get("/l/1/draft", headers=tom.headers)
    assert page.status_code == 200 and b"The draft has started." in page.data
    while state()["status"] == "running":
        time.wait(1)
    assert tom.client.get("/l/1/draft", headers=tom.headers).status_code == 200
    # The season is over and read-only. Looking at the old draft must not try to write "he is here".
    db.query("UPDATE leagues SET status = 'complete', completed_at = 'x' WHERE id = 1")
    assert tom.client.get("/l/1/draft", headers=tom.headers).status_code == 200
    assert Browser(app, 1).poll()["status"] == "complete"
    assert not tom.post("mock") and tom.status == 409    # the league door says so
    with pytest.raises(draft_board.DraftError, match="season_over"):
        draft_mock.start_alone(1, 1, 1, {})              # and so does the engine


def test_a_running_season_that_never_had_a_draft(lobby, app, time):
    lobby(teams=2)
    db.query("UPDATE leagues SET status = 'active' WHERE id = 1")
    tom = Browser(app, 1)
    page = tom.client.get("/l/1/draft", headers=tom.headers)
    assert page.status_code == 200 and b"The season has already started." in page.data
    response = tom.client.get("/l/1/draft/state", headers=tom.headers)
    assert response.status_code == 404 and response.get_json()["error"] == "season_started"
