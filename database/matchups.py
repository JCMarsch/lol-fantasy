"""Database access: matchups domain.

Extracted from database/__init__.py. Re-exported by database/__init__.py
so callers still write `import database as db; db.fn(...)`.
"""

from ._connection import get_db
from ._common import _SLOT_ORDER_CASE


def insert_matchup(week_number, home_team_id, away_team_id):
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO matchups (week_number, home_team_id, away_team_id) VALUES (?, ?, ?)",
            (week_number, home_team_id, away_team_id),
        )
        conn.commit()
    finally:
        conn.close()


def get_all_matchups():
    """Regular-season matchups joined with team names, ordered by week then id."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT m.*,
               ht.team_name AS home_team_name, ht.owner_name AS home_owner,
               at.team_name AS away_team_name, at.owner_name AS away_owner,
               wt.team_name AS winner_team_name
        FROM matchups m
        JOIN fantasy_teams ht ON m.home_team_id = ht.id
        JOIN fantasy_teams at ON m.away_team_id = at.id
        LEFT JOIN fantasy_teams wt ON m.winner_team_id = wt.id
        WHERE m.match_type = 'regular'
        ORDER BY m.week_number, m.id
        """
    ).fetchall()
    conn.close()
    return rows


def get_matchup_by_id(matchup_id):
    conn = get_db()
    row = conn.execute(
        """
        SELECT m.*,
               ht.team_name AS home_team_name, ht.owner_name AS home_owner,
               at.team_name AS away_team_name, at.owner_name AS away_owner,
               wt.team_name AS winner_team_name
        FROM matchups m
        JOIN fantasy_teams ht ON m.home_team_id = ht.id
        JOIN fantasy_teams at ON m.away_team_id = at.id
        LEFT JOIN fantasy_teams wt ON m.winner_team_id = wt.id
        WHERE m.id = ?
        """,
        (matchup_id,),
    ).fetchone()
    conn.close()
    return row


def get_matchups_for_week(week_number):
    """Regular-season matchups for a specific week."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT m.*,
               ht.team_name AS home_team_name,
               at.team_name AS away_team_name,
               wt.team_name AS winner_team_name
        FROM matchups m
        JOIN fantasy_teams ht ON m.home_team_id = ht.id
        JOIN fantasy_teams at ON m.away_team_id = at.id
        LEFT JOIN fantasy_teams wt ON m.winner_team_id = wt.id
        WHERE m.week_number = ? AND m.match_type = 'regular'
        ORDER BY m.id
        """,
        (week_number,),
    ).fetchall()
    conn.close()
    return rows


def finalize_matchup(matchup_id, home_points, away_points, winner_team_id):
    conn = get_db()
    try:
        conn.execute(
            """
            UPDATE matchups
            SET home_points = ?, away_points = ?, winner_team_id = ?, status = 'completed'
            WHERE id = ?
            """,
            (home_points, away_points, winner_team_id, matchup_id),
        )
        conn.commit()
    finally:
        conn.close()


def get_team_record(team_id):
    """Returns {wins, losses, draws} from completed regular-season matchups only."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT home_team_id, away_team_id, winner_team_id
        FROM matchups
        WHERE status = 'completed'
          AND match_type = 'regular'
          AND (home_team_id = ? OR away_team_id = ?)
        """,
        (team_id, team_id),
    ).fetchall()
    conn.close()
    wins = losses = draws = 0
    for r in rows:
        if r["winner_team_id"] is None:
            draws += 1
        elif r["winner_team_id"] == team_id:
            wins += 1
        else:
            losses += 1
    return {"wins": wins, "losses": losses, "draws": draws}


