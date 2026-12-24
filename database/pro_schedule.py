"""Database access: pro_schedule domain.

Extracted from database/__init__.py. Re-exported by database/__init__.py
so callers still write `import database as db; db.fn(...)`.
"""

from ._connection import get_db
from ._common import _SLOT_ORDER_CASE, _sql_now


def get_pro_team_names():
    """Return sorted list of unique pro team names from the players table."""
    conn = get_db()
    rows = conn.execute(
        "SELECT DISTINCT team_name FROM players ORDER BY team_name"
    ).fetchall()
    conn.close()
    return [r["team_name"] for r in rows]


def get_pro_team_stats():
    """
    Returns {team_name: {games, wins, losses, win_pct, barons, dragons, approx_pts}}
    from game_results team rows (player_name == team_name).
    approx_pts = wins*5 + barons + dragons (excludes sweep/perfect bonuses).
    """
    conn = get_db()
    rows = conn.execute(
        """
        SELECT team_name,
               COUNT(*)       AS games,
               SUM(win)       AS wins,
               COUNT(*) - SUM(win) AS losses,
               ROUND(AVG(CASE WHEN win THEN 100.0 ELSE 0 END), 0) AS win_pct,
               SUM(barons)    AS barons,
               SUM(dragons)   AS dragons,
               SUM(win)*5 + SUM(barons) + SUM(dragons) AS approx_pts
        FROM game_results
        WHERE player_name = team_name
        GROUP BY team_name
        """
    ).fetchall()
    conn.close()
    return {r["team_name"]: r for r in rows}


def get_pro_team_stats_for_range(start_date, end_date):
    """Same as get_pro_team_stats but filtered to a date range."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT team_name,
               COUNT(*)       AS games,
               SUM(win)       AS wins,
               COUNT(*) - SUM(win) AS losses,
               ROUND(AVG(CASE WHEN win THEN 100.0 ELSE 0 END), 0) AS win_pct,
               SUM(barons)    AS barons,
               SUM(dragons)   AS dragons,
               SUM(win)*5 + SUM(barons) + SUM(dragons) AS approx_pts
        FROM game_results
        WHERE player_name = team_name
          AND date BETWEEN ? AND ?
        GROUP BY team_name
        """,
        (start_date, end_date),
    ).fetchall()
    conn.close()
    return {r["team_name"]: r for r in rows}


def upsert_pro_schedule(match_id, league_id, start_time, state, team_a, team_b, best_of, last_refreshed):
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO pro_schedule
                (match_id, league_id, start_time, state, team_a, team_b, best_of, last_refreshed)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(match_id) DO UPDATE SET
                league_id      = excluded.league_id,
                start_time     = excluded.start_time,
                state          = excluded.state,
                team_a         = excluded.team_a,
                team_b         = excluded.team_b,
                best_of        = excluded.best_of,
                last_refreshed = excluded.last_refreshed
            """,
            (match_id, league_id, start_time, state, team_a, team_b, best_of, last_refreshed),
        )
        conn.commit()
    finally:
        conn.close()


def get_pro_schedule_between(start_utc, end_utc):
    """Matches scheduled (or in-progress) within the window, ordered by start_time."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT * FROM pro_schedule
        WHERE start_time BETWEEN ? AND ?
        ORDER BY start_time
        """,
        (start_utc, end_utc),
    ).fetchall()
    conn.close()
    return rows


def get_pro_schedule_last_refresh():
    """Returns the latest last_refreshed value in pro_schedule, or None if empty."""
    conn = get_db()
    row = conn.execute("SELECT MAX(last_refreshed) AS t FROM pro_schedule").fetchone()
    conn.close()
    return row["t"] if row else None


def get_upcoming_pro_schedule(league_id, limit=30):
    """Non-completed series with start_time in the future, ordered soonest first."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT * FROM pro_schedule
        WHERE league_id = ?
          AND state != 'completed'
          AND start_time >= ?
        ORDER BY start_time
        LIMIT ?
        """,
        (league_id, _sql_now(), limit),
    ).fetchall()
    conn.close()
    return rows


def get_recent_pro_schedule(league_id, limit=10):
    """Completed series, most recent first."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT * FROM pro_schedule
        WHERE league_id = ? AND state = 'completed'
        ORDER BY start_time DESC
        LIMIT ?
        """,
        (league_id, limit),
    ).fetchall()
    conn.close()
    return rows


def upsert_pro_standing(team_name, league_id, tournament_id, stage_name, wins, losses, rank, last_refreshed):
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO pro_standings
                (team_name, league_id, tournament_id, stage_name, wins, losses, rank, last_refreshed)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(team_name) DO UPDATE SET
                league_id      = excluded.league_id,
                tournament_id  = excluded.tournament_id,
                stage_name     = excluded.stage_name,
                wins           = excluded.wins,
                losses         = excluded.losses,
                rank           = excluded.rank,
                last_refreshed = excluded.last_refreshed
            """,
            (team_name, league_id, tournament_id, stage_name, wins, losses, rank, last_refreshed),
        )
        conn.commit()
    finally:
        conn.close()


