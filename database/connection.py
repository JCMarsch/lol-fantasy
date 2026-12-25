"""The door to the new database. Import it like this:

    from database import connection as db

    rows = db.query("SELECT * FROM trades WHERE league_id = ?", (league_id,))
    row = db.one("SELECT * FROM leagues WHERE id = ?", (league_id,))     # None if there is no such row

    with db.transaction():          # everything inside happens, or none of it
        db.query("UPDATE ...")
        db.query("INSERT ...")

Outside `with db.transaction():` each call opens its own connection and saves at once.
Inside, all calls share one connection. The functions find it by themselves, so nobody
has to pass a connection around.
"""

import os
import sqlite3
import threading
from contextlib import contextmanager

SCHEMA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema.sql")

# Kept in the database file itself, also at the top of schema.sql. The 2026 app never set it, so its files say 0.
# There is no step from 3 to 4, because no real database of the new kind exists yet: make test ones again.
SCHEMA_VERSION = 4

# Each web request and each job runs in its own thread, and each thread has its own values here.
_local = threading.local()


def _open():
    # isolation_level=None: Python starts no transactions behind our back. We write BEGIN ourselves.
    # timeout=20: wait up to 20 seconds if somebody else is writing.
    conn = sqlite3.connect(os.environ["DATABASE_PATH"], timeout=20, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _shared_connection():
    """The connection of the `with` block we are in, or None."""
    return getattr(_local, "conn", None)


# ── Reading and writing ──────────────────────────────────────────────────────

def query(sql, args=()):
    """Run one statement and return a list of rows (empty for an INSERT or UPDATE)."""
    shared = _shared_connection()
    if shared:
        if not shared.in_transaction:
            # After some errors, such as a full disk, SQLite undoes everything by itself. If somebody
            # caught that error and carried on, the rest would be saved without the first part.
            raise RuntimeError("SQLite has undone this transaction. Nothing more can be written in it.")
        return shared.execute(sql, args).fetchall()
    conn = _open()
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def one(sql, args=()):
    """The first row, or None."""
    rows = query(sql, args)
    return rows[0] if rows else None


@contextmanager
def transaction():
    """Everything inside happens, or none of it.

    It takes the write lock before reading, so what you read cannot change before you write.

    Inside another transaction it is a savepoint: if this part fails and the caller catches the
    error, only this part is undone. So a loop over many claims can carry on after a bad one.
    """
    shared = _shared_connection()
    if shared:
        if _local.read_only:
            raise RuntimeError("transaction() inside reading() would lose the changes. Use transaction() for both.")
        with _savepoint(shared):
            yield
        return

    conn = _open()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _share(conn, read_only=False)
        try:
            yield
        except BaseException:
            if conn.in_transaction:              # SQLite has already undone it after some errors, such as a full disk
                conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
        to_do = _local.afterwards
    finally:
        _local.conn = None
        conn.close()
    for function in to_do:
        function()


def after_commit(function):
    """Do this once the change is really saved, for example send an email. If the transaction is undone, it is not
    done at all. Outside a transaction it happens now."""
    if _shared_connection():
        _local.afterwards.append(function)
    else:
        function()


@contextmanager
def _savepoint(conn):
    waiting = len(_local.afterwards)
    _local.depth += 1
    name = f"part_{_local.depth}"
    conn.execute(f"SAVEPOINT {name}")
    try:
        yield
    except BaseException:
        if conn.in_transaction:
            conn.execute(f"ROLLBACK TO {name}")
        del _local.afterwards[waiting:]
        raise
    finally:
        _local.depth -= 1
        if conn.in_transaction:
            conn.execute(f"RELEASE {name}")


@contextmanager
def reading():
    """Several reads that must agree with each other. Nobody has to wait for it, and it cannot write."""
    if _shared_connection():
        yield
        return
    conn = _open()
    try:
        conn.execute("PRAGMA query_only = ON")
        conn.execute("BEGIN")
        _share(conn, read_only=True)
        yield
    finally:
        _local.conn = None
        conn.close()


def _share(conn, read_only):
    _local.conn = conn
    _local.depth = 0
    _local.afterwards = []                               # see after_commit()
    _local.read_only = read_only


# ── Making, checking and copying the file ────────────────────────────────────

def create(path):
    """Make a new, empty database."""
    conn = sqlite3.connect(path)
    try:
        with open(SCHEMA, encoding="utf-8") as f:
            # In one transaction, so a crash half way cannot leave a file with half of the tables.
            conn.executescript("BEGIN;\n" + f.read() + "\nCOMMIT;")
        # Saved in the file for good: with WAL, readers do not wait for a writer.
        conn.execute("PRAGMA journal_mode = WAL")
    finally:
        conn.close()


def check_at_start():
    """Called once when the website starts. It never migrates anything.

    It returns nothing if all is well. Otherwise the site stops with one plain sentence.
    """
    if sqlite3.sqlite_version_info < (3, 37):
        raise SystemExit(f"SQLite is {sqlite3.sqlite_version}. This app needs 3.37 or newer.")
    path = os.environ.get("DATABASE_PATH", "")
    if not path:
        raise SystemExit("DATABASE_PATH is not set. Point it at a file on the volume.")
    if not os.path.isdir(os.path.dirname(os.path.abspath(path))):
        raise SystemExit(f"The folder for {path} does not exist. Is the volume attached?")
    if not os.path.exists(path) or os.path.getsize(path) == 0:      # an empty file is no database either
        if os.environ.get("CREATE_EMPTY_DATABASE") != "1":
            raise SystemExit(f"There is no database at {path}. Upload the migrated file there, "
                             "or set CREATE_EMPTY_DATABASE=1 on a test site.")
        create(path)
    _check_file(path)


def _check_file(path):
    conn = None
    try:
        conn = sqlite3.connect(path)
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if 0 < version < SCHEMA_VERSION:
            raise SystemExit(f"{path} was made by an earlier state of this app (version {version}, needed is "
                             f"{SCHEMA_VERSION}). Make it again: with scripts/migrate_2026.py, or on a test site with an empty one.")
        if version != SCHEMA_VERSION:
            raise SystemExit(f"{path} is not a v2 database (version {version}). "
                             "Is DATABASE_PATH still pointing at the 2026 file?")
        if conn.execute("PRAGMA journal_mode = WAL").fetchone()[0] != "wal":
            raise SystemExit(f"{path} could not be switched to WAL mode.")
    except sqlite3.DatabaseError as error:
        raise SystemExit(f"{path} cannot be read as a database: {error}")
    finally:
        if conn:
            conn.close()


def backup_to(path):
    """Copy the whole database to `path` while the site keeps running.

    SQLite's own backup function is used because copying the file is not enough: the newest changes
    sit in a second file (-wal) for a while. The copy gets its real name only when it is complete.
    """
    partial = path + ".partial"
    if os.path.exists(partial):
        os.remove(partial)
    source = _open()
    copy = sqlite3.connect(partial)
    try:
        source.backup(copy)
        copy.execute("PRAGMA journal_mode = DELETE")      # one self-contained file, safe to download
    finally:
        copy.close()
        source.close()
    os.replace(partial, path)