def get_h2h_record(team_a_id, team_b_id):
    """Returns H2H stats between two teams across completed regular-season matchups."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT home_team_id, away_team_id, home_points, away_points, winner_team_id
        FROM matchups
        WHERE status = 'completed'
          AND match_type = 'regular'
          AND ((home_team_id = ? AND away_team_id = ?)
            OR (home_team_id = ? AND away_team_id = ?))
        """,
        (team_a_id, team_b_id, team_b_id, team_a_id),
    ).fetchall()
    conn.close()
    wins_a = wins_b = 0
    pts_a = pts_b = 0.0
    for r in rows:
        if r["winner_team_id"] == team_a_id:
            wins_a += 1
        elif r["winner_team_id"] == team_b_id:
            wins_b += 1
        if r["home_team_id"] == team_a_id:
            pts_a += r["home_points"] or 0
            pts_b += r["away_points"] or 0
        else:
            pts_b += r["home_points"] or 0
            pts_a += r["away_points"] or 0
    return {
        "wins_a": wins_a, "wins_b": wins_b,
        "pts_a": round(pts_a, 2), "pts_b": round(pts_b, 2),
        "games": len(rows),
    }


def has_schedule():
    """Returns True if any matchups have been generated."""
    conn = get_db()
    count = conn.execute("SELECT COUNT(*) FROM matchups").fetchone()[0]
    conn.close()
    return count > 0


def get_schedule_week_offset():
    """
    Returns the ISO week number of the first scheduled regular-season matchup.
    Used to display 'Week 1, 2, 3...' instead of raw ISO week numbers.
    """
    conn = get_db()
    row = conn.execute(
        "SELECT MIN(week_number) AS min_w FROM matchups WHERE match_type = 'regular'"
    ).fetchone()
    conn.close()
    return row["min_w"] or 1


# ── Playoff helpers ───────────────────────────────────────────────────────────


def insert_playoff_matchup(week_number, home_team_id, away_team_id, bracket, playoff_round):
    """Insert one playoff matchup row. Returns the new row id."""
    conn = get_db()
    try:
        cursor = conn.execute(
            """INSERT INTO matchups
               (week_number, home_team_id, away_team_id, status, match_type, bracket, playoff_round)
               VALUES (?, ?, ?, 'scheduled', 'playoff', ?, ?)""",
            (week_number, home_team_id, away_team_id, bracket, playoff_round),
        )
        matchup_id = cursor.lastrowid
        conn.commit()
    finally:
        conn.close()
    return matchup_id


def get_playoff_matchups():
    """All playoff matchups joined with team names, ordered by bracket / round / id."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT m.*,
               ht.team_name AS home_team_name,
               at.team_name AS away_team_name,
               wt.team_name AS winner_team_name
        FROM matchups m
        LEFT JOIN fantasy_teams ht ON m.home_team_id = ht.id
        LEFT JOIN fantasy_teams at ON m.away_team_id = at.id
        LEFT JOIN fantasy_teams wt ON m.winner_team_id = wt.id
        WHERE m.match_type = 'playoff'
        ORDER BY m.bracket DESC, m.playoff_round, m.id
        """
    ).fetchall()
    conn.close()
    return rows


def get_playoff_matchups_for_round(bracket, playoff_round):
    """Playoff matchups for a specific bracket + round, ordered by id."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT m.*,
               ht.team_name AS home_team_name,
               at.team_name AS away_team_name,
               wt.team_name AS winner_team_name
        FROM matchups m
        LEFT JOIN fantasy_teams ht ON m.home_team_id = ht.id
        LEFT JOIN fantasy_teams at ON m.away_team_id = at.id
        LEFT JOIN fantasy_teams wt ON m.winner_team_id = wt.id
        WHERE m.match_type = 'playoff' AND m.bracket = ? AND m.playoff_round = ?
        ORDER BY m.id
        """,
        (bracket, playoff_round),
    ).fetchall()
    conn.close()
    return rows


def get_playoff_matchups_for_week(week_number):
    """All playoff matchups for a specific week number."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT m.*,
               ht.team_name AS home_team_name,
               at.team_name AS away_team_name,
               wt.team_name AS winner_team_name
        FROM matchups m
        LEFT JOIN fantasy_teams ht ON m.home_team_id = ht.id
        LEFT JOIN fantasy_teams at ON m.away_team_id = at.id
        LEFT JOIN fantasy_teams wt ON m.winner_team_id = wt.id
        WHERE m.match_type = 'playoff' AND m.week_number = ?
        ORDER BY m.id
        """,
        (week_number,),
    ).fetchall()
    conn.close()
    return rows


