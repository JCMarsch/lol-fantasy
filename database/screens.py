"""SQL for the pages that show a league: This week, the table, the fixtures and the pro matches.

Only reading, and only SQL. What the numbers mean is worked out in services/week_facts.py.
A player or a pro team is an "item" here, ("player", 7) or ("team", 3), as in services/rosters.py.
"""

from database import connection as db


def item_of(row):
    return ("player", row["player_id"]) if row["player_id"] else ("team", row["pro_team_id"])


# ── The league ───────────────────────────────────────────────────────────────

def has_rules(league_id):
    """False for a league that somebody has only just made."""
    return bool(db.one("SELECT 1 FROM league_rules WHERE league_id = ?", (league_id,)))


def calendar(league_id):
    """Every week of the season."""
    return db.query("SELECT * FROM fantasy_weeks WHERE league_id = ? ORDER BY week_no", (league_id,))


def matchups(league_id):
    """The whole season, playoffs too. In the playoffs a team is NULL until it is known."""
    return db.query("SELECT * FROM matchups WHERE league_id = ? ORDER BY week_no, round_no, id", (league_id,))


def week_points(league_id):
    """{(week number, team id): {"points", "is_partial"}}"""
    rows = db.query("SELECT * FROM week_points WHERE league_id = ?", (league_id,))
    return {(row["week_no"], row["fantasy_team_id"]): {"points": row["points"], "is_partial": bool(row["is_partial"])}
            for row in rows}


def managers(league_id):
    """{team id: the name of its manager}. A team without a manager is not in it."""
    rows = db.query("""SELECT m.fantasy_team_id, u.display_name
                       FROM league_members m JOIN users u ON u.id = m.user_id
                       WHERE m.league_id = ? AND m.fantasy_team_id IS NOT NULL
                       ORDER BY m.joined_at DESC, u.id DESC""", (league_id,))
    return {row["fantasy_team_id"]: row["display_name"] for row in rows}      # two managers: the first one stays


def draft_time(league_id):
    """When the real draft is planned, or None."""
    row = db.one("""SELECT scheduled_at FROM drafts
                    WHERE league_id = ? AND kind = 'real' AND status IN ('lobby', 'running', 'paused')
                    ORDER BY id DESC LIMIT 1""", (league_id,))
    return row["scheduled_at"] if row else None


# ── Pro matches ──────────────────────────────────────────────────────────────

def competitions(league_id):
    return db.query("""SELECT c.* FROM league_competitions lc JOIN competitions c ON c.id = lc.competition_id
                       WHERE lc.league_id = ? ORDER BY lc.position""", (league_id,))


def matches(league_id, first_day, last_day):
    """The series of these days, in the order they are played. `games` = how many have statistics."""
    return db.query("""SELECT s.*, c.code AS competition, a.name AS name_a, a.short_name AS short_a,
                              b.name AS name_b, b.short_name AS short_b,
                              (SELECT COUNT(*) FROM pro_games g WHERE g.series_id = s.id) AS games
                       FROM league_competitions lc
                       JOIN competitions c ON c.id = lc.competition_id
                       JOIN pro_series s ON s.competition_id = c.id
                       LEFT JOIN pro_teams a ON a.id = s.team_a_id
                       LEFT JOIN pro_teams b ON b.id = s.team_b_id
                       WHERE lc.league_id = ? AND s.match_date BETWEEN ? AND ? AND s.state <> 'cancelled'
                       ORDER BY s.match_date, s.starts_at, s.id""", (league_id, first_day, last_day))


def match(league_id, series_id):
    """One series, if it is played in a competition of this league."""
    return db.one("""SELECT s.*, c.code AS competition, a.name AS name_a, a.short_name AS short_a,
                            b.name AS name_b, b.short_name AS short_b,
                            (SELECT COUNT(*) FROM pro_games g WHERE g.series_id = s.id) AS games
                     FROM league_competitions lc
                     JOIN competitions c ON c.id = lc.competition_id
                     JOIN pro_series s ON s.competition_id = c.id
                     LEFT JOIN pro_teams a ON a.id = s.team_a_id
                     LEFT JOIN pro_teams b ON b.id = s.team_b_id
                     WHERE lc.league_id = ? AND s.id = ?""", (league_id, series_id))


