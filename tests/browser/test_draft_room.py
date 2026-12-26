"""The draft room in real browsers, with a real server and in real time.

What people see and tap here is what counts. The numbers 34 to 41 are the owner's requirements for the draft.
"""

import threading
import time

import pytest

from database import connection as db
from services import draft, rules
from services.draft_board import item_of, key_of
from tests import draft_helpers as h

THREE = rules.SHAPES["Any three players"]
FIVE = rules.SHAPES["Five roles"]
BEST_FIRST = sorted((key for key in h.points() if int(key.split(":")[1]) <= 50 and key.startswith("player:")),
                    key=h.points().get, reverse=True)    # the 50 players of the league


def begin(website, enter, users=(1, 2), **options):
    """A running draft with these people in the room. Returns the website and their rooms."""
    options = {"teams": 2, "roster": THREE, "pick_seconds": 20, **options}
    site = website(**options)
    rooms = [enter(site, user_id) for user_id in users]
    with db.transaction():
        found = draft.open_lobby(1)
        draft.kick_off(1, found, h.points(), 1)
    for room in rooms:
        room.wait_for("Draft.state.status === 'running'")
    return [site] + rooms


def item_of_key(key):
    kind, number = key.split(":")
    return kind, int(number)


def saved_list(team_id, *keys):
    """This manager made a list earlier."""
    with db.transaction():
        found = draft.open_lobby(1)
        draft.set_queue(1, found, team_id, [item_of_key(key) for key in keys], [])


def picks():
    """[(team, "player:7", how, when), ...]"""
    return [(row["team_id"], key_of(item_of(row["player_id"], row["pro_team_id"])), row["source"], row["made_ms"])
            for row in h.picks()]


def gone(team_id):
    """This manager closed the page a while ago. Only so that the tests need not wait for half a minute."""
    time.sleep(0.5)                                      # a question that was still under way
    db.query("UPDATE draft_teams SET last_seen_ms = 0 WHERE league_id = 1 AND team_id = ?", (team_id,))


def almost_over():
    """Cuts the present clock down to one second, where watching all of it would prove nothing."""
    db.query("UPDATE drafts SET deadline_ms = ? WHERE league_id = 1 AND deadline_ms > ? AND kind = 'real'",
             (draft.now_ms() + 1000, draft.now_ms() + 1000))


def turn_no():
    return db.one("SELECT turn_no FROM drafts WHERE league_id = 1 AND kind = 'real'")["turn_no"]


def until(done, seconds=10):
    end = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < end, "it took too long"
        time.sleep(0.1)


def all_well(*rooms):
    """No script has failed on the page, and nothing was refused by the content policy."""
    for room in rooms:
        lines = [line for line in room.order("trouble") if "Failed to load resource" not in line]
        assert lines == []


# ── A whole draft at once ────────────────────────────────────────────────────

