"""The draft room for the people in it: on any screen, with a keyboard, with large letters, with a screen reader.

Each test here is something that once was in somebody's way.
"""

import time

import pytest

from database import connection as db
from services import draft, rules
from tests import draft_helpers as h
from tests.browser.test_draft_room import BEST_FIRST, FIVE, THREE, all_well, begin, picks, saved_list

SIX = rules.SHAPES["Five roles and a pro team"]
FULL = rules.SHAPES["Full (5 roles, Flex, pro team)"]


def focus(room):
    """What the keyboard is on: the name of the button in the script, for example "lock"."""
    return room.run("document.activeElement.dataset.k || document.activeElement.tagName")


def use(room, where):
    """Goes to a button with the keyboard and presses it."""
    room.run(f"document.querySelector('{where}').focus()")
    room.order("press", key="Enter")


def listen(room):
    """Keeps every sentence that a screen reader is given from now on, in the order it was given."""
    room.run("""(() => { window.heard = [];
        document.querySelectorAll('[aria-live=polite], [aria-live=assertive]').forEach((box) => new MutationObserver(() => {
            const shut_off = document.getElementById('sheet').open && !box.closest('dialog');      // behind a window
            if (box.textContent && !shut_off) window.heard.push(box.textContent); })
          .observe(box, { childList: true, characterData: true, subtree: true })); })()""")


# ── Before the draft ─────────────────────────────────────────────────────────

def test_alone_in_a_league_the_lobby_says_what_a_practice_draft_needs(website, enter):
    """It used to offer the button, and only a tap on it said that one team is too few."""
    site = website(teams=1, roster=THREE)
    tom = enter(site, 1)
    tom.wait_to_see("It needs a second team")
    assert tom.run("document.querySelector('#lobby a[href$=\"/manage/teams\"]').innerText") == "Add a team"
    assert not tom.run("document.querySelector('[data-do=practise]')")


def test_without_fixtures_the_way_on_is_one_tap(website, enter):
    """Dummy teams and no fixtures: the start was refused, and nothing said what to do instead."""
    site = website(teams=3, roster=THREE, pick_seconds=60)
    db.query("DELETE FROM league_members WHERE league_id = 1 AND user_id IN (2, 3)")
    db.query("UPDATE leagues SET status = 'setup' WHERE id = 1")
    tom = enter(site, 1)
    assert "Team2 and Team3 have no manager, so they pick by themselves" in tom.sees("#lobby")
    tom.do("ask-start")
    tom.wait_to_see("Every manager is here")
    tom.do("start")
    tom.wait_to_see("No fixtures yet")
    assert tom.run("document.querySelector('.acts [data-do=practise]').innerText") == "Practise instead"
    tom.do("start-test")
    tom.wait_for("Draft.state.status === 'running'")
    db.query("UPDATE drafts SET deadline_ms = 0 WHERE status = 'running' AND turn_no = 1")   # Tom's own first turn
    tom.wait_for("Draft.state.turn_no === 3", seconds=12)
    assert "No manager. Auto-pick at 0:00" in tom.sees("#bar")
    assert "ran out of time" not in tom.sees("#bar")
    tom.wait_for("Draft.state.turn_no >= 5", seconds=20)


