"""Database access: scores domain.

Extracted from database/__init__.py. Re-exported by database/__init__.py
so callers still write `import database as db; db.fn(...)`.
"""

from ._connection import get_db
from ._common import _SLOT_ORDER_CASE, _sql_now


def insert_game_result(date, player_name, team_name, kills, deaths, assists,
                        cs, win, first_blood, barons, dragons, game_id,
                        opponent_name="", series_game_number=1, champion="",
                        base_game_id=""):
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT OR IGNORE INTO game_results
                (date, player_name, team_name, kills, deaths, assists,
                 cs, win, first_blood, barons, dragons, game_id,
                 opponent_name, series_game_number, champion, base_game_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (date, player_name, team_name, kills, deaths, assists,
             cs, win, first_blood, barons, dragons, game_id,
             opponent_name, series_game_number, champion, base_game_id),
        )
        inserted = conn.execute("SELECT changes()").fetchone()[0]
        conn.commit()
    finally:
        conn.close()
    return inserted > 0


def get_results_for_date(date):
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM game_results WHERE date = ?", (date,)
    ).fetchall()
    conn.close()
    return rows


def has_results_for_date(date):
    conn = get_db()
    count = conn.execute(
        "SELECT COUNT(*) FROM game_results WHERE date = ?", (date,)
    ).fetchone()[0]
    conn.close()
    return count > 0


# ── Fantasy Scores ────────────────────────────────────────────────────────────


