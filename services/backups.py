"""The nightly copy of the database.

Only the agreed function stands here. Package J fills it in, with database.connection.backup_to().
"""


def make():
    """Copy the database and delete the oldest copies."""
    raise NotImplementedError("backups.make is built in package J.")
