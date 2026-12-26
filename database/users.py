"""People: accounts, and who belongs to which league."""

import sqlite3

from database import connection as db


# ── Accounts ─────────────────────────────────────────────────────────────────

def get(user_id):
    return db.one("SELECT * FROM users WHERE id = ?", (user_id,))


def by_name(username):
    """Capitals do not matter: the column is NOCASE."""
    return db.one("SELECT * FROM users WHERE username = ?", (username,))


def create(username, password_hash, display_name, now, is_site_admin=False, time_zone="Europe/London"):
    """Returns the id of the new account, or None if somebody already has that name."""
    try:
        with db.transaction():
            db.query("""INSERT INTO users (username, password_hash, display_name, is_site_admin, time_zone, created_at)
                        VALUES (?, ?, ?, ?, ?, ?)""",
                     (username, password_hash, display_name, int(is_site_admin), time_zone, now))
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
        db.query("DELETE FROM password_resets WHERE user_id = ?", (user_id,))        # a link from before has no use now
        db.query("UPDATE users SET password_hash = ?, session_version = session_version + 1 WHERE id = ?",
                 (password_hash, user_id))
        return get(user_id)["session_version"]


def make_site_admin(user_id):
    db.query("UPDATE users SET is_site_admin = 1 WHERE id = ?", (user_id,))


def unread_count(user_id):
    row = db.one("SELECT COUNT(*) AS number FROM notifications WHERE user_id = ? AND read_at IS NULL", (user_id,))
    return row["number"]


def without_a_league(since):
    """How many accounts were made since this moment and are in no league."""
    return db.one("""SELECT COUNT(*) AS number FROM users  -- all leagues
                     WHERE created_at >= ? AND id NOT IN (SELECT user_id FROM league_members)""", (since,))["number"]


def everybody():
    """For the site admin: every account, and in how many leagues it is."""
    return db.query("""
        -- all leagues, counted
        SELECT u.id, u.username, u.display_name, u.is_site_admin, u.created_at,
               (SELECT COUNT(*) FROM league_members m WHERE m.user_id = u.id) AS leagues
        FROM users u ORDER BY u.display_name COLLATE NOCASE, u.id""")


# ── A link for a new password ────────────────────────────────────────────────

def save_reset_link(user_id, token_hash, made_by, expires_at):
    """A new link ends the one from before."""
    db.query("""INSERT OR REPLACE INTO password_resets (user_id, token_hash, made_by, expires_at)
                VALUES (?, ?, ?, ?)""", (user_id, token_hash, made_by, expires_at))


def of_reset_link(token_hash, now):
    """The person this link is for, or None if it is used, too old or made up."""
    return db.one("""SELECT u.* FROM password_resets r JOIN users u ON u.id = r.user_id
                     WHERE r.token_hash = ? AND r.expires_at > ?""", (token_hash, now))


def use_reset_link(token_hash, password_hash, now):
    """Set the new password. Returns the person, or None if the link is no good. It works once."""
    with db.transaction():
        user = of_reset_link(token_hash, now)
        if user is None:
            return None
        set_password(user["id"], password_hash)          # deletes the link, and signs out every device
        return get(user["id"])


# ── Leagues ──────────────────────────────────────────────────────────────────

def leagues_of(user_id):
    """The leagues this person is in, running ones first, then the newest.

    team_place counts the league's teams from 0 in the order they were made. Together with team_colour and what is
    in team_crests it decides how the team looks (see helpers.league_kit).
    """
    return db.query("""
        -- all leagues of one person
        SELECT l.id, l.name, l.season_label, l.status, m.role, m.fantasy_team_id, t.name AS team_name,
               t.colour AS team_colour, c.recipe AS crest_recipe, c.file_name AS crest_picture,
               (SELECT COUNT(*) FROM fantasy_teams x WHERE x.league_id = l.id) AS teams,
               (SELECT COUNT(*) FROM fantasy_teams x WHERE x.league_id = l.id AND x.id < m.fantasy_team_id) AS team_place
        FROM league_members m
        JOIN leagues l ON l.id = m.league_id
        LEFT JOIN fantasy_teams t ON t.league_id = m.league_id AND t.id = m.fantasy_team_id
        LEFT JOIN team_crests c ON c.league_id = m.league_id AND c.fantasy_team_id = m.fantasy_team_id
        WHERE m.user_id = ?
        ORDER BY l.status = 'complete', l.id DESC""", (user_id,))


def membership(league_id, user_id):
    """His row in the league, with role and team. None if he is not in it."""
    return db.one("SELECT * FROM league_members WHERE league_id = ? AND user_id = ?", (league_id, user_id))


def league(league_id):
    return db.one("SELECT * FROM leagues WHERE id = ?", (league_id,))


def teams_in(league_id):
    """The league's fantasy teams, in the order they were made. The crest that somebody has chosen comes along, but not
    the picture itself, only its file name."""
    return db.query("""SELECT t.*, c.recipe AS crest_recipe, c.file_name AS crest_picture
                       FROM fantasy_teams t LEFT JOIN team_crests c ON c.league_id = t.league_id AND c.fantasy_team_id = t.id
                       WHERE t.league_id = ? ORDER BY t.id""", (league_id,))
