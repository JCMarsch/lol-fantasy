"""SQL for the pro data, which every league shares: competitions, teams, players, series, games.

Only SQL here. The rules about what may change are in services/ingest.py and
services/competitions.py.

    from database import pro
"""

from database import connection as db


def _new_id(sql, args):
    """Run an INSERT ... RETURNING id and give back the id."""
    return db.one(sql, args)["id"]


# ── Competitions and the sources' labels for them ────────────────────────────

def competition(competition_id):
    return db.one("SELECT * FROM competitions WHERE id = ?", (competition_id,))


def competitions():
    return db.query("SELECT * FROM competitions ORDER BY year DESC, code, starts_on, id")


def competition_named(code, year, split):
    return db.one("SELECT * FROM competitions WHERE code = ? AND year = ? AND split = ?", (code, year, split))


def add_competition(code, year, split, name, region, kind, time_zone, starts_on, ends_on, lolesports_league_id):
    return _new_id("""INSERT INTO competitions (code, year, split, name, region, kind, time_zone, starts_on,
                                                ends_on, lolesports_league_id)
                      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id""",
                   (code, year, split, name, region, kind, time_zone, starts_on, ends_on, lolesports_league_id))


def set_dates(competition_id, starts_on, ends_on, confirmed):
    db.query("UPDATE competitions SET starts_on = ?, ends_on = ?, dates_confirmed = ? WHERE id = ?",
             (starts_on, ends_on, int(confirmed), competition_id))


def labels():
    """Every label any source has used, the ones nobody has mapped first."""
    return db.query("""SELECT s.*, c.name AS competition_name
                       FROM competition_sources s LEFT JOIN competitions c ON c.id = s.competition_id
                       ORDER BY s.competition_id IS NOT NULL, s.source, s.source_key""")


def label(source, key):
    return db.one("SELECT * FROM competition_sources WHERE source = ? AND source_key = ?", (source, key))


def labels_of(competition_id, source):
    rows = db.query("""SELECT source_key FROM competition_sources
                       WHERE competition_id = ? AND source = ? ORDER BY source_key""", (competition_id, source))
    return [row["source_key"] for row in rows]


def main_source(competition_id):
    """The source in charge of this competition, or None."""
    row = db.one("SELECT source FROM competition_sources WHERE competition_id = ? AND is_main = 1", (competition_id,))
    return row["source"] if row else None


def note_label(source, key, games_seen, now):
    """Remember a label. Nothing changes unless it is new or has more games than before."""
    db.query("""INSERT INTO competition_sources (source, source_key, games_seen, last_seen_at) VALUES (?, ?, ?, ?)
                ON CONFLICT (source, source_key)
                DO UPDATE SET games_seen = excluded.games_seen, last_seen_at = excluded.last_seen_at
                WHERE excluded.games_seen > competition_sources.games_seen""", (source, key, games_seen, now))


def set_label(source, key, competition_id, is_main):
    db.query("""INSERT INTO competition_sources (source, source_key, competition_id, is_main) VALUES (?, ?, ?, ?)
                ON CONFLICT (source, source_key)
                DO UPDATE SET competition_id = excluded.competition_id, is_main = excluded.is_main""",
             (source, key, competition_id, int(is_main)))


def clear_main(competition_id):
    db.query("UPDATE competition_sources SET is_main = 0 WHERE competition_id = ?", (competition_id,))


# ── Names ────────────────────────────────────────────────────────────────────
# Both name columns ignore capitals.

def team_id(source, name):
    row = db.one("SELECT pro_team_id FROM pro_team_names WHERE source = ? AND name = ?", (source, name))
    return row["pro_team_id"] if row else None


def player_id(source, key):
    row = db.one("SELECT player_id FROM player_names WHERE source = ? AND name = ?", (source, key))
    return row["player_id"] if row else None


def has_name_in(source, player):
    """Does this source already have a name for this player?"""
    return bool(db.one("SELECT 1 FROM player_names WHERE source = ? AND player_id = ?", (source, player)))