def update_playoff_matchup_teams(matchup_id, home_team_id, away_team_id):
    conn = get_db()
    try:
        conn.execute(
            "UPDATE matchups SET home_team_id = ?, away_team_id = ? WHERE id = ?",
            (home_team_id, away_team_id, matchup_id),
        )
        conn.commit()
    finally:
        conn.close()


def delete_all_playoff_matchups():
    conn = get_db()
    try:
        conn.execute("DELETE FROM matchups WHERE match_type = 'playoff'")
        conn.commit()
    finally:
        conn.close()


def count_completed_playoff_matchups():
    conn = get_db()
    count = conn.execute(
        "SELECT COUNT(*) FROM matchups WHERE match_type = 'playoff' AND status = 'completed'"
    ).fetchone()[0]
    conn.close()
    return count


# ── Week Scores ───────────────────────────────────────────────────────────────


def upsert_week_score(week_number, fantasy_team_id, total_points):
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO week_scores (week_number, fantasy_team_id, total_points) VALUES (?, ?, ?)
            ON CONFLICT(week_number, fantasy_team_id) DO UPDATE SET total_points = excluded.total_points
            """,
            (week_number, fantasy_team_id, total_points),
        )
        conn.commit()
    finally:
        conn.close()


def get_week_scores(week_number):
    """Returns {fantasy_team_id: total_points} for the given week."""
    conn = get_db()
    rows = conn.execute(
        "SELECT fantasy_team_id, total_points FROM week_scores WHERE week_number = ?",
        (week_number,),
    ).fetchall()
    conn.close()
    return {r["fantasy_team_id"]: r["total_points"] for r in rows}


def get_all_week_scores_for_team(team_id):
    """All week_scores rows for a team, ordered by week_number."""
    conn = get_db()
    rows = conn.execute(
        "SELECT week_number, total_points FROM week_scores WHERE fantasy_team_id = ? ORDER BY week_number",
        (team_id,),
    ).fetchall()
    conn.close()
    return rows


def get_distinct_schedule_weeks():
    """All distinct week_numbers that have matchups, ordered ascending."""
    conn = get_db()
    rows = conn.execute(
        "SELECT DISTINCT week_number FROM matchups ORDER BY week_number"
    ).fetchall()
    conn.close()
    return [r["week_number"] for r in rows]


# ── Power Rankings ─────────────────────────────────────────────────────────────


def upsert_power_ranking(week_number, fantasy_team_id, rank, weighted_score,
                          previous_rank, blurb, calculated_at):
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO power_rankings
                (week_number, fantasy_team_id, rank, weighted_score, previous_rank, blurb, calculated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(week_number, fantasy_team_id) DO UPDATE SET
                rank           = excluded.rank,
                weighted_score = excluded.weighted_score,
                previous_rank  = excluded.previous_rank,
                blurb          = excluded.blurb,
                calculated_at  = excluded.calculated_at
            """,
            (week_number, fantasy_team_id, rank, weighted_score, previous_rank, blurb, calculated_at),
        )
        conn.commit()
    finally:
        conn.close()


def get_power_rankings(week_number):
    """Power rankings for a week ordered by rank ASC, with team names."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT pr.*, ft.team_name, ft.owner_name
        FROM power_rankings pr
        JOIN fantasy_teams ft ON pr.fantasy_team_id = ft.id
        WHERE pr.week_number = ?
        ORDER BY pr.rank ASC
        """,
        (week_number,),
    ).fetchall()
    conn.close()
    return rows


def get_distinct_ranked_weeks():
    """All week_numbers that have power rankings, newest first."""
    conn = get_db()
    rows = conn.execute(
        "SELECT DISTINCT week_number FROM power_rankings ORDER BY week_number DESC"
    ).fetchall()
    conn.close()
    return [r["week_number"] for r in rows]


# ── Trades ────────────────────────────────────────────────────────────────────
