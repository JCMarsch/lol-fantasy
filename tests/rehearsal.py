"""What tests/test_rehearsal.py needs to play a whole season: people with a browser each, invented pro matches,
the clock, the work of the jobs, and our own bookkeeping to compare the site with.

The site is used only through its pages here, with real sign-ins and real form tokens. Two things are done directly,
because that is quicker: making the accounts, and the results that the import would bring. In tests/rehearsal_jobs.py
those are real too.
"""

import html
import random
import re
import uuid
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

from werkzeug.security import generate_password_hash

import app as app_module
import clock
from database import connection as db
from database import site, users
from services import draft, jobs, moves, scoring
from tests import draft_helpers, season_2027

PASSWORD = "a long enough password"
SITE = "https://rifty.test"
SPRING, AUTUMN = 2, 3                                    # two competitions, one after the other


# ── Forms, as a browser reads them ───────────────────────────────────────────

class Forms(HTMLParser):
    """Every form of a page: {"action", "method", "sent": [(name, value)], "possible": {name: {values}}}"""

    def __init__(self, page):
        super().__init__()
        self.found, self._form, self._select = [], None, None
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        has = dict(attrs)
        if tag == "form":
            self._form = {"action": has.get("action"), "method": has.get("method", "get"), "sent": [], "possible": {}}
            self.found.append(self._form)
        if self._form is None or "disabled" in has:
            return
        name, value = has.get("name"), has.get("value")
        if tag == "input" and has.get("type") in ("checkbox", "radio"):
            self._offer(name, value or "on", "checked" in has)
        elif tag == "input" and name:
            self._form["sent"].append((name, value or ""))
        elif tag == "textarea":
            self._form["sent"].append((name, ""))
        elif tag == "select":
            self._select = name
        elif tag == "option":
            self._offer(self._select, value, "selected" in has)
        elif tag == "button" and name:
            self._offer(name, value, False)

    def _offer(self, name, value, is_chosen):
        self._form["possible"].setdefault(name, set()).add(value)
        if is_chosen:
            self._form["sent"].append((name, value))

    def handle_endtag(self, tag):
        if tag == "form":
            self._form = None


class Person:
    """Somebody with a browser of their own, so with cookies of their own."""

    def __init__(self, world, name):
        self.world, self.name, self.id = world, name, world.accounts.get(name)
        self.browser = world.app.test_client()
        self.path, self.page = "", ""

    # Every request says where it comes from, as browsers do. The form protection asks for that on https.
    def _ask(self, method, path, **more):
        answer = self.browser.open(path, method=method, base_url=SITE, headers={"Referer": SITE + "/"},
                                   follow_redirects=True, **more)
        assert answer.status_code == 200, f"{self.name}, {method} {path}: {answer.status_code}\n{self._text(answer)}"
        self.path, self.page = answer.request.full_path.rstrip("?"), answer.get_data(as_text=True)
        return self

    @staticmethod
    def _text(answer):
        return " ".join(re.sub(r"<[^>]+>", " ", answer.get_data(as_text=True)).split())[:2000]

    def open(self, path):
        return self._ask("GET", path)

    def text(self):
        without_scripts = re.sub(r"<script.*?</script>|<head.*?</head>", " ", self.page, flags=re.S)
        return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", without_scripts)).split())

    def send(self, action, files=None, **answers):
        """Fill in the form of this page whose address ends like this, and send it. An answer that the form
        doesn't offer is a mistake: then a real person could not have given it either. files = {"file": (stream, name)}"""
        forms = [one for one in Forms(self.page).found if (one["action"] or self.path).endswith(action)]
        assert forms, f"{self.path} has no form for {action}"
        # Two buttons can be two forms with the same address. Then it is the one that offers these answers.
        form = next((one for one in forms if all(str(value) in one["possible"].get(name, ()) for name, value in answers.items())),
                    forms[0])
        known = {name for name, _ in form["sent"]} | set(form["possible"])
        fields = [(name, value) for name, value in form["sent"] if name not in answers]
        for name, wanted in answers.items():
            assert name in known, f"{self.path} doesn't ask for {name}"
            for value in wanted if isinstance(wanted, list) else [wanted]:
                assert name not in form["possible"] or str(value) in form["possible"][name], f"{name} can't be {value}"
                fields.append((name, str(value)))
        path = html.unescape(form["action"] or self.path)
        if files:
            return self._ask("POST", path, data={**dict(fields), **files}, content_type="multipart/form-data")
        data = {}
        for name, value in fields:
            data.setdefault(name, []).append(value)
        return self._ask(form["method"].upper(), path, **({"data": data} if form["method"] == "post" else {"query_string": data}))

    def sign_in(self, then="/"):
        """From the page they wanted, over the sign-in page, and back to it."""
        self.open(then)
        assert self.path.startswith("/login"), self.path
        return self.send(self.path, username=self.name, password=PASSWORD)

    def room(self, path="state", **body):
        """What the script of the draft room asks. Returns the answer."""
        address = f"/l/{self.world.league_id}/draft/{path}"
        headers = {"Accept": "application/json", "Referer": SITE + "/", "X-CSRFToken": self._token()}
        answer = (self.browser.get(address, base_url=SITE, headers=headers) if path in ("state", "players")
                  else self.browser.post(address, base_url=SITE, headers=headers, json=body))
        assert answer.status_code == 200, (path, body, answer.get_json())
        return answer.get_json()

    def _token(self):
        return re.search(r'name="csrf-token" content="([^"]+)"', self.page)[1]


