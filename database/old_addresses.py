"""What blueprints/redirects.py looks up: what an address of the 2026 app was about, inside one league.

The old app wrote names in its addresses where this one has numbers. Trades and matchups kept their numbers when
the season of 2026 moved across.
"""

from database import connection as db


def team_named(league_id, name):
    """The id of the fantasy team with this name, or None."""
    return _id(db.one("SELECT id FROM fantasy_teams WHERE league_id = ? AND name = ? COLLATE NOCASE", (league_id, name)))


def player_named(league_id, name):
    """The id of the player with this name in the competitions of the league, or None. Two regions can both have a
    "Smash", so the league decides which one is meant."""
    return _id(db.one("""SELECT p.id FROM league_competitions lc
                         JOIN competition_players cp ON cp.competition_id = lc.competition_id
                         JOIN players p ON p.id = cp.player_id
                         WHERE lc.league_id = ? AND (p.name = ? OR p.id IN (SELECT player_id FROM player_names WHERE name = ?))
                         ORDER BY p.name = ? DESC, lc.position DESC LIMIT 1""", (league_id, name, name, name)))


def pro_team_named(league_id, name):
    """The id of the pro team, by any spelling that a source has used for it, or None."""
    return _id(db.one("""SELECT t.id FROM league_competitions lc
                         JOIN competition_teams ct ON ct.competition_id = lc.competition_id
                         JOIN pro_teams t ON t.id = ct.pro_team_id
                         WHERE lc.league_id = ? AND (t.name = ? OR t.id IN (SELECT pro_team_id FROM pro_team_names WHERE name = ?))
                         LIMIT 1""", (league_id, name, name)))


def matchup(league_id, matchup_id):
    return db.one("SELECT id, week_no FROM matchups WHERE league_id = ? AND id = ?", (league_id, matchup_id))


def series_of_game(league_id, game_name):
    """The id of the pro match with this game in it, by the name that the old app had for the game, or None."""
    return _id(db.one("""SELECT s.id FROM league_competitions lc
                         JOIN pro_series s ON s.competition_id = lc.competition_id
                         JOIN pro_games g ON g.series_id = s.id
                         WHERE lc.league_id = ? AND g.source = 'legacy' AND g.source_game_id = ?""", (league_id, game_name)))


def _id(row):
    return row["id"] if row else None
