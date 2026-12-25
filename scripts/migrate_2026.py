"""Move the 2026 season, one league in the old database, into the new database as league 1, read-only.

    python scripts/migrate_2026.py OLD.db NEW.db --draft draft_state.json --champion "Team name"

Run it by hand, on your own computer, on a DOWNLOADED copy. (The download is a zip with
lol_fantasy.db and draft_state.json in it. Unpack it first.) Read what it prints, then upload NEW.db.
It is never part of a deploy: the website only checks that its database is there.

It never writes to OLD.db. It:
  1. copies OLD.db and the draft file to a backup folder and proves that the copy is identical;
  2. builds a brand new file from that copy, NEW.db.partial, in one transaction;
  3. compares the two;
  4. only then renames NEW.db.partial to NEW.db.
If anything fails there is no NEW.db, and the old app still runs on OLD.db.
"""

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

# Lets this file find `services` and `database` when it is started from any folder.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import clock  # noqa: E402
from database import connection  # noqa: E402
from services import rules  # noqa: E402

LCK_ON_LOLESPORTS = "98767991310872058"


class MigrationError(Exception):
    """str(error) is a sentence for the person who runs the script."""


# ── 1. Backup ────────────────────────────────────────────────────────────────

def fingerprint(conn):
    """{table: (number of rows, hash of every row)}. Same answer = same data."""
    out = {}
    tables = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")
    for (table,) in tables.fetchall():
        rows = sorted(repr(tuple(row)) for row in conn.execute(f'SELECT * FROM "{table}"'))
        out[table] = (len(rows), hashlib.sha256("\n".join(rows).encode()).hexdigest())
    return out


def open_read_only(path):
    """A connection that cannot write. The path goes in as an address, so spaces and Windows paths work too."""
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)


def make_backup(old_path, draft_path, backup_dir):
    """Copy the old database and the draft file. Returns the path of the database copy."""
    if not os.path.exists(old_path):
        raise MigrationError(f"No database at {old_path}")
    os.makedirs(backup_dir, exist_ok=True)
    stamp = clock.now_utc().strftime("%Y%m%dT%H%M%SZ")
    copy_path = os.path.join(backup_dir, f"lol_fantasy-before-multi-league-{stamp}.db")

    source = open_read_only(old_path)
    copy = sqlite3.connect(copy_path)
    try:
        source.backup(copy)                              # also copies changes that are still in the -wal file
        health = copy.execute("PRAGMA integrity_check").fetchone()[0]
        if health != "ok" or fingerprint(source) != fingerprint(copy):
            raise MigrationError(f"The backup does not match the original ({health}). "
                                 "Is the old app still running? Stop it and try again.")
        copy.execute("PRAGMA journal_mode = DELETE")     # one self-contained file
    finally:
        source.close()
        copy.close()

    if draft_path and os.path.exists(draft_path):
        shutil.copy(draft_path, os.path.join(backup_dir, f"draft_state-{stamp}.json"))
    return copy_path


def read_draft_file(path, notes):
    """The draft as a dict, or None. A missing or damaged file does not stop the migration."""
    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as f:
            draft_state = json.load(f)
        if isinstance(draft_state, dict):
            return draft_state
        notes.append(f"{path} is not a draft file. Carried on without it.")
    except FileNotFoundError:
        notes.append(f"There is no draft file at {path}. Carried on without it.")
    except ValueError:
        notes.append(f"The draft file {path} is damaged. Carried on without it.")
    return None


# ── 2. Build ─────────────────────────────────────────────────────────────────

def build(old, new, draft_state, champion, notes):
    """Fill `new` from `old`. Adds to `notes` whatever a person should look at.
    Returns {old calendar week: new week number}."""
    now = clock.now_utc().strftime("%Y-%m-%dT%H:%M:%SZ")
    year = schedule_year(old)

    copy_users(old, new, now, notes)
    team = copy_pro_teams(old, new, notes)               # {name of the pro team: its new id}
    player = copy_players(old, new, notes)               # {name of the player: his id}
    copy_competition(old, new, year, now, team, notes)
    copy_games(old, new, team, player, notes)
    called = copy_league(old, new, year, now, notes)     # {fantasy team id: its name}
    week_no = copy_weeks(old, new, year)
    copy_matchups(old, new, week_no, notes)
    held = copy_scores(old, new, team, player, notes)
    copy_rosters(old, new, team, player, held, draft_state, notes)
    copy_waivers(old, new, team)
    copy_trades(old, new, team, now)
    copy_draft(old, new, team, player, draft_state, notes)
    finish(new, called, champion, now, notes)
    return week_no


def to_utc(text):
    """Any old timestamp -> 2026-04-07T22:00:00Z."""
    if not text:
        return None
    moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def day_after(day, days=1):
    return str(date.fromisoformat(day) + timedelta(days=days))


def week_dates(year, week):
    """Monday and Sunday of a calendar week. Weeks after the last one of a year run on into the next."""
    monday = date.fromisocalendar(year, 1, 1) + timedelta(weeks=week - 1)
    return str(monday), str(monday + timedelta(days=6))


