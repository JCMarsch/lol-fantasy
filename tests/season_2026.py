"""An invented 2026 season in a database like the one of the 2026 app, for the migration tests.

Real player names, made-up results, nine weeks from 28 October. Always the same, so a test can name
a day or a player. The points are worked out here with the scoring rules of 2026, written out once
more, so they do not depend on the code they are used to check.
"""

import json
import os
import random
import sqlite3
from datetime import date, timedelta

SCHEMA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "schema_2026.sql")
ROLES = ["Top", "Jungle", "Mid", "ADC", "Support"]
SLOTS = ROLES + ["Flex", "Team"]
FIRST_WEEK, LAST_WEEK = 44, 52                           # calendar weeks. The last one is still being played
TODAY = "2026-12-24"

PRO_TEAMS = {                                            # best team first, in the order of ROLES
    "Gen.G":               "Kiin Canyon Chovy Ruler Duro",
    "Hanwha Life Esports": "Zeus Peanut Zeka Viper Delight",
    "T1":                  "Doran Oner Faker Peyz Keria",
    "KT Rolster":          "PerfecT Cuzz Bdd Aiming Effort",
    "Dplus Kia":           "Siwoo Lucid ShowMaker Smash Career",
    "Nongshim RedForce":   "Kingen GIDEON Calix Jiwoo Lehends",
    "BNK FEARX":           "Clear Raptor VicLa Diable Kellin",
    "Kiwoom DRX":          "Rich Vincenzo Ucal Teddy Andil",
    "HANJIN BRION":        "Casting Croco Loki Hype Namgung",
    "DN SOOPers":          "DuDu Pyosik Clozer deokdam Peter",
}
FANTASY_TEAMS = ["Baron Nashor's Accountants", "Faker It Till You Make It", "Gank Me Later",
                 "Elder Drake Appreciation Society", "Chovy Wan Kenobi", "0/10 Powerspike"]


def write(db_path, draft_path):
    """Make both files."""
    rnd = random.Random(2027)                            # a fixed start, so every run gives the same numbers
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    with open(SCHEMA, encoding="utf-8") as f:
        conn.executescript(f.read())
    _people(conn)
    picks = _draft(conn)
    with open(draft_path, "w", encoding="utf-8") as f:
        json.dump({"started": True, "complete": True, "current_pick": len(picks), "picks": picks,
                   "team_order": list(range(1, len(FANTASY_TEAMS) + 1))}, f)
    _games(conn, rnd)
    _scores(conn)
    _matchups(conn)
    _moves_and_trades(conn)
    conn.commit()
    conn.execute("PRAGMA journal_mode = WAL")            # as the old app leaves it
    conn.close()


def _people(conn):
    for number, name in enumerate(FANTASY_TEAMS, 1):
        conn.execute("INSERT INTO fantasy_teams (id, owner_name, team_name) VALUES (?, ?, ?)", (number, f"Owner {number}", name))
        conn.execute("INSERT INTO waiver_priority VALUES (?, ?)", (number, 7 - number))
    conn.execute("INSERT INTO users (id, username, password_hash, is_admin) VALUES (1, 'admin', 'hash-1', 1)")
    for number in range(1, len(FANTASY_TEAMS) + 1):
        conn.execute("INSERT INTO users (id, username, password_hash, fantasy_team_id) VALUES (?, ?, ?, ?)",
                     (number + 1, f"owner_{'abcdef'[number - 1]}", f"hash-{number + 1}", number))
    for team, names in PRO_TEAMS.items():
        for name, role in zip(names.split(), ROLES):
            conn.execute("INSERT INTO players (player_name, team_name, role) VALUES (?, ?, ?)", (name, team, role))