def get_pro_standings(league_id):
    """Returns per-team standings rows for a league, ranked ascending."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT * FROM pro_standings
        WHERE league_id = ?
        ORDER BY
          CASE WHEN rank IS NULL THEN 1 ELSE 0 END,
          rank ASC,
          wins DESC,
          losses ASC
        """,
        (league_id,),
    ).fetchall()
    conn.close()
    return rows


def get_pro_team_series(team_name):
    """
    Returns series history for a pro team grouped by (date, opponent_name),
    ordered most-recent first.

    Each entry: {date, opponent, games: [{game_number, win, barons, dragons}],
                 team_wins, opp_wins}
    """
    conn = get_db()
    rows = conn.execute(
        """
        SELECT date, opponent_name, series_game_number, win, barons, dragons, game_id
        FROM game_results
        WHERE team_name = ? AND player_name = team_name
          AND opponent_name IS NOT NULL AND opponent_name != ''
        ORDER BY date DESC, game_id ASC
        """,
        (team_name,),
    ).fetchall()
    conn.close()

    series = []
    idx_map = {}  # (date, opponent) → index in series list
    for r in rows:
        key = (r["date"], r["opponent_name"])
        if key not in idx_map:
            idx_map[key] = len(series)
            series.append({
                "date":      r["date"],
                "opponent":  r["opponent_name"],
                "games":     [],
                "team_wins": 0,
                "opp_wins":  0,
            })
        s = series[idx_map[key]]
        s["games"].append({
            "game_number": len(s["games"]) + 1,   # position in arrival order (already sorted by game_id ASC)
            "win":         bool(r["win"]),
            "barons":      r["barons"],
            "dragons":     r["dragons"],
        })
        if r["win"]:
            s["team_wins"] += 1
        else:
            s["opp_wins"] += 1
    return series


# ── Users ─────────────────────────────────────────────────────────────────────


def get_lck_games():
    """
    Returns unique pro games derived from team rows, grouped by base_game_id.
    Uses a self-join on base_game_id to pair each game's two teams.
    """
    conn = get_db()
    rows = conn.execute("""
        SELECT
            t1.date,
            CASE WHEN t1.team_name < t2.team_name THEN t1.team_name ELSE t2.team_name END AS team_a,
            CASE WHEN t1.team_name < t2.team_name THEN t2.team_name ELSE t1.team_name END AS team_b,
            t1.series_game_number,
            CASE WHEN t1.team_name <= t2.team_name THEN t1.win ELSE t2.win END AS team_a_win,
            t1.base_game_id
        FROM game_results t1
        JOIN game_results t2
            ON  t2.base_game_id = t1.base_game_id
            AND t2.player_name  = t2.team_name
            AND t2.team_name   != t1.team_name
            AND t1.team_name    < t2.team_name
        WHERE t1.player_name  = t1.team_name
          AND t1.base_game_id IS NOT NULL AND t1.base_game_id != ''
        ORDER BY t1.date DESC, team_a, t1.series_game_number
    """).fetchall()
    conn.close()
    return rows


def get_lck_game_detail(base_game_id):
    """
    Returns player rows for a single game identified by base_game_id,
    with fantasy ownership info.  Excludes team-summary rows.
    """
    conn = get_db()
    rows = conn.execute("""
        SELECT
            gr.player_name, gr.team_name, gr.date, gr.series_game_number,
            gr.kills, gr.deaths, gr.assists, gr.cs, gr.win, gr.champion,
            p.role, p.id AS player_id,
            dp.fantasy_team_id,
            ft.team_name AS fantasy_team_name
        FROM game_results gr
        LEFT JOIN players p ON p.player_name = gr.player_name
        LEFT JOIN draft_picks dp ON dp.player_id = p.id
        LEFT JOIN fantasy_teams ft ON ft.id = dp.fantasy_team_id
        WHERE gr.base_game_id = ?
          AND gr.player_name != gr.team_name
        ORDER BY gr.team_name, p.role
    """, (base_game_id,)).fetchall()
    # Note: fantasy_teams uses 'team_name' not 'name'
    conn.close()
    return rows
