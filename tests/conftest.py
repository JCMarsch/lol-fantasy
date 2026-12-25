"""Shared pytest fixtures.

The environment is set up at the very top, before any project module is
imported, so no test can ever open the real database, write the real draft
file, start the scheduler or send an email.
"""

import atexit
import os
import re
import shutil
import socket
import sys
import tempfile
import threading
from datetime import datetime, timezone

import pytest
import requests

_SCRATCH_DIR = tempfile.mkdtemp(prefix="lol-fantasy-tests-")
atexit.register(shutil.rmtree, _SCRATCH_DIR, ignore_errors=True)

# Plain assignment (not setdefault) so values from the developer's shell cannot
# leak in. app.py calls load_dotenv(), which never replaces a variable that is
# already set, so the empty strings also keep .env values out.
os.environ["DATABASE_PATH"] = os.path.join(_SCRATCH_DIR, "unused.db")
os.environ["DATA_DIR"] = _SCRATCH_DIR
os.environ["SECRET_KEY"] = "test-secret-key-that-is-only-used-by-the-tests"
os.environ["DISABLE_SCHEDULER"] = "1"
os.environ["DISABLE_DRAFT_CLOCK"] = "1"                  # the draft tests move the time by hand
for _name in ("GMAIL_USER", "GMAIL_PASSWORD", "CREATE_EMPTY_DATABASE", "ART_FOLDER"):
    os.environ[_name] = ""

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

# app.py builds the website as soon as it is imported, and that needs a database.
from database import connection  # noqa: E402

connection.create(os.environ["DATABASE_PATH"])


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Make every network call fail at once, the way it would with no internet.

    `requests` is stubbed directly. Blocking name lookup as well covers the code
    that does not use requests: pandas.read_csv(url) and smtplib.
    A test that needs a response patches requests.get or fetcher.download_csv.
    """
    def blocked_request(self, method, url, *args, **kwargs):
        raise requests.ConnectionError(f"Network is blocked in tests: {method} {url}")

    def blocked_lookup(host, *args, **kwargs):
        raise socket.gaierror(f"Network is blocked in tests: {host}")

    monkeypatch.setattr(requests.Session, "request", blocked_request)
    monkeypatch.setattr(socket, "getaddrinfo", blocked_lookup)


@pytest.fixture(autouse=True)
def no_job_left_over(monkeypatch):
    """Some pages start a job and don't wait for it. The next test must not find it still at work, and with
    `monkeypatch` in the brackets this ends before the address of this test's database is forgotten."""
    yield
    for thread in threading.enumerate():
        if thread.name.startswith("job-"):
            thread.join(60)


@pytest.fixture
def set_clock(monkeypatch):
    """Freeze the app's clock: set_clock(2027, 6, 20, 23, 59) is that moment in UTC."""
    import clock

    def _set(*args):
        moment = datetime(*args, tzinfo=timezone.utc)
        monkeypatch.setattr(clock, "now_utc", lambda: moment)

    return _set


@pytest.fixture
def in_memory_db(monkeypatch, tmp_path):
    """A fresh, empty OLD database for one test. Returns the `database` package.

    It is a file in tmp_path rather than a real :memory: database, because every
    db function opens its own connection and :memory: is per connection.
    get_db() reads DATABASE_PATH on each call, so setting it is all we need.
    """
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import database
    from services import legacy_scoring as scoring
    database.init_db()
    # Weights are module-level state: put back the defaults in case an earlier
    # test changed them.
    scoring.apply_weights(database.get_league_settings())
    return database