def set_team_name(source, name, pro_team_id):
    db.query("INSERT OR REPLACE INTO pro_team_names (source, name, pro_team_id) VALUES (?, ?, ?)",
             (source, name, pro_team_id))


def set_player_name(source, key, player):
    db.query("INSERT OR REPLACE INTO player_names (source, name, player_id) VALUES (?, ?, ?)", (source, key, player))


def add_team(name, short_name):
    return _new_id("INSERT INTO pro_teams (name, short_name) VALUES (?, ?) RETURNING id", (name, short_name))


def add_player(name):
    return _new_id("INSERT INTO players (name) VALUES (?) RETURNING id", (name,))


def team(pro_team_id):
    return db.one("SELECT * FROM pro_teams WHERE id = ?", (pro_team_id,))


def teams():
    return db.query("SELECT * FROM pro_teams ORDER BY name, id")


def team_called(short_name):
    """The team with this short name, or None."""
    return db.one("SELECT * FROM pro_teams WHERE short_name = ? COLLATE NOCASE", (short_name,))


def set_short_name(pro_team_id, short_name):
    db.query("UPDATE pro_teams SET short_name = ? WHERE id = ?", (short_name, pro_team_id))


def player(player_id_):
    return db.one("SELECT * FROM players WHERE id = ?", (player_id_,))


def teams_spelled(name):
    """Teams that some source, or our own table, writes exactly like this."""
    rows = db.query("""SELECT pro_team_id AS id FROM pro_team_names WHERE name = ?
                       UNION SELECT id FROM pro_teams WHERE name = ? COLLATE NOCASE""", (name, name))
    return sorted(row["id"] for row in rows)


def players_spelled(key, name):
    rows = db.query("""SELECT player_id AS id FROM player_names WHERE name IN (?, ?)
                       UNION SELECT id FROM players WHERE name = ?""", (key, name, name))
    return sorted(row["id"] for row in rows)


# ── The teams and players of a competition ───────────────────────────────────

def add_competition_team(competition_id, pro_team_id):
    db.query("INSERT OR IGNORE INTO competition_teams (competition_id, pro_team_id) VALUES (?, ?)",
             (competition_id, pro_team_id))


def set_group(competition_id, pro_team_id, group_name):
    db.query("""UPDATE competition_teams SET group_name = ?
                WHERE competition_id = ? AND pro_team_id = ? AND group_name <> ?""",
             (group_name, competition_id, pro_team_id, group_name))


def competition_teams(competition_id):
    return db.query("""SELECT ct.*, t.name, t.short_name, t.logo_url
                       FROM competition_teams ct JOIN pro_teams t ON t.id = ct.pro_team_id
                       WHERE ct.competition_id = ? ORDER BY t.name""", (competition_id,))


def set_out_since(competition_id, pro_team_id, day):
    db.query("UPDATE competition_teams SET out_since = ? WHERE competition_id = ? AND pro_team_id = ?",
             (day, competition_id, pro_team_id))


def teams_out_but_playing(competition_id):
    """Marked as knocked out, yet with a match still to come."""
    return db.query("""SELECT DISTINCT t.name FROM competition_teams ct
                       JOIN pro_teams t ON t.id = ct.pro_team_id
                       JOIN pro_series s ON s.competition_id = ct.competition_id
                                        AND (s.team_a_id = ct.pro_team_id OR s.team_b_id = ct.pro_team_id)
                       WHERE ct.competition_id = ? AND ct.out_since IS NOT NULL
                         AND s.state = 'scheduled' AND s.match_date >= ct.out_since
                       ORDER BY t.name""", (competition_id,))


def pool_row(competition_id, player):
    return db.one("SELECT * FROM competition_players WHERE competition_id = ? AND player_id = ?",
                  (competition_id, player))


def set_pool_row(competition_id, player, pro_team_id, role, active, set_by_admin):
    db.query("""INSERT INTO competition_players (competition_id, player_id, pro_team_id, role, active, set_by_admin)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (competition_id, player_id) DO UPDATE SET pro_team_id = excluded.pro_team_id,
                    role = excluded.role, active = excluded.active, set_by_admin = excluded.set_by_admin""",
             (competition_id, player, pro_team_id, role, int(active), int(set_by_admin)))