def last_results(league_id):
    """Every finished series of the league's competitions, for the tables of the pro teams."""
    return db.query("""SELECT s.competition_id, s.team_a_id, s.team_b_id, s.wins_a, s.wins_b
                       FROM league_competitions lc JOIN pro_series s ON s.competition_id = lc.competition_id
                       WHERE lc.league_id = ? AND s.state = 'finished'""", (league_id,))


def pro_teams(league_id):
    """Who plays in the league's competitions, with their groups."""
    return db.query("""SELECT ct.*, t.name, t.short_name
                       FROM league_competitions lc
                       JOIN competition_teams ct ON ct.competition_id = lc.competition_id
                       JOIN pro_teams t ON t.id = ct.pro_team_id
                       WHERE lc.league_id = ? ORDER BY lc.position, ct.group_name, t.name""", (league_id,))


def player_games(league_id, series_id):
    """Every player of every game of one series, by role. fantasy_team_id = the team that had him that day."""
    return db.query("""SELECT x.*, g.game_no, g.minutes, p.name,
                              (SELECT cp.role FROM competition_players cp
                               WHERE cp.competition_id = s.competition_id AND cp.player_id = x.player_id) AS role,
                              (SELECT r.fantasy_team_id FROM roster_spots r
                               WHERE r.league_id = ? AND r.player_id = x.player_id AND r.from_date <= s.match_date
                                 AND (r.to_date IS NULL OR r.to_date >= s.match_date)) AS fantasy_team_id
                       FROM pro_games g
                       JOIN pro_series s ON s.id = g.series_id
                       JOIN player_games x ON x.game_id = g.id
                       JOIN players p ON p.id = x.player_id
                       WHERE g.series_id = ?
                       ORDER BY g.game_no, x.pro_team_id,
                                CASE role WHEN 'Top' THEN 1 WHEN 'Jungle' THEN 2 WHEN 'Mid' THEN 3 WHEN 'ADC' THEN 4 ELSE 5 END,
                                p.name""", (league_id, series_id))


def results_fetched_at(league_id):
    """When the results of this league's competition were last fetched without a problem (services/jobs.py), or None."""
    rows = db.query("""SELECT s.value FROM league_competitions lc
                       LEFT JOIN site_settings s ON s.key = 'updated:' || lc.competition_id
                       WHERE lc.league_id = ?""", (league_id,))
    moments = [row["value"] for row in rows]
    return min(moments) if moments and None not in moments else None


# ── Who played for whom ──────────────────────────────────────────────────────

def roster_spots(league_id, first_day, last_day):
    """Everybody who held a slot on one of these days. The first holder of a slot comes first."""
    return db.query("""SELECT r.*, COALESCE(p.name, t.name) AS name, t.short_name
                       FROM roster_spots r
                       LEFT JOIN players p ON p.id = r.player_id
                       LEFT JOIN pro_teams t ON t.id = r.pro_team_id
                       WHERE r.league_id = ? AND r.from_date <= ? AND (r.to_date IS NULL OR r.to_date >= ?)
                       ORDER BY r.fantasy_team_id, r.slot, r.from_date""", (league_id, last_day, first_day))


def slot_scores(league_id, first_day, last_day):
    """What each player and pro team scored for a fantasy team in these days, per slot."""
    return db.query("""SELECT s.fantasy_team_id, s.slot, s.player_id, s.pro_team_id, COALESCE(p.name, t.name) AS name,
                              t.short_name, SUM(s.points) AS points, SUM(s.games) AS games, MAX(s.is_partial) AS is_partial,
                              MIN(s.match_date) AS first_day
                       FROM scores s
                       LEFT JOIN players p ON p.id = s.player_id
                       LEFT JOIN pro_teams t ON t.id = s.pro_team_id
                       WHERE s.league_id = ? AND s.match_date BETWEEN ? AND ?
                       GROUP BY s.fantasy_team_id, s.slot, s.player_id, s.pro_team_id
                       ORDER BY s.fantasy_team_id, s.slot, first_day""", (league_id, first_day, last_day))


def player_lines(league_id, team_id, first_day, last_day):
    """Every game that the players of a fantasy team played for it in these days."""
    return _lines(league_id, team_id, first_day, last_day, "player_games", "player_id")


def team_lines(league_id, team_id, first_day, last_day):
    """The same for the pro team that a fantasy team has."""
    return _lines(league_id, team_id, first_day, last_day, "team_games", "pro_team_id")


