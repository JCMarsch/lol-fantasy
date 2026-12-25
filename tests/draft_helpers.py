"""A small site for the draft tests: a database with two leagues, the website, and a stand-in for a
browser that behaves like the draft room.
"""

import json
import os
import random
import sqlite3
import uuid
from datetime import timedelta

import app as app_module
import clock
from database import connection as db
from services import draft, draft_clock, rules
from services.draft_board import Board, get_draft
from tests.website import sign_in

ROLES = rules.ROLES
FULL = rules.SHAPES["Full (5 roles, Flex, pro team)"]
START = 1_800_000_000_000                                # a round number, in January 2027
SECOND = 1000

NO_TEAM = 90             # the user who runs league 1 but has no team in it
OUTSIDER = 99            # a user of the site who is in neither league


# ── The database ─────────────────────────────────────────────────────────────

def build(path, teams=6, roster=FULL, pro_teams=10, **draft_rules):
    """League 1 with fantasy teams 1, 2, 3, ... managed by users 1, 2, 3, ... User 1 is the commissioner.
    League 2 plays the same competition with teams 201 and 202, managed by users 21 and 22."""
    db.create(str(path))
    _keep_open(path)
    with db.transaction():
        _pro_data(pro_teams)
        draft_rules = {"pick_seconds": 60, "first_pick": "manual", **draft_rules}
        _league(1, [(number, number) for number in range(1, teams + 1)], roster, draft_rules)
        _league(2, [(201, 21), (202, 22)], roster, draft_rules)
        for user_id in (NO_TEAM, OUTSIDER):
            _user(user_id)
        db.query("INSERT INTO league_members (league_id, user_id, role, joined_at) VALUES (1, ?, 'commissioner', 'x')",
                 (NO_TEAM,))


_open_connections = []


def _keep_open(path):
    """Only for speed. When the last connection closes, SQLite tidies up the file, and that takes a
    while. So keep one open, and let go of those of earlier tests."""
    while len(_open_connections) > 3:
        _open_connections.pop(0).close()
    connection = sqlite3.connect(path, check_same_thread=False)
    connection.execute("SELECT * FROM drafts").fetchall()
    _open_connections.append(connection)


def _pro_data(pro_teams):
    db.query("""INSERT INTO competitions (id, code, year, split, name, region, time_zone)
                VALUES (1, 'LCK', 2027, 'Cup', 'LCK Cup', 'Korea', 'Asia/Seoul')""")
    player_id = 0
    for team_id in range(1, pro_teams + 1):
        db.query("INSERT INTO pro_teams (id, name, short_name) VALUES (?, ?, ?)", (team_id, f"Pro{team_id}", f"P{team_id}"))
        db.query("INSERT INTO competition_teams (competition_id, pro_team_id) VALUES (1, ?)", (team_id,))
        for role in ROLES:
            player_id += 1
            db.query("INSERT INTO players (id, name) VALUES (?, ?)", (player_id, f"{role}{team_id}"))
            db.query("INSERT INTO competition_players (competition_id, player_id, pro_team_id, role) VALUES (1, ?, ?, ?)",
                     (player_id, team_id, role))


def _user(user_id):
    db.query("INSERT INTO users (id, username, display_name, password_hash, created_at) VALUES (?, ?, ?, 'x', 'x')",
             (user_id, f"user{user_id}", f"User {user_id}"))


def _league(league_id, people, roster, draft_rules):
    db.query("""INSERT INTO leagues (id, name, season_label, status, max_teams, created_at)
                VALUES (?, ?, '2027', 'drafting', 20, 'x')""", (league_id, f"League{league_id}"))
    db.query("INSERT INTO league_competitions (league_id, competition_id, position) VALUES (?, 1, 1)", (league_id,))
    league_rules = rules.make("Cup", season={"roster": roster}, draft=draft_rules)
    db.query("INSERT INTO league_rules (league_id, applies_from, rules_json) VALUES (?, '0001-01-01', ?)",
             (league_id, json.dumps(league_rules)))
    for number, (team_id, user_id) in enumerate(people):
        join(league_id, team_id, user_id, "manager" if number else "commissioner")


def join(league_id, team_id, user_id, role="manager"):
    _user(user_id)
    db.query("INSERT INTO fantasy_teams (id, league_id, name) VALUES (?, ?, ?)", (team_id, league_id, f"Team{team_id}"))
    db.query("""INSERT INTO league_members (league_id, user_id, role, fantasy_team_id, joined_at)
                VALUES (?, ?, ?, ?, 'x')""", (league_id, user_id, role, team_id))


def points():
    """Made-up projections: always the same, and no two alike."""
    rnd = random.Random(1)
    found = {}
    for team_id in range(1, 21):
        found[f"team:{team_id}"] = rnd.random()
    for player_id in range(1, 101):
        found[f"player:{player_id}"] = 1 + rnd.random() * 30
    return found


def free(role, number=0, league_id=1):
    """The first (or second, ...) player of this role whom nobody has drafted in league 1's real draft."""
    rows = db.query("""SELECT player_id FROM league_players WHERE league_id = ? AND role = ?
                       AND player_id NOT IN (SELECT player_id FROM draft_selections
                                             WHERE league_id = ? AND player_id IS NOT NULL)
                       ORDER BY player_id""", (league_id, role, league_id))
    return ("player", rows[number]["player_id"])


