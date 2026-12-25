"""Messages between the draft room and the server that get lost, come late, come twice or overtake each other.

One manager has the room open on one or two devices and changes their mind all the time, and the commissioner pauses,
picks for them and takes picks back. Nobody here is a real browser: Page does what static/js/draft-talk.js does.

The world outside knows what the server cannot know: in which order the taps were really made. So the check is short:
whatever is drafted must come from a tap that is at least as new as the newest one that any page has called "Saved".
"""

import heapq
import os
import random

import pytest

from services import draft, draft_board, rules
from tests import draft_helpers as h
from tests.draft_helpers import SECOND, START

THREE = rules.SHAPES["Any three players"]
HOW_MANY = int(os.environ.get("DRAFT_ORDERS", 24))       # more than that by hand: DRAFT_ORDERS=5000 python -m pytest ...
LONGEST_DELAY = 25 * SECOND                              # longer than one turn


class Click:
    """One tap by a person. `no` is its place in the true order of all taps."""

    def __init__(self, world, kind, page, item=None):
        world.clicks += 1
        self.no, self.at, self.kind, self.page, self.item = world.clicks, world.now, kind, page, item
        self.turn, self.knows = page.state["turn_no"], page.state["choice_no"]
        self.version, self.list_no = page.state["version"], page.state.get("list_no")
        self.waiting, self.tried, self.done = True, world.now, False

    def __repr__(self):
        return f"{self.kind} no {self.no} at {self.at - START}"


class Page:
    """One open room. It keeps the last state, the newest tap that is not confirmed, and a new list."""

    def __init__(self, world):
        world.opened += 1                                # a new name on every load
        self.world, self.name, self.taps = world, f"page-{world.opened}", 0
        self.tap = self.lock = self.list = None
        self.state = world.ask_state()
        self.look()

    def hear(self, news):
        """An answer has come. An older one than the last is ignored."""
        if news["version"] < self.state["version"] or news["mine"] < self.state["mine"]:
            return
        self.state = news
        for wish in ("tap", "lock"):
            if getattr(self, wish) and getattr(self, wish).turn != news["turn_no"]:
                setattr(self, wish, None)
        self.look()

    def look(self):
        """What the person can read now. A page with nothing on its way shows the server's choice as saved."""
        if not self.tap and not self.lock:
            self.world.shown_choice(self.state)
        if not self.list:
            self.world.shown_list(self.state)

    def choose(self, item):
        self.lock, self.tap = None, self.click("tap", item)
        self.world.send(self.tap)

    def lock_in(self, item):
        self.lock = self.click("lock", item)
        self.world.send(self.lock)

    def click(self, kind, item):
        self.taps += 1
        click = Click(self.world, kind, self, item)
        click.number = self.taps
        return click

    def change_list(self, items):
        if self.list:                                    # one after the other, as on the page
            return
        self.list = Click(self.world, "list", self, items)
        self.list.before = [entry["item"] for entry in self.state["queue"]]
        self.world.send(self.list)

    def answer(self, click, error, news):
        """The answer to one message. `error` is None if it was done."""
        self.hear(news)
        for wish in ("tap", "lock", "list"):
            if getattr(self, wish) is click and error != "paused":
                setattr(self, wish, None)
        click.waiting = False
        self.look()

    def send_again(self):
        for click in (self.tap, self.lock, self.list):
            if click and self.world.now - click.tried > 3 * SECOND:
                self.world.send(click)


