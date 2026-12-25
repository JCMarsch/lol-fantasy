"""The pages of the person who runs the site: competitions, names, accounts, leagues, jobs, backups and pictures.

For anybody else these pages do not exist. They open no league: in a league the site admin is a stranger like
everybody who has not joined it. The one thing they can do to a league is open a finished season again, and that is
written in its history.
"""

import json
import os
import tempfile

from flask import Blueprint, abort, flash, g, redirect, render_template, request, send_file, url_for

import clock
import helpers
import pictures
from blueprints._league import site_admin_required
from database import corrections, pro, users
from database import leagues as store
from integrations.base import SourceError
from integrations.oracle_csv import OracleCsv
from services import accounts, backups, competitions, ingest, jobs, leagues, picture_files
from services.corrections import newest

bp = Blueprint("site", __name__, url_prefix="/site")

SOURCES = {"leaguepedia": "Leaguepedia", "oracle": "Uploaded files", "lolesports": "lolesports.com", "legacy": "The 2026 app"}
KIND_WORDS = {"league": "League", "cup": "Cup", "international": "International"}


# ── Small helpers ────────────────────────────────────────────────────────────

def _now():
    return helpers.utc_text(clock.now_utc())


def show(template, section, **values):
    return render_template(f"site/{template}.html", section=section, sections=_sections(), source_words=SOURCES, **values)


def _sections():
    """[(key, title, what is behind it, address)]"""
    rows = [("competitions", "Competitions", "Dates, and where the results come from"),
            ("names", "Names to match", "Teams and players a source writes in its own way"),
            ("people", "People", "Accounts, and links for a new password"),
            ("leagues", "Leagues", "Which there are, and opening a finished one again"),
            ("pictures", "Pictures", "Player photos and team logos"),
            ("jobs", "Jobs", "What runs by itself, and whether it worked"),
            ("backups", "Backups", "Copies of the whole database")]
    return [(key, title, what, url_for(f"site.{key}")) for key, title, what in rows]


def _back(page, message, kind="message", **values):
    flash(message, kind)
    return redirect(url_for(f"site.{page}", **values))


def _uploaded(field):
    """The file of a form, saved in a temporary place. The caller deletes it. None if no file was chosen."""
    sent = request.files.get(field)
    if not sent or not sent.filename:
        return None
    handle, path = tempfile.mkstemp()
    try:
        with os.fdopen(handle, "wb") as saved:
            sent.save(saved)
    except OSError:                                      # the disk is full, and half a big file must not stay on it
        os.remove(path)
        raise
    return path


# ── The first page ───────────────────────────────────────────────────────────

@bp.get("/")
@site_admin_required
def index():
    """What needs somebody, and nothing else."""
    waiting = competitions.unmapped()
    names = len(waiting["teams"]) + len(waiting["players"])
    labels = [label for label in pro.labels() if label["competition_id"] is None]
    to_do = []
    if names:
        to_do.append((f"{names} name{'s' if names > 1 else ''} to match", "Their points are missing until you say who they are.",
                      url_for("site.names")))
    if labels:
        to_do.append((f"{len(labels)} label{'s' if len(labels) > 1 else ''} without a competition",
                      f"Only matters if a league plays with {'them' if len(labels) > 1 else 'it'}.", url_for("site.competitions") + "#labels"))
    to_do += [(sentence, "", url_for("site.jobs")) for sentence in jobs.problems()]
    to_do += [(f"{job['title']}: the last run had a problem", "", url_for("site.jobs"))
              for job in jobs.overview() if job["problem"]]
    return show("index", "index", to_do=to_do)


# ── Competitions ─────────────────────────────────────────────────────────────

@bp.get("/competitions", endpoint="competitions")
@site_admin_required
def list_competitions():
    return _show_competitions(None)