def pool(competition_id):
    return db.query("""SELECT cp.*, p.name, t.short_name AS team_short_name
                       FROM competition_players cp
                       JOIN players p ON p.id = cp.player_id
                       JOIN pro_teams t ON t.id = cp.pro_team_id
                       WHERE cp.competition_id = ? ORDER BY t.name, cp.role, p.name""", (competition_id,))


def latest_day(competition_id, player):
    """The last day this player has statistics in this competition, or None."""
    return db.one("""SELECT MAX(s.match_date) AS day
                     FROM player_games x
                     JOIN pro_games g ON g.id = x.game_id
                     JOIN pro_series s ON s.id = g.series_id
                     WHERE x.player_id = ? AND s.competition_id = ?""", (player, competition_id))["day"]


# ── Series ───────────────────────────────────────────────────────────────────

def series_rows(competition_id):
    """Every series of a competition. `games` = how many games have statistics."""
    return db.query("""SELECT s.*, (SELECT COUNT(*) FROM pro_games g WHERE g.series_id = s.id) AS games
                       FROM pro_series s WHERE s.competition_id = ?
                       ORDER BY s.match_date, s.starts_at, s.id""", (competition_id,))


def series(series_id):
    return db.one("""SELECT s.*, a.name AS name_a, a.short_name AS short_a,
                            b.name AS name_b, b.short_name AS short_b,
                            (SELECT COUNT(*) FROM pro_games g WHERE g.series_id = s.id) AS games
                     FROM pro_series s
                     LEFT JOIN pro_teams a ON a.id = s.team_a_id
                     LEFT JOIN pro_teams b ON b.id = s.team_b_id
                     WHERE s.id = ?""", (series_id,))


def series_between(competition_id, first_day, last_day):
    """For the matches page: team names included."""
    return db.query("""SELECT s.*, a.name AS name_a, a.short_name AS short_a,
                              b.name AS name_b, b.short_name AS short_b,
                              (SELECT COUNT(*) FROM pro_games g WHERE g.series_id = s.id) AS games
                       FROM pro_series s
                       LEFT JOIN pro_teams a ON a.id = s.team_a_id
                       LEFT JOIN pro_teams b ON b.id = s.team_b_id
                       WHERE s.competition_id = ? AND s.match_date BETWEEN ? AND ? AND s.state <> 'cancelled'
                       ORDER BY s.match_date, s.starts_at, s.id""", (competition_id, first_day, last_day))


def add_series(competition_id, row):
    return _new_id("""INSERT INTO pro_series (competition_id, lolesports_id, stage, team_a_id, team_b_id, best_of,
                                              starts_at, match_date, state, wins_a, wins_b)
                      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id""",
                   (competition_id, row["lolesports_id"], row["stage"], row["team_a_id"], row["team_b_id"],
                    row["best_of"], row["starts_at"], row["match_date"], row["state"], row["wins_a"], row["wins_b"]))


def save_series(row):
    db.query("""UPDATE pro_series SET lolesports_id = ?, stage = ?, team_a_id = ?, team_b_id = ?, best_of = ?,
                                      starts_at = ?, match_date = ?, state = ?, wins_a = ?, wins_b = ?
                WHERE id = ?""",
             (row["lolesports_id"], row["stage"], row["team_a_id"], row["team_b_id"], row["best_of"],
              row["starts_at"], row["match_date"], row["state"], row["wins_a"], row["wins_b"], row["id"]))


def waiting_for_results(competition_id, started_before, since_day):
    """Matches that started before this moment and are not finished, or finished without all their
    statistics. Only from `since_day` on."""
    return db.query("""SELECT s.id FROM pro_series s
                       WHERE s.competition_id = ? AND s.match_date >= ?
                         AND ((s.state IN ('scheduled', 'live') AND s.starts_at < ?)
                              OR (s.state = 'finished'
                                  AND (SELECT COUNT(*) FROM pro_games g WHERE g.series_id = s.id) < s.wins_a + s.wins_b))""",
                    (competition_id, since_day, started_before))


