"""The steps that bring a database from one version to the next, without losing anything in it.

    bring_up(path)      do every step that this file still needs. All of them happen, or none

Whoever changes database/schema.sql raises SCHEMA_VERSION in database/connection.py and adds a step at the end of STEPS.
A test makes a database with the old tables, brings it up and compares it with a new one, so nothing can be forgotten.
A step that has once run on a real database stays as it is. What it does is written out here and not read from
schema.sql, because that file goes on changing.

People start this with scripts/upgrade_database.py, which makes a backup first. services/backups.py uses it for a
backup from before an upgrade.
"""

import sqlite3

from database.connection import SCHEMA_VERSION


class UpgradeError(Exception):
    """str(error) is a sentence for the person who runs the site."""


# ── The steps ────────────────────────────────────────────────────────────────

def add_team_crests(conn):
    """4 to 5: a team can have a crest that somebody has built or uploaded."""
    conn.execute("""
        CREATE TABLE team_crests (
            league_id       INTEGER NOT NULL,
            fantasy_team_id INTEGER NOT NULL,
            recipe          TEXT CHECK (json_valid(recipe)),
            picture         BLOB CHECK (length(picture) <= 204800),
            file_name       TEXT,
            PRIMARY KEY (league_id, fantasy_team_id),
            CHECK ((picture IS NULL) = (file_name IS NULL)),
            CHECK (recipe IS NOT NULL OR picture IS NOT NULL),
            FOREIGN KEY (league_id, fantasy_team_id) REFERENCES fantasy_teams(league_id, id)
        ) STRICT""")
    # A finished league stays as it is, like in every other table of a league.
    conn.execute("""CREATE TRIGGER done_team_crests_i BEFORE INSERT ON team_crests
        WHEN (SELECT status FROM leagues WHERE id = NEW.league_id) = 'complete'
        BEGIN SELECT RAISE(ABORT, 'league is complete'); END""")
    conn.execute("""CREATE TRIGGER done_team_crests_u BEFORE UPDATE ON team_crests
        WHEN 'complete' IN (SELECT status FROM leagues WHERE id IN (OLD.league_id, NEW.league_id))
        BEGIN SELECT RAISE(ABORT, 'league is complete'); END""")
    conn.execute("""CREATE TRIGGER done_team_crests_d BEFORE DELETE ON team_crests
        WHEN (SELECT status FROM leagues WHERE id = OLD.league_id) = 'complete'
        BEGIN SELECT RAISE(ABORT, 'league is complete'); END""")


# (the version it starts from, what it brings, the function). Each one goes up by one version.
STEPS = [
    (4, "crests that managers choose", add_team_crests),
]


# ── Doing them ───────────────────────────────────────────────────────────────

def can_start_from():
    """The earlier versions that can be brought up. Older ones were only ever test databases."""
    return [version for version, _, _ in STEPS]


def version_of(path):
    """The number that every database file has in it. The 2026 app never set it, so its files say 0."""
    conn = sqlite3.connect(path)
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


def bring_up(path):
    """Returns what was new, as a list of words. An empty list if the file was up to date already.

    The site may be running meanwhile. Somebody who saves something then waits a moment. If two people start this at
    the same time, the second one waits too and then finds nothing left to do.
    """
    conn = sqlite3.connect(path, timeout=20, isolation_level=None)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("BEGIN IMMEDIATE")                  # only now is the version read, so nobody can change it meanwhile
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        done = []
        for start, words, step in STEPS:
            if version == start:
                step(conn)
                version += 1
                done.append(words)
        if version != SCHEMA_VERSION:
            raise UpgradeError(f"There is no way from version {version} to version {SCHEMA_VERSION}.")
        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise UpgradeError("After the upgrade some rows would point at nothing.")
        conn.execute(f"PRAGMA user_version = {version}")
        conn.execute("COMMIT")
        return done
    finally:
        conn.close()                                     # without the COMMIT nothing has happened