def _lines(league_id, team_id, first_day, last_day, table, who):
    """A game counts for the fantasy team that had him on that day, and only if the match was not cancelled.
    `table` and `who` come from the two functions above, never from a visitor."""
    return db.query(f"""
        SELECT x.*, r.slot, g.game_no, s.id AS series_id, s.match_date, s.best_of, s.state, s.team_a_id, s.wins_a, s.wins_b,
               CASE WHEN s.team_a_id = x.pro_team_id THEN b.short_name ELSE a.short_name END AS against,
               (SELECT COUNT(*) FROM pro_games other WHERE other.series_id = s.id) AS stored
        FROM roster_spots r
        JOIN {table} x ON x.{who} = r.{who}
        JOIN pro_games g ON g.id = x.game_id
        JOIN pro_series s ON s.id = g.series_id
        JOIN league_competitions lc ON lc.competition_id = s.competition_id AND lc.league_id = r.league_id
        LEFT JOIN pro_teams a ON a.id = s.team_a_id
        LEFT JOIN pro_teams b ON b.id = s.team_b_id
        WHERE r.league_id = ? AND r.fantasy_team_id = ? AND s.match_date BETWEEN ? AND ? AND s.state <> 'cancelled'
          AND s.match_date >= r.from_date AND (r.to_date IS NULL OR s.match_date <= r.to_date)
        ORDER BY s.match_date, s.starts_at, s.id, g.game_no""", (league_id, team_id, first_day, last_day))


def best_players(league_id):
    """{team id: item}: of everybody on the team now, the player with the most points per game for this team.
    Nobody has played yet: the first one of the roster."""
    rows = db.query("""SELECT r.fantasy_team_id, r.player_id, r.pro_team_id,
                              (SELECT SUM(s.points) / SUM(s.games) FROM scores s
                               WHERE s.league_id = r.league_id AND s.fantasy_team_id = r.fantasy_team_id
                                 AND s.player_id = r.player_id) AS per_game
                       FROM roster_now r WHERE r.league_id = ?
                       ORDER BY r.fantasy_team_id, r.player_id IS NULL, per_game DESC, r.slot""", (league_id,))
    found = {}
    for row in rows:
        found.setdefault(row["fantasy_team_id"], item_of(row))
    return found


# ── What is waiting, and what has happened ───────────────────────────────────

def offers_to(league_id, team_id):
    """Trades that somebody has offered this team and that wait for an answer."""
    return db.query("""SELECT t.*, f.name AS from_name FROM trades t
                       JOIN fantasy_teams f ON f.league_id = t.league_id AND f.id = t.from_team_id
                       WHERE t.league_id = ? AND t.to_team_id = ? AND t.status = 'offered' ORDER BY t.offered_at""",
                    (league_id, team_id))


def trade_names(league_id, trade_id):
    """{giver's team id: [names]}"""
    given = {}
    for row in db.query("""SELECT i.giver_id, COALESCE(p.name, t.name) AS name FROM trade_items i
                           LEFT JOIN players p ON p.id = i.player_id
                           LEFT JOIN pro_teams t ON t.id = i.pro_team_id
                           WHERE i.league_id = ? AND i.trade_id = ? ORDER BY name""", (league_id, trade_id)):
        given.setdefault(row["giver_id"], []).append(row["name"])
    return given


def moves_waiting(league_id, team_id):
    """Adds and claims of this team that have not been carried out yet."""
    return db.query("""SELECT m.*, COALESCE(p.name, t.name) AS arrives, COALESCE(q.name, u.name) AS leaves
                       FROM roster_moves m
                       LEFT JOIN players p ON p.id = m.add_player_id
                       LEFT JOIN pro_teams t ON t.id = m.add_pro_team_id
                       LEFT JOIN players q ON q.id = m.drop_player_id
                       LEFT JOIN pro_teams u ON u.id = m.drop_pro_team_id
                       WHERE m.league_id = ? AND m.fantasy_team_id = ? AND m.status IN ('queued', 'waiting')
                       ORDER BY m.submitted_at, m.id""", (league_id, team_id))


def latest_moves(league_id, how_many):
    """The last moves that went through, the newest first."""
    return db.query("""SELECT m.*, m.resolved_at AS at, COALESCE(p.name, t.name) AS arrives, COALESCE(q.name, u.name) AS leaves
                       FROM roster_moves m
                       LEFT JOIN players p ON p.id = m.add_player_id
                       LEFT JOIN pro_teams t ON t.id = m.add_pro_team_id
                       LEFT JOIN players q ON q.id = m.drop_player_id
                       LEFT JOIN pro_teams u ON u.id = m.drop_pro_team_id
                       WHERE m.league_id = ? AND m.status = 'done'
                       ORDER BY m.resolved_at DESC, m.id DESC LIMIT ?""", (league_id, how_many))


