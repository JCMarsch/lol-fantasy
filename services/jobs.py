"""The work that happens without anybody clicking: results come in, weeks close, claims are settled.

    run_due()          scheduler.py calls this once a minute. It does whatever is due by now
    start("results")   the site admin's button: starts a job and does not wait for it
    run("results")     the same, and waits until it is done

There is one order for all of it, whoever starts it:

    fetch matches and results  ->  points  ->  then for every league:
    close finished weeks, moves that waited for the unlock, claims, trades, weeks and matchups from the fixtures

"results" and "schedule" do everything from the start, "league_work" does everything after the fetching.

What is due is worked out from the records in the database, not from the time of day. So a website that was down
for a week catches up at once, and two processes do not do the same work twice. Only one job runs at a time,
because it needs the lock on a small file. Every step can be repeated: the second time there is nothing to do.

A page finds the state of the jobs in overview(), history() and problems().
"""

import logging
import threading
from datetime import timedelta

import clock
from database import connection as db
from database import pro, site
from helpers import utc_text
from integrations.base import SourceError
from integrations.leaguepedia import Leaguepedia
from integrations.lolesports import Lolesports
from services import backups, competitions, draft_clock, ingest, leagues, matchups, moves, scoring, trades, weeks

log = logging.getLogger(__name__)

# The jobs, with what a page says about them.
JOBS = {
    "results": {"title": "Results", "what": "Fetches matches, line-ups and statistics, and works out the points.",
                "how_often": "Every half hour while a result is missing, otherwise once a day"},
    "schedule": {"title": "Match dates", "what": "Fetches dates, line-ups and results, without statistics.",
                 "how_often": "Every six hours"},
    "league_work": {"title": "Leagues", "what": "Closes weeks, and does the moves, claims and trades that are due.",
                    "how_often": "Every five minutes"},
    "backup": {"title": "Backup", "what": "Copies the whole database and checks the copy.",
               "how_often": f"Every night at {backups.HOUR:02d}:00 UTC"},
}

LEAGUE_WORK_EVERY = timedelta(minutes=5)
RESULTS_WHEN_MISSING = timedelta(minutes=30)
RESULTS_EVERY = timedelta(days=1)
SCHEDULE_EVERY = timedelta(hours=6)
BACKUP_AGAIN = timedelta(hours=1)                        # after one that failed

# When problems() speaks up. A fetch can take minutes, and the league work comes after it.
LEAGUE_WORK_LATE = timedelta(minutes=30)
BACKUP_LATE = timedelta(hours=50)                        # two nights missed

KEEP_GOOD_RUNS = timedelta(days=7)
KEEP_ALL_RUNS = timedelta(days=60)

# Since when this process has had a scheduler. None = the jobs are switched off here.
switched_on_at = None


def _now():
    return utc_text(clock.now_utc())


def _before(gap):
    """The moment this long ago. Moments are texts that sort by time, so "older than a day" is a simple <."""
    return utc_text(clock.now_utc() - gap)


# ── Starting ─────────────────────────────────────────────────────────────────

def run_due():
    """Everything that is due by now. It never raises, or the scheduler would only write a long error message."""
    try:
        _alone(_do_what_is_due)
    except Exception:
        log.exception("The jobs could not run")


def run(job, competition_id=None):
    """Do this job now, due or not. Returns False if another one is running.

    With a competition_id only that competition is fetched. It need not be in use yet, so this is how a new one
    gets its first matches.
    """
    return _alone(_work_of(job, competition_id))


def start(job, competition_id=None):
    """Like run(), but in the background: fetching takes longer than anybody waits for a page.
    Returns False if a job is running already."""
    work = _work_of(job, competition_id)
    lock = draft_clock.take_lock(draft_clock.JOBS_LOCK)
    if lock is None:
        return False

    def quietly():
        try:
            _alone(work, lock)                           # the new thread gets our lock, so nobody can come between
        except Exception:
            log.exception("The job %s could not run", job)
    try:
        threading.Thread(target=quietly, name=f"job-{job}", daemon=True).start()
    except RuntimeError:                                 # the server has no thread left
        lock.close()
        raise
    return True


def _work_of(job, competition_id):
    """The function that does this job. ValueError if there is no such job or competition."""
    if job not in JOBS:
        raise ValueError(f"There is no job called {job}")
    one = pro.competition(competition_id) if competition_id is not None else None
    if competition_id is not None and one is None:
        raise ValueError("There is no such competition")
    if job == "backup":
        return lambda: _write_down("backup", _backup)
    if job == "league_work":
        return lambda: _round({})
    return lambda: _round({job: [one] if one else site.competitions_in_use()})


def _alone(work, lock=None):
    """Do the work if nobody else is at it, in this process or another one. Returns whether it was done.
    `lock` = the caller has taken it already."""
    lock = lock or draft_clock.take_lock(draft_clock.JOBS_LOCK)
    if lock is None:
        return False
    try:
        site.end_lost_runs(_now())                       # we have the lock, so nothing can really be running
        work()
        site.forget_old_runs(_before(KEEP_GOOD_RUNS), _before(KEEP_ALL_RUNS))
        return True
    finally:
        lock.close()