def upsert_fantasy_score(date, fantasy_team_id, player_name, slot, points):
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO fantasy_scores (date, fantasy_team_id, player_name, slot, points)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT DO NOTHING
            """,
            (date, fantasy_team_id, player_name, slot, points),
        )
        conn.commit()
    finally:
        conn.close()


def get_scores_for_date(date):
    conn = get_db()
    rows = conn.execute(
        f"""
        SELECT fs.*, ft.team_name, ft.owner_name
        FROM fantasy_scores fs
        JOIN fantasy_teams ft ON fs.fantasy_team_id = ft.id
        WHERE fs.date = ?
        ORDER BY ft.team_name, {_SLOT_ORDER_CASE.format(col='fs.slot')}
        """,
        (date,),
    ).fetchall()
    conn.close()
    return rows


def get_standings():
    conn = get_db()
    rows = conn.execute(
        """
        SELECT ft.id, ft.team_name, ft.owner_name,
               ROUND(COALESCE(SUM(fs.points), 0), 2) AS total_points
        FROM fantasy_teams ft
        LEFT JOIN fantasy_scores fs ON ft.id = fs.fantasy_team_id
        GROUP BY ft.id
        ORDER BY total_points DESC
        """,
    ).fetchall()
    conn.close()
    return rows


def get_standings_with_weekly(week_start, week_end, season_start=None):
    """Returns standings with both weekly (Mon-Sun) and season totals.
    If season_start is given, total_points only counts scores on or after that date."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT ft.id, ft.team_name, ft.owner_name,
               ROUND(COALESCE(SUM(CASE WHEN fs.date BETWEEN ? AND ? THEN fs.points ELSE 0 END), 0), 2) AS week_points,
               ROUND(COALESCE(SUM(CASE WHEN (? IS NULL OR fs.date >= ?) THEN fs.points ELSE 0 END), 0), 2) AS total_points
        FROM fantasy_teams ft
        LEFT JOIN fantasy_scores fs ON ft.id = fs.fantasy_team_id
        GROUP BY ft.id
        ORDER BY total_points DESC
        """,
        (week_start, week_end, season_start, season_start),
    ).fetchall()
    conn.close()
    return rows


def get_standings_prev_week(prev_week_end, season_start=None):
    """Returns fantasy teams ordered by total_points accumulated up to prev_week_end.
    Used to compute week-over-week standings movement."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT ft.id,
               ROUND(COALESCE(SUM(
                   CASE WHEN (? IS NULL OR fs.date >= ?) AND fs.date <= ? THEN fs.points ELSE 0 END
               ), 0), 2) AS total_points
        FROM fantasy_teams ft
        LEFT JOIN fantasy_scores fs ON ft.id = fs.fantasy_team_id
        GROUP BY ft.id
        ORDER BY total_points DESC
        """,
        (season_start, season_start, prev_week_end),
    ).fetchall()
    conn.close()
    return rows


def get_games_played_this_week(week_start, week_end):
    """Returns {pro_team_name: game_count} for team-level rows in the current week."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT team_name, COUNT(DISTINCT base_game_id) AS cnt
        FROM game_results
        WHERE player_name = team_name
          AND date BETWEEN ? AND ?
        GROUP BY team_name
        """,
        (week_start, week_end),
    ).fetchall()
    conn.close()
    return {r["team_name"]: r["cnt"] for r in rows}


def get_player_week_stats(player_names, week_start, week_end):
    """Return summed game stats for a list of players over a date range.

    Returns {player_name: {kills, assists, deaths, cs, games}} for player rows only
    (excludes team-level rows where player_name == team_name).
    """
    if not player_names:
        return {}
    conn = get_db()
    placeholders = ",".join("?" * len(player_names))
    rows = conn.execute(
        f"""
        SELECT player_name,
               SUM(kills)   AS kills,
               SUM(assists) AS assists,
               SUM(deaths)  AS deaths,
               SUM(cs)      AS cs,
               COUNT(*)     AS games
        FROM game_results
        WHERE player_name IN ({placeholders})
          AND player_name != team_name
          AND date BETWEEN ? AND ?
        GROUP BY player_name
        """,
        (*player_names, week_start, week_end),
    ).fetchall()
    conn.close()
    return {r["player_name"]: dict(r) for r in rows}


def get_player_week_stats_per_game(player_names, team_names, week_start, week_end):
    """Per-game breakdown for stacked chart detail.

    Returns:
      players: {player_name: [{base_game_id, opponent_name, champion, kills, assists, deaths, cs, win, series_game_number}]}
      teams:   {team_name:   [{base_game_id, opponent_name, wins, barons, dragons}]}
    """
    players, teams = {}, {}
    if not player_names and not team_names:
        return players, teams
    conn = get_db()

    if player_names:
        ph = ",".join("?" * len(player_names))
        rows = conn.execute(
            f"""
            SELECT player_name, base_game_id, opponent_name, champion,
                   kills, assists, deaths, cs, win, series_game_number
            FROM game_results
            WHERE player_name IN ({ph})
              AND player_name != team_name
              AND date BETWEEN ? AND ?
            ORDER BY player_name, base_game_id
            """,
            (*player_names, week_start, week_end),
        ).fetchall()
        for r in rows:
            players.setdefault(r["player_name"], []).append(dict(r))

    if team_names:
        ph = ",".join("?" * len(team_names))
        rows = conn.execute(
            f"""
            SELECT team_name, base_game_id, opponent_name,
                   win AS wins, barons, dragons
            FROM game_results
            WHERE team_name IN ({ph})
              AND player_name = team_name
              AND date BETWEEN ? AND ?
            ORDER BY team_name, base_game_id
            """,
            (*team_names, week_start, week_end),
        ).fetchall()
        for r in rows:
            teams.setdefault(r["team_name"], []).append(dict(r))

    conn.close()
    return players, teams


def get_player_season_stat_avgs(player_names):
    """Per-game season averages for kills/assists/deaths/cs for a list of players."""
    if not player_names:
        return {}
    conn = get_db()
    placeholders = ",".join("?" * len(player_names))
    rows = conn.execute(
        f"""
        SELECT player_name,
               ROUND(AVG(kills),   2) AS kills_avg,
               ROUND(AVG(assists), 2) AS assists_avg,
               ROUND(AVG(deaths),  2) AS deaths_avg,
               ROUND(AVG(cs),      2) AS cs_avg
        FROM game_results
        WHERE player_name IN ({placeholders})
          AND player_name != team_name
        GROUP BY player_name
        """,
        player_names,
    ).fetchall()
    conn.close()
    return {r["player_name"]: dict(r) for r in rows}


def get_team_week_stats(team_names, week_start, week_end):
    """Summed wins/barons/dragons and game count for team-level rows over a date range."""
    if not team_names:
        return {}
    conn = get_db()
    placeholders = ",".join("?" * len(team_names))
    rows = conn.execute(
        f"""
        SELECT team_name,
               SUM(win)     AS wins,
               SUM(barons)  AS barons,
               SUM(dragons) AS dragons,
               COUNT(*)     AS games
        FROM game_results
        WHERE team_name IN ({placeholders})
          AND player_name = team_name
          AND date BETWEEN ? AND ?
        GROUP BY team_name
        """,
        (*team_names, week_start, week_end),
    ).fetchall()
    conn.close()
    return {r["team_name"]: dict(r) for r in rows}


def get_games_played_this_week_by_series(week_start, week_end):
    """Count games played per series this week.

    Returns {frozenset({team_a, team_b}): games_played}. Uses team-level rows (player_name = team_name)
    and counts distinct base_game_id per unordered team pair, so both halves of the pairing
    contribute to the same series count.
    """
    conn = get_db()
    rows = conn.execute(
        """
        SELECT base_game_id, team_name, opponent_name
        FROM game_results
        WHERE player_name = team_name
          AND date BETWEEN ? AND ?
          AND opponent_name != ''
        """,
        (week_start, week_end),
    ).fetchall()
    conn.close()
    # Deduplicate by base_game_id — each series game appears twice (once per team row)
    games_by_id = {r["base_game_id"]: frozenset([r["team_name"], r["opponent_name"]]) for r in rows}
    counts: dict[frozenset, int] = {}
    for pair in games_by_id.values():
        if len(pair) != 2:
            continue
        counts[pair] = counts.get(pair, 0) + 1
    return counts


def get_series_scores_this_week(week_start, week_end):
    """Per-series per-team wins played so far this week.

    Returns {frozenset({team_a, team_b}): {team_a: wins, team_b: wins}}.
    Each team row (player_name = team_name) carries that team's own win flag for
    that game, so we tally wins per team under the unordered pair key.
    """
    conn = get_db()
    rows = conn.execute(
        """
        SELECT team_name, opponent_name, win
        FROM game_results
        WHERE player_name = team_name
          AND date BETWEEN ? AND ?
          AND opponent_name != ''
        """,
        (week_start, week_end),
    ).fetchall()
    conn.close()
    scores: dict[frozenset, dict[str, int]] = {}
    for r in rows:
        team = r["team_name"]
        opp = r["opponent_name"]
        if not team or not opp:
            continue
        key = frozenset([team, opp])
        bucket = scores.setdefault(key, {team: 0, opp: 0})
        bucket.setdefault(team, 0)
        bucket.setdefault(opp, 0)
        if r["win"]:
            bucket[team] += 1
    return scores


def upsert_player_form(
    player_name, season_avg, last_3_avg, form_indicator, last_updated,
    avg_ppg_wins=0.0, avg_ppg_losses=0.0,
):
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO player_form (
                player_name, season_avg, last_3_avg, form_indicator, last_updated,
                avg_ppg_wins, avg_ppg_losses
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(player_name) DO UPDATE SET
                season_avg     = excluded.season_avg,
                last_3_avg     = excluded.last_3_avg,
                form_indicator = excluded.form_indicator,
                last_updated   = excluded.last_updated,
                avg_ppg_wins   = excluded.avg_ppg_wins,
                avg_ppg_losses = excluded.avg_ppg_losses
            """,
            (
                player_name, season_avg, last_3_avg, form_indicator, last_updated,
                avg_ppg_wins, avg_ppg_losses,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def get_player_form(player_name):
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM player_form WHERE player_name = ?", (player_name,)
    ).fetchone()
    conn.close()
    return row