# ── Games and their statistics ───────────────────────────────────────────────

def game(game_id):
    return db.one("""SELECT g.*, s.competition_id, s.match_date FROM pro_games g
                     JOIN pro_series s ON s.id = g.series_id WHERE g.id = ?""", (game_id,))


def games_of_series(series_id):
    return db.query("SELECT * FROM pro_games WHERE series_id = ? ORDER BY game_no", (series_id,))


def game_from_source(source, source_game_id):
    return db.one("SELECT * FROM pro_games WHERE source = ? AND source_game_id = ?", (source, source_game_id))


def game_number(series_id, game_no):
    return db.one("SELECT * FROM pro_games WHERE series_id = ? AND game_no = ?", (series_id, game_no))


def add_game(series_id, game_no, source, source_game_id, minutes):
    return _new_id("""INSERT INTO pro_games (series_id, game_no, source, source_game_id, minutes)
                      VALUES (?, ?, ?, ?, ?) RETURNING id""", (series_id, game_no, source, source_game_id, minutes))


def take_over_game(game_id, source, source_game_id):
    """The source in charge now brings a game another source brought first, or a source gave it another id."""
    db.query("UPDATE pro_games SET source = ?, source_game_id = ? WHERE id = ?", (source, source_game_id, game_id))


def set_minutes(game_id, minutes):
    db.query("UPDATE pro_games SET minutes = ? WHERE id = ?", (minutes, game_id))


def player_lines(game_id):
    return db.query("""SELECT x.*, p.name FROM player_games x JOIN players p ON p.id = x.player_id
                       WHERE x.game_id = ? ORDER BY x.pro_team_id, x.player_id""", (game_id,))


def save_player_line(game_id, row):
    """Add the line, or replace the one this player has in this game."""
    db.query("""INSERT INTO player_games (game_id, player_id, pro_team_id, champion, kills, deaths, assists, cs,
                                          win, corrected)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (game_id, player_id) DO UPDATE SET pro_team_id = excluded.pro_team_id,
                    champion = excluded.champion, kills = excluded.kills, deaths = excluded.deaths,
                    assists = excluded.assists, cs = excluded.cs, win = excluded.win, corrected = excluded.corrected""",
             (game_id, row["player_id"], row["pro_team_id"], row["champion"], row["kills"], row["deaths"],
              row["assists"], row["cs"], row["win"], row["corrected"]))


def delete_player_line(game_id, player):
    db.query("DELETE FROM player_games WHERE game_id = ? AND player_id = ?", (game_id, player))


def team_lines(game_id):
    return db.query("""SELECT x.*, t.name, t.short_name FROM team_games x JOIN pro_teams t ON t.id = x.pro_team_id
                       WHERE x.game_id = ? ORDER BY x.pro_team_id""", (game_id,))


def save_team_line(game_id, row):
    db.query("""INSERT INTO team_games (game_id, pro_team_id, win, deaths, barons, dragons, corrected)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (game_id, pro_team_id) DO UPDATE SET win = excluded.win, deaths = excluded.deaths,
                    barons = excluded.barons, dragons = excluded.dragons, corrected = excluded.corrected""",
             (game_id, row["pro_team_id"], row["win"], row["deaths"], row["barons"], row["dragons"], row["corrected"]))


def delete_team_line(game_id, pro_team_id):
    db.query("DELETE FROM team_games WHERE game_id = ? AND pro_team_id = ?", (game_id, pro_team_id))


def set_winner(game_id, pro_team_id):
    """This team won the game and the other one lost it, in every line of the game."""
    db.query("UPDATE player_games SET win = (pro_team_id = ?) WHERE game_id = ?", (pro_team_id, game_id))
    db.query("UPDATE team_games SET win = (pro_team_id = ?) WHERE game_id = ?", (pro_team_id, game_id))


def games_won(series_id):
    """{pro team id: games it won}, counted from the games that have statistics."""
    rows = db.query("""SELECT x.pro_team_id, SUM(x.win) AS won FROM team_games x JOIN pro_games g ON g.id = x.game_id
                       WHERE g.series_id = ? GROUP BY x.pro_team_id""", (series_id,))
    return {row["pro_team_id"]: row["won"] for row in rows}


