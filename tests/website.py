"""The test website, and a crawl that opens every address of it.

The site has leagues 1 (2026, finished), 2 and 3 (same players, running) from tests/helpers.py. fill() gives 2
and 3 one of everything, and make_empty_league() adds one without teams. Everything private to a league has its
"secret" word in it, for example Secret3, so a page that shows another league's things gives itself away.

People: 2 runs league 2 and 3 plays in it. 4 runs league 3 and 5 plays in it. 1 is the site admin.
90 is in leagues 1 and 2 without a team. 91 is in no league. 92 runs the empty league 4.
"""

import re

from werkzeug.security import generate_password_hash

from database import connection as db
from tests.helpers import NOW, league_tables, pid

PASSWORD = "a long enough password"
_HASH = generate_password_hash(PASSWORD, method="pbkdf2:sha256:1000")      # quick on purpose, for the tests only

COMMISSIONER, MANAGER, OTHER_COMMISSIONER, OTHER_MANAGER, SITE_ADMIN = 2, 3, 4, 5, 1
WATCHER, STRANGER, NEW_COMMISSIONER = 90, 91, 92


# ── Filling it ───────────────────────────────────────────────────────────────

def add_person(user_id, name):
    if not db.one("SELECT id FROM users WHERE id = ?", (user_id,)):
        db.query("INSERT INTO users (id, username, password_hash, display_name, created_at) VALUES (?, ?, ?, ?, ?)",
                 (user_id, name, _HASH, name, NOW))


def join(league_id, user_id, role="manager", team_id=None):
    db.query("INSERT INTO league_members (league_id, user_id, role, fantasy_team_id, joined_at) VALUES (?, ?, ?, ?, ?)",
             (league_id, user_id, role, team_id, NOW))


def fill(league_id):
    """One of everything a page can show. The trade, matchup, move and draft of league 2 all have number 2000."""
    secret, here, number = f"Secret{league_id}", league_id, league_id * 1000
    home, away, user = here * 100, here * 100 + 1, here * 2 - 2
    db.query("""INSERT INTO trades (id, league_id, from_team_id, to_team_id, note, offered_at)
                VALUES (?, ?, ?, ?, ?, ?)""", (number, here, home, away, f"{secret} trade note", NOW))
    db.query("INSERT INTO trade_items (league_id, trade_id, giver_id, player_id) VALUES (?, ?, ?, ?)",
             (here, number, home, pid("Chovy")))
    db.query("INSERT INTO matchups (id, league_id, week_no, home_team_id, away_team_id) VALUES (?, ?, 1, ?, ?)",
             (number, here, home, away))
    db.query("""INSERT INTO roster_moves (id, league_id, fantasy_team_id, kind, add_player_id, status, reason, submitted_at,
                                          resolved_at)
                VALUES (?, ?, ?, 'add', ?, 'failed', ?, ?, ?)""",
             (number, here, home, pid("Chovy"), f"{secret} move reason", NOW, NOW))
    db.query("INSERT INTO league_log (league_id, at, action, message) VALUES (?, ?, 'rules', ?)",
             (here, NOW, f"{secret} log line"))
    db.query("""INSERT INTO league_invites (token, league_id, created_by, expires_at, uses_left)
                VALUES (?, ?, ?, '2099-01-01T00:00:00Z', 5)""", (invite_token(here), here, user))
    db.query("INSERT INTO notifications (user_id, league_id, message, created_at) VALUES (?, ?, ?, ?)",
             (user, here, f"{secret} message", NOW))
    db.query("INSERT INTO drafts (id, league_id, kind) VALUES (?, ?, 'mock')", (number, here))
    for seat, team_id in enumerate((home, away), 1):
        db.query("INSERT INTO draft_teams (league_id, draft_id, team_id, seat) VALUES (?, ?, ?, ?)",
                 (here, number, team_id, seat))
    if here == 2:
        for user_id, name in ((WATCHER, "watcher"), (STRANGER, "stranger")):
            add_person(user_id, name)
        join(1, WATCHER)
        join(2, WATCHER)


def invite_token(league_id):
    return f"Secret{league_id}-invite-token-long-enough"


def make_empty_league(league_id):
    """Just created: a commissioner, no teams, no weeks, no rules."""
    add_person(NEW_COMMISSIONER, "newcomer")
    db.query("INSERT INTO leagues (id, name, season_label, max_teams, created_at) VALUES (?, ?, '2027', 8, ?)",
             (league_id, f"Secret{league_id} league", NOW))
    db.query("UPDATE leagues SET name = name || ' Secret' || id WHERE id IN (2, 3)")
    join(league_id, NEW_COMMISSIONER, "commissioner")


# ── Signing in ───────────────────────────────────────────────────────────────

