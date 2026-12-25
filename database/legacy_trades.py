"""Database access of the 2026 app: trades domain. The new one is in trades.py.

Extracted from database/__init__.py. Re-exported by database/__init__.py
so callers still write `import database as db; db.fn(...)`.
"""

from datetime import timedelta

import clock

from ._connection import get_db
from ._common import _SLOT_ORDER_CASE


def insert_trade(offering_team_id, receiving_team_id, offered_at):
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO trades (offering_team_id, receiving_team_id, offered_at) VALUES (?, ?, ?)",
            (offering_team_id, receiving_team_id, offered_at),
        )
        trade_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.commit()
    finally:
        conn.close()
    return trade_id


def insert_trade_player(trade_id, player_id, direction, team_pick=None):
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO trade_players (trade_id, player_id, team_pick, direction) VALUES (?, ?, ?, ?)",
            (trade_id, player_id, team_pick, direction),
        )
        conn.commit()
    finally:
        conn.close()


def get_trade_by_id(trade_id):
    conn = get_db()
    row = conn.execute(
        """
        SELECT t.*,
               ot.team_name AS offering_team_name, ot.owner_name AS offering_owner,
               rt.team_name AS receiving_team_name, rt.owner_name AS receiving_owner
        FROM trades t
        JOIN fantasy_teams ot ON t.offering_team_id = ot.id
        JOIN fantasy_teams rt ON t.receiving_team_id = rt.id
        WHERE t.id = ?
        """,
        (trade_id,),
    ).fetchone()
    conn.close()
    return row


def get_trade_players(trade_id):
    """Items (players or team picks) in a trade with direction and display info."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT tp.direction, tp.team_pick,
               p.id AS player_id, p.player_name, p.team_name AS pro_team,
               COALESCE(p.player_name, tp.team_pick) AS display_name,
               COALESCE(p.role, 'Team')              AS role
        FROM trade_players tp
        LEFT JOIN players p ON tp.player_id = p.id
        WHERE tp.trade_id = ?
        ORDER BY tp.direction, display_name
        """,
        (trade_id,),
    ).fetchall()
    conn.close()
    return rows


def update_trade_status(trade_id, status, resolved_at=None):
    conn = get_db()
    try:
        conn.execute(
            "UPDATE trades SET status = ?, resolved_at = ? WHERE id = ?",
            (status, resolved_at, trade_id),
        )
        conn.commit()
    finally:
        conn.close()


def insert_trade_vote(trade_id, voting_team_id, vote):
    conn = get_db()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO trade_votes (trade_id, voting_team_id, vote) VALUES (?, ?, ?)",
            (trade_id, voting_team_id, vote),
        )
        conn.commit()
    finally:
        conn.close()


def get_trade_votes(trade_id):
    conn = get_db()
    rows = conn.execute(
        """
        SELECT tv.vote, ft.team_name, ft.id AS team_id
        FROM trade_votes tv
        JOIN fantasy_teams ft ON tv.voting_team_id = ft.id
        WHERE tv.trade_id = ?
        """,
        (trade_id,),
    ).fetchall()
    conn.close()
    return rows


def has_voted(trade_id, team_id):
    conn = get_db()
    row = conn.execute(
        "SELECT id FROM trade_votes WHERE trade_id = ? AND voting_team_id = ?",
        (trade_id, team_id),
    ).fetchone()
    conn.close()
    return row is not None


def get_all_trades():
    """Summary of all trades ordered by newest first."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT t.*,
               ot.team_name AS offering_team_name,
               rt.team_name AS receiving_team_name
        FROM trades t
        JOIN fantasy_teams ot ON t.offering_team_id = ot.id
        JOIN fantasy_teams rt ON t.receiving_team_id = rt.id
        ORDER BY t.offered_at DESC
        """
    ).fetchall()
    conn.close()
    return rows


def get_accepted_trades_past_veto_window():
    """Trades accepted >24 hours ago still in 'accepted' status."""
    cutoff = (clock.now_utc() - timedelta(hours=24)).isoformat()
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM trades WHERE status = 'accepted' AND resolved_at <= ?",
        (cutoff,),
    ).fetchall()
    conn.close()
    return rows