def team_deaths(game_id, pro_team_id):
    """The team's deaths added up from its five players. None unless all five are known."""
    return db.one("""SELECT CASE WHEN COUNT(*) = 5 AND COUNT(deaths) = 5 THEN SUM(deaths) END AS deaths
                     FROM player_games WHERE game_id = ? AND pro_team_id = ?""", (game_id, pro_team_id))["deaths"]


# ── What the last imports could not place ────────────────────────────────────

def save_setting(key, value):
    db.query("""INSERT INTO site_settings (key, value) VALUES (?, ?)
                ON CONFLICT (key) DO UPDATE SET value = excluded.value WHERE value <> excluded.value""", (key, value))


def settings_starting(prefix):
    return db.query("SELECT key, value FROM site_settings WHERE key LIKE ? ORDER BY key", (prefix + "%",))


# ── What a page needs for its pictures ───────────────────────────────────────

def looks(league_id, since):
    """{("player", 7): {"name", "pro_team", "role", "champion", "shares_name"}, ("team", 3): {...}} for everybody in
    the competitions of a league. champion = the one he has played most since that day, "" if he has not played.
    shares_name = another player on the site has the same name."""
    found = {}
    for row in db.query("""SELECT DISTINCT t.id, t.name, t.short_name
                           FROM league_competitions lc
                           JOIN competition_teams ct ON ct.competition_id = lc.competition_id
                           JOIN pro_teams t ON t.id = ct.pro_team_id
                           WHERE lc.league_id = ?""", (league_id,)):
        found["team", row["id"]] = {"name": row["name"], "pro_team": row["short_name"], "role": "Team", "champion": "",
                                    "shares_name": False}

    # In the order of the competitions, so that his newest pro team stays.
    for row in db.query("""SELECT p.id, p.name, cp.role, t.short_name,
                                  (SELECT COUNT(*) FROM players other WHERE other.name = p.name COLLATE NOCASE) AS called_that
                           FROM league_competitions lc
                           JOIN competition_players cp ON cp.competition_id = lc.competition_id
                           JOIN players p ON p.id = cp.player_id
                           JOIN pro_teams t ON t.id = cp.pro_team_id
                           WHERE lc.league_id = ? ORDER BY lc.position""", (league_id,)):
        found["player", row["id"]] = {"name": row["name"], "pro_team": row["short_name"], "role": row["role"],
                                      "champion": "", "shares_name": row["called_that"] > 1}

    # Rarest first, so that the last one written, and kept, is the one he plays most.
    for row in db.query("""SELECT x.player_id, x.champion
                           FROM player_games x
                           JOIN pro_games g ON g.id = x.game_id
                           JOIN pro_series s ON s.id = g.series_id
                           WHERE s.match_date >= ? AND x.champion <> ''
                             AND x.player_id IN (SELECT cp.player_id FROM league_competitions lc
                                                 JOIN competition_players cp ON cp.competition_id = lc.competition_id
                                                 WHERE lc.league_id = ?)
                           GROUP BY x.player_id, x.champion
                           ORDER BY COUNT(*), MAX(g.id)""", (since, league_id)):
        found["player", row["player_id"]]["champion"] = row["champion"]
    return found


def names_and_teams():
    """Every player on the site with his newest pro team's short name, and how many players have the same name."""
    return db.query("""SELECT p.name, (SELECT COUNT(*) FROM players other WHERE other.name = p.name COLLATE NOCASE) AS called_that,
                              (SELECT t.short_name FROM competition_players cp
                               JOIN competitions c ON c.id = cp.competition_id
                               JOIN pro_teams t ON t.id = cp.pro_team_id
                               WHERE cp.player_id = p.id ORDER BY c.year DESC, c.starts_on DESC LIMIT 1) AS pro_team
                       FROM players p ORDER BY p.id""")


def everybody():
    """Every player we know, for a list to choose from."""
    return db.query("SELECT id, name FROM players ORDER BY name COLLATE NOCASE, id")