def _show_competitions(error):
    rows = [{**dict(row), "source": pro.main_source(row["id"])} for row in pro.competitions()]
    return show("competitions", "competitions", rows=rows, form=request.form, error=error, kinds=KIND_WORDS,
                 loose=[label for label in pro.labels() if label["competition_id"] is None])


@bp.post("/competitions")
@site_admin_required
def add_competition():
    form = {name: request.form.get(name, "").strip() for name in
            ("code", "year", "split", "name", "region", "time_zone", "kind", "starts_on", "ends_on", "lolesports_league_id")}
    needed = ("code", "split", "name", "region", "time_zone")
    if not all(form[name] for name in needed) or not 2000 <= (helpers.whole_number(form["year"]) or 0) <= 2100:
        return _show_competitions("Fill in everything above the dates. The year is a number such as 2027."), 400
    try:
        number = competitions.add(form["code"], int(form["year"]), form["split"], form["name"], form["region"],
                                  form["time_zone"], form["kind"], form["starts_on"] or None, form["ends_on"] or None,
                                  form["lolesports_league_id"] or None)
    except competitions.CompetitionError as error:
        return _show_competitions(str(error)), 400
    return _back("competition", "Saved. Now say where its results come from.", competition_id=number)


def competition_or_404(competition_id):
    return pro.competition(competition_id) or abort(404)


@bp.get("/competitions/<int:competition_id>")
@site_admin_required
def competition(competition_id):
    row = competition_or_404(competition_id)
    return show("competition", "competitions", row=row, teams=pro.competition_teams(competition_id),
                 labels=[label for label in pro.labels() if label["competition_id"] == competition_id],
                 loose=[label for label in pro.labels() if label["competition_id"] is None],
                 maybe_out={team["pro_team_id"] for team in competitions.possibly_out(competition_id)},
                 problems=_import_problems(competition_id), today=_now()[:10], can_fetch=jobs.can_fetch(row),
                 corrected=corrections.of_competition(competition_id), can_undo=newest(corrections.alive(competition_id)))


def _import_problems(competition_id):
    """What the latest imports of this competition could not sort out: [(source, sentence)]"""
    found = []
    for setting in pro.settings_starting(f"ingest:{competition_id}:"):
        saved = json.loads(setting["value"])
        found += [(saved["source"], sentence) for sentence in saved["problems"]]
    return sorted(set(found))


@bp.post("/competitions/<int:competition_id>/dates")
@site_admin_required
def save_dates(competition_id):
    competition_or_404(competition_id)
    try:
        competitions.set_dates(competition_id, request.form.get("starts_on") or None, request.form.get("ends_on") or None,
                               request.form.get("confirmed") == "1")
    except competitions.CompetitionError as error:
        return _back("competition", str(error), "error", competition_id=competition_id)
    return _back("competition", "Saved.", competition_id=competition_id)


@bp.post("/labels")
@site_admin_required
def save_label():
    """What a source calls a competition. do = "match" (competition_id says which), "take off" or "in charge"."""
    form = request.form
    source, label, do = form.get("source", ""), form.get("label", "").strip(), form.get("do", "match")
    number = helpers.whole_number(form.get("competition_id"))
    page = {"page": "competition", "competition_id": number} if number and pro.competition(number) else {"page": "competitions"}
    if source not in SOURCES or not label or len(label) > 200:
        return _back(message="Give the label exactly as the source writes it.", kind="error", **page)
    try:
        if do == "take off":
            competitions.unmap_label(source, label)
        elif do == "in charge":
            competitions.set_main(source, label)
        else:
            competitions.map_label(source, label, number)
    except competitions.CompetitionError as error:
        return _back(message=str(error), kind="error", **page)
    return _back(message="Saved. It counts from the next time the results are fetched.", **page)


