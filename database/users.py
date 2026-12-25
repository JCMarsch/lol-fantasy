"""People: accounts, and who belongs to which league."""

import sqlite3

from database import connection as db


# ── Accounts ─────────────────────────────────────────────────────────────────

def get(user_id):
    return db.one("SELECT * FROM users WHERE id = ?", (user_id,))


def by_name(username):
    """Capitals do not matter: the column is NOCASE."""
    return db.one("SELECT * FROM users WHERE username = ?", (username,))


def create(username, password_hash, display_name, now, is_site_admin=False):
    """Returns the id of the new account, or None if somebody already has that name."""
    try:
        with db.transaction():
            db.query("""INSERT INTO users (username, password_hash, display_name, is_site_admin, created_at)
                        VALUES (?, ?, ?, ?, ?)""",
                     (username, password_hash, display_name, int(is_site_admin), now))
            return db.one("SELECT last_insert_rowid() AS id")["id"]
    except sqlite3.IntegrityError:
        if by_name(username):
            return None
        raise


def save_details(user_id, username, display_name, time_zone):
    """Returns False if somebody else already has that username."""
    try:
        db.query("UPDATE users SET username = ?, display_name = ?, time_zone = ? WHERE id = ?",
                 (username, display_name, time_zone, user_id))
        return True
    except sqlite3.IntegrityError:
        owner = by_name(username)
        if owner and owner["id"] != user_id:
            return False
        raise


def set_password(user_id, password_hash):
    """The higher session number signs the person out everywhere. Returns the new number."""
    with db.transaction():
        db.query("UPDATE users SET password_hash = ?, session_version = session_version + 1 WHERE id = ?",
                 (password_hash, user_id))
        return get(user_id)["session_version"]


def make_site_admin(user_id):
    db.query("UPDATE users SET is_site_admin = 1 WHERE id = ?", (user_id,))


def unread_count(user_id):
    row = db.one("SELECT COUNT(*) AS number FROM notifications WHERE user_id = ? AND read_at IS NULL", (user_id,))
    return row["number"]


# ── Leagues ──────────────────────────────────────────────────────────────────

def leagues_of(user_id):
    """The leagues this person is in, running ones first, then the newest.

    team_place counts the league's teams from 0 in the order they were made. It decides the team's
    colour and badge (see helpers.py).
    """
    return db.query("""
        -- all leagues of one person
        SELECT l.id, l.name, l.season_label, l.status, m.role, m.fantasy_team_id, t.name AS team_name,
               (SELECT COUNT(*) FROM fantasy_teams x WHERE x.league_id = l.id) AS teams,
               (SELECT COUNT(*) FROM fantasy_teams x WHERE x.league_id = l.id AND x.id < m.fantasy_team_id) AS team_place
        FROM league_members m
        JOIN leagues l ON l.id = m.league_id
        LEFT JOIN fantasy_teams t ON t.league_id = m.league_id AND t.id = m.fantasy_team_id
        WHERE m.user_id = ?
        ORDER BY l.status = 'complete', l.id DESC""", (user_id,))


def membership(league_id, user_id):
    """His row in the league, with role and team. None if he is not in it."""
    return db.one("SELECT * FROM league_members WHERE league_id = ? AND user_id = ?", (league_id, user_id))


def league(league_id):
    return db.one("SELECT * FROM leagues WHERE id = ?", (league_id,))


def teams_in(league_id):
    """The league's fantasy teams, in the order they were made."""
    return db.query("SELECT * FROM fantasy_teams WHERE league_id = ? ORDER BY id", (league_id,))
