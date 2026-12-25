"""Settings of the whole website, kept in the table site_settings."""

from database import connection as db


def setting(key, default=""):
    row = db.one("SELECT value FROM site_settings WHERE key = ?", (key,))
    return row["value"] if row else default
