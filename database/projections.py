"""What services/projections.py reads: who is in the competitions of a league, their last games, and the
matches still to come. Games of cancelled matches are left out, and so are games with a blank statistic:
a blank is not a nought, so it would pull an average down.
"""

from database import connection as db


def people(league_id):
    """{player id: (role, pro team id)} for everybody in the league's competitions, benched players too.
    If he is in two of them, the last one of the league counts."""
    rows = db.query("""SELECT cp.player_id, cp.role, cp.pro_team_id
                       FROM league_competitions lc
                       JOIN competition_players cp ON cp.competition_id = lc.competition_id
                       WHERE lc.league_id = ? ORDER BY lc.position""", (league_id,))
    return {row["player_id"]: (row["role"], row["pro_team_id"]) for row in rows}


def last_player_games(league_id, before, how_many):
    """The last games of each of those players, newest first. Any competition counts, because before the
    first match of a new season the last season is all there is."""
    return db.query("""
        SELECT * FROM (
            SELECT x.player_id, x.kills, x.deaths, x.assists, x.cs, x.win,
                   ROW_NUMBER() OVER (PARTITION BY x.player_id
                                      ORDER BY s.match_date DESC, s.id DESC, g.game_no DESC) AS newest
            FROM player_games x
            JOIN pro_games g ON g.id = x.game_id
            JOIN pro_series s ON s.id = g.series_id
            WHERE s.match_date < ? AND s.state <> 'cancelled'
              AND x.kills IS NOT NULL AND x.deaths IS NOT NULL AND x.assists IS NOT NULL AND x.cs IS NOT NULL
              AND x.player_id IN (SELECT cp.player_id FROM league_competitions lc
                                  JOIN competition_players cp ON cp.competition_id = lc.competition_id
                                  WHERE lc.league_id = ?)
        ) WHERE newest <= ? ORDER BY player_id, newest""", (before, league_id, how_many))


def last_team_games(league_id, before, how_many):
    """The same for the pro teams, with the result of the match each game belongs to."""
    return db.query("""
        SELECT * FROM (
            SELECT x.pro_team_id, x.win, x.deaths, x.barons, x.dragons,
                   s.id AS series_id, s.best_of, s.state, s.team_a_id, s.wins_a, s.wins_b,
                   ROW_NUMBER() OVER (PARTITION BY x.pro_team_id
                                      ORDER BY s.match_date DESC, s.id DESC, g.game_no DESC) AS newest
            FROM team_games x
            JOIN pro_games g ON g.id = x.game_id
            JOIN pro_series s ON s.id = g.series_id
            WHERE s.match_date < ? AND s.state <> 'cancelled'
              AND x.deaths IS NOT NULL AND x.barons IS NOT NULL AND x.dragons IS NOT NULL
              AND x.pro_team_id IN (SELECT ct.pro_team_id FROM league_competitions lc
                                    JOIN competition_teams ct ON ct.competition_id = lc.competition_id
                                    WHERE lc.league_id = ?)
        ) WHERE newest <= ? ORDER BY pro_team_id, newest""", (before, league_id, how_many))


def matches_to_come(league_id, first_day, last_day):
    """Matches of the league's competitions that are not counted yet, with the number of games already in. A match
    that is over is one of them until all its statistics are here: its points are still to come."""
    return db.query("""
        SELECT s.id, s.competition_id, s.team_a_id, s.team_b_id, s.best_of,
               (SELECT COUNT(*) FROM pro_games g WHERE g.series_id = s.id) AS played
        FROM league_competitions lc
        JOIN pro_series s ON s.competition_id = lc.competition_id
        WHERE lc.league_id = ? AND s.match_date BETWEEN ? AND ? AND s.state <> 'cancelled'
          -- 99: as long as it is not finished, more games may come
          AND (SELECT COUNT(*) FROM pro_games g WHERE g.series_id = s.id)
              < CASE s.state WHEN 'finished' THEN s.wins_a + s.wins_b ELSE 99 END
        ORDER BY s.match_date, s.starts_at, s.id""", (league_id, first_day, last_day))


def line_ups(league_id):
    """{(competition id, player id): pro team id} for the players who are in their team's line-up now."""
    rows = db.query("""SELECT cp.competition_id, cp.player_id, cp.pro_team_id
                       FROM league_competitions lc
                       JOIN competition_players cp ON cp.competition_id = lc.competition_id
                       WHERE lc.league_id = ? AND cp.active = 1""", (league_id,))
    return {(row["competition_id"], row["player_id"]): row["pro_team_id"] for row in rows}