@pytest.mark.parametrize("width", [320, 360, 390])
def test_the_bar_keeps_its_height_so_that_the_button_stays_on_the_painting(website, enter, width):
    """A longer line, a lost connection and the last seconds made the bar higher. That pushed the words into the big name,
    and the button over the edge of the painting."""
    site, _ = begin(website, enter, users=(1,), pick_seconds=300)
    tom = enter(site, 1, width=width, name="narrow")
    tom.run("window.first = JSON.stringify(Draft.state)")
    states = {
        "mine": "",
        "my last seconds": "s.deadline_ms = s.now + 6000",
        "paused": "s.status = 'paused'; s.paused_ms = 83000",
        "no connection": "Draft.offline = true",
        "nobody runs it": "s.order[s.turn_no - 1] = other.team_id; other.manager = null",
        "a long name": "s.order[s.turn_no - 1] = other.team_id; other.who = 'Alexander the Great of Macedon'",
        "a usual name": "s.order[s.turn_no - 1] = other.team_id; other.who = 'Alexander'",
        "away": "s.order[s.turn_no - 1] = other.team_id; other.autopick = true; Draft.here = []",
    }
    for name, change in states.items():                  # drawn and measured in one go, before the next answer comes
        seen = tom.run("""(function () {
            const s = Draft.state = JSON.parse(window.first), other = s.teams.find(t => t.team_id !== Draft.facts.me());
            s.deadline_ms = s.now + 83000;
            Draft.offline = false;
            %s;
            Draft.draw(); Draft.tick();
            const box = where => document.querySelector(where).getBoundingClientRect(), line = document.querySelector("#bar .turn h1");
            return {bar: box("#bar").height, words: box("#bar .turn").bottom, name: box(".giant").top,
                    button: box("#suggestion .sug-b").bottom, edge: box("#paint .paint").bottom, title: line.scrollWidth - line.clientWidth,
                    cut: document.querySelector("#bar .up") && document.querySelector("#bar .up").scrollWidth > document.querySelector("#bar .up").clientWidth,
                    about: getComputedStyle(document.querySelector("#suggestion .t p:not(.lab)")).whiteSpace};
        })()""" % change)
        assert seen["bar"] == 92, (name, seen)
        assert seen["words"] < seen["name"] and seen["button"] < seen["edge"], (name, seen)
        assert seen["title"] <= 0, (name, seen)          # "'s pick" is never cut off
        assert not seen["cut"] or name == "a long name", (name, seen)
        assert seen["about"] == "normal", (name, seen)   # the words about the player may take the lines they need


def test_when_the_time_has_come_the_lobby_says_who_has_to_start(website, enter):
    """Nothing starts by itself at that time. So the room must not let people think so."""
    site = website(teams=2, roster=THREE)
    draft.schedule(1, "2027-01-15T18:00:00Z", 1)
    db.query("UPDATE drafts SET scheduled_at = '2020-01-15T18:00:00Z' WHERE league_id = 1 AND kind = 'real'")
    boss, ann = enter(site, 1, 2)
    assert boss.sees("#bar h1") == "It's time to start"
    assert ann.sees("#bar h1") == "Waiting for the commissioner to start"


# ── My turn ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("tab", ["list", "team", "board", "players"])
def test_lock_in_is_whole_on_every_tab(website, enter, tab):
    """My list is short, so the page once stopped halfway, with one half of Lock in under the bar and no other one."""
    site, tom = begin(website, enter, users=[1], pick_seconds=60, roster=FIVE)
    tom.tab(tab)
    time.sleep(0.2)
    whole = tom.run("""(() => { const bar = document.getElementById('bar').getBoundingClientRect().bottom;
        return [...document.querySelectorAll('[data-do=lock]')].filter((one) => one.offsetParent).filter((one) => {
            const box = one.getBoundingClientRect(), middle = box.x + box.width / 2;
            return box.top >= bar && one.contains(document.elementFromPoint(middle, box.top + 3))
                && one.contains(document.elementFromPoint(middle, box.bottom - 3)); }).length; })()""")
    assert whole == 1
    all_well(tom)


def test_my_turn_is_seen_and_heard_behind_an_open_window(website, enter):
    """Ann is adding people to her list when her turn begins. The window covers the room."""
    site, tom, ann = begin(website, enter, pick_seconds=60)
    ann.tab("list")
    ann.do("add-players")
    assert "Your pick" not in ann.sees("#sheet")
    listen(ann)
    tom.do("lock")
    ann.wait_for("Draft.facts.myTurn()")
    ann.wait_to_see("It's your pick", where="#sheet")
    assert ann.run("document.querySelector('#sheet [data-time]').textContent.includes(':')")
    ann.wait_for("window.heard.some((words) => words.startsWith('Your pick. Suggested: '))")
    ann.tap("#sheet [data-do=to-my-pick]")
    assert not ann.run("document.getElementById('sheet').open") and ann.run("window.scrollY") == 0
    all_well(ann)


def test_a_screen_reader_hears_that_the_choice_is_saved(website, enter):
    site, tom = begin(website, enter, users=[1], pick_seconds=60)
    tom.wait_for("document.getElementById('shout').textContent.startsWith('Your pick')")
    listen(tom)
    tom.network({"path": "/draft/choose", "what": "delay the answer", "ms": 900, "times": 1})
    tom.run(f"Draft.choose('{BEST_FIRST[4]}')")
    time.sleep(0.6)
    assert tom.run("window.heard") == []                 # not before the server has said so
    name = tom.run(f"Draft.facts.person('{BEST_FIRST[4]}').name")
    tom.wait_for(f"window.heard.includes('{name} is saved as your choice. Nobody is drafted yet.')")


