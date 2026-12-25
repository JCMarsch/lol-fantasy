"""What belongs to the whole website: its settings, and the records of the jobs (services/jobs.py)."""

from database import connection as db


# ── Settings ─────────────────────────────────────────────────────────────────

def setting(key, default=""):
    row = db.one("SELECT value FROM site_settings WHERE key = ?", (key,))
    return row["value"] if row else default


def save_setting(key, value):
    db.query("""INSERT INTO site_settings (key, value) VALUES (?, ?)
                ON CONFLICT (key) DO UPDATE SET value = excluded.value""", (key, value))


# ── One row for every run of a job ───────────────────────────────────────────

def start_run(job, now):
    """Returns the id of the new row."""
    return db.one("INSERT INTO job_runs (job, started_at) VALUES (?, ?) RETURNING id", (job, now))["id"]


def end_run(run_id, status, detail, now):
    db.query("UPDATE job_runs SET status = ?, detail = ?, finished_at = ? WHERE id = ?", (status, detail, now, run_id))


def last_run(job, status=None):
    """The newest run of this job, or the newest one that ended like this. None if there is none."""
    return db.one("SELECT * FROM job_runs WHERE job = ? AND (? IS NULL OR status = ?) ORDER BY id DESC LIMIT 1",
                  (job, status, status))


def runs(how_many, only_failed=False):
    """The latest runs of all jobs, the newest first."""
    return db.query("SELECT * FROM job_runs WHERE status = 'failed' OR ? = 0 ORDER BY id DESC LIMIT ?",
                    (int(only_failed), how_many))


def end_lost_runs(now):
    """For whoever has just got the lock of the jobs: a run that still says "running" was cut off."""
    db.query("""UPDATE job_runs SET status = 'failed', finished_at = ?, detail = 'The website stopped in the middle of it.'
                WHERE status = 'running'""", (now,))


def forget_old_runs(good_before, all_before):
    """The league work alone makes 288 rows a day. The newest run and the newest good one of each job always stay."""
    db.query("""DELETE FROM job_runs
                WHERE ((status = 'ok' AND started_at < ?) OR started_at < ?)
                  AND id NOT IN (SELECT MAX(id) FROM job_runs GROUP BY job, status)""", (good_before, all_before))


# ── What there is to do ──────────────────────────────────────────────────────

def competitions_in_use():
    """Every competition that a league follows whose season is not over."""
    return db.query("""SELECT * FROM competitions WHERE id IN (
                           SELECT lc.competition_id FROM league_competitions lc
                           JOIN leagues l ON l.id = lc.league_id WHERE l.status <> 'complete')
                       ORDER BY id  -- all leagues""")


def leagues_to_look_after():
    """Every league whose season is not over. is_drafting = its draft is running or paused."""
    return db.query("""SELECT l.*, EXISTS (SELECT 1 FROM drafts d WHERE d.league_id = l.id AND d.kind = 'real'
                                             AND d.status IN ('running', 'paused')) AS is_drafting
                       FROM leagues l
                       WHERE l.status <> 'complete'
                         AND EXISTS (SELECT 1 FROM league_competitions lc WHERE lc.league_id = l.id)
                         AND EXISTS (SELECT 1 FROM league_rules r WHERE r.league_id = l.id)
                       ORDER BY l.id  -- all leagues""")


def leagues_drafting(competition_id, since_ms):
    """Names of the leagues that are drafting from this competition, if something has happened there since."""
    rows = db.query("""SELECT l.name FROM drafts d
                       JOIN leagues l ON l.id = d.league_id
                       JOIN league_competitions lc ON lc.league_id = d.league_id
                       WHERE lc.competition_id = ? AND d.kind = 'real' AND d.status IN ('running', 'paused')
                         AND (SELECT MAX(e.at_ms) FROM draft_events e WHERE e.draft_id = d.id) >= ?
                       ORDER BY l.name  -- all leagues""", (competition_id, since_ms))
    return [row["name"] for row in rows]


def scoring_problems():
    """Days that could not be scored, with the reason."""
    return db.query("""SELECT q.*, l.name FROM scores_due q JOIN leagues l ON l.id = q.league_id
                       WHERE q.last_error IS NOT NULL ORDER BY q.league_id, q.match_date  -- all leagues""")