@bp.post("/competitions/<int:competition_id>/teams/<int:pro_team_id>")
@site_admin_required
def save_team_out(competition_id, pro_team_id):
    """Knocked out, or back in. The players of a team that is out can't be drafted or added any more."""
    competition_or_404(competition_id)
    try:
        if request.form.get("out") == "1":
            competitions.knock_out(competition_id, pro_team_id, request.form.get("day", ""))
        else:
            competitions.bring_back(competition_id, pro_team_id)
    except competitions.CompetitionError as error:
        return _back("competition", str(error), "error", competition_id=competition_id)
    return _back("competition", "Saved.", competition_id=competition_id)


@bp.post("/competitions/<int:competition_id>/short-names")
@site_admin_required
def save_short_names(competition_id):
    competition_or_404(competition_id)
    wanted = {team["pro_team_id"]: request.form.get(f"short-{team['pro_team_id']}", team["short_name"])
              for team in pro.competition_teams(competition_id)}
    try:
        competitions.set_short_names(wanted)
    except competitions.CompetitionError as error:
        return _back("competition", str(error), "error", competition_id=competition_id)
    return _back("competition", "The short names are saved.", competition_id=competition_id)


@bp.post("/competitions/<int:competition_id>/fetch")
@site_admin_required
def fetch(competition_id):
    competition_or_404(competition_id)
    if not jobs.start("results", competition_id):
        return _back("competition", "Something is being fetched already. Try again in a few minutes.", "warn",
                     competition_id=competition_id)
    return _back("competition", "It is being fetched now. That can take a few minutes. The page Jobs shows how it went.",
                 competition_id=competition_id)


@bp.post("/upload")
@site_admin_required
def upload():
    """A match data file with Oracle's Elixir's columns, for when no source can be reached. How big it may be is said
    in app.py. The points, and the weeks that can close now, are the work of the background job."""
    path = _uploaded("file")
    if path is None:
        return _back("competitions", "Choose a file first.", "error")
    try:
        reports = ingest.upload(OracleCsv(path))
    except (SourceError, ingest.IngestError) as error:
        return _back("competitions", str(error), "error")
    finally:
        os.remove(path)
    if not reports:
        return _back("competitions", "The file was read, but none of its competitions is known here. Match its labels below, "
                     "then upload it again.", "warn")
    return show("uploaded", "competitions", reports=[_in_words(report) for report in reports], began=jobs.start("league_work"))


def _in_words(report):
    new, changed = report.get("new_games", 0), report.get("changed_games", 0)
    unknown = len(report.get("unknown_teams", [])) + len(report.get("unknown_players", []))
    return {"name": pro.competition(report["competition_id"])["name"], "problems": report["problems"], "unknown": unknown,
            "say": f"{new} new game{'s' if new != 1 else ''}, {changed} changed."}


# ── Names ────────────────────────────────────────────────────────────────────

@bp.get("/names")
@site_admin_required
def names():
    return show("names", "names", waiting=competitions.unmapped(), teams=pro.teams(), players=pro.everybody())


@bp.post("/names")
@site_admin_required
def save_name():
    """what = "team" or "player". is = the number of the one we have, or "new"."""
    form = request.form
    what, source, name, chosen = form.get("what"), form.get("source", ""), form.get("name", ""), form.get("is", "")
    waiting = competitions.unmapped()["teams" if what == "team" else "players"]
    entry = next((one for one in waiting if one["source"] == source and one.get("key", one["name"]) == name), None)
    if entry is None:
        return _back("names", "That name is matched already.", "warn")
    if chosen != "new" and helpers.whole_number(chosen) is None:
        return _back("names", "Choose who it is first.", "error")
    try:
        if what == "team":
            competitions.new_team(source, name) if chosen == "new" else competitions.map_team(source, name, int(chosen))
        elif chosen == "new":
            competitions.new_player(source, name, entry["name"])
        else:
            competitions.map_player(source, name, int(chosen))
    except competitions.CompetitionError as error:
        return _back("names", str(error), "error")
    return _back("names", f"{entry['name']} is matched. It counts from the next time the results are fetched.")