def test_a_bot_has_no_clock_that_runs_out(website, enter):
    """A bot picks after a moment. The room said "Time's up" each time, as if something had gone wrong."""
    site = website(teams=6, roster=THREE)
    ann = enter(site, 6)                                 # five bots go before her
    ann.do("practise")
    ann.wait_for("Draft.state.kind === 'mock' && Draft.state.turn_no < 4")
    ann.run("""(() => { window.bar = []; setInterval(() => Draft.facts.myTurn() || window.bar.push(
        document.getElementById('bar').textContent), 40); })()""")
    ann.wait_for("Draft.facts.myTurn()", 25)
    seen = ann.run("[...new Set(window.bar)].join(' ')")
    assert "'s pick" in seen and "Bot" in seen and "Time's up" not in seen and "0:00" not in seen


# ── With the keyboard ────────────────────────────────────────────────────────

def test_the_keyboard_keeps_its_place_in_my_list(website, enter):
    site = website(teams=2, roster=THREE)
    a, b, c = BEST_FIRST[:3]
    saved_list(1, a, b, c)
    tom = enter(site, 1, phone=False)
    use(tom, f'[data-do=up][data-key="{b}"]')
    assert focus(tom) == f"down-{b}"                     # it is at the top now, so "up" is switched off
    use(tom, f'[data-do=down][data-key="{a}"]')
    assert focus(tom) == f"up-{a}"
    use(tom, f'[data-do=unlist][data-key="{c}"]')
    assert focus(tom) == f"unlist-{a}"                   # the one that came up to its place
    use(tom, f'[data-do=unlist][data-key="{a}"]')
    assert focus(tom) == f"unlist-{b}"
    use(tom, f'[data-do=unlist][data-key="{b}"]')
    assert focus(tom) == "add-players"
    all_well(tom)


def test_the_keyboard_keeps_its_place_while_lock_in_is_on_its_way(website, enter):
    site, tom = begin(website, enter, users=[1], pick_seconds=60)
    tom.network({"path": "/draft/pick", "what": "delay the answer", "ms": 3000, "times": 1})
    tom.wait_for("!Draft.facts.tooSoon()")
    use(tom, "[data-do=lock]")
    tom.wait_to_see("Locking in", where="#suggestion")
    assert focus(tom) == "lock"
    tom.order("press", key="Enter")                      # does nothing: it is on its way already
    tom.wait_for("Draft.state.turn_no === 2")
    assert len(picks()) == 1


def test_the_keyboard_is_never_sent_back_to_the_top(website, enter):
    """What was pressed is gone afterwards: the window has closed, the turn is over. Change is where one goes on, and not
    Lock in, or a second Enter would draft somebody."""
    site, tom = begin(website, enter, users=[1], pick_seconds=60)
    tom.wait_for("!Draft.facts.tooSoon()")
    use(tom, "#suggestion [data-do=change]")
    use(tom, "#sheet [data-do=select]")
    tom.wait_to_see("Your choice Saved", where="#suggestion")
    assert focus(tom) == "change"
    use(tom, "#suggestion [data-do=lock]")
    tom.wait_to_see("is yours")
    assert focus(tom) == "change"
    assert len(picks()) == 1


# ── Every size ───────────────────────────────────────────────────────────────

def test_a_phone_on_its_side_says_whom_the_suggestion_means(website, enter):
    site, tom, ann = begin(website, enter, pick_seconds=60, roster=FIVE)
    room = enter(site, 2, name="on its side", width=844, height=390)
    name = room.run("Draft.facts.person(Draft.facts.serverPick().key).name")
    box = room.run("""(() => { const box = document.querySelector('#suggestion h2 .named').getBoundingClientRect();
        return [box.width, box.height]; })()""")
    assert name in room.sees("#suggestion h2") and box[0] > 20 and box[1] > 10
    tom.do("lock")
    for _ in range(2):                                   # Ann has two picks in a row. After the second one comes the moment
        room.wait_for("Draft.facts.myTurn() && !Draft.facts.tooSoon()")
        turn = room.state("turn_no")
        room.do("lock")
        room.wait_for(f"Draft.state.turn_no === {turn + 1}")
    room.wait_to_see("is yours")
    right, face = room.run("""(() => { const words = document.createRange();
        words.selectNodeContents(document.querySelector('.gotp'));
        return [words.getBoundingClientRect().right, innerWidth * 0.36]; })()""")
    assert right <= face                                 # nothing is written across the player's face
    all_well(room)


