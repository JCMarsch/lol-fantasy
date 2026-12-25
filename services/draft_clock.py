"""The thread that runs the draft clock, once a second, whether or not anybody has the room open.

app.py calls start() once, in the web process. It does not belong to the scheduler, so
DISABLE_SCHEDULER does not stop it.

Only one process may run the clock. There should be only one web process anyway, but during a
deploy two can overlap, and somebody may set --workers 2 by mistake. So the clock belongs to
whoever holds the lock on a small file next to the database. The operating system lets go of the
lock when that process ends, however it ends, and then the next one takes over within a second.
"""

import logging
import os
import sqlite3
import threading

from database import connection as db
from services import draft

EVERY_SECONDS = 1
LATE_MS = 15_000         # a clock that has been silent for this long is reported as broken

JOBS_LOCK = ".jobs.db"   # see take_lock(): held while a job runs, and while a backup is put back

_thread = None
_stop = threading.Event()


def start():
    """Start the thread. Calling it again does nothing."""
    global _thread
    if _thread and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=_run, name="draft-clock", daemon=True)
    _thread.start()


def stop():
    """For tests. The website never stops its clock."""
    _stop.set()
    if _thread:
        _thread.join()


def _run():
    lock = None
    while not _stop.wait(EVERY_SECONDS):
        try:
            lock = lock or take_lock()
            if lock:
                draft.tick_all()
        except Exception:                                # the thread must never die: try again in a second
            logging.exception("The draft clock had an error")
    if lock:
        lock.close()


def take_lock(ending=".clock.db"):
    """An open connection that holds the lock, or None if another process has it. The jobs have a lock of their
    own, in a file with another ending (JOBS_LOCK).

    The file is an empty SQLite database, because SQLite can lock a file on every system and
    Python has no lock of its own that does.
    """
    # check_same_thread=False: a page takes the lock and hands it to the thread that does the job.
    lock = sqlite3.connect(os.environ["DATABASE_PATH"] + ending, timeout=0, isolation_level=None, check_same_thread=False)
    try:
        lock.execute("BEGIN EXCLUSIVE")
        return lock
    except sqlite3.OperationalError as error:
        lock.close()
        if "locked" in str(error):
            return None
        raise


def problem(now=None):
    """For /healthz: a sentence if a running draft has no working clock, otherwise None."""
    row = db.one("""SELECT MIN(tick_ms) AS oldest FROM drafts WHERE status = 'running'  -- all leagues
                    AND league_id NOT IN (SELECT id FROM leagues WHERE status = 'complete')""")
    if row["oldest"] is not None and draft.now_ms(now) - row["oldest"] > LATE_MS:
        return "A draft is running, but its clock is not."
    return None
