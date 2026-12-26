"""Copies of the whole database: a nightly one, and one whenever the site admin asks.

    make()            copy the database, check the copy, throw old ones away
    listing()         the copies there are, the newest first
    download(name)    one of them as a zip, with a note on how to put it back
    restore(path)     put a copy in the place of the database (scripts/restore_backup.py)

They lie in the folder "backups" next to the database, so on the server on the same volume. That helps against
mistakes, not against losing the volume. So download one now and then.

The draft is part of the database now, so one file is everything. Pictures are not in it: the scripts in
scripts/ fetch them again.
"""

import io
import os
import re
import sqlite3
import zipfile
from datetime import timedelta

import clock
from database import connection as db
from helpers import utc_text
from services import draft_clock, upgrades

HOUR = 3                                                 # UTC: no matches, and nobody drafts
KEEP_NIGHTS = 14                                         # the last copy of each of these days
KEEP_NEWEST = 5                                          # and these, whenever they were made
NAME = re.compile(r"rifty-(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)(\d\d)\.db")

NOTE = """This is a copy of the whole Rifty database: {name}

To put it back:
1. Copy {name} to the server, on the volume, next to the database. This note takes the volume to be /data.
2. In the service's own shell:  python scripts/restore_backup.py /data/{name}
   It first saves what is there now, then puts this copy in its place.
3. Look at the site. The jobs fetch what has happened since by themselves.

It holds usernames, email addresses and password hashes. Keep it to yourself.
"""


class BackupError(Exception):
    """str(error) is a sentence for the site admin."""


class OtherDatabase(BackupError):
    """A healthy database, but not one of this app, or of another version of it."""


def folder():
    return os.path.join(os.path.dirname(os.path.abspath(os.environ["DATABASE_PATH"])), "backups")


def last_night():
    """When the latest nightly copy was due."""
    now = clock.now_utc()
    tonight = now.replace(hour=HOUR, minute=0, second=0, microsecond=0)
    return utc_text(tonight if tonight <= now else tonight - timedelta(days=1))


# ── Making ───────────────────────────────────────────────────────────────────

def make():
    """Copy the database and check the copy. Returns it as listing() does."""
    return make_one_of(db.SCHEMA_VERSION)


def make_one_of(version):
    """The same for a database of this version. Just before an upgrade it is an earlier one.

    Old copies go only when the new one is good, so a full disk cannot cost us the last one.
    """
    os.makedirs(folder(), exist_ok=True)
    name = clock.now_utc().strftime("rifty-%Y%m%d-%H%M%S.db")
    path = os.path.join(folder(), name)
    unchecked = path + ".unchecked"
    try:
        db.backup_to(unchecked)
        check(unchecked, [version])
        os.replace(unchecked, path)                      # only a checked copy ever has the real name
    except (sqlite3.Error, OSError) as error:
        raise BackupError(f"The backup could not be made: {error}") from error
    finally:
        for left_over in os.listdir(folder()):           # of this try, and of one that was cut off by a restart
            if ".unchecked" in left_over:
                os.remove(os.path.join(folder(), left_over))
    _throw_old_ones_away()
    return next(copy for copy in listing() if copy["name"] == name)


def check(path, versions=(db.SCHEMA_VERSION,)):
    """Raise BackupError unless this file is a whole database of this app, in one of these versions."""
    copy = None
    try:
        if os.path.getsize(path) == 0:                   # SQLite would take it for an empty database
            raise BackupError("The file is empty.")
        copy = sqlite3.connect(f"file:{_for_address(path)}?mode=ro", uri=True)
        version = copy.execute("PRAGMA user_version").fetchone()[0]
        if version not in versions:
            raise OtherDatabase(f"This is not a database of this app (version {version}).")
        answer = copy.execute("PRAGMA integrity_check").fetchone()[0]
        if answer != "ok":
            raise BackupError(f"The file is damaged: {answer}")
    except (sqlite3.Error, OSError) as error:
        raise BackupError(f"The file cannot be read as a database: {error}") from error
    finally:
        if copy:
            copy.close()


def _for_address(path):
    """In an address, these three signs mean something else."""
    return path.replace("%", "%25").replace("?", "%3f").replace("#", "%23")