# ── The world: matches, the clock and the jobs ───────────────────────────────

class World:
    def __init__(self, path, monkeypatch, people, first_day="2027-06-02", number_of_weeks=8, seed=1):
        self.open_the_site(path, monkeypatch, seed)
        season_2027._pro_teams()
        season_2027._pro_season(SPRING, 2027, first_day, number_of_weeks, "", self.random)
        self._vary_the_length()
        quick_hash = generate_password_hash(PASSWORD, method="pbkdf2:sha256:1000")
        for name in people:
            users.create(name, quick_hash, name, self.now)
            self.accounts[name] = users.by_name(name)["id"]

    def open_the_site(self, path, monkeypatch, seed):
        """An empty database and a clock that we move by hand."""
        monkeypatch.setenv("DATABASE_PATH", str(path))
        db.create(str(path))
        draft_helpers._keep_open(path)                   # much quicker
        self.app = app_module.create_app()
        self.random, self.accounts, self.now, self.league_id = random.Random(seed), {}, "", None
        monkeypatch.setattr(draft, "random", random.Random(seed))        # the order is drawn, but always the same
        monkeypatch.setattr(clock, "now_utc", lambda: datetime.fromisoformat(self.now.replace("Z", "+00:00")))
        self.set_clock("2027-05-20T18:00:00Z")

    def _vary_the_length(self):
        """Not only best of three."""
        for row in db.query("SELECT id FROM pro_series"):
            best_of = 5 if row["id"] % 7 == 0 else 1 if row["id"] % 5 == 0 else 3
            db.query("UPDATE pro_series SET best_of = ? WHERE id = ?", (best_of, row["id"]))

    def next_split(self):
        season_2027._pro_season(AUTUMN, 2028, "2027-09-01", 5, "", self.random)
        db.query("UPDATE competitions SET name = 'LCK 2027 Rounds 3-4' WHERE id = ?", (AUTUMN,))

    def set_clock(self, now):
        self.now = now

    def wait_until(self, moment, step_hours=2):
        """Time goes by. Matches are played, and the jobs come round."""
        while self.now < moment:
            later = datetime.fromisoformat(self.now.replace("Z", "+00:00")) + timedelta(hours=step_hours)
            self.now = min(later.strftime("%Y-%m-%dT%H:%M:%SZ"), moment)
            self.play_what_is_due()
            self.jobs()

    def play_what_is_due(self):
        db.query("UPDATE pro_series SET state = 'live' WHERE state = 'scheduled' AND starts_at <= ?", (self.now,))
        three_hours_ago = moves.hours_later(self.now, -3)
        for series in db.query("SELECT * FROM pro_series WHERE state = 'live' AND starts_at <= ? ORDER BY starts_at, id",
                               (three_hours_ago,)):
            self._play(series)
            scoring.queue_day(series["competition_id"], series["match_date"], self.now)

    def _play(self, series):
        a, b, needed = series["team_a_id"], series["team_b_id"], series["best_of"] // 2 + 1
        wins = {a: 0, b: 0}
        while max(wins.values()) < needed:
            winner, loser = self.random.choice([(a, b), (b, a)])
            wins[winner] += 1
            game_no = sum(wins.values())
            game_id = db.one("""INSERT INTO pro_games (series_id, game_no, source, source_game_id, minutes)
                                VALUES (?, ?, 'test', ?, 31) RETURNING id""",
                             (series["id"], game_no, f"{series['id']}-{game_no}"))["id"]
            kills = {winner: self.random.randint(13, 24), loser: self.random.choice([0, 3, 6, 9, 12])}
            for team, other in ((winner, loser), (loser, winner)):
                season_2027._team_lines(game_id, team, kills[team], kills[other], team == winner, 31, self.random)
        db.query("UPDATE pro_series SET state = 'finished', wins_a = ?, wins_b = ? WHERE id = ?", (wins[a], wins[b], series["id"]))

    def jobs(self):
        """The real background jobs. Only the fetching has nothing to do here: play_what_is_due() stands in for it."""
        assert jobs.run("league_work")
        last = site.last_run("league_work")
        assert last["status"] == "ok", last["detail"]

    def draft_everything(self, present, absent=()):
        """Everybody who is present takes what the room suggests, a few seconds into their turn. The server drafts
        for the others. Returns how long each turn of the absent took, in seconds."""
        seconds, waited = 0, []
        draft_id = draft.real_draft(self.league_id)["id"]
        begun = {}
        while draft.real_draft(self.league_id)["status"] == "running":
            for person in present.values():
                person.room()
            state = draft.state(self.league_id, draft_id)
            turn = state["turn_no"]
            up = state["order"][turn - 1]
            begun.setdefault(turn, seconds)
            if up in present and seconds > begun[turn]:
                mine = present[up].room()
                present[up].room("pick", turn=turn, item=mine["suggested"]["item"], token=str(uuid.uuid4()),
                                 page="a-page-of-theirs", tap=turn, knows=mine["choice_no"])
            seconds += 2
            self.set_clock(moves.hours_later(self.now, 2 / 3600))
            draft.tick_all()
            if up in absent and draft.get_draft(self.league_id, draft_id)["turn_no"] != turn:
                waited.append(seconds - begun[turn])
        return waited