def schedule_year(old):
    """The old week numbers have no year. Take the year that puts most scored days inside the schedule."""
    weeks = [row[0] for row in old.execute("SELECT week_number FROM matchups UNION SELECT week_number FROM week_scores")]
    days = [row[0] for row in old.execute("SELECT DISTINCT date FROM fantasy_scores")]
    if not days:
        return clock.today_utc().year
    if not weeks:
        return date.fromisoformat(max(days)).isocalendar()[0]

    def days_inside(year):
        spans = [week_dates(year, week) for week in weeks]
        return sum(any(first <= day <= last for first, last in spans) for day in days)

    first_year = int(min(days)[:4])
    return max((first_year + 1, first_year, first_year - 1), key=days_inside)


# People and pro data ........................................................

def copy_users(old, new, now, notes):
    """Ids stay the same, and so do the passwords."""
    taken = set()
    for user in old.execute("SELECT * FROM users ORDER BY id").fetchall():
        name = user["username"]
        if name.lower() in taken:                        # the new login ignores capitals, so 'alexx' and 'Alexx' clash
            name = f"{name}-{user['id']}"
            notes.append(f"Two logins differ only by capitals. {user['username']!r} (id {user['id']}) is now {name!r}. "
                         "Tell them; the password is the same.")
        taken.add(name.lower())
        team = old.execute("SELECT email FROM fantasy_teams WHERE id = ?", (user["fantasy_team_id"],)).fetchone()
        new.execute("""INSERT INTO users (id, username, password_hash, display_name, email, is_site_admin, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (user["id"], name, user["password_hash"], user["username"],
                     team["email"] if team else None, int(bool(user["is_admin"])), now))


def add_spelling(new, table, column, name, number, notes):
    """Remember how the old app wrote this name. The new app ignores capitals here, so 'Gen.G' and
    'GEN.G' cannot both be listed: the first one is."""
    added = new.execute(f"INSERT OR IGNORE INTO {table} (source, name, {column}) VALUES ('legacy', ?, ?)", (name, number))
    if added.rowcount == 0:
        notes.append(f"{name!r} is in the old data twice, with different capitals. Both are kept. Merge them if they are the same.")


def copy_pro_teams(old, new, notes):
    """Every name that appears anywhere. Two names for one team can be merged later on the site."""
    names = [row[0] for row in old.execute("""
        SELECT team_name FROM players
        UNION SELECT team_name      FROM game_results
        UNION SELECT opponent_name  FROM game_results
        UNION SELECT team_pick      FROM draft_picks
        UNION SELECT team_pick      FROM waivers
        UNION SELECT team_pick      FROM waiver_claims
        UNION SELECT drop_team_pick FROM waiver_claims
        UNION SELECT team_pick      FROM trade_players
        UNION SELECT player_name    FROM fantasy_scores WHERE slot = 'Team'""") if row[0]]
    logos = dict(old.execute("SELECT team_name, logo_url FROM team_logos").fetchall())
    team = {}
    for number, name in enumerate(sorted(names), 1):
        team[name] = number
        new.execute("INSERT INTO pro_teams (id, name, short_name, logo_url) VALUES (?, ?, ?, ?)",
                    (number, name, name, logos.get(name)))
        add_spelling(new, "pro_team_names", "pro_team_id", name, number, notes)
    return team


def copy_players(old, new, notes):
    """Players keep their ids. Names that appear only in results get a new one."""
    player = {}
    for row in old.execute("SELECT * FROM players ORDER BY id"):
        player[row["player_name"]] = row["id"]
        new.execute("INSERT INTO players (id, name, image_url) VALUES (?, ?, ?)",
                    (row["id"], row["player_name"], row["image_url"]))
    in_results = old.execute("""
        SELECT player_name FROM game_results WHERE player_name <> team_name
        UNION SELECT player_name FROM fantasy_scores WHERE slot <> 'Team'""").fetchall()
    for (name,) in in_results:
        if name and name not in player:
            player[name] = new.execute("INSERT INTO players (name) VALUES (?)", (name,)).lastrowid
            notes.append(f"Player {name!r} was in the results but not in the players table. Added.")
    for name, number in player.items():
        add_spelling(new, "player_names", "player_id", name, number, notes)
    return player


def copy_competition(old, new, year, now, team, notes):
    """One competition for the whole of 2026, because the old database has no splits."""
    first, last = old.execute("SELECT MIN(date), MAX(date) FROM game_results").fetchone()
    new.execute("""INSERT INTO competitions (id, code, year, split, name, region, time_zone, starts_on, ends_on,
                                             dates_confirmed, lolesports_league_id, is_open)
                   VALUES (1, 'LCK', ?, 'All', ?, 'Korea', 'Asia/Seoul', ?, ?, 1, ?, 0)""",
                (year, f"LCK {year}", first, last, LCK_ON_LOLESPORTS))
    new.execute("""INSERT INTO competition_sources (source, source_key, competition_id, last_seen_at)
                   VALUES ('legacy', ?, 1, ?)""", (f"LCK {year}", now))
    for number in team.values():
        new.execute("INSERT INTO competition_teams (competition_id, pro_team_id) VALUES (1, ?)", (number,))
    for row in old.execute("SELECT * FROM players ORDER BY id"):
        if row["team_name"] and row["role"] in rules.ROLES:
            new.execute("INSERT INTO competition_players (competition_id, player_id, pro_team_id, role) VALUES (1, ?, ?, ?)",
                        (row["id"], team[row["team_name"]], row["role"]))
        else:
            notes.append(f"Player {row['player_name']!r} has no team or role in the old data. "
                         f"Kept, but not listed as an LCK {year} player.")


def copy_games(old, new, team, player, notes):
    """The old table has one row per player and one per team in each game. A series is not stored
    there: it is all the games of the same two teams on the same day."""
    games = {}
    for row in old.execute("SELECT * FROM game_results ORDER BY date, base_game_id, id"):
        games.setdefault((row["date"], row["base_game_id"] or row["game_id"]), []).append(row)

    # Rows that cannot be placed in a series, for example results typed into the old admin page, which
    # have no opponent. verify() reads this list, so it is kept beside the old data. (A temporary
    # table lives in memory, not in the file.)
    old.execute("CREATE TEMP TABLE left_out (id INTEGER)")
    series = {}                                          # (day, team, team) -> [series id, games so far]
    for (day, game_name), rows in games.items():
        names = {row["team_name"] for row in rows} | {row["opponent_name"] for row in rows if row["opponent_name"]}
        if len(names) != 2:
            for row in rows:
                old.execute("INSERT INTO left_out VALUES (?)", (row["id"],))
                notes.append(f"The result of {row['player_name']} on {day} has no two known teams. It was left out of "
                             "the pro results. Fantasy scores are not affected.")
            continue
        a, b = sorted(team[name] for name in names)
        if (day, a, b) not in series:
            series_id = new.execute("""INSERT INTO pro_series (competition_id, team_a_id, team_b_id, match_date, state)
                                       VALUES (1, ?, ?, ?, 'finished')""", (a, b, day)).lastrowid
            series[day, a, b] = [series_id, 0]
        entry = series[day, a, b]
        entry[1] += 1
        game_id = new.execute("INSERT INTO pro_games (series_id, game_no, source, source_game_id) VALUES (?, ?, 'legacy', ?)",
                              (entry[0], entry[1], game_name)).lastrowid
        copy_one_game(new, game_id, rows, team, player)
    set_series_results(new)


def copy_one_game(new, game_id, rows, team, player):
    people = [row for row in rows if row["player_name"] != row["team_name"]]
    team_rows = [row for row in rows if row["player_name"] == row["team_name"]]
    for row in people:
        new.execute("""INSERT INTO player_games (game_id, player_id, pro_team_id, champion, kills, deaths, assists, cs, win)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (game_id, player[row["player_name"]], team[row["team_name"]], row["champion"] or "",
                     row["kills"], row["deaths"], row["assists"], row["cs"], int(bool(row["win"]))))
    for row in team_rows:
        deaths = [p["deaths"] for p in people if p["team_name"] == row["team_name"]]
        deaths = None if None in deaths else sum(deaths)     # one blank, and the total is not known
        new.execute("""INSERT INTO team_games (game_id, pro_team_id, win, deaths, barons, dragons)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (game_id, team[row["team_name"]], int(bool(row["win"])), deaths, row["barons"], row["dragons"]))


def set_series_results(new):
    for side in ("a", "b"):
        new.execute(f"""UPDATE pro_series SET wins_{side} = (
                            SELECT COUNT(*) FROM pro_games g JOIN team_games t ON t.game_id = g.id
                            WHERE g.series_id = pro_series.id AND t.pro_team_id = pro_series.team_{side}_id AND t.win = 1)""")
    new.execute("UPDATE pro_series SET best_of = CASE WHEN MAX(wins_a, wins_b) >= 3 THEN 5 ELSE 3 END")


# League 1 ...................................................................

def rules_from(settings):
    """The 2026 rules in the new format, checked by the code that also checks the commissioner's form."""
    def number(key, default):
        try:
            return float(settings[key])
        except (KeyError, TypeError, ValueError):
            return float(default)

    # limits=False: this is history. What was played is kept, even if the new form would refuse the number.
    return rules.make(
        "Like 2026", limits=False,
        scoring={
            "kill": number("kill_pts", 3), "death": number("death_pts", -1), "assist": number("assist_pts", 1.5),
            "cs_per_10": number("cs_per_10_pts", 0.5), "win": number("win_bonus_pts", 2),
            "pro_win": number("team_win_pts", 5), "baron": number("baron_pts", 1), "dragon": number("dragon_pts", 1),
            "sweep_bo5": number("clean_sweep_pts", 3), "deathless_game": number("perfect_game_pts", 5),
        },
        waivers={"mode": "rolling", "hours": int(number("waiver_window_hours", 24))})


def copy_league(old, new, year, now, notes):
    """The league, its rules, teams and members. Returns {fantasy team id: name}."""
    teams = old.execute("SELECT * FROM fantasy_teams ORDER BY id").fetchall()
    settings = dict(old.execute("SELECT key, value FROM league_settings").fetchall())
    waiver_rank = dict(old.execute("SELECT fantasy_team_id, priority_rank FROM waiver_priority").fetchall())
    new.execute("""INSERT INTO leagues (id, name, season_label, status, max_teams, created_at)
                   VALUES (1, ?, ?, 'setup', ?, ?)""", (f"LCK {year}", f"LCK {year}", max(2, len(teams)), now))
    new.execute("INSERT INTO league_competitions (league_id, competition_id, position) VALUES (1, 1, 1)")
    new.execute("INSERT INTO league_rules (league_id, applies_from, rules_json) VALUES (1, '0001-01-01', ?)",
                (json.dumps(rules_from(settings)),))

    called, used = {}, set()
    for team in teams:
        name = (team["team_name"] or "").strip()[:40] or f"Team {team['id']}"
        if name.lower() in used:
            name = f"{name[:34]}-{team['id']}"
        used.add(name.lower())
        called[team["id"]] = name
        if name != team["team_name"]:
            notes.append(f"Fantasy team {team['id']} was called {team['team_name']!r}. It is now {name!r}.")
        new.execute("INSERT INTO fantasy_teams (id, league_id, name, waiver_rank) VALUES (?, 1, ?, ?)",
                    (team["id"], name, waiver_rank.get(team["id"])))
    for user in old.execute("SELECT * FROM users ORDER BY id"):
        new.execute("""INSERT INTO league_members (league_id, user_id, role, fantasy_team_id, joined_at)
                       VALUES (1, ?, ?, ?, ?)""",
                    (user["id"], "commissioner" if user["is_admin"] else "manager", user["fantasy_team_id"], now))
    return called


def copy_weeks(old, new, year):
    """The old calendar weeks 14, 15, ... become weeks 1 to N with real dates."""
    week_no = {}
    for week in old.execute("""SELECT week_number, SUM(match_type = 'regular') AS regular, MIN(status = 'completed') AS done
                               FROM matchups GROUP BY week_number ORDER BY week_number"""):
        number = len(week_no) + 1
        week_no[week["week_number"]] = number
        first, last = week_dates(year, week["week_number"])
        new.execute("""INSERT INTO fantasy_weeks (league_id, week_no, label, kind, starts_on, ends_on, finalised_at)
                       VALUES (1, ?, ?, ?, ?, ?, ?)""",
                    (number, f"Week {number}", "regular" if week["regular"] else "playoff", first, last,
                     f"{last}T23:59:00Z" if week["done"] else None))
    return week_no


def copy_matchups(old, new, week_no, notes):
    unplayed = 0
    for m in old.execute("SELECT * FROM matchups ORDER BY id"):
        done = m["status"] == "completed"
        winner = m["winner_team_id"]
        if m["match_type"] == "playoff" and not winner:
            winner = m["home_team_id"]                   # the tie rule of 2026
        if not done:
            unplayed += 1
        new.execute("""INSERT INTO matchups (id, league_id, week_no, kind, home_team_id, away_team_id, home_points,
                                             away_points, winner_team_id, is_final, bracket, round_no)
                       VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (m["id"], week_no[m["week_number"]], m["match_type"], m["home_team_id"], m["away_team_id"],
                     m["home_points"] if done else None, m["away_points"] if done else None,
                     winner if done else None, int(done), m["bracket"], m["playoff_round"]))
    if unplayed:
        notes.append(f"{unplayed} matchup(s) were never finished in the old app. They are kept, without a result.")


# Scores and rosters .........................................................

def copy_scores(old, new, team, player, notes):
    """Daily scores, copied exactly. Two rows for one slot on one day are added up, as the old table did.

    Returns who held each slot on each scored day:
        {(fantasy team, slot): [(day, player id, pro team id), ...]}
    """
    held = {}
    for s in old.execute("""SELECT date, fantasy_team_id, slot, MAX(player_name) AS name, SUM(points) AS points, COUNT(*) AS n
                            FROM fantasy_scores WHERE player_name <> ''
                            GROUP BY date, fantasy_team_id, slot ORDER BY date"""):
        if s["n"] > 1:
            notes.append(f"{s['n']} score rows for team {s['fantasy_team_id']} {s['slot']} on {s['date']} were added together.")
        player_id = None if s["slot"] == "Team" else player[s["name"]]
        pro_team_id = team[s["name"]] if s["slot"] == "Team" else None
        new.execute("""INSERT INTO scores (league_id, match_date, fantasy_team_id, slot, player_id, pro_team_id, games, points)
                       VALUES (1, ?, ?, ?, ?, ?, ?, ?)""",
                    (s["date"], s["fantasy_team_id"], s["slot"], player_id, pro_team_id,
                     games_that_day(new, s["date"], player_id, pro_team_id), s["points"]))
        held.setdefault((s["fantasy_team_id"], s["slot"]), []).append((s["date"], player_id, pro_team_id))
    return held


def games_that_day(new, day, player_id, pro_team_id):
    if player_id:
        table, column, number = "player_games", "player_id", player_id
    else:
        table, column, number = "team_games", "pro_team_id", pro_team_id
    return new.execute(f"""SELECT COUNT(*) FROM {table} x
                           JOIN pro_games g ON g.id = x.game_id JOIN pro_series s ON s.id = g.series_id
                           WHERE x.{column} = ? AND s.match_date = ?""", (number, day)).fetchone()[0]


def copy_rosters(old, new, team, player, held, draft_state, notes):
    """Who held what: first from the scored days, then the rosters as they stood at the end."""
    name_of = {("player", number): name for name, number in player.items()}
    name_of.update({("team", number): name for name, number in team.items()})

    def name(player_id, pro_team_id):
        return name_of["player", player_id] if player_id else name_of["team", pro_team_id]

    days_of = {}                                         # (player, pro team) -> [(day, fantasy team, slot)]
    for (fantasy_team, slot), rows in held.items():
        for day, player_id, pro_team_id in rows:
            days_of.setdefault((player_id, pro_team_id), []).append((day, fantasy_team, slot))
    note_shared_days(days_of, name, notes)

    at_the_end = {(row["fantasy_team_id"], row["slot"]): (row["player_id"], team.get(row["team_pick"]))
                  for row in old.execute("SELECT * FROM draft_picks")}
    last_day = old.execute("SELECT MAX(date) FROM game_results").fetchone()[0] or str(clock.today_utc())
    role = {row["id"]: row["role"] for row in old.execute("SELECT id, role FROM players")}
    how = how_he_came(old, draft_state)

    # Where two teams scored with the same player on one day, both are kept, because both counted.
    # The new database refuses that, so for this import of history the rule is lifted and then put back.
    guard = new.execute("SELECT sql FROM sqlite_master WHERE name = 'one_owner_any_day_insert'").fetchone()[0]
    new.execute("DROP TRIGGER one_owner_any_day_insert")
    owned = set()                                        # everybody who has an owner at the end
    for key in sorted(set(held) | set(at_the_end)):
        fantasy_team, slot = key
        spells = spells_of_slot(key, held.get(key, []), days_of)
        final = at_the_end.get(key, (None, None))
        if final != (None, None):
            if final in owned:
                notes.append(f"{name(*final)} is on two rosters in the old data. The second one is recorded as ended.")
            else:
                owned.add(final)
                add_final_holder(spells, final, last_day)
        for first, last, player_id, pro_team_id in spells:
            new.execute("""INSERT INTO roster_spots (league_id, fantasy_team_id, slot, player_id, pro_team_id, role,
                                                     from_date, to_date, how)
                           VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (fantasy_team, slot, player_id, pro_team_id, role_in(slot, role.get(player_id)),
                         first, last, how(fantasy_team, name(player_id, pro_team_id))))
    new.execute(guard)


def note_shared_days(days_of, name, notes):
    for (player_id, pro_team_id), rows in sorted(days_of.items(), key=str):
        for day, times in Counter(day for day, _, _ in rows).items():
            if times > 1:
                notes.append(f"{name(player_id, pro_team_id)} scored for two teams on {day}. "
                             "Both are kept, because both counted.")


def role_in(slot, role):
    """His role. If the old data does not know it, the slot says enough."""
    if slot == "Team":
        return "Team"
    if role in rules.ROLES:
        return role
    return slot if slot in rules.ROLES else "Mid"


def spells_of_slot(key, scored_days, days_of):
    """Turn scored days into spells: [[first day, last day, player id, pro team id], ...]

    We only know the days that were scored. A spell lasts until the day before the next one starts,
    or until the day before another team had the same player, if that was sooner.
    """
    spells = []
    for day, player_id, pro_team_id in sorted(scored_days, key=lambda row: row[0]):
        if spells and spells[-1][2:] == [player_id, pro_team_id]:
            spells[-1][1] = day
        else:
            spells.append([day, day, player_id, pro_team_id])
    for spell, following in zip(spells, spells[1:]):
        first_day, last_scored_day, player_id, pro_team_id = spell
        spell[1] = day_after(following[0], -1)
        elsewhere = [day for day, fantasy_team, slot in days_of[player_id, pro_team_id]
                     if day > first_day and (fantasy_team, slot) != key]
        if elsewhere and min(elsewhere) <= spell[1]:
            spell[1] = max(last_scored_day, day_after(min(elsewhere), -1))
    return spells


def add_final_holder(spells, final, last_day):
    """The holder at the end has an open spell: it has no last day."""
    if spells and spells[-1][2:] == list(final):
        spells[-1][1] = None
    else:
        start = day_after(spells[-1][1]) if spells else last_day
        spells.append([start, None, *final])


def how_he_came(old, draft_state):
    """Returns a function (fantasy team, name) -> 'trade', 'draft' or 'claim'."""
    drafted = {(pick.get("team_id"), pick.get("player")) for pick in (draft_state or {}).get("picks", [])}
    traded = set()
    for row in old.execute("""
            SELECT CASE WHEN tp.direction = 'offered' THEN t.receiving_team_id ELSE t.offering_team_id END AS new_owner,
                   COALESCE(p.player_name, tp.team_pick) AS name
            FROM trades t JOIN trade_players tp ON tp.trade_id = t.id LEFT JOIN players p ON p.id = tp.player_id
            WHERE t.status = 'completed'"""):
        traded.add((row["new_owner"], row["name"]))

    def how(fantasy_team, name):
        if (fantasy_team, name) in traded:
            return "trade"
        return "draft" if (fantasy_team, name) in drafted else "claim"
    return how


# Moves, trades and the draft ................................................

def copy_waivers(old, new, team):
    """Drops and claims, for the history page."""
    for w in old.execute("SELECT * FROM waivers ORDER BY id"):
        dropped_at, pro_team_id = to_utc(w["date_dropped"]), team.get(w["team_pick"])
        new.execute("""INSERT INTO waivers (id, league_id, player_id, pro_team_id, dropped_by_team_id, dropped_at, clears_at, status)
                       VALUES (?, 1, ?, ?, ?, ?, ?, ?)""",
                    (w["id"], w["player_id"], pro_team_id, w["dropped_by_team_id"], dropped_at, to_utc(w["expires_at"]),
                     "claimed" if w["status"] == "claimed" else "cleared"))
        new.execute("""INSERT INTO roster_moves (league_id, fantasy_team_id, kind, drop_player_id, drop_pro_team_id,
                                                 status, submitted_at, resolved_at)
                       VALUES (1, ?, 'drop', ?, ?, 'done', ?, ?)""",
                    (w["dropped_by_team_id"], w["player_id"], pro_team_id, dropped_at, dropped_at))
    for c in old.execute("SELECT * FROM waiver_claims ORDER BY id"):
        status = {"successful": "done", "pending": "cancelled"}.get(c["status"], "failed")
        submitted_at = to_utc(c["submitted_at"])
        new.execute("""INSERT INTO roster_moves (league_id, fantasy_team_id, kind, add_player_id, add_pro_team_id,
                                                 drop_player_id, drop_pro_team_id, status, reason, submitted_at, resolved_at)
                       VALUES (1, ?, 'add', ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (c["claiming_team_id"], c["player_id"], team.get(c["team_pick"]), c["drop_player_id"],
                     team.get(c["drop_team_pick"]), status, "Season ended" if status == "cancelled" else None,
                     submitted_at, submitted_at))


def copy_trades(old, new, team, now):
    new_status = {"completed": "completed", "vetoed": "vetoed", "rejected": "declined", "pending": "withdrawn"}
    for t in old.execute("SELECT * FROM trades ORDER BY id"):
        was_open = t["status"] in ("pending", "accepted")
        new.execute("""INSERT INTO trades (id, league_id, from_team_id, to_team_id, status, offered_at, resolved_at, reason)
                       VALUES (?, 1, ?, ?, ?, ?, ?, ?)""",
                    (t["id"], t["offering_team_id"], t["receiving_team_id"], new_status.get(t["status"], "failed"),
                     to_utc(t["offered_at"]), to_utc(t["resolved_at"]) or now,
                     "Season ended before it went through" if was_open else None))
        for item in old.execute("SELECT * FROM trade_players WHERE trade_id = ?", (t["id"],)):
            giver = t["offering_team_id"] if item["direction"] == "offered" else t["receiving_team_id"]
            # OR IGNORE: the same player listed twice in one trade is kept once.
            new.execute("""INSERT OR IGNORE INTO trade_items (league_id, trade_id, giver_id, player_id, pro_team_id)
                           VALUES (1, ?, ?, ?, ?)""", (t["id"], giver, item["player_id"], team.get(item["team_pick"])))
    for vote in old.execute("SELECT * FROM trade_votes"):
        new.execute("INSERT INTO trade_votes (league_id, trade_id, fantasy_team_id, veto) VALUES (1, ?, ?, ?)",
                    (vote["trade_id"], vote["voting_team_id"], int(vote["vote"] == "veto")))


def copy_draft(old, new, team, player, draft_state, notes):
    """The draft board. If the draft file does not fit the database, the board is left out and the rest goes on."""
    if not draft_state or not draft_state.get("picks"):
        notes.append("No draft picks given. 2026 has no draft board, and first owners show as pickups.")
        return
    role = {row["id"]: row["role"] for row in old.execute("SELECT id, role FROM players")}
    new.execute("SAVEPOINT draft_board")
    try:
        write_draft(new, team, player, role, draft_state["team_order"], draft_state["picks"])
    except (sqlite3.IntegrityError, KeyError, TypeError) as error:
        new.execute("ROLLBACK TO draft_board")
        notes.append(f"The draft file does not match the database ({error!r}). The draft board was not imported.")
    new.execute("RELEASE draft_board")


def write_draft(new, team, player, role, order, picks):
    new.execute("INSERT INTO drafts (id, league_id, status, turn_no) VALUES (1, 1, 'complete', ?)", (len(picks) + 1,))
    for seat, fantasy_team in enumerate(order, 1):
        new.execute("INSERT INTO draft_teams (league_id, draft_id, team_id, seat, ready) VALUES (1, 1, ?, ?, 1)",
                    (fantasy_team, seat))
    for turn, pick in enumerate(sorted(picks, key=lambda pick: pick["pick_num"]), 1):
        round_no = (turn - 1) // len(order) + 1
        new.execute("INSERT INTO draft_turns (league_id, draft_id, turn_no, round_no, team_id) VALUES (1, 1, ?, ?, ?)",
                    (turn, round_no, pick["team_id"]))
        is_team = pick["slot"] == "Team"
        player_id = None if is_team else player[pick["player"]]
        pro_team_id = team[pick["player"]] if is_team else None
        # The old file has no times (made_ms = 0) and no tokens, so the token is made up here.
        new.execute("""INSERT INTO draft_selections (league_id, draft_id, turn_no, team_id, player_id, pro_team_id,
                                                     role, source, made_ms, token)
                       VALUES (1, 1, ?, ?, ?, ?, ?, 'manual', 0, ?)""",
                    (turn, pick["team_id"], player_id, pro_team_id, role_in(pick["slot"], role.get(player_id)), f"2026-{turn}"))


def finish(new, called, champion, now, notes):
    """The champion, and the lock. From here on the database itself refuses changes to 2026."""
    champion_id = None
    if champion:
        ids = {name.lower(): number for number, name in called.items()}
        champion_id = ids.get(champion.strip().lower())
        if champion_id is None:
            raise MigrationError(f"No fantasy team called {champion!r}. The teams are: {', '.join(called.values())}")
    else:
        notes.append("No champion given. Pass --champion, because the old database does not say who won.")
    new.execute("UPDATE leagues SET status = 'complete', completed_at = ?, champion_team_id = ? WHERE id = 1",
                (now, champion_id))
    new.execute("""INSERT INTO league_log (league_id, at, action, message)
                   VALUES (1, ?, 'migrated', 'Copied from the 2026 app. Read-only.')""", (now,))


# ── 3. Check ─────────────────────────────────────────────────────────────────

# (what, question to the old database, the same question to the new one)
COMPARE = [
    ("season points per team",
     "SELECT fantasy_team_id, ROUND(SUM(points), 2) FROM fantasy_scores GROUP BY 1 ORDER BY 1",
     "SELECT fantasy_team_id, ROUND(SUM(points), 2) FROM scores GROUP BY 1 ORDER BY 1"),
    ("points per team per day",
     """SELECT date, fantasy_team_id, ROUND(SUM(points), 2) FROM fantasy_scores
        WHERE player_name <> '' GROUP BY 1, 2 ORDER BY 1, 2""",
     "SELECT match_date, fantasy_team_id, ROUND(SUM(points), 2) FROM scores GROUP BY 1, 2 ORDER BY 1, 2"),
    ("matchup results",
     "SELECT id, home_team_id, away_team_id, home_points, away_points FROM matchups WHERE status = 'completed' ORDER BY id",
     "SELECT id, home_team_id, away_team_id, home_points, away_points FROM matchups WHERE is_final = 1 ORDER BY id"),
    ("wins",
     """SELECT winner_team_id, COUNT(*) FROM matchups
        WHERE status = 'completed' AND match_type = 'regular' GROUP BY 1 ORDER BY 1""",
     "SELECT winner_team_id, COUNT(*) FROM matchups WHERE is_final = 1 AND kind = 'regular' GROUP BY 1 ORDER BY 1"),
    ("kills, deaths, assists, CS",
     """SELECT player_name, COUNT(*), SUM(kills), SUM(deaths), SUM(assists), SUM(cs), SUM(win) FROM game_results
        WHERE player_name <> team_name AND id NOT IN (SELECT id FROM left_out) GROUP BY 1 ORDER BY 1""",
     """SELECT p.name, COUNT(*), SUM(kills), SUM(deaths), SUM(assists), SUM(cs), SUM(win)
        FROM player_games g JOIN players p ON p.id = g.player_id GROUP BY p.id ORDER BY p.name COLLATE BINARY"""),
    ("logins",
     "SELECT id, username, password_hash FROM users ORDER BY id",
     "SELECT id, display_name, password_hash FROM users ORDER BY id"),
    # A player on two rosters: only the first one counts.
    ("rosters at the end",
     """SELECT team_id, slot, item FROM (
            SELECT d.fantasy_team_id AS team_id, d.slot, COALESCE(p.player_name, d.team_pick) AS item,
                   ROW_NUMBER() OVER (PARTITION BY COALESCE(p.player_name, d.team_pick)
                                      ORDER BY d.fantasy_team_id, d.slot) AS nth
            FROM draft_picks d LEFT JOIN players p ON p.id = d.player_id)
        WHERE item IS NOT NULL AND nth = 1 ORDER BY 1, 2""",
     """SELECT r.fantasy_team_id, r.slot, COALESCE(p.name, t.name) FROM roster_now r
        LEFT JOIN players p ON p.id = r.player_id LEFT JOIN pro_teams t ON t.id = r.pro_team_id ORDER BY 1, 2"""),
]


def verify(old, new):
    """A list of problems. Empty = the two databases say the same."""
    problems = []
    for what, old_sql, new_sql in COMPARE:
        before = [tuple(row) for row in old.execute(old_sql)]
        after = [tuple(row) for row in new.execute(new_sql)]
        if before != after:
            different = next(((a, b) for a, b in zip(before, after) if a != b), "one list is longer")
            problems.append(f"{what}: {len(before)} old rows, {len(after)} new rows, first difference {different}")

    # The roster history must give back exactly who scored on each day.
    wrong = new.execute("""
        SELECT COUNT(*) FROM scores s WHERE 1 <> (
            SELECT COUNT(*) FROM roster_spots r
            WHERE r.league_id = s.league_id AND r.fantasy_team_id = s.fantasy_team_id AND r.slot = s.slot
              AND r.player_id IS s.player_id AND r.pro_team_id IS s.pro_team_id
              AND r.from_date <= s.match_date AND (r.to_date IS NULL OR r.to_date >= s.match_date))""").fetchone()[0]
    if wrong:
        problems.append(f"roster history disagrees with {wrong} score rows")
    if new.execute("PRAGMA foreign_key_check").fetchall():
        problems.append("broken links between tables")
    if new.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        problems.append("integrity check failed")
    if not is_read_only(new):
        problems.append("league 1 is not read-only")
    return problems


def is_read_only(new):
    """Try to change the finished season. The database has to refuse."""
    try:
        new.execute("UPDATE leagues SET name = 'changed' WHERE id = 1")
    except sqlite3.IntegrityError:
        return True
    return False


def compare_week_totals(old, new, week_no):
    """Not an error, only something to look at: the old database also stored week totals by themselves."""
    notes = []
    for row in old.execute("SELECT * FROM week_scores"):
        if row["week_number"] not in week_no:
            continue
        found = new.execute("SELECT points FROM week_points WHERE league_id = 1 AND week_no = ? AND fantasy_team_id = ?",
                            (week_no[row["week_number"]], row["fantasy_team_id"])).fetchone()
        points = found["points"] if found else 0
        if abs(points - row["total_points"]) > 0.011:
            notes.append(f"Week {row['week_number']} team {row['fantasy_team_id']}: old total {row['total_points']}, "
                         f"daily scores add up to {points}.")
    return notes


# ── 4. Put it together ───────────────────────────────────────────────────────

def remove_database(path):
    for ending in ("", "-wal", "-shm", "-journal"):
        if os.path.exists(path + ending):
            os.remove(path + ending)


def migrate(old_path, new_path, draft_path=None, champion=None, backup_dir=None):
    """Returns (path of the backup, notes for a person to read). Raises MigrationError."""
    if os.path.exists(new_path):
        raise MigrationError(f"{new_path} already exists. Nothing was done.")
    if backup_dir is None:
        backup_dir = os.path.join(os.path.dirname(os.path.abspath(new_path)), "backups")
    backup = make_backup(old_path, draft_path, backup_dir)
    notes = []
    draft_state = read_draft_file(draft_path, notes)

    partial = new_path + ".partial"
    remove_database(partial)                             # left over from a computer that was switched off
    connection.create(partial)
    old = open_read_only(backup)
    new = sqlite3.connect(partial, isolation_level=None)
    old.row_factory = new.row_factory = sqlite3.Row
    try:
        new.execute("PRAGMA foreign_keys = ON")
        new.execute("BEGIN IMMEDIATE")
        week_no = build(old, new, draft_state, champion, notes)
        new.execute("COMMIT")
        problems = verify(old, new)
        if problems:
            raise MigrationError("Checks failed:\n  " + "\n  ".join(problems))
        notes += compare_week_totals(old, new, week_no)
    except BaseException:
        new.close()
        old.close()
        remove_database(partial)
        raise
    new.close()                                          # also empties the -wal file into the database
    old.close()
    os.replace(partial, new_path)
    return backup, notes


def main():
    parser = argparse.ArgumentParser(description="Move the 2026 season into a new database.")
    parser.add_argument("old")
    parser.add_argument("new")
    parser.add_argument("--draft", help="the old draft_state.json")
    parser.add_argument("--champion", help="name of the fantasy team that won 2026")
    parser.add_argument("--backup-dir", help="default: a folder called backups, next to NEW.db")
    args = parser.parse_args()
    try:
        backup, notes = migrate(args.old, args.new, args.draft, args.champion, args.backup_dir)
    except MigrationError as error:
        sys.exit(f"NOT MIGRATED. {error}")
    except sqlite3.Error as error:                       # something in the old data that nobody thought of
        sys.exit(f"NOT MIGRATED. The old database is unchanged. The new one refused something: {error}")
    print(f"Backup:   {backup}")
    print(f"Created:  {args.new}")
    print("All checks passed.")
    for note in notes:
        print("Look at:  " + note)


if __name__ == "__main__":
    main()
