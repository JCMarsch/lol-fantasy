"""Small tools for the tests of the new engines: a site with three leagues, and short ways to fill it.

League 1 is the imported 2026 season, finished and read-only. Leagues 2 and 3 play the same 2027
competition with the same pro players, so a mix-up between leagues shows.
Fantasy teams of league 2 are 200 and 201, of league 3 300 and 301.
"""

import ast
import json
import re
import shutil

from database import connection as db
from scripts import migrate_2026
from services import rosters, rules
from tests import season_2026

NOW = "2027-04-01T10:00:00Z"
SLOTS = rules.make()["season"]["roster"]


# ── Building the files. conftest.py does this once and gives each test its own copy ──

def write_old_season(folder):
    season_2026.write(str(folder / "old.db"), str(folder / "draft_state.json"))


def copy_database(source, target):
    """Copy a database that nobody has open, with its -wal file if there is one."""
    for ending in ("", "-wal"):
        if (source.parent / (source.name + ending)).exists():
            shutil.copy(str(source) + ending, str(target) + ending)


def migrate(folder, new_name="new.db", **options):
    """Run the migration on folder/old.db. Returns (path of the backup, notes)."""
    options.setdefault("draft_path", str(folder / "draft_state.json"))
    return migrate_2026.migrate(str(folder / "old.db"), str(folder / new_name),
                                backup_dir=str(folder / "backups"), **options)


def build_site(folder):
    """The migrated league 1, plus leagues 2 and 3. DATABASE_PATH has to point at folder/new.db already."""
    migrate(folder)
    db.query("""INSERT INTO competitions (id, code, year, split, name, region, time_zone)
                VALUES (2, 'LCK', 2027, 'Rounds 1-2', 'LCK 2027 Rounds 1-2', 'Korea', 'Asia/Seoul')""")
    db.query("""INSERT INTO competition_teams (competition_id, pro_team_id)
                SELECT 2, pro_team_id FROM competition_teams WHERE competition_id = 1""")
    db.query("""INSERT INTO competition_players (competition_id, player_id, pro_team_id, role)
                SELECT 2, player_id, pro_team_id, role FROM competition_players WHERE competition_id = 1""")
    make_league(2, users=(2, 3))
    make_league(3, users=(4, 5))


def make_league(league_id, users, **changes):
    """An active league with four weeks from Monday 5 April 2027. The first user is the commissioner."""
    db.query("INSERT INTO leagues (id, name, season_label, max_teams, created_at) VALUES (?, ?, '2027', 8, ?)",
             (league_id, f"League{league_id}", NOW))
    db.query("INSERT INTO league_competitions (league_id, competition_id, position) VALUES (?, 2, 1)", (league_id,))
    set_rules(league_id, rules.make("Like 2026", **changes))
    for i, user_id in enumerate(users):
        team_id = league_id * 100 + i
        db.query("INSERT INTO fantasy_teams (id, league_id, name, waiver_rank) VALUES (?, ?, ?, ?)",
                 (team_id, league_id, f"Secret{league_id}-{i}", i + 1))
        db.query("INSERT INTO league_members (league_id, user_id, role, fantasy_team_id, joined_at) VALUES (?, ?, ?, ?, ?)",
                 (league_id, user_id, "commissioner" if i == 0 else "manager", team_id, NOW))
    for number, (first, last) in enumerate([("2027-04-05", "2027-04-11"), ("2027-04-12", "2027-04-18"),
                                            ("2027-04-19", "2027-04-25"), ("2027-04-26", "2027-05-02")], 1):
        db.query("INSERT INTO fantasy_weeks (league_id, week_no, label, starts_on, ends_on) VALUES (?, ?, ?, ?, ?)",
                 (league_id, number, f"Week {number}", first, last))
    db.query("UPDATE leagues SET status = 'active' WHERE id = ?", (league_id,))


def set_rules(league_id, new_rules):
    """Straight into the table, without the checks of rules.change()."""
    db.query("DELETE FROM league_rules WHERE league_id = ?", (league_id,))
    db.query("INSERT INTO league_rules (league_id, applies_from, rules_json) VALUES (?, '0001-01-01', ?)",
             (league_id, json.dumps(new_rules)))


# ── Names instead of ids ─────────────────────────────────────────────────────

def pid(name):
    return db.one("SELECT id FROM players WHERE name = ?", (name,))["id"]


def tid(name):
    return db.one("SELECT id FROM pro_teams WHERE name = ?", (name,))["id"]


def player(name):
    """The item that rosters.change() wants."""
    return ("player", pid(name))


def pro_team(name):
    return ("team", tid(name))


def roster(league_id, team_id, day="2027-04-05", **who):
    """roster(2, 200, Mid="Chovy", Team="Gen.G") puts them on the team from that day."""
    items = [pro_team(name) if slot == "Team" else player(name) for slot, name in who.items()]
    rosters.change(league_id, SLOTS, {team_id: ([], items)}, day, "draft")


def swap(league_id, team_id, leaving, arriving, day, how="add"):
    """One team, one player out, one player in."""
    rosters.change(league_id, SLOTS, {team_id: ([player(leaving)], [player(arriving)])}, day, how)