def _draft(conn):
    """A snake draft. Chovy goes first, then everybody takes the best player who fits. Round 5 is for pro teams."""
    pool = conn.execute("SELECT * FROM players ORDER BY player_name <> 'Chovy', id").fetchall()
    pro_teams = list(PRO_TEAMS)
    order = list(range(1, len(FANTASY_TEAMS) + 1))
    filled, picks = {team: set() for team in order}, []
    for round_no in range(len(SLOTS)):
        for team in order if round_no % 2 == 0 else reversed(order):
            if round_no == 4:
                name, slot = pro_teams.pop(0), "Team"
                conn.execute("INSERT INTO draft_picks (fantasy_team_id, team_pick, slot) VALUES (?, ?, 'Team')", (team, name))
            else:
                row = next(p for p in pool if p["role"] not in filled[team] or "Flex" not in filled[team])
                pool.remove(row)
                name, slot = row["player_name"], row["role"] if row["role"] not in filled[team] else "Flex"
                conn.execute("INSERT INTO draft_picks (fantasy_team_id, player_id, slot) VALUES (?, ?, ?)", (team, row["id"], slot))
            filled[team].add(slot)
            picks.append({"pick_num": len(picks), "team_id": team, "player": name, "slot": slot})
    return picks


def _games(conn, rnd):
    """Wednesday to Saturday, five series over each two days, best of three."""
    for week in range(FIRST_WEEK, LAST_WEEK + 1):
        for day_no in range(4):
            day = str(date.fromisocalendar(2026, week, 3) + timedelta(days=day_no))
            if day >= TODAY:
                continue
            teams = list(PRO_TEAMS)
            rnd.shuffle(teams)
            for i in range(3 if day_no % 2 == 0 else 2):
                _series(conn, rnd, day, i, teams[2 * i], teams[2 * i + 1])


def _series(conn, rnd, day, series_no, a, b):
    wins = {a: 0, b: 0}
    while max(wins.values()) < 2:
        winner = rnd.choice((a, b))
        wins[winner] += 1
        game_no = sum(wins.values())
        game = f"{day}-{series_no}-{game_no}"
        for team, opponent in ((a, b), (b, a)):
            won = team == winner
            for name in PRO_TEAMS[team].split():
                kills, deaths = (rnd.randint(1, 8), rnd.randint(0, 2)) if won else (rnd.randint(0, 4), rnd.randint(1, 6))
                _result(conn, day, name, team, opponent, game, game_no, won,
                        kills=kills, deaths=deaths, assists=rnd.randint(1, 14), cs=rnd.randint(20, 360), champion="Azir")
            _result(conn, day, team, team, opponent, game, game_no, won,
                    barons=rnd.randint(0, 1) if won else 0, dragons=rnd.randint(2, 4) if won else rnd.randint(0, 2))


