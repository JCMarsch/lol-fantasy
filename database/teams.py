"""Database access: teams domain.

Extracted from database/__init__.py. Re-exported by database/__init__.py
so callers still write `import database as db; db.fn(...)`.
"""

from ._connection import get_db
from ._common import _SLOT_ORDER_CASE


def get_all_fantasy_teams():
    conn = get_db()
    rows = conn.execute("SELECT * FROM fantasy_teams ORDER BY team_name").fetchall()
    conn.close()
    return rows


def get_fantasy_team(team_id):
    conn = get_db()
    row = conn.execute("SELECT * FROM fantasy_teams WHERE id = ?", (team_id,)).fetchone()
    conn.close()
    return row


def create_fantasy_team(owner_name, team_name):
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO fantasy_teams (owner_name, team_name) VALUES (?, ?)",
            (owner_name, team_name),
        )
        conn.commit()
    finally:
        conn.close()


def delete_fantasy_team(team_id):
    """
    Delete a fantasy team. Raises ValueError if the team has any draft picks,
    matchups, or trades — those require manual cleanup first.
    """
    conn = get_db()
    try:
        checks = [
            ("draft_picks",   "fantasy_team_id"),
            ("matchups",      "home_team_id"),
            ("matchups",      "away_team_id"),
            ("trades",        "offering_team_id"),
            ("trades",        "receiving_team_id"),
        ]
        for table, col in checks:
            n = conn.execute(
                f"SELECT COUNT(*) AS n FROM {table} WHERE {col} = ?", (team_id,)
            ).fetchone()["n"]
            if n > 0:
                raise ValueError(
                    f"Cannot delete: team has rows in '{table}'. "
                    "Reset the draft and clear matchups first."
                )
        # Safe to delete — clean up peripheral tables
        for table, col in [
            ("waiver_priority",   "fantasy_team_id"),
            ("waiver_claims",     "claiming_team_id"),
            ("week_scores",       "fantasy_team_id"),
            ("power_rankings",    "fantasy_team_id"),
            ("notifications",     "fantasy_team_id"),
            ("fantasy_scores",    "fantasy_team_id"),
        ]:
            conn.execute(f"DELETE FROM {table} WHERE {col} = ?", (team_id,))
        conn.execute("DELETE FROM fantasy_teams WHERE id = ?", (team_id,))
        conn.commit()
    finally:
        conn.close()


# ── Players ───────────────────────────────────────────────────────────────────


def get_fantasy_team_by_name(team_name):
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM fantasy_teams WHERE team_name = ?", (team_name,)
    ).fetchone()
    conn.close()
    return row


def get_team_scores_by_date(fantasy_team_id):
    """All fantasy score rows for a team, newest date first."""
    conn = get_db()
    rows = conn.execute(
        f"""
        SELECT date, slot, player_name, points
        FROM fantasy_scores
        WHERE fantasy_team_id = ?
        ORDER BY date DESC, {_SLOT_ORDER_CASE.format(col='slot')}
        """,
        (fantasy_team_id,),
    ).fetchall()
    conn.close()
    return rows


def update_team_name(fantasy_team_id, new_name):
    conn = get_db()
    try:
        conn.execute("UPDATE fantasy_teams SET team_name = ? WHERE id = ?", (new_name, fantasy_team_id))
        conn.commit()
        return True, None
    except Exception as e:
        return False, str(e)
    finally:
        conn.close()


def update_team_email(team_id, email):
    conn = get_db()
    try:
        conn.execute(
            "UPDATE fantasy_teams SET email = ? WHERE id = ?", (email, team_id)
        )
        conn.commit()
    finally:
        conn.close()


# ── Draft slot helpers ────────────────────────────────────────────────────────