class World:
    def __init__(self, seed, pages=2, commissioner=True, troubles=True):
        self.dice, self.now, self.clicks, self.post, self.sent = random.Random(seed), START, 0, [], 0
        self.troubles, self.commissioner, self.is_down = troubles, commissioner, False
        self.opened = 0
        self.saved, self.newest_shown, self.epoch = {}, 0, 0         # choice_no: the click that made it
        self.lists, self.newest_list, self.last_undo = {}, 0, START
        self.arrived = []                                # taps of this turn in the order they came in, for the exact model
        self.was = {"drafted": 0, "older": 0, "chosen": 0, "undo": 0, "assign": 0, "twice": 0}
        self.pages = [Page(self) for _ in range(pages)]

    # ── The server ───────────────────────────────────────────────────────────

    def ask_state(self):
        return draft.state(1, 1, 1, now=self.now)

    def seat(self):
        return draft_board.get_seat(1, 1, 1)

    def shown_choice(self, state):
        """Somebody reads "Saved" beside this choice."""
        if state.get("chosen") and state["turn_no"] == self.ask_state()["turn_no"]:
            click = self.saved.get(state["choice_no"])
            if click and click.epoch == self.epoch:
                self.newest_shown = max(self.newest_shown, click.no)

    def shown_list(self, state):
        click = self.lists.get(tuple(entry["item"] for entry in state.get("queue", [])))
        if click:
            self.newest_list = max(self.newest_list, click)

    def new_turn(self):
        self.newest_shown, self.epoch, self.arrived = 0, self.epoch + 1, []

    def deliver(self, click):
        """One message reaches the server."""
        before, turn = self.seat()["choice_no"], draft_board.get_draft(1, 1)["turn_no"]
        error = None
        try:
            getattr(self, "do_" + click.kind)(click)
        except draft_board.DraftError as problem:
            error = str(problem)
        self.was["older"] += error == "older_choice"
        if error is None and click.kind == "tap" and self.seat()["choice_no"] != before:
            assert click.no >= self.newest_shown, f"{click} replaced what was shown as saved, no {self.newest_shown}"
            click.epoch = self.epoch
            self.saved[self.seat()["choice_no"]] = click
        if click.kind in ("tap", "lock") and click.turn == turn and error in (None, "older_choice", "paused"):
            self.arrived.append(click)
        if draft_board.get_draft(1, 1)["turn_no"] != turn:
            self.new_turn()
        return error

    def do_tap(self, click):
        draft.choose(1, 1, click.turn, 1, click.item, now=self.now, tap=self.marks(click))

    def do_lock(self, click):
        done = draft.pick(1, 1, click.turn, 1, click.item, f"lock-{click.no}", now=self.now, tap=self.marks(click))
        if done == "ok":
            assert click.no >= self.newest_shown, f"{click} was drafted over no {self.newest_shown}"
            self.was["drafted"] += 1

    def marks(self, click):
        return draft.Tap(click.page.name, click.number, click.knows)

    def do_list(self, click):
        was = draft_board.get_list(1, 1, 1)
        draft.set_queue(1, 1, 1, click.item, click.before, now=self.now, list_no=click.list_no)
        if was != click.item:
            assert click.no >= self.newest_list, f"{click} replaced the newer list no {self.newest_list}"
            self.lists[tuple(click.item)] = click.no

    def do_assign(self, click):
        if draft.assign(1, 1, click.turn, 1, click.item, 1, f"assign-{click.no}", now=self.now,
                        version=click.version) == "ok":
            assert not click.done, f"{click} counted twice"
            assert click.at >= self.last_undo, f"{click} is from before the undo"
            click.done = True
            self.was["assign"] += 1

    def do_undo(self, click):
        draft.undo_to(1, 1, click.item, 1, expected_turn=click.turn, now=self.now, version=click.version)
        assert not click.done, f"{click} counted twice"
        click.done, self.last_undo = True, self.now
        self.was["undo"] += 1
        self.new_turn()

    def do_pause(self, click):
        draft.pause(1, 1, 1, now=self.now)

    def do_resume(self, click):
        draft.resume(1, 1, 1, now=self.now)

    # ── The network ──────────────────────────────────────────────────────────

    def later(self, ms, what, *details):
        self.sent += 1
        heapq.heappush(self.post, (self.now + ms, self.sent, what, details))

    def delay(self):
        dice = self.dice.random()
        if not self.troubles or dice < .6:
            return self.dice.randint(20, 300)
        return self.dice.randint(300, 4 * SECOND if dice < .85 else LONGEST_DELAY)

    def send(self, click):
        click.tried = self.now
        copies = self.dice.choice([0, 1, 1, 1, 1, 2]) if self.troubles else 1
        self.was["twice"] += copies == 2
        for _ in range(copies):
            self.later(self.delay(), self.at_the_server, click)

    def at_the_server(self, click):
        if self.is_down:
            return
        error = self.deliver(click)
        news = self.ask_state()
        if not self.troubles or self.dice.random() < .85:
            self.later(self.delay(), click.page.answer, click, error, news)

    def poll(self, page):
        if page in self.pages and not self.is_down:
            draft.seen(1, 1, 1, now=self.now)
            self.later(self.delay(), page.hear, self.ask_state())

    # ── The people ───────────────────────────────────────────────────────────

    def second(self):
        """Once a second: the server's clock, news for the pages, and perhaps somebody does something."""
        if not self.is_down:
            self.tick()
        for page in self.pages:
            self.poll(page)
            page.send_again()
        now = draft_board.get_draft(1, 1)
        if now["status"] == "complete":
            return
        if now["status"] == "running" and draft._team_on_clock(1, now) == 2 and not self.is_down:
            draft.pick(1, 1, now["turn_no"], 2, h.who_fits(2)[0], f"two-{self.now}", now=self.now)
            self.new_turn()
        if self.troubles and self.dice.random() < .02:
            self.is_down = not self.is_down
        elif self.is_down and self.dice.random() < .3:
            self.is_down = False
        for page in list(self.pages):
            self.act(page)
        if self.commissioner:
            self.run_the_draft(self.dice.choice(self.pages))
        self.later(SECOND, self.second)

    def tick(self):
        found = draft_board.get_draft(1, 1)
        mine, seat = draft._team_on_clock(1, found) == 1, self.seat()
        is_saved = draft_board.item_of(seat["chosen_player_id"], seat["chosen_pro_team_id"])
        if not draft.tick(1, 1, now=self.now):
            return
        assert self.now > found["deadline_ms"] + draft.GRACE_MS
        if mine:
            pick = h.picks()[-1]
            drafted = draft_board.item_of(pick["player_id"], pick["pro_team_id"])
            self.was["drafted"] += 1
            if self.newest_shown:
                assert pick["source"] == "chosen" and drafted == is_saved
                assert self.saved[seat["choice_no"]].no >= self.newest_shown and self.saved[seat["choice_no"]].item == drafted
            self.was["chosen"] += pick["source"] == "chosen"
            if len(self.pages) == 1 and not self.commissioner:           # then there is only one right answer
                newest = max(self.arrived, key=lambda click: click.no, default=None)
                assert newest is None or (newest.kind, newest.item) == ("tap", drafted)
        self.new_turn()

    def act(self, page):
        state, dice = page.state, self.dice.random()
        if state["status"] not in ("running", "paused"):
            return
        my_turn = state["order"][state["turn_no"] - 1] == 1
        free = [("player", number) for number in range(1, 51)
                if ("player", number) not in [tuple(pick["item"]) for pick in state["picks"]]]
        if my_turn and state["status"] == "running" and not page.lock:
            for _ in range(self.dice.choice([0, 0, 1, 1, 2, 3])):
                self.later(self.dice.randint(0, 900), self.tap_now, page, self.dice.choice(free))
            if dice < .04:
                page.lock_in(self.dice.choice(free))
        elif dice < .3:
            wishes = [tuple(entry["item"]) for entry in state["queue"]]
            one = self.dice.choice(free[:3])             # few players, so that the same list comes back often
            page.change_list([item for item in wishes if item != one] if one in wishes else wishes + [one])
        if self.commissioner and dice > .97:             # a reload: the same person, but a new page that knows nothing
            self.pages[self.pages.index(page)] = Page(self)

    def tap_now(self, page, item):
        state = page.state
        if page in self.pages and not page.lock and state["status"] == "running" and state["order"][state["turn_no"] - 1] == 1:
            page.choose(item)

    def run_the_draft(self, page):
        state, dice = page.state, self.dice.random()
        if state["status"] == "complete":
            return
        if state["status"] == "paused" and dice < .4:
            self.send(Click(self, "resume", page))
        elif state["status"] == "running" and dice < .02:
            self.send(Click(self, "pause", page))
        elif dice > .97 and state["picks"] and self.was["undo"] < 5:
            self.send(Click(self, "undo", page, self.dice.randint(max(1, len(state["picks"]) - 2), len(state["picks"]))))
        elif .90 < dice < .94 and state["status"] in ("running", "paused") and state["order"][state["turn_no"] - 1] == 1:
            self.send(Click(self, "assign", page, self.dice.choice(h.who_fits(1) or [("player", 1)])))

    def run(self):
        self.later(0, self.second)
        while self.post and self.now < START + 900 * SECOND:
            self.now, _, what, details = heapq.heappop(self.post)
            what(*details)
        return self.was


@pytest.fixture
def play(tmp_path, monkeypatch):
    def start(seed, **world):
        path = tmp_path / f"{seed}.db"
        monkeypatch.setenv("DATABASE_PATH", str(path))
        h.build(path, teams=2, roster=THREE, pick_seconds=12)
        draft.open_lobby(1)
        draft.set_order(1, 1, [1, 2], now=START)
        draft.kick_off(1, 1, h.points(), 1, now=START)
        try:
            return World(seed, **world).run()
        finally:
            for name in tmp_path.glob(f"{seed}.db*"):
                name.unlink()
    return start


def total(results):
    return {what: sum(one[what] for one in results) for what in results[0]}


def test_one_page_and_a_bad_network(play):
    """One page alone: whatever has arrived in time, the newest tap is the one that is drafted."""
    was = total([play(seed, pages=1, commissioner=False) for seed in range(HOW_MANY // 3)])
    assert was["chosen"] > HOW_MANY // 6 and was["older"] and was["twice"]          # otherwise nothing was tested


def test_two_devices_reloads_and_the_commissioner(play):
    was = total([play(seed) for seed in range(1000, 1000 + HOW_MANY)])
    assert was["chosen"] > HOW_MANY // 2 and was["older"] and was["undo"] and was["assign"]