@pytest.fixture
def old_seeded_db(in_memory_db):
    """The old database with a small league: 2 fantasy teams, 3 users, rosters, one finished matchup.

    Only for the tests of old service modules that are not replaced yet.
    """
    db = in_memory_db

    conn = db.get_db()
    c = conn.cursor()

    # Fantasy teams first — users reference them via fantasy_team_id.
    c.execute("INSERT INTO fantasy_teams (id, owner_name, team_name) VALUES (1, 'owner_a', 'Blast Zone')")
    c.execute("INSERT INTO fantasy_teams (id, owner_name, team_name) VALUES (2, 'owner_b', 'Dragon Soul')")

    # Users (1 admin, 2 owners). Passwords are test placeholders.
    c.execute("INSERT INTO users (id, username, password_hash, is_admin, fantasy_team_id) VALUES (1, 'admin', 'x', 1, NULL)")
    c.execute("INSERT INTO users (id, username, password_hash, is_admin, fantasy_team_id) VALUES (2, 'owner_a', 'x', 0, 1)")
    c.execute("INSERT INTO users (id, username, password_hash, is_admin, fantasy_team_id) VALUES (3, 'owner_b', 'x', 0, 2)")

    # Pro team logo + a pro standings row (LCK).
    c.execute("INSERT INTO team_logos (team_name, logo_url) VALUES ('T1', 'https://example/t1.png')")
    c.execute("INSERT INTO team_logos (team_name, logo_url) VALUES ('Hanwha Life', 'https://example/hle.png')")
    c.execute(
        """INSERT INTO pro_standings (team_name, league_id, tournament_id, stage_name,
           wins, losses, rank, last_refreshed)
           VALUES ('T1', '98767991310872058', 't-id', 'Regular', 2, 1, 1, '2026-04-20T00:00:00Z'),
                  ('Hanwha Life', '98767991310872058', 't-id', 'Regular', 1, 2, 2, '2026-04-20T00:00:00Z')"""
    )

    # Players — one per role for both rosters, plus a free agent.
    players = [
        (1, "Zeus", "T1", "Top"),
        (2, "Oner", "T1", "Jungle"),
        (3, "Faker", "T1", "Mid"),
        (4, "Gumayusi", "T1", "ADC"),
        (5, "Keria", "T1", "Support"),
        (6, "Doran", "Hanwha Life", "Top"),
        (7, "Peanut", "Hanwha Life", "Jungle"),
        (8, "Zeka", "Hanwha Life", "Mid"),
        (9, "Viper", "Hanwha Life", "ADC"),
        (10, "Delight", "Hanwha Life", "Support"),
        (11, "FreeAgent", "T1", "Mid"),  # deliberately unrostered
    ]
    for pid, name, team, role in players:
        c.execute(
            "INSERT INTO players (id, player_name, team_name, role) VALUES (?, ?, ?, ?)",
            (pid, name, team, role),
        )

    # Rosters: team 1 picks T1 players, team 2 picks Hanwha Life players. Team slot = pro team.
    roster_a = [("Top", 1), ("Jungle", 2), ("Mid", 3), ("ADC", 4), ("Support", 5), ("Flex", None)]
    roster_b = [("Top", 6), ("Jungle", 7), ("Mid", 8), ("ADC", 9), ("Support", 10), ("Flex", None)]
    for slot, pid in roster_a:
        c.execute(
            "INSERT INTO draft_picks (fantasy_team_id, slot, player_id) VALUES (1, ?, ?)",
            (slot, pid),
        )
    for slot, pid in roster_b:
        c.execute(
            "INSERT INTO draft_picks (fantasy_team_id, slot, player_id) VALUES (2, ?, ?)",
            (slot, pid),
        )
    # Team slot picks a pro team by name.
    c.execute("INSERT INTO draft_picks (fantasy_team_id, slot, player_id, team_pick) VALUES (1, 'Team', NULL, 'T1')")
    c.execute("INSERT INTO draft_picks (fantasy_team_id, slot, player_id, team_pick) VALUES (2, 'Team', NULL, 'Hanwha Life')")

    # Waiver priority — team 2 first, team 1 second.
    c.execute("INSERT INTO waiver_priority (fantasy_team_id, priority_rank) VALUES (2, 1)")
    c.execute("INSERT INTO waiver_priority (fantasy_team_id, priority_rank) VALUES (1, 2)")

    # Week 1 schedule + a completed week-1 matchup: team 1 vs team 2.
    c.execute(
        """INSERT INTO matchups (id, week_number, home_team_id, away_team_id,
             home_points, away_points, winner_team_id, status, match_type)
             VALUES (1, 1, 1, 2, 45.5, 30.0, 1, 'completed', 'regular')"""
    )
    # Pending week-2 matchup (for /current-matchup / /schedule).
    c.execute(
        """INSERT INTO matchups (id, week_number, home_team_id, away_team_id,
             home_points, away_points, winner_team_id, status, match_type)
             VALUES (2, 2, 2, 1, 0, 0, NULL, 'pending', 'regular')"""
    )

    # Game results + fantasy_scores for the completed week 1 matchup.
    # Two dates within week 1: 2026-01-07 (Wed) and 2026-01-10 (Sat).
    gr = [
        ("2026-01-07", "Zeus",      "T1",           3, 2, 5, 220, 1, "g1-1", "Hanwha Life"),
        ("2026-01-07", "Oner",      "T1",           4, 3, 7, 180, 1, "g1-2", "Hanwha Life"),
        ("2026-01-07", "Faker",     "T1",           6, 1, 8, 300, 1, "g1-3", "Hanwha Life"),
        ("2026-01-07", "Gumayusi",  "T1",           5, 2, 6, 310, 1, "g1-4", "Hanwha Life"),
        ("2026-01-07", "Keria",     "T1",           1, 2, 12, 45, 1, "g1-5", "Hanwha Life"),
        ("2026-01-07", "Doran",     "Hanwha Life",  2, 5, 3, 180, 0, "g1-6", "T1"),
        ("2026-01-07", "Peanut",    "Hanwha Life",  3, 4, 5, 160, 0, "g1-7", "T1"),
        ("2026-01-07", "Zeka",      "Hanwha Life",  4, 6, 4, 250, 0, "g1-8", "T1"),
        ("2026-01-07", "Viper",     "Hanwha Life",  5, 5, 4, 270, 0, "g1-9", "T1"),
        ("2026-01-07", "Delight",   "Hanwha Life",  0, 4, 8, 35,  0, "g1-10", "T1"),
    ]
    for d, name, team, k, dth, a, cs, win, gid, opp in gr:
        c.execute(
            """INSERT INTO game_results (date, player_name, team_name, kills, deaths,
               assists, cs, win, game_id, opponent_name, series_game_number)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)""",
            (d, name, team, k, dth, a, cs, win, gid, opp),
        )
    # Fantasy score rows for both teams on that date.
    scores = [
        (1, "Zeus", "Top", 23.5),
        (1, "Oner", "Jungle", 10.0),
        (1, "Faker", "Mid", 31.0),
        (1, "Gumayusi", "ADC", 20.5),
        (1, "Keria", "Support", 14.5),
        (1, "T1", "Team", 10.0),
        (2, "Doran", "Top", 5.0),
        (2, "Peanut", "Jungle", 7.0),
        (2, "Zeka", "Mid", 6.0),
        (2, "Viper", "ADC", 8.5),
        (2, "Delight", "Support", 3.5),
        (2, "Hanwha Life", "Team", 0.0),
    ]
    for team_id, name, slot, pts in scores:
        c.execute(
            "INSERT INTO fantasy_scores (date, fantasy_team_id, player_name, slot, points) VALUES ('2026-01-07', ?, ?, ?, ?)",
            (team_id, name, slot, pts),
        )

    # League settings — accept whatever defaults get_league_settings() yields;
    # caller may override via set_league_settings.

    conn.commit()
    conn.close()
    return db


