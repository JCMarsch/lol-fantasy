"""SQL for the messages people get inside the app. The rules are in services/notify.py."""

from database import connection as db


def add(user_id, league_id, kind, text, link, once_key, now):
    """Returns False if this person has a message with the same once_key already."""
    return bool(db.query("""INSERT INTO notifications (user_id, league_id, kind, message, link, once_key, created_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT (user_id, once_key) DO NOTHING RETURNING id""",
                         (user_id, league_id, kind, text, link, once_key, now)))


def latest(user_id, how_many, before=None):
    """One page of somebody's messages, the newest first. before = the id of the last one on the page before."""
    return db.query("""SELECT n.*, l.name AS league_name FROM notifications n  -- all leagues, but one person
                       LEFT JOIN leagues l ON l.id = n.league_id
                       WHERE n.user_id = ? AND n.id < ? ORDER BY n.id DESC LIMIT ?""",
                    (user_id, before or 2**62, how_many))


def one_of(user_id, message_id):
    """The message, or None if there is none or it is somebody else's."""
    return db.one("SELECT * FROM notifications WHERE user_id = ? AND id = ?  -- all leagues, but one person", (user_id, message_id))


def mark_read(user_id, message_id, now):
    db.query("""UPDATE notifications SET read_at = ?  -- all leagues, but one person
                WHERE user_id = ? AND id = ? AND read_at IS NULL""", (now, user_id, message_id))


def mark_all_read(user_id, newest_id, now):
    """Up to and including newest_id: one that came in a second ago has not been seen yet."""
    db.query("""UPDATE notifications SET read_at = ?  -- all leagues, but one person
                WHERE user_id = ? AND id <= ? AND read_at IS NULL""", (now, user_id, newest_id))


def save_choices(user_id, quiet_kinds, email, wants_email):
    """quiet_kinds = a JSON list. email = None for no address."""
    db.query("UPDATE users SET quiet_kinds = ?, email = ?, wants_email = ? WHERE id = ?",
             (quiet_kinds, email, int(wants_email), user_id))
