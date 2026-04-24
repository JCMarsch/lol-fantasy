"""Database access: waivers domain.

Extracted from database/__init__.py. Re-exported by database/__init__.py
so callers still write `import database as db; db.fn(...)`.
"""

from ._connection import get_db
from ._common import _SLOT_ORDER_CASE


def insert_waiver(player_id, dropped_by_team_id, date_dropped, expires_at, team_pick=None):
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO waivers (player_id, team_pick, dropped_by_team_id, date_dropped, expires_at, status)
            VALUES (?, ?, ?, ?, ?, 'pending')
            """,
            (player_id, team_pick, dropped_by_team_id, date_dropped, expires_at),
        )
        conn.commit()
    finally:
        conn.close()


def get_active_waivers():
    """All pending waivers (players and team picks) with dropping team info, soonest expiry first."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT w.id, w.player_id, w.team_pick, w.expires_at,
               p.player_name, p.team_name AS pro_team, p.role,
               ft.team_name AS dropped_by_team_name, ft.id AS dropped_by_team_id
        FROM waivers w
        LEFT JOIN players p  ON w.player_id = p.id
        JOIN fantasy_teams ft ON w.dropped_by_team_id = ft.id
        WHERE w.status = 'pending'
        ORDER BY w.expires_at ASC
        """
    ).fetchall()
    conn.close()
    return rows


def get_expired_pending_waivers():
    """Waivers whose 24-hour period has passed but haven't been cleared yet."""
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    conn = get_db()
    rows = conn.execute(
        """
        SELECT w.id as waiver_id, w.player_id, w.team_pick,
               p.player_name, p.role,
               COALESCE(p.player_name, w.team_pick) AS display_name
        FROM waivers w
        LEFT JOIN players p ON w.player_id = p.id
        WHERE w.status = 'pending' AND w.expires_at <= ?
        """,
        (now,),
    ).fetchall()
    conn.close()
    return rows


def get_all_pending_waivers():
    """All pending waivers regardless of expiry (for admin force-process)."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT w.id as waiver_id, w.player_id, w.team_pick,
               p.player_name, p.role,
               COALESCE(p.player_name, w.team_pick) AS display_name
        FROM waivers w
        LEFT JOIN players p ON w.player_id = p.id
        WHERE w.status = 'pending'
        ORDER BY w.expires_at ASC
        """
    ).fetchall()
    conn.close()
    return rows


def update_waiver_status(waiver_id, status):
    conn = get_db()
    try:
        conn.execute("UPDATE waivers SET status = ? WHERE id = ?", (status, waiver_id))
        conn.commit()
    finally:
        conn.close()


def get_free_agents():
    """Players not on any roster and not on active waivers."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT p.*
        FROM players p
        WHERE p.id NOT IN (
            SELECT player_id FROM draft_picks WHERE player_id IS NOT NULL
        )
        AND p.id NOT IN (
            SELECT player_id FROM waivers WHERE status = 'pending'
        )
        ORDER BY p.role, p.player_name
        """
    ).fetchall()
    conn.close()
    return rows


def is_player_on_active_waiver(player_id):
    conn = get_db()
    row = conn.execute(
        "SELECT id FROM waivers WHERE player_id = ? AND status = 'pending'",
        (player_id,),
    ).fetchone()
    conn.close()
    return row is not None


# ── Waiver Claims ─────────────────────────────────────────────────────────────


def insert_waiver_claim(player_id, claiming_team_id, target_slot, drop_player_id, submitted_at,
                        team_pick=None, drop_team_pick=None, status='pending'):
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO waiver_claims
                (player_id, team_pick, claiming_team_id, target_slot, drop_player_id,
                 drop_team_pick, submitted_at, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (player_id, team_pick, claiming_team_id, target_slot, drop_player_id,
             drop_team_pick, submitted_at, status),
        )
        conn.commit()
    finally:
        conn.close()


def has_pending_claim(claiming_team_id, player_id):
    conn = get_db()
    row = conn.execute(
        "SELECT id FROM waiver_claims WHERE claiming_team_id = ? AND player_id = ? AND status = 'pending'",
        (claiming_team_id, player_id),
    ).fetchone()
    conn.close()
    return row is not None


def has_pending_team_claim(claiming_team_id, team_pick):
    conn = get_db()
    row = conn.execute(
        "SELECT id FROM waiver_claims WHERE claiming_team_id = ? AND team_pick = ? AND status = 'pending'",
        (claiming_team_id, team_pick),
    ).fetchone()
    conn.close()
    return row is not None


def is_team_pick_on_active_waiver(team_pick):
    conn = get_db()
    row = conn.execute(
        "SELECT id FROM waivers WHERE team_pick = ? AND status = 'pending'",
        (team_pick,),
    ).fetchone()
    conn.close()
    return row is not None


def get_pending_claims_for_team(team_id):
    """Team's pending claims with player/team info."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT wc.id, wc.player_id, wc.team_pick, wc.target_slot, wc.drop_player_id,
               wc.drop_team_pick, wc.submitted_at,
               p.player_name, p.team_name AS pro_team, p.role,
               dp.player_name AS drop_player_name,
               COALESCE(p.player_name, wc.team_pick)       AS display_name,
               COALESCE(dp.player_name, wc.drop_team_pick) AS drop_display_name
        FROM waiver_claims wc
        LEFT JOIN players p  ON wc.player_id     = p.id
        LEFT JOIN players dp ON wc.drop_player_id = dp.id
        WHERE wc.claiming_team_id = ? AND wc.status = 'pending'
        ORDER BY wc.submitted_at ASC
        """,
        (team_id,),
    ).fetchall()
    conn.close()
    return rows


def delete_waiver_claim(claim_id):
    conn = get_db()
    try:
        conn.execute("DELETE FROM waiver_claims WHERE id = ?", (claim_id,))
        conn.commit()
    finally:
        conn.close()


def get_claim_by_id(claim_id):
    conn = get_db()
    row = conn.execute("SELECT * FROM waiver_claims WHERE id = ?", (claim_id,)).fetchone()
    conn.close()
    return row


# ── Team slot helpers ─────────────────────────────────────────────────────────


def get_waiver_priority():
    """Returns teams ordered by priority rank (rank 1 = highest priority)."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT wp.priority_rank, ft.id, ft.team_name, ft.owner_name
        FROM waiver_priority wp
        JOIN fantasy_teams ft ON wp.fantasy_team_id = ft.id
        ORDER BY wp.priority_rank ASC
        """
    ).fetchall()
    conn.close()
    return rows


def upsert_waiver_priority(fantasy_team_id, priority_rank):
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO waiver_priority (fantasy_team_id, priority_rank) VALUES (?, ?)
            ON CONFLICT(fantasy_team_id) DO UPDATE SET priority_rank = excluded.priority_rank
            """,
            (fantasy_team_id, priority_rank),
        )
        conn.commit()
    finally:
        conn.close()


def get_max_priority_rank():
    conn = get_db()
    row = conn.execute("SELECT MAX(priority_rank) AS mx FROM waiver_priority").fetchone()
    conn.close()
    return row["mx"] or 0


# ── Matchups ──────────────────────────────────────────────────────────────────