@bp.post("/names/all")
@site_admin_required
def save_names():
    """The two shortcuts: those that are written the same way, and those that are all new."""
    if request.form.get("do") == "new":
        number = competitions.add_the_new_ones()
        return _back("names", f"{number} added. They count from the next time the results are fetched.")
    number = competitions.match_same_spelling()
    return _back("names", f"{number} matched. They count from the next time the results are fetched.")


# ── People ───────────────────────────────────────────────────────────────────

@bp.get("/people")
@site_admin_required
def people():
    return show("people", "people", everybody=users.everybody(), link=None)


@bp.post("/people/<int:user_id>/reset")
@site_admin_required
def reset_link(user_id):
    """Makes the link and shows it once. We keep only a hash of it, so it can't be shown again."""
    person = users.get(user_id) or abort(404)
    token = accounts.make_reset_link(user_id, g.user["id"], _now())
    return show("people", "people", everybody=users.everybody(), person=person, hours=accounts.RESET_HOURS,
                 link=url_for("auth.new_password", token=token, _external=True))


# ── Leagues ──────────────────────────────────────────────────────────────────

@bp.get("/leagues", endpoint="leagues")
@site_admin_required
def list_leagues():
    return show("leagues", "leagues", rows=store.all_leagues())


@bp.post("/leagues/reopen")
@site_admin_required
def reopen():
    number = helpers.whole_number(request.form.get("league"))
    if request.form.get("sure") != "1" or not number:
        return _back("leagues", "Tick the box first.", "error")
    try:
        leagues.reopen(number, g.user["id"], _now())
    except leagues.LeagueError as error:
        return _back("leagues", str(error), "error")
    return _back("leagues", "It is open again. When the mistake is put right, whoever runs the league has to close it.")


# ── Pictures ─────────────────────────────────────────────────────────────────

@bp.get("/pictures", endpoint="pictures")
@site_admin_required
def list_pictures():
    return _show_pictures()


def _show_pictures(saved=None, refused=None):
    folder = pictures.art_folder()
    counts = {kind: len(os.listdir(os.path.join(folder, kind))) if folder and os.path.isdir(os.path.join(folder, kind)) else 0
              for kind in pictures.ART_FOLDERS}
    return show("pictures", "pictures", counts=counts, has_folder=bool(folder), is_on=pictures.show_art(),
                 saved=saved, refused=refused)


@bp.post("/pictures")
@site_admin_required
def add_pictures():
    path = _uploaded("file")
    if path is None:
        return _back("pictures", "Choose a zip file first.", "error")
    try:
        saved, refused = picture_files.import_zip(path, pictures.art_folder())
    except picture_files.PictureError as error:
        return _back("pictures", str(error), "error")
    finally:
        os.remove(path)
    return _show_pictures(saved, refused)


# ── Jobs and backups ─────────────────────────────────────────────────────────

@bp.get("/jobs", endpoint="jobs")
@site_admin_required
def list_jobs():
    return show("jobs", "jobs", overview=jobs.overview(), problems=jobs.problems(), history=jobs.history(30))


@bp.post("/jobs/<job>")
@site_admin_required
def run_job(job):
    if job not in jobs.JOBS:
        abort(404)
    page = "backups" if job == "backup" else "jobs"
    if not jobs.start(job):
        return _back(page, "Another job is running. Try again in a few minutes.", "warn")
    return _back(page, "Started. Reload this page in a moment to see how it went.")


@bp.get("/backups", endpoint="backups")
@site_admin_required
def list_backups():
    return show("backups", "backups", copies=backups.listing())


@bp.get("/backups/<file_name>")
@site_admin_required
def download_backup(file_name):
    zipped = backups.download(file_name)
    if zipped is None:
        abort(404)
    return send_file(zipped, mimetype="application/zip", as_attachment=True, download_name=f"{file_name}.zip")