def _throw_old_ones_away():
    copies = listing()
    keep = {copy["name"] for copy in copies[:KEEP_NEWEST]}
    last_of_day = {}
    for copy in copies:                                  # the newest first, so the first one of a day is its last
        last_of_day.setdefault(copy["made_at"][:10], copy["name"])
    keep |= set(list(last_of_day.values())[:KEEP_NIGHTS])
    for copy in copies:
        if copy["name"] not in keep:
            os.remove(os.path.join(folder(), copy["name"]))


# ── Looking and downloading ──────────────────────────────────────────────────

def listing():
    """[{"name", "made_at", "bytes"}], the newest first."""
    found = []
    for name in os.listdir(folder()) if os.path.isdir(folder()) else []:
        parts = NAME.fullmatch(name)
        if parts:
            made_at = "{}-{}-{}T{}:{}:{}Z".format(*parts.groups())
            found.append({"name": name, "made_at": made_at, "bytes": os.path.getsize(os.path.join(folder(), name))})
    return sorted(found, key=lambda copy: copy["name"], reverse=True)


def download(name):
    """A zip in memory with this copy and a note on how to put it back. None if there is no such copy.

    The name comes from a browser, so it only counts if it is in our own list. Nobody can ask for another file.
    """
    if name not in [copy["name"] for copy in listing()]:
        return None
    zipped = io.BytesIO()
    with zipfile.ZipFile(zipped, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(os.path.join(folder(), name), name)
        z.writestr("HOW-TO-RESTORE.txt", NOTE.format(name=name))
    zipped.seek(0)
    return zipped


# ── Putting one back ─────────────────────────────────────────────────────────

def restore(path):
    """Put the copy at `path` (a .db, or a zip from download()) in the place of the database.

    Returns the name of a copy of what was there before, or None if that could not be read any more. Then the
    broken file is still there under another name. If the copy at `path` is no good, nothing changes.
    A copy from before an upgrade is brought up to the version of today first. The file at `path` stays as it is.
    """
    lock = draft_clock.take_lock(draft_clock.JOBS_LOCK)
    if lock is None:
        raise BackupError("The jobs are busy with the database. Try again in a minute.")
    live = os.environ["DATABASE_PATH"]
    fresh = live + ".restore"
    try:
        _unpack(path, fresh)
        check(fresh, [*upgrades.can_start_from(), db.SCHEMA_VERSION])
        upgrades.bring_up(fresh)
        check(fresh)
        before = _save_what_is_there(live)
        if before:
            _copy_over(fresh, live)
        else:
            _set_aside(live)
            os.replace(fresh, live)
    except (sqlite3.Error, OSError, upgrades.UpgradeError) as error:
        raise BackupError(f"It could not be put back: {error}") from error
    finally:
        if os.path.exists(fresh):
            os.remove(fresh)
        lock.close()
    db.check_at_start()                                  # it also switches the file to WAL mode
    return before


def _unpack(path, target):
    with open(target, "wb") as f:
        if not zipfile.is_zipfile(path):
            with open(path, "rb") as copy:
                f.write(copy.read())
            return
        with zipfile.ZipFile(path) as z:
            names = [name for name in z.namelist() if name.endswith(".db")]
            if len(names) != 1:
                raise BackupError("There has to be exactly one database in the zip.")
            f.write(z.read(names[0]))


def _save_what_is_there(live):
    """The name of a new copy of the database as it is, or None if it is missing or broken."""
    try:
        check(live)
    except OtherDatabase:
        raise BackupError("DATABASE_PATH points at a database of another app or version. If the backup really belongs "
                          "in its place, move that file away first.") from None
    except BackupError:
        return None
    return make()["name"]                                # if this fails, for want of space, we go no further


def _copy_over(fresh, live):
    """With SQLite's own function: all or nothing, and the site can go on running meanwhile."""
    source, target = sqlite3.connect(fresh), sqlite3.connect(live, timeout=20)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()


def _set_aside(live):
    """A broken file keeps its data under another name. Its -wal file belongs to it and must not meet the new one."""
    ending = clock.now_utc().strftime(".broken-%Y%m%d-%H%M%S")
    for part in ("", "-wal", "-shm"):
        if os.path.exists(live + part):
            os.replace(live + part, live + ending + part)