# ── What is due ──────────────────────────────────────────────────────────────

def _do_what_is_due():
    wanted = _what_to_fetch()
    if wanted["results"] or wanted["schedule"] or _last_began("league_work") <= _before(LEAGUE_WORK_EVERY):
        _round(wanted)
    if _backup_is_due():
        _write_down("backup", _backup)


def _last_began(job, status=None):
    """When the job last began. "" if it never has, and that is earlier than every moment."""
    row = site.last_run(job, status)
    return row["started_at"] if row else ""


def _what_to_fetch():
    """{"results": [competitions], "schedule": [competitions]}"""
    wanted = {"results": [], "schedule": []}
    for competition in site.competitions_in_use():
        try:
            kind = _fetch_due(competition)
        except Exception:                                # the others still have their turn, and we just try this one
            log.exception("It is not clear whether %s is due", competition["name"])
            tried = site.setting(f"fetched:{competition['id']}:results")
            kind = "results" if tried <= _before(RESULTS_WHEN_MISSING) else None
        if kind:
            wanted[kind].append(competition)
    return wanted


def _fetch_due(competition):
    """"results", "schedule" or None. A fetch of the results brings the dates as well."""
    number = competition["id"]
    if not _sources(competition) or ingest.drafting(number):
        return None                                      # once the draft is over it is still due, and comes at once
    last_results = site.setting(f"fetched:{number}:results")
    last_schedule = max(last_results, site.setting(f"fetched:{number}:schedule"))
    is_missing = competitions.waiting_for_results(number)
    if last_results <= _before(RESULTS_WHEN_MISSING if is_missing else RESULTS_EVERY):
        return "results"
    return "schedule" if last_schedule <= _before(SCHEDULE_EVERY) else None


def _backup_is_due():
    """No good backup since last night, and none was tried within the hour."""
    return _last_began("backup", "ok") < backups.last_night() and _last_began("backup") <= _before(BACKUP_AGAIN)


# ── The one order ────────────────────────────────────────────────────────────

def _round(wanted):
    """`wanted` = {"results": [competitions], "schedule": [competitions]}, see _what_to_fetch()."""
    for kind in ("schedule", "results"):
        if wanted.get(kind):
            _write_down(kind, lambda: _fetch(kind, wanted[kind]))
    _write_down("league_work", _league_work)


def _write_down(job, work):
    """Do the work, with a row in job_runs. work() returns (sentences, did anything go wrong)."""
    run_id = site.start_run(job, _now())
    try:
        sentences, went_wrong = work()
    except Exception as error:
        sentences, went_wrong = [_reason(error, job)], True
    site.end_run(run_id, "failed" if went_wrong else "ok", "\n".join(sentences), _now())


def _reason(error, what):
    """Our own errors are sentences already. For any other the details go to the server's log."""
    if isinstance(error, (SourceError, ingest.IngestError, weeks.WeekError, backups.BackupError)):
        return str(error)
    log.error("%s went wrong", what, exc_info=error)
    return f"Something broke: {error!r}"


# ── Fetching ─────────────────────────────────────────────────────────────────

def _sources(competition):
    """Where the matches of this competition can be fetched. None if they only come as uploaded files."""
    sources = []
    if pro.labels_of(competition["id"], Leaguepedia.name):
        sources.append(Leaguepedia())
    if competition["lolesports_league_id"] and competition["starts_on"]:
        sources.append(Lolesports())
    return sources


def can_fetch(competition):
    """For the button on the competition's page: is there anywhere to fetch it from?"""
    return bool(_sources(competition))


def _fetch(kind, wanted):
    """One competition or source that fails does not stop the others."""
    sentences, went_wrong = [], False
    for competition in wanted:
        try:
            lines, failed = _fetch_one(kind, competition)
        except Exception as error:
            lines, failed = [f"{competition['name']}: {_reason(error, competition['name'])}"], True
            site.save_setting(f"fetched:{competition['id']}:{kind}", _now())           # not again every minute
        sentences += lines
        went_wrong = went_wrong or failed
    return sentences, went_wrong


def _fetch_one(kind, competition):
    """Returns (sentences, did anything go wrong)."""
    number, name = competition["id"], competition["name"]
    sources = _sources(competition)
    if not sources:
        return [f"{name}: there is nowhere to fetch it from. Its results come from uploaded files."], False
    if ingest.drafting(number):
        return [f"{name}: not now, because a league is drafting from it."], False

    # Also when it fails: a source that is down is asked again after the usual time, not every minute.
    tried_before = site.setting(f"fetched:{number}:{kind}")
    site.save_setting(f"fetched:{number}:{kind}", _now())
    sentences, went_wrong = [], False
    for source in sources:
        try:
            fetch = ingest.run if kind == "results" else ingest.schedule
            news = _news(fetch(number, source))
        except Exception as error:
            news, went_wrong = _reason(error, name), True
        sentences.append(f"{name}, {source.name}: {news}")
    if went_wrong and ingest.drafting(number):
        # A draft began during the download, so it was not stored. After the draft it is still due.
        site.save_setting(f"fetched:{number}:{kind}", tried_before)
    if kind == "results" and not went_wrong:
        site.save_setting(f"updated:{number}", _now())   # the pages say "updated 15:02"
    return sentences, went_wrong