def sign_in(client, user_id):
    """Straight into the cookie, without the login page."""
    with client.session_transaction() as cookie:
        cookie.clear()
        cookie["user_id"] = user_id
        cookie["session_version"] = db.one("SELECT session_version FROM users WHERE id = ?", (user_id,))["session_version"]


def sign_out(client):
    with client.session_transaction() as cookie:
        cookie.clear()


# ── The crawl ────────────────────────────────────────────────────────────────

def values_for(league_id):
    """What to write in the place of <int:team_id> and so on. Use these names in your addresses. If you need a
    new one, add it here with an id that belongs to this league, or the crawl stops with an error."""
    return {"league_id": league_id, "team_id": league_id * 100, "trade_id": league_id * 1000,
            "matchup_id": league_id * 1000, "move_id": league_id * 1000, "draft_id": league_id * 1000, "token": invite_token(league_id), "week_no": 1,
            "user_id": league_id * 2 - 2,
            # the pro world is the same for all leagues
            "player_id": pid("Chovy"), "pro_team_id": 1, "series_id": 1, "competition_id": 2,
            "game_id": 1, "correction_id": 1,
            "kind": "players", "file_name": "chovy.webp", "champion": "jhin", "job": "results", "notification_id": league_id,
            "name": "Chovy", "game_name": "LCK_1_1"}


def fill_in(rule, values):
    def value(match):
        if match[1] not in values:
            raise AssertionError(f"{rule.rule}: tests/website.py does not know what <{match[1]}> is. "
                                 "Add it to values_for(), or use one of the names there.")
        return str(values[match[1]])
    return re.sub(r"<(?:[^:>]+:)?(\w+)>", value, rule.rule)


def pages(app, league_only=False):
    """[(rule, method)] for every page and every form."""
    found = []
    for rule in app.url_map.iter_rules():
        if rule.endpoint == "static" or (league_only and not rule.rule.startswith("/l/")):
            continue
        found += [(rule, method) for method in ("GET", "POST", "PUT", "PATCH", "DELETE") if method in rule.methods]
    return found


def undeclared(app):
    """Forms, and pages outside a league, that do not say who may use them."""
    missing = []
    for rule, method in pages(app):
        in_league = rule.rule.startswith("/l/")
        says_who = hasattr(app.view_functions[rule.endpoint], "access")
        if not says_who and not (in_league and method == "GET"):
            missing.append(f"{method} {rule.rule}")
    return missing


def not_through_the_door(app):
    """Pages with a league in the address that were not made with league_blueprint()."""
    bad = []
    for rule, _ in pages(app):
        if rule.rule.startswith("/l/") or "league_id" in rule.arguments:
            blueprint = app.blueprints.get(rule.endpoint.split(".")[0])
            if not getattr(blueprint, "is_league", False):
                bad.append(rule.rule)
    return bad


def open_to_outsiders(app, league_id=3, outsiders=(None, COMMISSIONER, STRANGER, SITE_ADMIN)):
    """Every address of a league, opened by people who are not in it. Returns what is wrong."""
    client, problems = app.test_client(), []
    for rule, method in pages(app, league_only=True):
        for outsider in outsiders:
            sign_out(client) if outsider is None else sign_in(client, outsider)
            real = client.open(fill_in(rule, values_for(league_id)), method=method)
            made_up = client.open(fill_in(rule, {**values_for(league_id), "league_id": 999}), method=method)
            if outsider is None:
                fine = real.status_code == made_up.status_code == 302 and "/login" in real.location
            else:
                fine = real.status_code == made_up.status_code == 404 and real.data == made_up.data
            if not fine or b"Secret" in real.data:
                problems.append(f"{method} {rule.rule} as {outsider}: {real.status_code}")
    return problems


def leaks_and_crashes(app, league_id, user_id, items_of=None, method="GET"):
    """Every address of his own league, opened by a member. items_of=3 puts league 3's trades, teams and so on in
    the addresses. No page may crash or show the secret word of a league he is not in."""
    client, problems = app.test_client(), []
    sign_in(client, user_id)
    mine = {row["league_id"] for row in db.query("SELECT league_id FROM league_members WHERE user_id = ?", (user_id,))}
    values = {**values_for(items_of or league_id), "league_id": league_id}
    for rule, a_method in pages(app):
        if a_method != method or rule.endpoint in ("auth.logout", "auth.change_password"):
            continue
        answer = client.open(fill_in(rule, values), method=method)
        shown = {int(number) for number in re.findall(r"Secret(\d)", answer.get_data(as_text=True))}
        if answer.status_code >= 500 or shown - mine:
            problems.append(f"{method} {rule.rule} as {user_id}: {answer.status_code}, shows leagues {sorted(shown)}")
    return problems


def everything_in(league_id):
    """All rows of a league, to compare before and after."""
    tables = sorted(league_tables())
    return {table: [tuple(row) for row in db.query(f"SELECT * FROM {table} WHERE league_id = ?", (league_id,))]
            for table in tables}