# ── The new database (see tests/helpers.py) ──────────────────────────────────
# Building it takes a moment, so it is built once and every test works on its own copy.

@pytest.fixture(scope="session")
def _old_season_files(tmp_path_factory):
    from tests import helpers
    folder = tmp_path_factory.mktemp("old_season")
    helpers.write_old_season(folder)
    return folder


@pytest.fixture(scope="session")
def _site_files(_old_season_files, tmp_path_factory):
    from tests import helpers
    folder = tmp_path_factory.mktemp("site")
    for name in ("old.db", "draft_state.json"):
        shutil.copy(_old_season_files / name, folder / name)
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("DATABASE_PATH", str(folder / "new.db"))
        helpers.build_site(folder)
    return folder


@pytest.fixture
def old_season(_old_season_files, tmp_path):
    """A folder with old.db and draft_state.json, as downloaded from the 2026 app."""
    for name in ("old.db", "draft_state.json"):
        shutil.copy(_old_season_files / name, tmp_path / name)
    return tmp_path


@pytest.fixture
def site(_site_files, tmp_path, monkeypatch):
    """The new database with league 1 (2026, finished) and leagues 2 and 3 (2027, running)."""
    from tests import helpers
    helpers.copy_database(_site_files / "new.db", tmp_path / "site.db")
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "site.db"))


# ── A site that looks like a real one (see tests/season_2027.py) ─────────────

@pytest.fixture(scope="session")
def _season_files(tmp_path_factory):
    from tests import season_2027
    folder = tmp_path_factory.mktemp("season")
    for moment in season_2027.NOW:
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("DATABASE_PATH", str(folder / f"{moment}.db"))
            season_2027.build(folder / f"{moment}.db", moment)
    return folder


def _use_season(moment, files, tmp_path, monkeypatch, set_clock):
    from tests import helpers, season_2027
    helpers.copy_database(files / f"{moment}.db", tmp_path / "season.db")
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "season.db"))
    set_clock(*[int(part) for part in re.findall(r"\d+", season_2027.NOW[moment])[:5]])


@pytest.fixture
def season(_season_files, tmp_path, monkeypatch, set_clock):
    """League 1 is finished, league 2 is in week 6 with eight teams, league 3 is empty. It is Friday 14 May 2027."""
    _use_season("friday", _season_files, tmp_path, monkeypatch, set_clock)


@pytest.fixture
def season_tuesday(_season_files, tmp_path, monkeypatch, set_clock):
    """The same three days earlier, on Tuesday evening: rosters are still open and two claims are waiting."""
    _use_season("tuesday", _season_files, tmp_path, monkeypatch, set_clock)


# ── The website (see tests/website.py) ───────────────────────────────────────

@pytest.fixture
def app(site):
    """The website on the test site: league 1 (finished), 2 and 3 (running), and the empty league 4."""
    from tests import website
    website.fill(2)
    website.fill(3)
    website.make_empty_league(4)
    return _website()


def _website():
    import app as app_module
    from blueprints import auth
    from services import jobs
    auth.forget_failures()
    jobs.switched_on_at = "9999"                 # no scheduler runs in the tests. For /healthz it has always just started
    app = app_module.create_app()
    app.config["TESTING"] = True
    app.config["WTF_CSRF_ENABLED"] = False       # the tests of the form protection switch it on again
    return app


@pytest.fixture
def season_app(season):
    """The website on the realistic site. client = season_app.test_client()"""
    return _website()


@pytest.fixture
def client(app):
    """A browser on the website. Nobody is signed in yet: website.sign_in(client, user_id)."""
    return app.test_client()