def _news(report):
    """What an import has done, in one line. What a person has to look at is on the page of the competitions."""
    parts = [f"{report[key]} {words}" for key, words in (
        ("new_series", "new matches"), ("changed_series", "changed matches"), ("new_games", "new games"),
        ("changed_games", "changed games")) if report[key]]
    unknown = len(report["unknown_teams"]) + len(report["unknown_players"])
    if unknown:
        parts.append(f"{unknown} names nobody has matched yet")
    if report["problems"]:
        parts.append(f"{len(report['problems'])} things to look at")
    return (", ".join(parts) or "nothing new") + "."


# ── The leagues ──────────────────────────────────────────────────────────────

def _league_work():
    """One league or step that fails does not stop the others."""
    problems_found = []

    def attempt(what, step, *details):
        try:
            step(*details)
        except Exception as error:
            problems_found.append(f"{what}: {_reason(error, what)}")

    attempt("Points", scoring.score_waiting_days)
    for row in site.scoring_problems():                  # it notes its own errors, one for each league and day
        problems_found.append(f"{row['name']}, points of {row['match_date']}: {row['last_error']}")
    all_leagues = site.leagues_to_look_after()
    for league in all_leagues:
        for what, step in _steps(league):
            attempt(f"{league['name']}, {what}", step, league["id"], _now())
    if problems_found:
        return problems_found, True
    return [f"{len(all_leagues)} league{'s' if len(all_leagues) != 1 else ''} looked after."], False


def _steps(league):
    """[(what it is about, function)] in the order in which they have to happen.

    The weeks come first, because the waiver order starts again with the new table. Then the moves that were
    asked for during the lock, and only then the claims.
    """
    if league["is_drafting"]:
        return []                                        # nothing moves under a draft. It looks at the weeks itself
    steps = []
    if league["status"] == "active":
        steps = [("closing weeks", weeks.close_due), ("moves", moves.run_queued), ("claims", moves.run_claims),
                 ("trades", trades.complete_due)]
    return steps + [("weeks", _follow_the_fixtures)]


def _follow_the_fixtures(league_id, now):
    """Weeks, locks and matchups from the fixture list. If that needs a decision, the commissioner hears of it once."""
    try:
        leagues.make_weeks(league_id, now)
    except weeks.WeekError as error:
        # The days of the weeks stay as they are, but rosters must still lock before the first match in them.
        weeks.set_locks(league_id, now, squeeze=True)
        with db.transaction():
            matchups.tell_once(league_id, "weeks_need_help", f"The weeks don't follow the match dates any more. {error}",
                               f"/l/{league_id}/manage/weeks")
        raise


# ── The backup ───────────────────────────────────────────────────────────────

def _backup():
    made = backups.make()
    return [f"{made['name']}, {made['bytes'] / 1_000_000:.1f} MB, checked."], False


# ── For the pages and /healthz ───────────────────────────────────────────────

def overview():
    """One dict for each job, for a page of the site admin:

    job, title, what, how_often    the name in the address, and words for people
    last                           the newest run as a row of job_runs, or None
    last_good                      when it last began and went well, or None
    is_running                     True while it runs
    problem                        a sentence or several lines if the newest run failed, otherwise None
    """
    found = []
    for job, words in JOBS.items():
        last = site.last_run(job)
        failed = last is not None and last["status"] == "failed"
        found.append({"job": job, **words, "last": last, "last_good": _last_began(job, "ok") or None,
                      "is_running": last is not None and last["status"] == "running",
                      "problem": last["detail"] if failed else None})
    return found


def history(how_many=50, only_failed=False):
    """The latest runs of all jobs as rows of job_runs, the newest first."""
    return site.runs(how_many, only_failed)


def problems():
    """Sentences about jobs that do not come round any more. Empty = all is well. /healthz is red if there is one.

    A job that runs and reports an error is not in here, for example because Leaguepedia is down: see overview().
    """
    found = []
    if switched_on_at is None:
        found.append("The jobs are switched off on this server (DISABLE_SCHEDULER).")
    else:
        # After a start the records are as old as the break was long. The jobs get a little time first.
        just_started = switched_on_at > _before(LEAGUE_WORK_LATE)
        if not just_started and _last_began("league_work") < _before(LEAGUE_WORK_LATE):
            found.append("The jobs have not run for more than half an hour.")
        if not just_started and _last_began("backup", "ok") < _before(BACKUP_LATE):
            found.append("There has been no good backup for two nights.")
    clock_problem = draft_clock.problem()
    return found + [clock_problem] if clock_problem else found