# ── Our own bookkeeping: no code of the app, only what was drafted, agreed and played ──

class Book:
    def __init__(self, world):
        self.world, self.changes = world, []             # [(first day, team id, items out, items in)]
        self.competition = SPRING

    def drafted(self, picks):
        for pick in picks:
            self.changes.append(("0000-00-00", pick["team"], [], [tuple(pick["item"])]))

    def change(self, team_id, out=(), into=()):
        """Somebody goes and somebody comes, from the first day that has not begun in Seoul."""
        moment = datetime.fromisoformat(self.world.now.replace("Z", "+00:00"))
        today = str(moment.astimezone(ZoneInfo("Asia/Seoul")).date())
        first_day = str(date.fromisoformat(today) + timedelta(days=1)) if self.has_begun(today) else today
        self.changes.append((first_day, team_id, list(out), list(into)))

    def has_begun(self, day):
        """Has the first match of this day begun?"""
        return bool(db.query("SELECT 1 FROM pro_series WHERE competition_id = ? AND match_date = ? AND starts_at <= ?",
                             (self.competition, day, self.world.now)))

    def played_days(self):
        return [row["match_date"] for row in db.query("""SELECT DISTINCT match_date FROM pro_series
                                                         WHERE competition_id = ? AND state = 'finished' ORDER BY 1""",
                                                      (self.competition,))]

    def roster(self, team_id, day="9999"):
        items = []
        for first_day, team, out, into in self.changes:
            if team == team_id and first_day <= day:
                items = [item for item in items if item not in out] + into
        return set(items)

    def points_of(self, item, day):
        """Points of one player or pro team on one day with the usual rules, or None if they did not play."""
        kind, number = item
        table, column = ("player_games", "player_id") if kind == "player" else ("team_games", "pro_team_id")
        series = {}
        for row in db.query(f"""SELECT x.*, s.id AS series, s.best_of, s.wins_a, s.wins_b, s.team_a_id FROM {table} x
                                JOIN pro_games g ON g.id = x.game_id JOIN pro_series s ON s.id = g.series_id
                                WHERE x.{column} = ? AND s.match_date = ? AND s.competition_id = ?""",
                            (number, day, self.competition)):
            series.setdefault(row["series"], []).append(row)
        if not series:
            return None
        total = 0
        for games in series.values():
            first = games[0]
            share = (first["best_of"] // 2 + 1) / (first["wins_a"] + first["wins_b"])
            if kind == "player":
                total += share * sum(3 * g["kills"] - g["deaths"] + 1.5 * g["assists"] + g["cs"] / 20 + 2 * g["win"] for g in games)
            else:
                total += share * sum(5 * g["win"] + g["barons"] + g["dragons"] for g in games)
                lost = first["wins_b"] if first["team_a_id"] == number else first["wins_a"]
                total += 3 if first["best_of"] == 5 and lost == 0 else 0
                total += 5 if any(g["deaths"] == 0 for g in games) else 0
        return round(total, 2)

    def week_points(self, team_id, week):
        days = [str(date.fromisoformat(week["starts_on"]) + timedelta(days=number)) for number in range(7)]
        return round(sum(self.points_of(item, day) or 0 for day in days for item in self.roster(team_id, day)), 2)