def picks(league_id=1):
    return db.query("SELECT * FROM draft_selections WHERE league_id = ? ORDER BY draft_id, turn_no", (league_id,))


def events(kind, league_id=1):
    """[(when, detail), ...] of one kind of event."""
    return [(row["at_ms"], json.loads(row["detail"])) for row in
            db.query("SELECT * FROM draft_events WHERE league_id = ? AND kind = ? ORDER BY version", (league_id, kind))]


def who_fits(team_id, draft_id=1, league_id=1):
    with db.reading():                                   # one connection instead of ten: much faster
        board = Board(league_id, get_draft(league_id, draft_id))
        return [item for item in board.best if board.why_not(team_id, item) is None]


# ── The app ──────────────────────────────────────────────────────────────────

def make_app():
    """The whole website, with its real league door. Form protection has its own test in test_draft_http.py."""
    app = app_module.create_app()
    app.config["WTF_CSRF_ENABLED"] = False               # not TESTING: a crash has to give an error page, as for real
    return app


def cookie_for(user_id):
    """The login cookie of this person, for a real web server that knows nothing of the test."""
    signer = app_module.app.session_interface.get_signing_serializer(app_module.app)
    return "session=" + signer.dumps({"user_id": user_id, "session_version": 1})


def make_site():
    """For the test in real time: the app with its clock, the way the web server starts it.
    Each tick is written to a file with the number of the process, so the test can see who ticks."""
    app = make_app()
    real_tick_all = draft.tick_all

    def tick_all(now=None):
        with open(os.environ["TICK_LOG"], "a", encoding="utf-8") as f:
            f.write(f"{os.getpid()}\n")
        real_tick_all(now)

    draft.tick_all = tick_all
    draft_clock.start()
    return app


# ── Time ─────────────────────────────────────────────────────────────────────

class FakeTime:
    """The app's clock, moved by hand. `ms` is the current moment."""

    def __init__(self, monkeypatch):
        self.ms = START
        monkeypatch.setattr(clock, "now_utc", lambda: draft.EPOCH + timedelta(milliseconds=self.ms))

    def wait(self, seconds, *in_the_room):
        """Let time go by second by second. The server's clock ticks, and the browsers that were
        named have the room open, so they ask for news."""
        for _ in range(int(seconds)):
            self.ms += SECOND
            draft.tick_all()
            for browser in in_the_room:
                browser.poll()

    def server_down(self, seconds):
        """Time goes by and nothing ticks."""
        self.ms += int(seconds * SECOND)


# ── A browser with the draft room open ───────────────────────────────────────

class Browser:
    """One device of one user. It keeps the last state, like the page does."""

    def __init__(self, app, user_id, league_id=1, draft_id=None):
        self.client = app.test_client()
        sign_in(self.client, user_id)
        self.headers = {"Accept": "application/json"}    # so errors come as JSON too, never as a login page
        self.address = f"/l/{league_id}/draft"
        self.query = {"draft": draft_id} if draft_id else {}
        self.state = {}
        self.answer = None                               # of the last POST
        self.page, self.taps = str(uuid.uuid4()), 0      # as the page makes them when it is loaded

    def poll(self):
        known = {"v": self.state["version"], "mine": self.state["mine"]} if self.state else {}
        response = self.client.get(self.address + "/state", headers=self.headers, query_string={**self.query, **known})
        assert response.status_code == 200, response.data
        self.state.update(response.get_json())
        return self.state

    def post(self, path, **body):
        """Returns True if it was done. self.answer is what the server said."""
        if path in ("admin/assign", "admin/undo", "admin/order"):       # the page sends the version that it was showing
            body.setdefault("version", self.state.get("version", 0))
        response = self.client.post(f"{self.address}/{path}", json=body, headers=self.headers, query_string=self.query)
        self.status = response.status_code
        self.answer = response.get_json()
        if self.answer and "state" in self.answer:
            self.state.update(self.answer["state"])
        return self.status == 200

    # What a person can do in the room. Each one uses what the page was showing, right or wrong.

    def tap_on(self, item):
        """A tap as the page writes it down at that moment. Send it later with post() and it is an old one."""
        self.taps += 1
        return {"turn": self.state["turn_no"], "item": item, "page": self.page, "tap": self.taps,
                "knows": self.state.get("choice_no", 0)}

    def choose(self, item):
        return self.post("choose", **self.tap_on(item))

    def lock_in(self, item, token=None):
        return self.post("pick", **self.tap_on(item), token=token or str(uuid.uuid4()))

    def my_list(self):
        return [entry["item"] for entry in self.state["queue"]]

    def save_list(self, items):
        return self.post("queue", items=items, before=self.my_list(), list_no=self.state["list_no"])

    def suggested(self):
        """(item, source) as the page shows it."""
        return tuple(self.state["suggested"]["item"]), self.state["suggested"]["source"]

    def seconds_left(self):
        return (self.state["deadline_ms"] - self.state["now"]) / 1000
