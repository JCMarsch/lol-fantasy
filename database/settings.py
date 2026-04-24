"""Database access: settings domain.

Extracted from database/__init__.py. Re-exported by database/__init__.py
so callers still write `import database as db; db.fn(...)`.
"""

from ._connection import get_db
from ._common import _SLOT_ORDER_CASE


def upsert_team_logo(team_name, logo_url):
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO team_logos (team_name, logo_url) VALUES (?, ?) "
            "ON CONFLICT(team_name) DO UPDATE SET logo_url = excluded.logo_url",
            (team_name, logo_url),
        )
        conn.commit()
    finally:
        conn.close()


def get_all_team_logos():
    """Returns {team_name: logo_url} for all stored logos."""
    conn = get_db()
    rows = conn.execute("SELECT team_name, logo_url FROM team_logos").fetchall()
    conn.close()
    return {r["team_name"]: r["logo_url"] for r in rows}


# ── League Settings ───────────────────────────────────────────────────────────

_LEAGUE_SETTINGS_DEFAULTS = {
    # Player scoring
    "kill_pts":            "3.0",
    "death_pts":           "-1.0",
    "assist_pts":          "1.5",
    "cs_per_10_pts":       "0.5",
    "win_bonus_pts":       "2.0",
    # Team scoring
    "team_win_pts":        "5.0",
    "baron_pts":           "1.0",
    "dragon_pts":          "1.0",
    "clean_sweep_pts":     "3.0",
    "perfect_game_pts":    "5.0",
    # Roster lock (0=Mon … 6=Sun); lock Tue 22:00 UTC → Sun 22:00 UTC (= 11pm BST)
    "lock_day":            "1",
    "lock_hour_utc":       "22",
    "unlock_hour_utc":     "22",
    # Waiver window
    "waiver_window_hours": "24",
    # Season
    "season_start_date":   "",
    # Playoffs
    "playoffs_enabled":    "0",
    "playoff_start_week":  "",
    # Data source
    "csv_url":             "https://drive.google.com/uc?export=download&id=1hnpbrUpBMS1TZI7IovfpKeZfWJH1Aptm",
}


def get_league_settings() -> dict:
    """Returns all league settings merged with defaults."""
    conn = get_db()
    rows = conn.execute("SELECT key, value FROM league_settings").fetchall()
    conn.close()
    result = _LEAGUE_SETTINGS_DEFAULTS.copy()
    result.update({r["key"]: r["value"] for r in rows})
    return result


def set_league_settings(settings: dict):
    """Bulk-upsert league settings."""
    conn = get_db()
    for key, value in settings.items():
        conn.execute(
            "INSERT OR REPLACE INTO league_settings (key, value) VALUES (?, ?)",
            (key, str(value)),
        )
    conn.commit()
    conn.close()


def get_last_updated():
    """Returns the most recent date in game_results, or None."""
    conn = get_db()
    row = conn.execute("SELECT MAX(date) AS last_date FROM game_results").fetchone()
    conn.close()
    return row["last_date"] if row else None


def insert_notification(fantasy_team_id, message, created_at):
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO notifications (fantasy_team_id, message, created_at) VALUES (?, ?, ?)",
            (fantasy_team_id, message, created_at),
        )
        conn.commit()
    finally:
        conn.close()


def get_notifications_for_team(team_id):
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM notifications WHERE fantasy_team_id = ? ORDER BY created_at DESC",
        (team_id,),
    ).fetchall()
    conn.close()
    return rows


def get_unread_count(team_id):
    conn = get_db()
    count = conn.execute(
        "SELECT COUNT(*) FROM notifications WHERE fantasy_team_id = ? AND read = 0",
        (team_id,),
    ).fetchone()[0]
    conn.close()
    return count


def mark_all_read(team_id):
    conn = get_db()
    try:
        conn.execute(
            "UPDATE notifications SET read = 1 WHERE fantasy_team_id = ?", (team_id,)
        )
        conn.commit()
    finally:
        conn.close()


def full_season_reset():
    """
    Wipes all runtime season data: scores, game results, waivers, matchups,
    trades, rankings, notifications, draft picks, and queues.
    Does NOT delete teams, players, or users.
    """
    conn = get_db()
    try:
        tables = [
            "fantasy_scores",
            "game_results",
            "waiver_claims",
            "waivers",
            "waiver_priority",
            "matchups",
            "week_scores",
            "power_rankings",
            "trade_votes",
            "trade_players",
            "trades",
            "player_form",
            "notifications",
            "draft_picks",
            "draft_queue",
            "queued_moves",
        ]
        for t in tables:
            conn.execute(f"DELETE FROM {t}")
        conn.commit()
    finally:
        conn.close()


# ── Queued Moves ──────────────────────────────────────────────────────────────


def insert_queued_move(move_type, fantasy_team_id, user_id, payload_json, queued_at):
    conn = get_db()
    try:
        cur = conn.execute(
            """INSERT INTO queued_moves
               (move_type, fantasy_team_id, user_id, payload, queued_at)
               VALUES (?, ?, ?, ?, ?)""",
            (move_type, fantasy_team_id, user_id, payload_json, queued_at),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def get_queued_moves_for_team(fantasy_team_id):
    conn = get_db()
    rows = conn.execute(
        """SELECT qm.*, ft.team_name as team_name
           FROM queued_moves qm
           JOIN fantasy_teams ft ON ft.id = qm.fantasy_team_id
           WHERE qm.fantasy_team_id = ? AND qm.status = 'pending'
           ORDER BY qm.queued_at""",
        (fantasy_team_id,),
    ).fetchall()
    conn.close()
    return rows


def get_all_pending_queued_moves():
    conn = get_db()
    rows = conn.execute(
        """SELECT qm.*, ft.team_name as team_name
           FROM queued_moves qm
           JOIN fantasy_teams ft ON ft.id = qm.fantasy_team_id
           WHERE qm.status = 'pending'
           ORDER BY qm.queued_at""",
    ).fetchall()
    conn.close()
    return rows


def cancel_queued_move(move_id, fantasy_team_id):
    """Cancel a pending queued move. Pass fantasy_team_id=None for admin (no ownership check)."""
    conn = get_db()
    try:
        if fantasy_team_id is None:
            conn.execute(
                "UPDATE queued_moves SET status='cancelled' WHERE id=? AND status='pending'",
                (move_id,),
            )
        else:
            conn.execute(
                "UPDATE queued_moves SET status='cancelled' "
                "WHERE id=? AND fantasy_team_id=? AND status='pending'",
                (move_id, fantasy_team_id),
            )
        conn.commit()
        return conn.total_changes > 0
    finally:
        conn.close()


def resolve_queued_move(move_id, status, executed_at, result_note):
    conn = get_db()
    try:
        conn.execute(
            "UPDATE queued_moves SET status=?, executed_at=?, result_note=? WHERE id=?",
            (status, executed_at, result_note, move_id),
        )
        conn.commit()
    finally:
        conn.close()


# ── LCK Schedule / Results ────────────────────────────────────────────────────