def _result(conn, day, name, team, opponent, game, game_no, won, **stats):
    row = {"date": day, "player_name": name, "team_name": team, "opponent_name": opponent, "win": int(won),
           "game_id": f"{game}_{name}", "base_game_id": game, "series_game_number": game_no, **stats}
    conn.execute(f"INSERT INTO game_results ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values()))


def _scores(conn):
    """The scoring rules of 2026: every game counts, and all bonuses are per day."""
    rosters = conn.execute("""SELECT d.fantasy_team_id, d.slot, COALESCE(p.player_name, d.team_pick) AS name
                              FROM draft_picks d LEFT JOIN players p ON p.id = d.player_id""").fetchall()
    for (day,) in conn.execute("SELECT DISTINCT date FROM game_results ORDER BY date").fetchall():
        for spot in rosters:
            rows = conn.execute("SELECT * FROM game_results WHERE date = ? AND player_name = ?", (day, spot["name"])).fetchall()
            points = sum(_team_points(row) if spot["slot"] == "Team" else _player_points(row) for row in rows)
            if spot["slot"] == "Team":
                if len(rows) == 3 and all(row["win"] for row in rows):
                    points += 3
                if any(_deaths(conn, row) == 0 for row in rows):
                    points += 5
            conn.execute("INSERT INTO fantasy_scores (date, fantasy_team_id, player_name, slot, points) VALUES (?, ?, ?, ?, ?)",
                         (day, spot["fantasy_team_id"], spot["name"], spot["slot"], points))


def _player_points(row):
    points = row["kills"] * 3 - row["deaths"] + row["assists"] * 1.5 + row["cs"] / 10 * 0.5 + (2 if row["win"] else 0)
    return round(points, 2)


def _team_points(row):
    return row["win"] * 5 + row["barons"] + row["dragons"]


def _deaths(conn, team_row):
    return conn.execute("SELECT SUM(deaths) FROM game_results WHERE base_game_id = ? AND team_name = ? AND player_name <> team_name",
                        (team_row["base_game_id"], team_row["team_name"])).fetchone()[0]


def _matchups(conn):
    """Everybody plays everybody, one round a week, then a playoff round that never happened."""
    circle = list(range(1, len(FANTASY_TEAMS) + 1))
    for week in range(FIRST_WEEK, LAST_WEEK + 1):
        first = date.fromisocalendar(2026, week, 1)
        points = dict(conn.execute("""SELECT fantasy_team_id, ROUND(SUM(points), 2) FROM fantasy_scores
                                      WHERE date BETWEEN ? AND ? GROUP BY 1""", (str(first), str(first + timedelta(days=6)))).fetchall())
        for team, total in points.items():
            conn.execute("INSERT INTO week_scores (week_number, fantasy_team_id, total_points) VALUES (?, ?, ?)", (week, team, total))
        for home, away in zip(circle[:3], reversed(circle[3:])):
            if week == LAST_WEEK:
                conn.execute("INSERT INTO matchups (week_number, home_team_id, away_team_id) VALUES (?, ?, ?)", (week, home, away))
            else:
                winner = home if points[home] >= points[away] else away
                conn.execute("""INSERT INTO matchups (week_number, home_team_id, away_team_id, home_points, away_points, winner_team_id, status)
                                VALUES (?, ?, ?, ?, ?, ?, 'completed')""", (week, home, away, points[home], points[away], winner))
        circle = [circle[0], circle[-1]] + circle[1:-1]
    for home, away in ((1, 4), (2, 3)):
        conn.execute("""INSERT INTO matchups (week_number, home_team_id, away_team_id, match_type, bracket, playoff_round)
                        VALUES (?, ?, ?, 'playoff', 'upper', 1)""", (LAST_WEEK + 1, home, away))


def _moves_and_trades(conn):
    """One of each kind, with the time formats of the old app."""
    def player(name):
        return conn.execute("SELECT id FROM players WHERE player_name = ?", (name,)).fetchone()[0]

    time = "2026-12-2{}T04:40:01.623143+00:00".format
    conn.execute("INSERT INTO waivers (player_id, dropped_by_team_id, date_dropped, expires_at) VALUES (?, 3, ?, ?)", (player("Loki"), time(3), time(4)))
    conn.execute("INSERT INTO waivers (team_pick, dropped_by_team_id, date_dropped, expires_at, status) VALUES ('DN SOOPers', 4, ?, ?, 'claimed')", (time(0), time(1)))
    conn.execute("""INSERT INTO waiver_claims (player_id, claiming_team_id, target_slot, drop_player_id, submitted_at, status)
                    VALUES (?, 5, 'Mid', ?, ?, 'successful')""", (player("Hype"), player("Teddy"), time(1)))
    conn.execute("INSERT INTO waiver_claims (player_id, claiming_team_id, target_slot, submitted_at) VALUES (?, 1, 'Flex', ?)", (player("Loki"), time(3)))
    for number, (giver, receiver, status) in enumerate([(2, 1, "pending"), (3, 4, "accepted"), (5, 6, "completed"), (1, 6, "rejected")], 1):
        conn.execute("INSERT INTO trades (id, offering_team_id, receiving_team_id, status, offered_at, resolved_at) VALUES (?, ?, ?, ?, ?, ?)",
                     (number, giver, receiver, status, time(0), None if status == "pending" else time(1)))
        for team, direction in ((giver, "offered"), (receiver, "requested")):
            conn.execute("""INSERT INTO trade_players (trade_id, player_id, direction)
                            SELECT ?, player_id, ? FROM draft_picks WHERE fantasy_team_id = ? AND slot = 'Top'""", (number, direction, team))
    conn.execute("INSERT INTO trade_votes (trade_id, voting_team_id, vote) VALUES (2, 5, 'veto')")