@pytest.mark.parametrize("width, height", [(768, 1024), (1180, 820)])
def test_a_tablet_shows_my_list_down_to_its_end(website, enter, width, height):
    """It was cut off in the middle, and the other half of its place was empty."""
    site = website(teams=2, roster=FIVE, pick_seconds=60)
    saved_list(1, BEST_FIRST[0])
    room = enter(site, 1, width=width, height=height)
    with db.transaction():
        draft.kick_off(1, draft.open_lobby(1), h.points(), 1)
    room.wait_for("Draft.state.status === 'running'")
    time.sleep(0.2)
    gap, hidden = room.run("""(() => { const list = document.getElementById('list'), board = document.querySelector('.p-board');
        return [board.getBoundingClientRect().top - list.getBoundingClientRect().bottom, list.scrollHeight - list.clientHeight]; })()""")
    assert abs(gap) <= 2 and hidden <= 2


@pytest.mark.parametrize("roster", [SIX, FULL], ids=["six", "seven"])
@pytest.mark.parametrize("width", [320, 360, 390])
def test_the_names_of_the_places_fit_on_a_small_phone(website, enter, width, roster):
    """"Support" once was "Suppor" and "t"."""
    site, tom = begin(website, enter, users=[1], pick_seconds=60, roster=roster)
    room = enter(site, 1, name="small", width=width, height=640)
    broken = room.run("""(() => [...document.querySelectorAll('.empty-slot b')].filter((word) => {
        const range = document.createRange(); range.selectNodeContents(word);
        const lines = new Set([...range.getClientRects()].map((one) => Math.round(one.top))).size;
        return word.scrollWidth > word.clientWidth || lines > word.textContent.split(' ').length; })
        .map((word) => word.textContent))()""")
    assert broken == []


def test_the_numbers_in_the_list_say_what_they_are(website, enter):
    site, tom = begin(website, enter, users=[1], pick_seconds=60)
    tom.tab("players")
    assert "Per game" in tom.sees("#pool .ghead")
    assert " a game" in tom.run("document.querySelector('#pool .pick .body').textContent")


def test_large_letters_push_nothing_out_of_reach(website, enter):
    """Somebody who has set their letters to twice the size."""
    site, tom = begin(website, enter, users=[1], pick_seconds=60)
    tom.network({"path": "/draft/state", "what": "lose the question"})           # so the room is not drawn again meanwhile
    tom.run("""(() => { const all = [...document.querySelectorAll('#room *:not(svg, svg *)')]
          .map((one) => [one, parseFloat(getComputedStyle(one).fontSize)]);
        all.forEach(([one, size]) => { one.style.fontSize = size * 2 + 'px'; one.style.lineHeight = '1.2'; }); })()""")
    time.sleep(0.5)                                      # the ground of the bar fades in
    outside, above, ground = tom.run("""(() => { const box = (what) => document.querySelector(what).getBoundingClientRect();
        return [['lock', 'change'].filter((what) => box(`.sug-b [data-do=${what}]`).right > innerWidth),
                box('#bar').bottom - box('.sug .t').top,
                getComputedStyle(document.getElementById('bar')).backgroundColor]; })()""")
    assert outside == [] and above <= 0 and ground != "rgba(0, 0, 0, 0)"


def test_the_icons_stay_when_the_signal_is_gone(website, enter):
    """Without a signal the arrows of my list and the pictures on the tabs were empty places."""
    site = website(teams=2, roster=THREE, pick_seconds=60)
    saved_list(1, *BEST_FIRST[:2])
    tom = enter(site, 1)
    with db.transaction():
        draft.kick_off(1, draft.open_lobby(1), h.points(), 1)
    tom.wait_for("Draft.state.status === 'running'")
    tom.order("offline", on=True)
    tom.tab("list")
    tom.do("down")
    tom.wait_to_see("Not saved", where="#list")
    time.sleep(0.5)
    empty = tom.run("""[...document.querySelectorAll('#room svg use')].filter((one) => one.closest('svg').checkVisibility())
        .filter((one) => !one.getBBox().width).map((one) => one.getAttribute('href').split('#')[1])""")
    assert empty == []
