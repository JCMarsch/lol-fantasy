"""Shared pytest fixtures.

The environment is set up at the very top, before any project module is
imported, so no test can ever open the real database, write the real draft
file, start the scheduler or send an email.
"""

import atexit
import os
import shutil
import socket
import sys
import tempfile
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
for _name in ("GMAIL_USER", "GMAIL_PASSWORD", "PROD_URL", "RESTORE_SECRET"):
    os.environ[_name] = ""

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))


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
    """A fresh, empty database for one test. Returns the `database` package.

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
def app_client(in_memory_db):
    """Flask test client on the same scratch database as `in_memory_db`.

    Returns (client, app_module). The scheduler stays off (DISABLE_SCHEDULER).
    """
    import app as app_module
    app_module.app.config["TESTING"] = True
    return app_module.app.test_client(), app_module


_ROLES = {
    "admin":   (1, None, True,  "admin"),
    "owner_a": (2, 1,    False, "owner_a"),
    "owner_b": (3, 2,    False, "owner_b"),
}


def login_as(client, role="admin"):
    """Set a session cookie on the test client for the given role.

    Matches the users seeded by `seeded_client`: "admin" (user 1, no team),
    "owner_a" (user 2, team 1), "owner_b" (user 3, team 2).
    """
    user_id, team_id, is_admin, username = _ROLES[role]
    with client.session_transaction() as sess:
        sess["user_id"] = user_id
        sess["username"] = username
        sess["is_admin"] = is_admin
        sess["fantasy_team_id"] = team_id
        sess["pred_weight_l3"] = 0.5
        sess["pred_weight_avg"] = 0.3
        sess["pred_weight_vs_opp"] = 0.2


@pytest.fixture
def seeded_client(app_client):
    """Seed a minimal viable league: 2 fantasy teams, 3 users, rostered players,
    a generated schedule, one completed matchup with game results and fantasy
    scores, and a pro team logo/standing row. Yields (client, app_module).

    Intentionally small — every route either tolerates empty-ish state or relies
    on this baseline. Tests that need more (trades, waivers, notifications)
    extend it with extra inserts inline.
    """
    client, app_mod = app_client
    db = app_mod.db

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
    return client, app_mod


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
