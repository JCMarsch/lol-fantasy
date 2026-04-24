"""Database access: users domain.

Extracted from database/__init__.py. Re-exported by database/__init__.py
so callers still write `import database as db; db.fn(...)`.
"""

from ._connection import get_db
from ._common import _SLOT_ORDER_CASE


def create_user(username, password_hash, is_admin=False, fantasy_team_id=None):
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO users (username, password_hash, is_admin, fantasy_team_id)
            VALUES (?, ?, ?, ?)
            """,
            (username, password_hash, int(is_admin), fantasy_team_id),
        )
        conn.commit()
    finally:
        conn.close()


def get_user_count():
    conn = get_db()
    count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    conn.close()
    return count


def assign_user_team(user_id, fantasy_team_id):
    conn = get_db()
    try:
        conn.execute(
            "UPDATE users SET fantasy_team_id = ? WHERE id = ?",
            (fantasy_team_id, user_id),
        )
        conn.commit()
    finally:
        conn.close()


def get_user_by_username(username):
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM users WHERE username = ?", (username,)
    ).fetchone()
    conn.close()
    return row


def get_user_by_id(user_id):
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    conn.close()
    return row


def get_all_users():
    conn = get_db()
    rows = conn.execute(
        """
        SELECT u.*, ft.team_name
        FROM users u
        LEFT JOIN fantasy_teams ft ON u.fantasy_team_id = ft.id
        ORDER BY u.is_admin DESC, u.username
        """
    ).fetchall()
    conn.close()
    return rows


def delete_user(user_id):
    conn = get_db()
    try:
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        conn.commit()
    finally:
        conn.close()


def update_username(user_id, new_username):
    conn = get_db()
    try:
        conn.execute("UPDATE users SET username = ? WHERE id = ?", (new_username, user_id))
        conn.commit()
        return True, None
    except Exception as e:
        return False, str(e)
    finally:
        conn.close()


def update_password(user_id, new_password_hash):
    conn = get_db()
    try:
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (new_password_hash, user_id))
        conn.commit()
    finally:
        conn.close()


def update_user_team(user_id, fantasy_team_id):
    conn = get_db()
    try:
        conn.execute(
            "UPDATE users SET fantasy_team_id = ? WHERE id = ?",
            (fantasy_team_id, user_id),
        )
        conn.commit()
    finally:
        conn.close()


# ── Roster slot helpers ────────────────────────────────────────────────────────


def get_user_weights(user_id):
    """Return prediction blend weights for a user, with defaults if missing."""
    conn = get_db()
    row = conn.execute(
        "SELECT pred_weight_l3, pred_weight_avg, pred_weight_vs_opp FROM users WHERE id=?",
        (user_id,),
    ).fetchone()
    conn.close()
    if row:
        return {"l3": row["pred_weight_l3"], "avg": row["pred_weight_avg"],
                "vs_opp": row["pred_weight_vs_opp"]}
    return {"l3": 0.5, "avg": 0.3, "vs_opp": 0.2}


def update_user_weights(user_id, w_l3, w_avg, w_opp):
    conn = get_db()
    conn.execute(
        "UPDATE users SET pred_weight_l3=?, pred_weight_avg=?, pred_weight_vs_opp=? WHERE id=?",
        (w_l3, w_avg, w_opp, user_id),
    )
    conn.commit()
    conn.close()