def get_all_player_form():
    """Returns {player_name: row} dict for bulk lookups."""
    conn = get_db()
    rows = conn.execute("SELECT * FROM player_form").fetchall()
    conn.close()
    return {r["player_name"]: r for r in rows}


def get_player_vs_opponent_avg(player_name, opponent_name):
    """Average fantasy points for player in games where their pro team faced opponent_name."""
    if not player_name or not opponent_name:
        return None
    conn = get_db()
    row = conn.execute(
        """SELECT ROUND(AVG(fs.points), 2) AS avg_pts
           FROM fantasy_scores fs
           JOIN game_results gr ON gr.player_name = fs.player_name AND gr.date = fs.date
           WHERE fs.player_name = ? AND gr.opponent_name = ?""",
        (player_name, opponent_name),
    ).fetchone()
    conn.close()
    return row["avg_pts"] if row and row["avg_pts"] is not None else None


def get_upcoming_matches_for_team(team_name, limit=50):
    """All future scheduled pro_schedule rows involving team_name."""
    conn = get_db()
    rows = conn.execute(
        """SELECT * FROM pro_schedule
           WHERE (team_a = ? OR team_b = ?)
             AND state != 'completed'
             AND start_time >= ?
           ORDER BY start_time LIMIT ?""",
        (team_name, team_name, _sql_now(), limit),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_player_pts_bulk(player_names, week_start, week_end):
    """Returns {player_name: {week_pts, season_pts}} for a list of players.
    Queries game_results directly so it works for free agents too."""
    if not player_names:
        return {}
    conn = get_db()
    placeholders = ",".join("?" * len(player_names))
    score_expr = (
        "kills * 3.0 + deaths * -1.0 + assists * 1.5 "
        "+ (cs / 10.0) * 0.5 + CASE WHEN win THEN 2.0 ELSE 0.0 END"
    )
    rows = conn.execute(
        f"""
        SELECT player_name,
               ROUND(SUM(CASE WHEN date BETWEEN ? AND ?
                         THEN {score_expr} ELSE 0 END), 1) AS week_pts,
               ROUND(SUM({score_expr}), 1) AS season_pts
        FROM game_results
        WHERE player_name IN ({placeholders})
          AND player_name != team_name
        GROUP BY player_name
        """,
        [week_start, week_end] + list(player_names),
    ).fetchall()
    conn.close()
    return {r["player_name"]: {"week_pts": r["week_pts"] or 0.0,
                                "season_pts": r["season_pts"] or 0.0}
            for r in rows}


# ── Notifications ─────────────────────────────────────────────────────────────


def get_weeks_with_data():
    """
    Returns list of dicts {iso_year, iso_week, label, start_date, end_date}
    for each ISO week that has game results, newest first.
    ISO week derived from Python (correct), not SQLite strftime.
    """
    from datetime import date as _date
    conn = get_db()
    dates = conn.execute(
        "SELECT DISTINCT date FROM game_results ORDER BY date DESC"
    ).fetchall()
    conn.close()

    seen = set()
    result = []
    for row in dates:
        try:
            d = _date.fromisoformat(row["date"])
        except (ValueError, TypeError):
            continue
        iso = d.isocalendar()
        key = (iso[0], iso[1])  # (iso_year, iso_week)
        if key in seen:
            continue
        seen.add(key)
        yr, wk = iso[0], iso[1]
        start = _date.fromisocalendar(yr, wk, 1)  # Monday
        end   = _date.fromisocalendar(yr, wk, 7)  # Sunday
        result.append({
            "iso_year":   yr,
            "iso_week":   wk,
            "label":      f"{yr} W{wk} ({start.strftime('%b %d')}–{end.strftime('%b %d')})",
            "start_date": str(start),
            "end_date":   str(end),
        })
    return result
