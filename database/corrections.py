"""SQL for what the site admin has put right by hand in the results. The rules are in services/corrections.py.

    from database import corrections as store
"""

from database import connection as db

_ROWS = """SELECT c.*, m.display_name AS made_by_name, u.display_name AS undone_by_name, g.series_id, g.game_no,
                  a.short_name AS short_a, b.short_name AS short_b
           FROM corrections c
           JOIN users m ON m.id = c.made_by
           LEFT JOIN users u ON u.id = c.undone_by
           LEFT JOIN pro_games g ON g.id = c.game_id
           LEFT JOIN pro_series s ON s.id = g.series_id
           LEFT JOIN pro_teams a ON a.id = s.team_a_id
           LEFT JOIN pro_teams b ON b.id = s.team_b_id"""


def add(competition_id, made_by, made_at, said, before_json, game_id=None, player_id=None, now_player_id=None, winner_id=None):
    db.query("""INSERT INTO corrections (competition_id, game_id, player_id, now_player_id, winner_id, said, before_json,
                                         made_by, made_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
             (competition_id, game_id, player_id, now_player_id, winner_id, said, before_json, made_by, made_at))


def one(correction_id):
    return db.one("SELECT * FROM corrections WHERE id = ?", (correction_id,))


def set_undone(correction_id, user_id, now):
    db.query("UPDATE corrections SET undone_by = ?, undone_at = ? WHERE id = ?", (user_id, now, correction_id))


def of_competition(competition_id):
    """All of them with the names a page shows, the newest first."""
    return db.query(f"{_ROWS} WHERE c.competition_id = ? ORDER BY c.id DESC", (competition_id,))


def alive(competition_id):
    """Those that count, so not the ones that were undone. The newest first."""
    return db.query("SELECT * FROM corrections WHERE competition_id = ? AND undone_at IS NULL ORDER BY id DESC",
                    (competition_id,))


def winners_in(series_id):
    """The numbers of the games of this series whose winner was put right by hand."""
    rows = db.query("""SELECT DISTINCT g.game_no FROM corrections c JOIN pro_games g ON g.id = c.game_id
                       WHERE g.series_id = ? AND c.winner_id IS NOT NULL AND c.undone_at IS NULL""", (series_id,))
    return {row["game_no"] for row in rows}


def of_winners(series_id):
    """The corrections of a winner in this series that count, the oldest first."""
    return db.query("""SELECT c.* FROM corrections c JOIN pro_games g ON g.id = c.game_id
                       WHERE g.series_id = ? AND c.winner_id IS NOT NULL AND c.undone_at IS NULL ORDER BY c.id""", (series_id,))


def days_changed_since(league_id, moment):
    """{(competition id, match day)} of the results that were put right, or back, after this moment."""
    rows = db.query("""SELECT DISTINCT s.competition_id, s.match_date FROM league_competitions lc
                       JOIN corrections c ON c.competition_id = lc.competition_id
                       JOIN pro_games g ON g.id = c.game_id
                       JOIN pro_series s ON s.id = g.series_id
                       WHERE lc.league_id = ? AND (c.made_at >= ? OR c.undone_at >= ?)""", (league_id, moment, moment))
    return {(row["competition_id"], row["match_date"]) for row in rows}


def leagues_on_day(competition_id, day):
    """The running leagues that play with this competition and have a week on this day."""
    rows = db.query("""SELECT DISTINCT l.id FROM leagues l
                       JOIN league_competitions lc ON lc.league_id = l.id
                       JOIN fantasy_weeks w ON w.league_id = l.id AND ? BETWEEN w.starts_on AND w.ends_on
                       WHERE lc.competition_id = ? AND l.status = 'active' ORDER BY l.id  -- all leagues""",
                    (day, competition_id))
    return [row["id"] for row in rows]


def leagues_following(competition_id):
    rows = db.query("""SELECT l.id FROM leagues l JOIN league_competitions lc ON lc.league_id = l.id
                       WHERE lc.competition_id = ? AND l.status <> 'complete' ORDER BY l.id  -- all leagues""",
                    (competition_id,))
    return [row["id"] for row in rows]