def latest_trades(league_id, how_many):
    return db.query("""SELECT t.*, t.resolved_at AS at FROM trades t
                       WHERE t.league_id = ? AND t.status = 'completed'
                       ORDER BY t.resolved_at DESC, t.id DESC LIMIT ?""", (league_id, how_many))


# ── Players and pro teams ────────────────────────────────────────────────────

def pool(league_id):
    """Everybody who can be drafted or added now, with the pro team they play for."""
    return db.query("""SELECT lp.player_id, NULL AS pro_team_id, p.name, lp.role, t.id AS plays_for, t.name AS pro_name, t.short_name
                       FROM league_players lp
                       JOIN players p ON p.id = lp.player_id
                       JOIN pro_teams t ON t.id = lp.pro_team_id
                       WHERE lp.league_id = ?
                       UNION ALL
                       SELECT NULL, t.id, t.name, 'Team', t.id, t.name, t.short_name
                       FROM league_pro_teams lt JOIN pro_teams t ON t.id = lt.pro_team_id
                       WHERE lt.league_id = ?""", (league_id, league_id))


def last_day_of_a_finished_season(league_id):
    """The last day of a season that is over, or None while it still runs."""
    return db.one("""SELECT MAX(w.ends_on) AS day FROM fantasy_weeks w JOIN leagues l ON l.id = w.league_id
                     WHERE w.league_id = ? AND l.status = 'complete'""", (league_id,))["day"]


def rosters_now(league_id):
    """Everybody who is on a fantasy team now. Somebody can still be on one after leaving the pool."""
    return db.query("""SELECT r.fantasy_team_id, r.slot, r.player_id, r.pro_team_id, r.role, COALESCE(p.name, t.name) AS name
                       FROM roster_now r
                       LEFT JOIN players p ON p.id = r.player_id
                       LEFT JOIN pro_teams t ON t.id = r.pro_team_id
                       WHERE r.league_id = ?""", (league_id,))


def person(league_id, item):
    """A player or a pro team of the league's competitions, benched or knocked out as well. None for anybody else."""
    if item[0] == "team":
        return db.one("""SELECT NULL AS player_id, t.id AS pro_team_id, t.name, 'Team' AS role, t.id AS plays_for,
                                t.name AS pro_name, t.short_name
                         FROM league_competitions lc
                         JOIN competition_teams ct ON ct.competition_id = lc.competition_id
                         JOIN pro_teams t ON t.id = ct.pro_team_id
                         WHERE lc.league_id = ? AND t.id = ?""", (league_id, item[1]))
    return db.one("""SELECT p.id AS player_id, NULL AS pro_team_id, p.name, cp.role, t.id AS plays_for,
                            t.name AS pro_name, t.short_name
                     FROM league_competitions lc
                     JOIN competition_players cp ON cp.competition_id = lc.competition_id
                     JOIN players p ON p.id = cp.player_id
                     JOIN pro_teams t ON t.id = cp.pro_team_id
                     WHERE lc.league_id = ? AND p.id = ?
                     ORDER BY lc.position DESC LIMIT 1""", (league_id, item[1]))


def line_up_of(league_id, pro_team_id):
    """The players of a pro team who are in its line-up now."""
    return db.query("""SELECT lp.player_id, NULL AS pro_team_id, p.name, lp.role
                       FROM league_players lp JOIN players p ON p.id = lp.player_id
                       WHERE lp.league_id = ? AND lp.pro_team_id = ?""", (league_id, pro_team_id))


def games_of(league_id, item):
    """Every game of a player or a pro team in the competitions of this league, the oldest first."""
    return _games(item, "s.competition_id IN (SELECT competition_id FROM league_competitions WHERE league_id = ?)", league_id)


def older_games_of(item, before):
    """Every game from before this day, in any competition, for somebody who has not played in this one yet."""
    return _games(item, "s.match_date < ?", before)


