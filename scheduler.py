"""
scheduler.py — Daily auto-update job.

Flow:
  1. Fetch new game results for today (fetcher.run_daily_fetch)
  2. If any new results exist, recalculate fantasy scores for today
  3. Skip silently if no games were played

The scheduler runs inside the Flask process using APScheduler.
It is started once in app.py via start_scheduler(app).
"""
import logging
import os
from datetime import date

from apscheduler.schedulers.background import BackgroundScheduler

import database as db
from integrations import fetcher
from services.scoring import calculate_scores, calculate_form
from services import waivers as waiver_wire
from services import matchups as matchup_engine
from services import trades as trade_engine
from services import queued_moves as move_queue
from integrations import lolesports_schedule as lck_schedule

logger = logging.getLogger(__name__)

_scheduler = None


def recalculate_scores_for_date(target_date: date):
    """Wrapper kept for app.py compatibility."""
    return calculate_scores(str(target_date))


def daily_job(app):
    """Top-level job function run by APScheduler each day."""
    with app.app_context():
        today = date.today()
        logger.info("=== Daily job triggered for %s ===", today)

        new_results = fetcher.run_daily_fetch(today)

        if new_results == 0 and not db.has_results_for_date(str(today)):
            logger.info("No games today (%s) — nothing to score.", today)

        # Process trades whose veto window has passed
        completed = trade_engine.process_accepted_trades()
        if completed:
            logger.info("Completed %d trade(s).", completed)

        # Recalculate form only when new game rows actually landed — form is a
        # pure function of game_results, so re-running it on quiet days is waste.
        if new_results > 0:
            try:
                calculate_form()
                logger.info("Player form indicators updated.")
            except Exception as exc:
                logger.warning("calculate_form failed: %s", exc)


def midnight_waiver_job(app):
    """Process expired waiver claims at midnight UTC."""
    with app.app_context():
        claimed = waiver_wire.process_waivers()
        if claimed:
            logger.info("Waiver processing: %d player(s) claimed.", claimed)
        else:
            logger.info("Waiver processing: no claims to process.")


def unlock_queued_moves_job(app):
    """Execute lock-window queued moves at roster unlock (Sun 22:00 UTC).

    Runs right as the lock ends so queued waiver claims land in waiver_claims
    in time for the midnight waiver processor a couple hours later, and
    queued drops land before the Wed game window.
    """
    with app.app_context():
        from datetime import datetime, timezone
        now_dow = datetime.now(timezone.utc).weekday()
        if now_dow != 6:   # 6 = Sunday — safety guard
            return
        executed = move_queue.process_queued_moves()
        logger.info("Queued moves processed: %d executed.", executed)


def finalize_week_job(app):
    """Finalise the completed week's matchups — runs Sunday 23:59 UTC."""
    with app.app_context():
        week_num = matchup_engine.get_current_week_number()
        count = matchup_engine.finalize_week(week_num)
        if count:
            logger.info("Finalised %d matchup(s) for week %d.", count, week_num)
        else:
            logger.info("No matchups to finalise for week %d.", week_num)


def lck_schedule_refresh_job(app):
    """Refresh LCK pro schedule + standings from lolesports.

    Standings piggyback on this job because they only change when matches
    finish — which is exactly when the schedule job picks up state transitions.
    """
    with app.app_context():
        try:
            upserted = lck_schedule.refresh_schedule()
            logger.info("LCK schedule refresh: %d rows upserted.", upserted)
        except Exception as exc:
            logger.warning("LCK schedule refresh failed: %s", exc)
        try:
            standings = lck_schedule.refresh_pro_standings()
            logger.info("LCK standings refresh: %d rows upserted.", standings)
        except Exception as exc:
            logger.warning("LCK standings refresh failed: %s", exc)


def power_rankings_job(app):
    """Calculate power rankings — runs Wednesday 00:30 UTC, just after queued-move execution."""
    with app.app_context():
        week_num = matchup_engine.get_current_week_number() - 1  # just-completed week
        if week_num < 1:
            return
        count = matchup_engine.calculate_power_rankings(week_num)
        logger.info("Power rankings calculated for week %d (%d teams).", week_num, count)


def start_scheduler(app):
    """Start the background jobs, unless DISABLE_SCHEDULER=1. Returns the scheduler or None."""
    global _scheduler
    if os.environ.get("DISABLE_SCHEDULER") == "1":
        logger.info("DISABLE_SCHEDULER=1 — background jobs not started.")
        return None
    _scheduler = BackgroundScheduler(timezone="UTC")
    # Fetch results at multiple times on game days (Wed–Sun) and once nightly
    for job_hour, job_id in [(14, "fetch_14h"), (20, "fetch_20h"), (23, "fetch_23h")]:
        _scheduler.add_job(
            daily_job,
            trigger="cron",
            hour=job_hour,
            minute=0,
            args=[app],
            id=job_id,
            replace_existing=True,
        )
    _scheduler.add_job(
        midnight_waiver_job,
        trigger="cron",
        hour=0,
        minute=0,
        args=[app],
        id="waiver_processing",
        replace_existing=True,
    )
    _scheduler.add_job(
        finalize_week_job,
        trigger="cron",
        day_of_week="sun",
        hour=23,
        minute=59,
        args=[app],
        id="finalize_week",
        replace_existing=True,
    )
    _scheduler.add_job(
        unlock_queued_moves_job,
        trigger="cron",
        day_of_week="sun",
        hour=22,
        minute=0,
        args=[app],
        id="queued_moves",
        replace_existing=True,
    )
    _scheduler.add_job(
        power_rankings_job,
        trigger="cron",
        day_of_week="wed",
        hour=0,
        minute=30,
        args=[app],
        id="power_rankings",
        replace_existing=True,
    )
    for job_hour, job_id in [(13, "lck_schedule_13h"), (19, "lck_schedule_19h"), (22, "lck_schedule_22h")]:
        _scheduler.add_job(
            lck_schedule_refresh_job,
            trigger="cron",
            hour=job_hour,
            minute=0,
            args=[app],
            id=job_id,
            replace_existing=True,
        )
    _scheduler.start()
    logger.info(
        "Scheduler started — fetch 14:00/20:00/23:00, waivers 00:00, "
        "queued moves Sun 22:00, finalise Sun 23:59, power rankings Wed 00:30, "
        "LCK schedule refresh 13:00/19:00/22:00 (all UTC)."
    )
    return _scheduler