def trade(league_id, team_a, name_a, team_b, name_b, day):
    changes = {team_a: ([player(name_a)], [player(name_b)]), team_b: ([player(name_b)], [player(name_a)])}
    rosters.change(league_id, SLOTS, changes, day, "trade")


def names(league_id, team_id, day):
    """{slot: player name} on that day. Pro teams are left out."""
    return {spot["slot"]: db.one("SELECT name FROM players WHERE id = ?", (spot["player_id"],))["name"]
            for spot in rosters.on_day(league_id, day) if spot["fantasy_team_id"] == team_id and spot["player_id"]}


# ── Pro matches ──────────────────────────────────────────────────────────────

def fixture(day, hour=8, competition=2, stage=""):
    """A series that still has to be played. Returns its id."""
    db.query("""INSERT INTO pro_series (competition_id, team_a_id, team_b_id, starts_at, match_date, stage)
                VALUES (?, ?, ?, ?, ?, ?)""",
             (competition, tid("Gen.G"), tid("T1"), f"{day}T{hour:02d}:00:00Z", day, stage))
    return db.one("SELECT MAX(id) AS id FROM pro_series")["id"]


def series(day, team_a, team_b, games, best_of=3, competition=2):
    """A finished series with statistics of team_a. games = [{player: (kills, deaths, assists, cs, win)}, ...],
    one dict per game. Returns its id."""
    db.query("""INSERT INTO pro_series (competition_id, team_a_id, team_b_id, best_of, match_date, state)
                VALUES (?, ?, ?, ?, ?, 'finished')""", (competition, tid(team_a), tid(team_b), best_of, day))
    series_id = db.one("SELECT MAX(id) AS id FROM pro_series")["id"]
    for game_no, lines in enumerate(games, 1):
        add_game(series_id, game_no, team_a, lines)
        won = next(iter(lines.values()))[4]
        db.query("UPDATE pro_series SET wins_a = wins_a + ?, wins_b = wins_b + ? WHERE id = ?", (won, 1 - won, series_id))
    return series_id


def add_game(series_id, game_no, team_name, lines):
    """The statistics of one game. It does not touch the result of the series."""
    db.query("INSERT INTO pro_games (series_id, game_no, source, source_game_id) VALUES (?, ?, 'test', ?)",
             (series_id, game_no, f"{series_id}-{game_no}"))
    game_id = db.one("SELECT MAX(id) AS id FROM pro_games")["id"]
    for name, (kills, deaths, assists, cs, win) in lines.items():
        db.query("""INSERT INTO player_games (game_id, player_id, pro_team_id, kills, deaths, assists, cs, win)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)""", (game_id, pid(name), tid(team_name), kills, deaths, assists, cs, win))
    db.query("INSERT INTO team_games (game_id, pro_team_id, win, deaths, barons, dragons) VALUES (?, ?, ?, 3, 1, 2)",
             (game_id, tid(team_name), win))


# ── The check that reads the code ────────────────────────────────────────────

def league_tables():
    """Every table and view with a league_id. (`leagues` itself has none, and messages belong to a person.)"""
    rows = db.query("SELECT name, sql FROM sqlite_master WHERE type IN ('table', 'view')")
    return {row["name"] for row in rows if re.search(r"\bleague_id\b", row["sql"])
            and row["name"] not in ("leagues", "notifications", "job_runs")}


def unsafe_sql(source, tables):
    """SQL in a piece of Python that reads or changes a league table without `league_id = ?` in its
    WHERE or ON, or with a bare OR that could get round it.

    Work that is meant for every league says so in the SQL: `-- all leagues`.
    This is a safety net, not a proof: it cannot see whether the right league was passed in.
    """
    return [text[:80] for text in _texts(source) if _is_unsafe(text, tables)]


def _texts(source):
    """All strings in the code. The {parts} of an f-string become an x."""
    inside_f_string = set()
    for node in ast.walk(ast.parse(source)):
        if id(node) in inside_f_string:
            continue
        if isinstance(node, ast.JoinedStr):
            inside_f_string |= {id(part) for part in node.values}
            yield "".join(part.value if isinstance(part, ast.Constant) else "x" for part in node.values)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.value


def _is_unsafe(text, tables):
    if "-- all leagues" in text or not re.match(r"\s*(SELECT|INSERT|UPDATE|DELETE|WITH)\b", text):
        return False
    if not set(re.findall(r"\b(?:FROM|JOIN|INTO|UPDATE)\s+(\w+)", text)) & tables:
        return False
    if re.match(r"\s*INSERT INTO \w+\s*(\(.*?\))?\s*VALUES", text, re.S):
        return False                                     # the database checks the links of a new row
    names_league = re.search(r"\b(WHERE|AND|ON)\s+(\w+\.)?league_id\s*=\s*\?", text)
    without_brackets = re.sub(r"\([^()]*\)", "", re.sub(r"\([^()]*\)", "", text))     # an OR in brackets is fine
    return not names_league or bool(re.search(r"\bOR\b", without_brackets))