def _games(item, where, value):
    """`where` comes from the two functions above, never from a visitor."""
    table, who = ("player_games", "player_id") if item[0] == "player" else ("team_games", "pro_team_id")
    return db.query(f"""
        SELECT x.*, g.game_no, s.id AS series_id, s.match_date, s.best_of, s.state, s.team_a_id, s.wins_a, s.wins_b,
               CASE WHEN s.team_a_id = x.pro_team_id THEN b.short_name ELSE a.short_name END AS against,
               (SELECT COUNT(*) FROM pro_games other WHERE other.series_id = s.id) AS stored
        FROM {table} x
        JOIN pro_games g ON g.id = x.game_id
        JOIN pro_series s ON s.id = g.series_id
        LEFT JOIN pro_teams a ON a.id = s.team_a_id
        LEFT JOIN pro_teams b ON b.id = s.team_b_id
        WHERE x.{who} = ? AND s.state <> 'cancelled' AND {where}
        ORDER BY s.match_date, s.starts_at, s.id, g.game_no""", (item[1], value))


def games_of_role(league_id, role):
    """What everybody with this role did in every game of the league's competitions, to compare with."""
    if role == "Team":
        return db.query("""SELECT x.*, s.id AS series_id, s.best_of, s.state, s.team_a_id, s.wins_a, s.wins_b
                           FROM league_competitions lc
                           JOIN pro_series s ON s.competition_id = lc.competition_id
                           JOIN pro_games g ON g.series_id = s.id
                           JOIN team_games x ON x.game_id = g.id
                           WHERE lc.league_id = ? AND s.state <> 'cancelled'
                           ORDER BY x.pro_team_id, s.id, g.game_no""", (league_id,))
    return db.query("""SELECT x.*
                       FROM league_competitions lc
                       JOIN competition_players cp ON cp.competition_id = lc.competition_id AND cp.role = ?
                       JOIN pro_series s ON s.competition_id = lc.competition_id
                       JOIN pro_games g ON g.series_id = s.id
                       JOIN player_games x ON x.game_id = g.id AND x.player_id = cp.player_id
                       WHERE lc.league_id = ? AND s.state <> 'cancelled'""", (role, league_id))


def ownership(league_id, item):
    """Every spell of a player or a pro team on a fantasy team of this league, the oldest first."""
    who = "player_id" if item[0] == "player" else "pro_team_id"
    return db.query(f"""SELECT r.fantasy_team_id, r.from_date, r.to_date, r.how, t.name AS team
                        FROM roster_spots r
                        JOIN fantasy_teams t ON t.league_id = r.league_id AND t.id = r.fantasy_team_id
                        WHERE r.league_id = ? AND r.{who} = ? ORDER BY r.from_date, r.id""", (league_id, item[1]))


def was_dropped(league_id, item):
    """True if some team of this league has let them go. Somebody who comes and goes on one day leaves no spell behind."""
    who = "drop_player_id" if item[0] == "player" else "drop_pro_team_id"
    return bool(db.one(f"SELECT 1 FROM roster_moves WHERE league_id = ? AND {who} = ? AND status = 'done'", (league_id, item[1])))


# ── One fantasy team ─────────────────────────────────────────────────────────

def points_by_slot(league_id, team_id):
    """{(week number, slot): points} of this team, for every week in which it has any."""
    rows = db.query("""SELECT w.week_no, s.slot, ROUND(SUM(s.points), 2) AS points
                       FROM fantasy_weeks w
                       JOIN scores s ON s.league_id = w.league_id AND s.match_date BETWEEN w.starts_on AND w.ends_on
                       WHERE w.league_id = ? AND s.fantasy_team_id = ?
                       GROUP BY w.week_no, s.slot""", (league_id, team_id))
    return {(row["week_no"], row["slot"]): row["points"] for row in rows}


def season_points(league_id, team_id):
    """{item: points} that each player and pro team has scored for this fantasy team in the whole season."""
    rows = db.query("""SELECT player_id, pro_team_id, ROUND(SUM(points), 2) AS points FROM scores
                       WHERE league_id = ? AND fantasy_team_id = ? GROUP BY player_id, pro_team_id""", (league_id, team_id))
    return {item_of(row): row["points"] for row in rows}


def drafted(league_id):
    """{item: fantasy team} of everybody who has been picked in the league's real draft so far."""
    rows = db.query("""SELECT s.player_id, s.pro_team_id, s.team_id
                       FROM draft_selections s JOIN drafts d ON d.league_id = s.league_id AND d.id = s.draft_id
                       WHERE s.league_id = ? AND d.kind = 'real' AND d.status <> 'cancelled'""", (league_id,))
    return {item_of(row): row["team_id"] for row in rows}