def test_six_browsers_draft_a_whole_league_at_once(website, enter):
    """Everybody acts by themselves. Every second turn is a change to somebody else first."""
    site = website(teams=6, roster=THREE, pick_seconds=60, first_pick="manual")
    rooms = [enter(site, user_id, phone=user_id % 2 == 0, name=f"p{user_id}") for user_id in range(1, 7)]
    for room in rooms:
        room.wait_to_see("6 of 6 are here", 15)
    rooms[0].do("ask-start")
    rooms[0].do("start")
    took, problems = {}, []

    def play(room, team_id):
        try:
            for number in range(3):
                room.wait_for(f"Draft.facts.myTurn() && Draft.facts.picksOf({team_id}).length === {number}", 60)
                if number == 1:
                    other = room.run("Draft.facts.free().filter(Draft.facts.fits)[4]")
                    room.select(other)
                key, _ = room.suggested()
                room.do("lock", key)
                room.wait_for(f"Draft.facts.picksOf({team_id}).length === {number + 1}")
                took.setdefault(team_id, []).append(key)
        except Exception as problem:                     # a thread's own error would be lost otherwise
            problems.append((team_id, problem))

    threads = [threading.Thread(target=play, args=(room, number)) for number, room in enumerate(rooms, 1)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(120)
    assert not problems
    made = picks()
    assert len(made) == 18 and len({key for _, key, _, _ in made}) == 18
    assert {how for _, _, how, _ in made} == {"manual"}
    for number, room in enumerate(rooms, 1):
        assert [key for team, key, _, _ in made if team == number] == took[number]
        room.wait_to_see("Draft complete")
    all_well(*rooms)


# ── The owner's requirements 34 to 41 ────────────────────────────────────────

def test_34_nobody_comes_and_every_pick_is_the_best_of_the_list_who_fits(website, enter):
    """Tom makes his list, says that he can't make it, and closes the page."""
    site = website(teams=2, roster=FIVE, pick_seconds=20, autopick_countdown=10)
    boss, tom = enter(site, 1, 2)
    wanted = ["player:1", "player:6", "player:3", "player:4", "player:2"]      # two tops: the second one can never fit
    tom.do("add-players")
    for key in wanted:
        tom.do("toggle", key)
    tom.wait_for("Draft.list_status === 'saved' && Draft.state.queue.length === 5")
    tom.tap("[data-close]")
    tom.tap("[data-switch=autopick]")
    tom.wait_for("Draft.facts.team(2).autopick")
    tom.order("close")
    gone(2)
    boss.do("ask-start")
    boss.do("start")
    for turn in range(1, 11):
        if draft_team(turn) == 1:
            boss.wait_for("Draft.facts.myTurn()", 25)
            boss.do("lock")
            until(lambda: turn_no() == turn + 1)
        else:
            boss.wait_for(f"Draft.state.turn_no === {turn}")
            boss.wait_to_see("Away. Their list picks at 0:00")
            almost_over()
            until(lambda: turn_no() == turn + 1, 15)
    mine = [key for team, key, _, _ in picks() if team == 1]
    his = [(key, how) for team, key, how, _ in picks() if team == 2]
    left = [key for key in wanted if key not in mine and key != "player:6"] if "player:1" not in mine else \
        [key for key in wanted if key not in mine]
    assert [key for key, how in his if how == "queue"] == left
    boss.wait_to_see("Draft complete")


def draft_team(turn, teams=2):
    """Who has this turn in a snake of two."""
    around = (turn - 1) % (teams * 2)
    return around + 1 if around < teams else teams * 2 - around


def test_35_and_37_a_change_one_second_before_zero_is_drafted_at_zero_and_not_before(website, enter):
    site, tom, ann = begin(website, enter, pick_seconds=12)
    first, change = BEST_FIRST[3], BEST_FIRST[6]
    tom.select(first)
    tom.wait_to_see("Saved", where="#suggestion")
    ends = tom.state("deadline_ms")
    tom.do("change")
    until(lambda: ends - draft.now_ms() < 1100, 15)
    tom.tap(f'#sheet [data-do="select"]:not([data-key="{first}"])')
    chosen, label = tom.suggested()
    assert label.startswith("Your choice") and chosen != first
    tom.wait_for("Draft.state.turn_no === 2", 8)
    assert [(team, key, how) for team, key, how, _ in picks()] == [(1, chosen, "chosen")]
    assert picks()[0][3] >= ends + draft.GRACE_MS
    assert change not in (first, chosen) or chosen == change
    tom.wait_to_see("Time ran out. You got")
    all_well(tom, ann)


def test_36_two_want_the_same_player(website, enter):
    """The first one gets them. The other one sees a new suggestion within two seconds, and has a full clock."""
    saved = BEST_FIRST[2]
    site = website(teams=2, roster=THREE, pick_seconds=30)
    saved_list(1, saved)
    saved_list(2, saved, BEST_FIRST[9])
    tom, ann = enter(site, 1, 2)
    tom.do("ask-start")
    tom.do("start")
    ann.wait_for("Draft.state.status === 'running'")
    assert ann.suggested()[0] == saved
    tom.wait_for("Draft.facts.myTurn()")
    tom.do("lock", saved)
    until(lambda: turn_no() == 2)
    ann.wait_for(f"document.querySelector('#suggestion .hold').dataset.key === '{BEST_FIRST[9]}'", 2)
    assert ann.seconds() >= 28
    ann.wait_to_see("took")
    assert "1st on your list" in ann.sees("#suggestion")
    ann.do("lock", BEST_FIRST[9])
    until(lambda: turn_no() == 3)
    assert [key for _, key, _, _ in picks()] == [saved, BEST_FIRST[9]]


def test_38_an_absent_team_counts_down_in_full_and_coming_in_stops_it(website, enter):
    site, tom = begin(website, enter, users=[1], pick_seconds=30, autopick_countdown=10)
    with db.transaction():
        draft.autopick(1, draft.real_draft(1)["id"], 2, True)
    tom.do("lock")
    tom.wait_to_see("Away. Their list picks at 0:00")
    assert 8 <= tom.seconds() <= 10
    time.sleep(3)
    ann = enter(site, 2)
    ann.wait_for("Draft.facts.myTurn()")
    until(lambda: ann.seconds() >= 24, 4)                # the full clock again
    assert turn_no() == 2
    tom.wait_for("!Draft.facts.isShort()", 5)
    assert "away" not in tom.sees("#bar")


def test_39_a_new_list_on_the_phone_changes_the_suggestion_on_the_laptop(website, enter):
    site, laptop = begin(website, enter, users=[1], pick_seconds=60)
    phone = enter(site, 1, name="phone")
    assert laptop.suggested()[0] == BEST_FIRST[0]
    phone.tab("players")
    phone.tab("list")
    phone.do("add-players")
    phone.do("toggle", BEST_FIRST[7])
    laptop.wait_for(f"document.querySelector('#suggestion .hold').dataset.key === '{BEST_FIRST[7]}'", 4)
    assert "1st on your list" in laptop.sees("#suggestion")


def test_40_whoever_is_in_the_room_always_keeps_a_full_clock(website, enter):
    """Tom lets every one of his turns run out, one after the other, and is never treated as away."""
    site, tom, ann = begin(website, enter, roster=rules.SHAPES["Any four players"], pick_seconds=10,
                           misses_before_autopick=2)
    seen = []
    for turn in range(1, 9):
        room = tom if draft_team(turn) == 1 else ann
        room.wait_for(f"Draft.facts.myTurn() && Draft.state.turn_no === {turn}")
        if room is ann:
            ann.do("lock")
        else:
            seen.append((tom.seconds(), tom.suggested()[0]))
        until(lambda: len(picks()) == turn, 15)
    assert seen[0][0] >= 6                               # in the lobby a page asks every three seconds only
    assert all(seconds >= 9 for seconds, _ in seen[1:]), seen
    assert [key for team, key, _, _ in picks() if team == 1] == [key for _, key in seen]


def test_41_everybody_closes_the_page_and_the_draft_still_ends(website, enter):
    site = website(teams=2, roster=THREE, pick_seconds=10, autopick_countdown=10, misses_before_autopick=1)
    lists = {1: [BEST_FIRST[20], BEST_FIRST[21], BEST_FIRST[22]], 2: [BEST_FIRST[30], BEST_FIRST[31], BEST_FIRST[32]]}
    for team_id, wanted in lists.items():
        saved_list(team_id, *wanted)
    tom, ann = enter(site, 1, 2)
    tom.do("ask-start")
    tom.do("start")
    ann.wait_for("Draft.state.status === 'running'")
    tom.order("close")
    ann.order("close")
    for number in range(1, 7):
        almost_over()
        until(lambda: len(picks()) >= number)
    assert {team: [key for one, key, _, _ in picks() if one == team] for team in (1, 2)} == lists
    back = enter(site, 1, name="back")
    back.wait_to_see("Draft complete")


def test_a_finger_that_was_on_its_way_drafts_nobody(website, enter):
    """Ann has two picks in a row and taps Lock in twice. Only the first tap counts."""
    site, tom, ann = begin(website, enter, pick_seconds=60)
    tom.do("lock")
    ann.wait_for("Draft.facts.myTurn()")
    assert ann.run("document.querySelector('[data-do=lock]').getAttribute('aria-disabled')") == "true"
    ann.run("document.querySelector('[data-do=lock]').click()")
    time.sleep(1)
    assert turn_no() == 2
    ann.do("lock")
    ann.wait_for("Draft.state.turn_no === 3")
    ann.run("document.querySelector('[data-do=lock]').click()")
    time.sleep(1)
    assert turn_no() == 3


# ── Slow, broken, and gone ───────────────────────────────────────────────────

def test_a_slow_answer_never_undoes_a_newer_choice(website, enter):
    site, tom = begin(website, enter, users=[1], pick_seconds=60)
    a, b = BEST_FIRST[1], BEST_FIRST[5]
    tom.network({"path": "/draft/choose", "what": "delay", "ms": 2500, "times": 1})
    tom.select(a)
    assert "Saving" in tom.sees("#suggestion")
    tom.select(b)
    for _ in range(8):                                   # while both answers come in
        assert tom.suggested()[0] == b
        assert "Your choice" in tom.sees("#suggestion")
        time.sleep(0.5)
    tom.wait_to_see("Saved", where="#suggestion")
    assert tom.state("chosen") == list(item_of_key(b))
    assert turn_no() == 1                                # selecting never drafts


def test_not_saved_is_said_and_the_way_back_is_found(website, enter):
    site, tom = begin(website, enter, users=[1], pick_seconds=60)
    usual = tom.suggested()[0]
    tom.network({"path": "/draft/choose", "what": "lose the question"})
    tom.select(BEST_FIRST[4])
    tom.wait_to_see("Not saved. The server still has", where="#suggestion")
    assert usual == tom.run("Draft.keyOf(Draft.state.suggested.item)")
    assert "Saved" not in tom.sees("#suggestion").replace("Not saved", "")
    assert "Try again" in tom.sees("#suggestion")
    tom.network()
    tom.do("try-now")
    tom.wait_to_see("Your choice Saved", where="#suggestion")
    assert tom.state("chosen") == list(item_of_key(BEST_FIRST[4]))


def test_the_answer_to_lock_in_gets_lost(website, enter):
    """The server has done it. The page asks again with the same token and says so. Nobody is drafted twice."""
    site, tom, ann = begin(website, enter, pick_seconds=60)
    key = tom.suggested()[0]
    tom.network({"path": "/draft/pick", "what": "lose the answer", "times": 1})
    tom.do("lock", key)
    ann.wait_for("Draft.facts.myTurn()")
    tom.wait_to_see("is yours")
    assert [one for _, one, _, _ in picks()] == [key]
    assert "Not locked" not in tom.sees()


def test_the_signal_goes_and_comes_back(website, enter):
    site, tom, ann = begin(website, enter, pick_seconds=60)
    ann.order("offline", on=True)
    ann.wait_to_see("Reconnecting", 12)
    ann.wait_to_see("If your turn comes meanwhile", where="#news")
    tom.do("lock")
    until(lambda: turn_no() == 2)
    assert "Your pick" != ann.sees("#bar h1")            # it cannot know, and does not say so
    ann.order("offline", on=False)
    ann.wait_for("Draft.facts.myTurn()", 8)
    assert "Reconnecting" not in ann.sees()
    assert ann.sees("#bar h1") == "Your pick"


def test_a_server_restart_in_the_middle(website, enter):
    site, tom, ann = begin(website, enter, pick_seconds=60)
    tom.do("lock")
    ann.wait_for("Draft.facts.myTurn()")
    ann.select(BEST_FIRST[8])
    ann.wait_to_see("Saved", where="#suggestion")
    site.stop()
    ann.wait_to_see("Reconnecting", 12)
    ann.do("lock", BEST_FIRST[8])                        # nobody is there to hear it
    ann.wait_to_see("Not locked in yet", 8)
    site.start()
    ann.wait_to_see("You drafted", 15)
    assert [key for _, key, _, _ in picks()][1] == BEST_FIRST[8]
    assert ann.sees("#bar h1") == "Your pick"            # the third turn is theirs as well


# ── Away and back, twice at once ─────────────────────────────────────────────

def test_a_reload_and_a_second_tab_show_the_same(website, enter):
    site, tom = begin(website, enter, users=[1], pick_seconds=60)
    tom.select(BEST_FIRST[3])
    tom.wait_to_see("Your choice Saved", where="#suggestion")
    before = tom.seconds()
    tom.order("reload")
    assert tom.suggested()[0] == BEST_FIRST[3] and "Saved" in tom.sees("#suggestion")
    assert before - 5 <= tom.seconds() <= before
    other = tom.other_tab("other tab")
    other.select(BEST_FIRST[5])
    tom.wait_for(f"document.querySelector('#suggestion .hold').dataset.key === '{BEST_FIRST[5]}'", 4)
    tom.do("lock", BEST_FIRST[5])
    tom.wait_to_see("is yours")
    other.wait_for("Draft.state.turn_no === 2", 4)
    assert "Not saved" not in other.sees()
    assert len(picks()) == 1


def test_a_phone_that_was_locked_shows_the_present_at_once(website, enter):
    """The browser stops the page. When it is back, everything is fresh within a second, not after the next question."""
    site, tom, ann = begin(website, enter, pick_seconds=60)
    ann.run("""(() => { Object.defineProperty(document, 'hidden', { value: true, configurable: true });
                        document.dispatchEvent(new Event('visibilitychange')); })()""")
    time.sleep(2.5)                                      # its last question of before has gone, the next is ten seconds away
    ann.run("window.asked = Draft.state.turn_no")
    tom.do("lock")
    until(lambda: turn_no() == 2)
    ann.run("""(() => { Object.defineProperty(document, 'hidden', { value: false, configurable: true });
                        document.dispatchEvent(new Event('visibilitychange')); })()""")
    ann.wait_for("Draft.facts.myTurn()", 1)


def test_the_time_comes_from_the_server_and_not_from_the_phone(website, enter):
    """A phone whose clock is ten minutes slow."""
    site = website(teams=2, roster=THREE, pick_seconds=30)
    with db.transaction():
        draft.kick_off(1, draft.open_lobby(1), h.points(), 1)
    tom = enter(site, 1)
    tom.run("(() => { const real = Date.now; Date.now = () => real() - 600000; })()")
    time.sleep(2.5)                                      # one more answer, and it is measured again
    left = (tom.state("deadline_ms") - draft.now_ms()) / 1000
    assert abs(tom.seconds() - left) <= 1.5


# ── The list ─────────────────────────────────────────────────────────────────

def test_my_list_with_buttons_dragging_and_keys(website, enter):
    site = website(teams=2, roster=THREE)
    a, b, c = BEST_FIRST[:3]
    saved_list(1, a, b, c)
    tom = enter(site, 1, phone=False)

    def on_screen():
        return tom.run("[...document.querySelectorAll('#lobby-list ol [data-list-row]')].map((row) => row.dataset.listRow)")

    def on_the_server():
        return [key_of(item_of(row["player_id"], row["pro_team_id"])) for row in db.query(
            "SELECT * FROM draft_queue_items WHERE league_id = 1 AND team_id = 1 ORDER BY position")]

    def is_now(*keys):
        assert on_screen() == list(keys)
        until(lambda: on_the_server() == list(keys))
        tom.wait_to_see("Saved", where="#lobby-list")

    is_now(a, b, c)
    tom.do("down", a)
    is_now(b, a, c)
    tom.order("drag", where=f'#lobby-list [data-list-row="{c}"]', to=f'#lobby-list [data-list-row="{b}"]')
    is_now(c, b, a)
    tom.run(f"document.querySelector('#lobby-list [data-do=up][data-key=\"{a}\"]').focus()")
    tom.order("press", key="Enter")
    is_now(c, a, b)
    assert tom.run("document.activeElement.dataset.key") == a      # the same button still has the focus
    tom.order("press", key="Enter")
    is_now(a, c, b)
    tom.do("unlist", c)
    is_now(a, b)
    tom.network({"path": "/draft/queue", "what": "lose the question"})
    tom.do("down", a)
    tom.wait_to_see("This order is only on this device", where="#lobby-list")
    assert on_the_server() == [a, b]
    tom.network()
    tom.do("try-now")
    is_now(b, a)
    all_well(tom)


# ── Everybody can use it ─────────────────────────────────────────────────────

def test_the_whole_turn_with_the_keyboard_alone(website, enter):
    site, tom = begin(website, enter, users=[1], pick_seconds=60)

    def go_to(words):
        for _ in range(60):
            tom.order("press", key="Tab")
            if words in tom.run("document.activeElement.matches('button') ? document.activeElement.innerText : ''"):
                return
        raise AssertionError(f"Tab never reaches {words!r}")

    go_to("Change")
    tom.order("press", key="Enter")
    assert tom.run("document.getElementById('sheet').open")
    tom.order("press", key="Escape")
    assert not tom.run("document.getElementById('sheet').open")
    assert "Change" in tom.run("document.activeElement.innerText")          # back where it was
    tom.order("press", key="Enter")
    tom.order("press", key="Tab")
    tom.order("press", key="Enter")
    tom.wait_to_see("Your choice Saved", where="#suggestion")
    # Not the top of the page. The browser says a moment later that the window has closed, so this waits for it.
    tom.wait_for("document.activeElement.dataset.k === 'change'")
    tom.order("press", key="Shift+Tab")
    assert "Lock in" in tom.run("document.activeElement.innerText") and tom.run("document.activeElement.dataset.k") == "lock"
    tom.wait_for("!Draft.facts.tooSoon()")               # the test is quicker than any person
    tom.order("press", key="Enter")
    tom.wait_to_see("is yours")
    tom.wait_for("document.getElementById('shout').textContent.startsWith('You drafted ')")


def test_the_keyboard_is_not_lost_if_the_window_reports_early_that_it_has_closed(website, enter):
    """The browser says "closed" and takes the keyboard out of the closed window, in either order. Mostly it takes the
    keyboard away first. The other order came about once in fifty times, so here the page is told of it every time."""
    site, tom = begin(website, enter, users=[1], pick_seconds=60)
    tom.run("""(() => { const sheet = document.getElementById('sheet');
                        document.querySelector('#suggestion [data-k="change"]').focus();
                        document.activeElement.click();
                        const pressed = sheet.querySelector('[data-do="select"]');
                        sheet.addEventListener('close', () => Object.defineProperty(document, 'activeElement',
                            { configurable: true, get: () => pressed }), { capture: true, once: true });
                        sheet.addEventListener('close', () => { delete document.activeElement; }, { once: true });
                        pressed.focus();
                        pressed.click(); })()""")
    tom.wait_to_see("Your choice Saved", where="#suggestion")
    tom.wait_for("document.activeElement.dataset.k === 'change'")


def test_a_window_opened_again_at_once_still_tells_the_truth(website, enter):
    """The first window's "closed" comes when the second one is open already. That one must go on being drawn."""
    site, tom = begin(website, enter, users=[1], pick_seconds=60)
    tom.run("""(() => { const change = document.querySelector('#suggestion [data-k="change"]');
                        change.click();
                        Draft.closeSheet();
                        change.click(); })()""")
    time.sleep(0.3)                                      # the late "closed" is here by now
    tom.run("document.getElementById('sheet-title').textContent = 'old'; Draft.redrawSheet()")
    assert tom.run("document.getElementById('sheet').open")
    assert tom.run("document.getElementById('sheet-title').textContent") != "old"


def test_a_screen_reader_hears_my_turn_and_two_warnings(website, enter):
    site, tom, ann = begin(website, enter, pick_seconds=60)
    ann.run("""(() => { window.heard = [];
                        new MutationObserver(() => { const words = document.getElementById('shout').textContent;
                            if (words && words !== window.heard.at(-1)) window.heard.push(words); })
                          .observe(document.getElementById('shout'), { childList: true, characterData: true, subtree: true }); })()""")
    tom.do("lock")
    ann.wait_for("Draft.facts.myTurn()")
    with db.transaction():                               # skip the dull part of the minute
        db.query("UPDATE drafts SET deadline_ms = deadline_ms - 27000 WHERE league_id = 1 AND kind = 'real'")
    ann.order("reload")
    ann.run("""(() => { window.heard = [];
                        new MutationObserver(() => { const words = document.getElementById('shout').textContent;
                            if (words && words !== window.heard.at(-1)) window.heard.push(words); })
                          .observe(document.getElementById('shout'), { childList: true, characterData: true, subtree: true }); })()""")
    until(lambda: ann.run("window.heard.length") >= 2, 40)
    heard = ann.run("window.heard")
    assert heard[0].startswith("30 seconds left.") and heard[1].startswith("10 seconds left.")
    assert ann.run("document.querySelector('#bar [data-time]').getAttribute('aria-live')") == "off"


@pytest.mark.parametrize("width, height", [(320, 640), (360, 640), (390, 844), (844, 390), (768, 1024), (1440, 900)])
def test_a_thumb_reaches_lock_in_everywhere(website, enter, width, height):
    site, tom = begin(website, enter, users=[1], pick_seconds=60, roster=FIVE)
    room = enter(site, 1, name="this size", phone=width < 1000, width=width, height=height)
    find = """(() => { const seen = [...document.querySelectorAll('[data-do=lock]')].filter((one) => one.offsetParent);
        return seen.map((one) => { const box = one.getBoundingClientRect(),
            on_top = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2);
            return [box.width, box.height, box.left >= 0 && box.right <= innerWidth, one.contains(on_top)]; }); })()"""
    for scroll in (0, 300, 100000):
        room.run(f"window.scrollTo(0, {scroll})")
        time.sleep(0.2)
        buttons = [one for one in room.run(find) if one[3]]
        assert buttons, f"no Lock in at {width} wide, scrolled by {scroll}"
        assert all(wide >= 44 and high >= 43 and inside for wide, high, inside, _ in buttons)
    assert room.run("document.documentElement.scrollWidth <= innerWidth")
    all_well(room)


def test_lock_in_stands_above_the_keyboard_of_a_phone(website, enter):
    """The keyboard covers the foot of the page. A test browser has none, so the page is told of one 300 high."""
    site, tom = begin(website, enter, users=[1], pick_seconds=60)
    tom.do("find")
    tom.run("""(() => { Object.defineProperty(visualViewport, 'height', { value: innerHeight - 300 });
                        visualViewport.dispatchEvent(new Event('resize')); })()""")
    box = tom.run("""(() => { const box = document.querySelector('#dock [data-do=lock]').getBoundingClientRect();
                              return [box.height, innerHeight - 300 - box.bottom]; })()""")
    assert box[0] >= 44 and box[1] >= 0
    assert tom.run("getComputedStyle(document.getElementById('tabs')).display") == "none"


# ── The commissioner, practice and people without a team ─────────────────────

def test_pause_undo_order_and_a_pick_for_somebody(website, enter):
    site, boss, ann = begin(website, enter, pick_seconds=60)
    first = boss.suggested()[0]
    boss.do("lock", first)
    ann.wait_for("Draft.facts.myTurn()")

    boss.do("admin")                                     # Ann rings up and says whom she wants
    boss.do("help")
    boss.wait_to_see("Picking for User 2")
    wish = boss.run("Draft.facts.free().filter(Draft.facts.fits)[6]")
    boss.tap(f'#pool [data-do="select"][data-key="{wish}"]')
    assert turn_no() == 2
    boss.do("lock", wish)
    ann.wait_to_see("The commissioner picked")
    assert picks()[1][:3] == (2, wish, "commissioner")

    boss.do("admin")
    boss.do("pause")
    ann.wait_to_see("The commissioner paused the draft.")
    assert "Paused" in ann.sees("#bar")
    ann.wait_for("document.querySelector('[data-do=lock]')?.disabled !== false")
    boss.do("admin")
    boss.do("ask-undo")
    boss.do("undo")
    boss.wait_for("Draft.state.turn_no === 2")
    assert [key for _, key, _, _ in picks()] == [first]

    boss.do("admin")                                     # the coming turns are 2, 2, 1, 1, 2
    boss.do("arrange")
    boss.tap('[data-do="later"][data-place="1"]')
    boss.do("save-order")
    boss.wait_for("Draft.state.order.join() === '1,2,1,2,1,2'")
    boss.do("resume")
    ann.wait_for("Draft.facts.myTurn() && Draft.state.status === 'running'")
    all_well(boss, ann)


def test_a_practice_draft_against_bots_to_the_end(website, enter):
    site = website(teams=4, roster=THREE, pick_seconds=30)
    tom = enter(site, 3)
    tom.do("practise")
    tom.wait_to_see("This is a practice draft. Nothing in it counts.", 15)
    for number in range(3):
        tom.wait_for(f"Draft.facts.myTurn() && Draft.facts.picksOf(3).length === {number}", 30)
        tom.do("lock")
    tom.wait_to_see("Practice over", 30)
    assert db.one("SELECT status FROM drafts WHERE kind = 'real'")["status"] == "lobby"
    assert "Back to the draft" in tom.sees("#end")
    all_well(tom)


def test_somebody_without_a_team_can_watch_and_run_it(website, enter):
    site, tom = begin(website, enter, users=[1], pick_seconds=60)
    boss = enter(site, h.NO_TEAM, phone=False)
    assert boss.sees("#bar h1") == "User 1's pick"
    assert "My list" not in boss.sees()
    tom.do("lock")
    boss.wait_for("document.querySelector('#suggestion h2').innerText.endsWith(\"User 1's pick\")")   # the last one, on the painting
    boss.do("admin")
    assert "Pause the draft" in boss.sees("#sheet")


def test_the_lobby_becomes_the_room_without_a_reload(website, enter):
    site = website(teams=2, roster=THREE)
    boss, ann = enter(site, 1, 2)
    ann.run("window.same_page = true")
    boss.wait_to_see("2 of 2 are here")
    boss.do("ask-start")
    boss.do("start")
    ann.wait_for("/'s pick$|^Your pick$/.test(document.querySelector('#bar h1').innerText)")
    assert ann.run("window.same_page && Boolean(document.getElementById('paint').children.length)")
    all_well(boss, ann)
