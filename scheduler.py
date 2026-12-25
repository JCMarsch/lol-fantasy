"""Starts the background jobs inside the website's own process.

app.py calls start_scheduler() once, when the website starts. Once a minute it asks services/jobs.py to do
whatever is due. What that is, and in which order, is decided there and not here.

DISABLE_SCHEDULER=1 switches it off, for example while a database is being moved. Then nothing is fetched, no
week closes by itself, and /healthz says that something is wrong.
"""

import logging
import os

from apscheduler.schedulers.background import BackgroundScheduler

import clock
from helpers import utc_text
from services import jobs

logger = logging.getLogger(__name__)

_scheduler = None


def start_scheduler():
    """Returns the scheduler, or None if it is switched off. Calling it again starts nothing."""
    global _scheduler
    if os.environ.get("DISABLE_SCHEDULER") == "1":
        logger.info("DISABLE_SCHEDULER=1, so the background jobs are not started.")
        return None
    if _scheduler is None:
        logging.getLogger("apscheduler").setLevel(logging.ERROR)       # otherwise two lines every minute
        _scheduler = BackgroundScheduler(timezone="UTC")
        # If one round takes longer than a minute, the next ones are left out, not saved up.
        _scheduler.add_job(jobs.run_due, trigger="interval", minutes=1, id="jobs", max_instances=1,
                           coalesce=True, misfire_grace_time=None)
        _scheduler.start()
        jobs.switched_on_at = utc_text(clock.now_utc())
        logger.info("The background jobs are started.")
    return _scheduler
