"""Database access: players domain.

Extracted from database/__init__.py. Re-exported by database/__init__.py
so callers still write `import database as db; db.fn(...)`.
"""

from ._connection import get_db
from ._common import _SLOT_ORDER_CASE


def get_all_players():
    conn = get_db()
    rows = conn.execute("SELECT * FROM players ORDER BY role, player_name").fetchall()
    conn.close()
    return rows


def get_players_by_role(role):
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM players WHERE role = ? ORDER BY player_name", (role,)
    ).fetchall()
    conn.close()
    return rows


def get_players_with_stats(year=None):
    """
    Returns all players with aggregated season stats and their current fantasy team.
    Optionally filtered to a specific year (string e.g. '2025').
    Ordered by total fantasy points descending.
    """
    conn = get_db()
    rows = conn.execute(
        """
        SELECT
            p.id, p.player_name, p.team_name, p.role,
            COALESCE(p.image_url, '')  AS image_url,
            COALESCE(p.region, 'LCK') AS region,
            ft.team_name               AS fantasy_team_name,
            COUNT(gr.id)               AS games,
            COALESCE(ROUND(AVG(gr.kills),   1), 0) AS avg_kills,
            COALESCE(ROUND(AVG(gr.deaths),  1), 0) AS avg_deaths,
            COALESCE(ROUND(AVG(gr.assists), 1), 0) AS avg_assists,
            COALESCE(ROUND(AVG(gr.cs),      0), 0) AS avg_cs,
            COALESCE(ROUND(SUM(
                gr.kills * 3.0 + gr.deaths * -1.0 + gr.assists * 1.5 +
                (gr.cs / 10.0) * 0.5 + CASE WHEN gr.win THEN 2.0 ELSE 0.0 END
            ), 2), 0) AS total_pts,
            COALESCE(ROUND(AVG(
                gr.kills * 3.0 + gr.deaths * -1.0 + gr.assists * 1.5 +
                (gr.cs / 10.0) * 0.5 + CASE WHEN gr.win THEN 2.0 ELSE 0.0 END
            ), 2), 0) AS avg_pts,
            COALESCE(ROUND(AVG(CASE WHEN gr.win THEN 100.0 ELSE 0 END), 0), 0) AS win_pct
        FROM players p
        LEFT JOIN game_results gr
            ON  gr.player_name = p.player_name
            AND gr.player_name != gr.team_name
            AND (? IS NULL OR strftime('%Y', gr.date) = ?)
        LEFT JOIN draft_picks dp ON dp.player_id = p.id AND dp.slot != 'Team'
        LEFT JOIN fantasy_teams ft ON dp.fantasy_team_id = ft.id
        GROUP BY p.id
        ORDER BY total_pts DESC, p.team_name, p.role
        """,
        (year, year),
    ).fetchall()
    conn.close()
    return rows


def get_game_result_years():
    """Returns distinct years present in game_results, newest first."""
    conn = get_db()
    rows = conn.execute(
        "SELECT DISTINCT strftime('%Y', date) AS yr FROM game_results ORDER BY yr DESC"
    ).fetchall()
    conn.close()
    return [r["yr"] for r in rows if r["yr"]]


def upsert_player(player_name, team_name, role, image_url=None, region="LCK"):
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO players (player_name, team_name, role, image_url, region)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(player_name) DO UPDATE SET
                team_name = excluded.team_name,
                role      = excluded.role,
                image_url = COALESCE(excluded.image_url, players.image_url),
                region    = excluded.region
            """,
            (player_name, team_name, role, image_url, region),
        )
        conn.commit()
    finally:
        conn.close()


# ── Draft Picks ───────────────────────────────────────────────────────────────


def get_player_by_id(player_id):
    conn = get_db()
    row = conn.execute("SELECT * FROM players WHERE id = ?", (player_id,)).fetchone()
    conn.close()
    return row


def get_player_by_name(player_name):
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM players WHERE player_name = ?", (player_name,)
    ).fetchone()
    conn.close()
    return row


def get_player_game_log(player_name, start_date=None, end_date=None):
    """
    All game_results rows for a player (excluding team rows), newest first.
    Optionally restricted to [start_date, end_date] (inclusive, YYYY-MM-DD).
    """
    conn = get_db()
    if start_date and end_date:
        rows = conn.execute(
            """
            SELECT * FROM game_results
            WHERE player_name = ? AND player_name != team_name
              AND date BETWEEN ? AND ?
            ORDER BY date DESC, game_id ASC
            """,
            (player_name, start_date, end_date),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT * FROM game_results
            WHERE player_name = ? AND player_name != team_name
            ORDER BY date DESC, game_id ASC
            """,
            (player_name,),
        ).fetchall()
    conn.close()
    return rows


def get_players_with_stats_for_range(start_date, end_date, role=None):
    """Like get_players_with_stats but filtered to a specific date range."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT
            p.id, p.player_name, p.team_name, p.role,
            COALESCE(p.image_url, '')  AS image_url,
            COALESCE(p.region, 'LCK') AS region,
            ft.team_name               AS fantasy_team_name,
            COUNT(gr.id)               AS games,
            COALESCE(ROUND(AVG(gr.kills),   1), 0) AS avg_kills,
            COALESCE(ROUND(AVG(gr.deaths),  1), 0) AS avg_deaths,
            COALESCE(ROUND(AVG(gr.assists), 1), 0) AS avg_assists,
            COALESCE(ROUND(AVG(gr.cs),      0), 0) AS avg_cs,
            COALESCE(ROUND(SUM(
                gr.kills * 3.0 + gr.deaths * -1.0 + gr.assists * 1.5 +
                (gr.cs / 10.0) * 0.5 + CASE WHEN gr.win THEN 2.0 ELSE 0.0 END
            ), 2), 0) AS total_pts,
            COALESCE(ROUND(AVG(
                gr.kills * 3.0 + gr.deaths * -1.0 + gr.assists * 1.5 +
                (gr.cs / 10.0) * 0.5 + CASE WHEN gr.win THEN 2.0 ELSE 0.0 END
            ), 2), 0) AS avg_pts,
            COALESCE(ROUND(AVG(CASE WHEN gr.win THEN 100.0 ELSE 0 END), 0), 0) AS win_pct
        FROM players p
        LEFT JOIN game_results gr
            ON  gr.player_name = p.player_name
            AND gr.player_name != gr.team_name
            AND gr.date BETWEEN ? AND ?
        LEFT JOIN draft_picks dp ON dp.player_id = p.id AND dp.slot != 'Team'
        LEFT JOIN fantasy_teams ft ON dp.fantasy_team_id = ft.id
        GROUP BY p.id
        ORDER BY total_pts DESC, p.team_name, p.role
        """,
        (start_date, end_date),
    ).fetchall()
    conn.close()
    if role:
        rows = [r for r in rows if r["role"] == role]
    return rows


# ── Full season reset ─────────────────────────────────────────────────────────
