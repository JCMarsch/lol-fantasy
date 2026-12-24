"""Admin routes: league settings, CSV refresh, team/user/player management,
schedule generation, finalise week, force-process waivers/trades, season reset."""

import io
import math
import os
import sqlite3
import tempfile
import zipfile
from datetime import date

from flask import (
    Blueprint, render_template, request, redirect, url_for, flash, session,
    send_file, abort,
)
from werkzeug.security import generate_password_hash

import database as db
from services import draft as draft_manager
from integrations import fetcher
from integrations import lolesports_schedule as lolesports_mod
from services import legacy_matchups as matchup_engine
from services import queued_moves as move_queue
from services import legacy_scoring as scoring_module
from services import legacy_trades as trade_engine
from services import waivers as waiver_wire
from auth import admin_required
from helpers import _week_range
from scheduler import recalculate_scores_for_date
from services.legacy_scoring import calculate_scores


admin_bp = Blueprint("admin", __name__)


@admin_bp.route("/admin")
@admin_required
def admin():
    return render_template(
        "admin.html",
        users=db.get_all_users(),
        fantasy_teams=db.get_all_fantasy_teams(),
        prod_url=os.environ.get("PROD_URL", ""),
    )


@admin_bp.route("/admin/season-reset", methods=["POST"])
@admin_required
def season_reset():
    """Wipe ALL season data: scores, games, waivers, matchups, trades, draft. Keep teams/players/users."""
    draft_manager.reset_state()
    db.full_season_reset()
    flash("Full season reset complete — all game data, scores, matchups, trades, waivers, and draft cleared.")
    return redirect(url_for("admin.admin"))


@admin_bp.route("/admin/league-settings", methods=["GET", "POST"])
@admin_required
def admin_league_settings():
    if request.method == "POST":
        f = request.form
        old_settings = db.get_league_settings()

        playoffs_enabled = "1" if f.get("playoffs_enabled") else "0"
        settings = {
            "kill_pts":            f.get("kill_pts", "3.0"),
            "death_pts":           f.get("death_pts", "-1.0"),
            "assist_pts":          f.get("assist_pts", "1.5"),
            "cs_per_10_pts":       f.get("cs_per_10_pts", "0.5"),
            "win_bonus_pts":       f.get("win_bonus_pts", "2.0"),
            "team_win_pts":        f.get("team_win_pts", "5.0"),
            "baron_pts":           f.get("baron_pts", "1.0"),
            "dragon_pts":          f.get("dragon_pts", "1.0"),
            "clean_sweep_pts":     f.get("clean_sweep_pts", "3.0"),
            "perfect_game_pts":    f.get("perfect_game_pts", "5.0"),
            "lock_day":            f.get("lock_day", "1"),
            "lock_hour_utc":       f.get("lock_hour_utc", "22"),
            "unlock_hour_utc":     f.get("unlock_hour_utc", "22"),
            "waiver_window_hours": f.get("waiver_window_hours", "24"),
            "season_start_date":   f.get("season_start_date", ""),
            "playoffs_enabled":    playoffs_enabled,
            "playoff_start_week":  f.get("playoff_start_week", ""),
            "csv_url":             f.get("csv_url", ""),
        }

        was_enabled = old_settings.get("playoffs_enabled") == "1"
        now_enabled = playoffs_enabled == "1"

        db.set_league_settings(settings)
        scoring_module.apply_weights(settings)

        if now_enabled and not was_enabled:
            start_week_str = settings["playoff_start_week"]
            if start_week_str:
                start_week = int(start_week_str)
            else:
                start_week = matchup_engine.get_current_week_number() + 1
            week_start, week_end = _week_range()
            season_start = settings.get("season_start_date") or None
            rows = db.get_standings_with_weekly(week_start, week_end, season_start)
            ranked = matchup_engine.rank_standings(list(rows))
            seeded_ids = [r["id"] for r in ranked]
            n = matchup_engine.generate_playoff_bracket(start_week, seeded_ids)
            flash(f"Playoffs enabled — {n} Round 1 bracket matchup(s) generated from current standings.")
        elif was_enabled and not now_enabled:
            completed = db.count_completed_playoff_matchups()
            if completed > 0:
                db.set_league_settings({"playoffs_enabled": "1"})
                flash("Cannot disable playoffs — completed bracket matches exist. Use Full Season Reset to start over.", "error")
            else:
                db.delete_all_playoff_matchups()
                flash("Playoffs disabled — pending bracket removed.")

        if f.get("recalculate"):
            conn = db.get_db()
            dates = [r["date"] for r in conn.execute(
                "SELECT DISTINCT date FROM game_results ORDER BY date"
            ).fetchall()]
            conn.close()
            for d in dates:
                calculate_scores(d)
            flash(f"Settings saved and scores recalculated across {len(dates)} date(s).")
        elif not (now_enabled and not was_enabled) and not (was_enabled and not now_enabled):
            flash("League settings saved.")
        return redirect(url_for("admin.admin_league_settings"))

    settings = db.get_league_settings()

    # Season length suggester.
    playoff_suggestion = None
    try:
        upcoming = db.get_upcoming_pro_schedule(lolesports_mod.LCK_LEAGUE_ID, limit=200)
        iso_weeks = sorted({
            date.fromisoformat(r["start_time"][:10]).isocalendar()[1]
            for r in upcoming
        })
        num_teams = len(db.get_all_fantasy_teams())
        if iso_weeks and num_teams >= 2:
            bracket_size = math.ceil(num_teams / 2)
            playoff_weeks = max(1, math.ceil(math.log2(bracket_size))) if bracket_size > 1 else 1
            last_regular_week = iso_weeks[-1] - playoff_weeks
            playoff_suggestion = {
                "remaining_weeks": len(iso_weeks),
                "num_teams": num_teams,
                "bracket_size": bracket_size,
                "playoff_weeks": playoff_weeks,
                "last_regular_week": last_regular_week,
                "playoff_start_week": last_regular_week + 1,
            }
    except Exception:
        pass

    return render_template("admin_league_settings.html", settings=settings,
                           playoff_suggestion=playoff_suggestion)


@admin_bp.route("/admin/refresh", methods=["POST"])
@admin_required
def admin_refresh():
    try:
        total = fetcher.run_daily_fetch()
    except Exception as exc:
        flash(f"Fetch failed: {exc}", "error")
        return redirect(url_for("admin.admin"))
    if total:
        flash(f"Fetched {total} new rows. Scores recalculated.")
    else:
        flash("No new data found.")
    return redirect(url_for("admin.admin"))


@admin_bp.route("/admin/refresh-lck-schedule", methods=["POST"])
@admin_required
def admin_refresh_lck_schedule():
    try:
        schedule_rows = lolesports_mod.refresh_schedule()
        standings_rows = lolesports_mod.refresh_pro_standings()
        flash(f"LCK schedule refreshed — {schedule_rows} match(es), {standings_rows} standing(s) updated.")
    except Exception as exc:
        flash(f"LCK schedule refresh failed: {exc}", "error")
    return redirect(url_for("admin.admin"))


def _draft_state_path():
    """Where services/draft.py keeps its file."""
    folder = os.environ.get("DATA_DIR") or os.path.dirname(draft_manager.__file__)
    return os.path.join(folder, "draft_state.json")


def _make_backup_zip():
    """A zip in memory: the whole database, plus the draft file if there is one.

    The database is copied with SQLite's own backup function. Copying the file
    is not enough: the newest changes sit in a second file (-wal) for a while.
    """
    zip_bytes = io.BytesIO()
    with tempfile.TemporaryDirectory() as folder:        # deleted at the end, also after an error
        copy_path = os.path.join(folder, "lol_fantasy.db")
        live = db.get_db()
        copy = sqlite3.connect(copy_path)
        try:
            live.backup(copy)
            copy.execute("PRAGMA journal_mode = DELETE")  # one self-contained file
        finally:
            copy.close()
            live.close()
        with zipfile.ZipFile(zip_bytes, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(copy_path, "lol_fantasy.db")
            if os.path.exists(_draft_state_path()):
                z.write(_draft_state_path(), "draft_state.json")
    zip_bytes.seek(0)
    return zip_bytes


@admin_bp.route("/admin/export-db")
def export_db():
    """Download a backup zip: lol_fantasy.db and draft_state.json."""
    secret = os.environ.get("RESTORE_SECRET")
    if not secret:
        abort(404)
    if request.headers.get("X-Restore-Secret") != secret:
        abort(403)
    return send_file(_make_backup_zip(), as_attachment=True,
                     download_name="lol_fantasy_backup.zip", mimetype="application/zip")


def _restore_backup(downloaded):
    """Put a downloaded backup in place of the local data. `downloaded` is bytes."""
    with tempfile.TemporaryDirectory() as folder:
        copy_path = os.path.join(folder, "lol_fantasy.db")
        draft_state = None
        is_zip = zipfile.is_zipfile(io.BytesIO(downloaded))
        if is_zip:
            with zipfile.ZipFile(io.BytesIO(downloaded)) as z:
                db_bytes = z.read("lol_fantasy.db")
                if "draft_state.json" in z.namelist():
                    draft_state = z.read("draft_state.json")
        else:
            db_bytes = downloaded                         # a site on the previous version sends only the database
        with open(copy_path, "wb") as f:
            f.write(db_bytes)

        copy = sqlite3.connect(copy_path)
        live = db.get_db()
        try:
            copy.backup(live)                             # all or nothing, and safe while the site is running
        finally:
            live.close()
            copy.close()

    if draft_state is not None:
        with open(_draft_state_path(), "wb") as f:
            f.write(draft_state)
    elif is_zip:
        draft_manager.reset_state()                       # the other site has no draft, so neither has this one


@admin_bp.route("/admin/restore-from-prod", methods=["POST"])
@admin_required
def admin_restore_from_prod():
    """Download the backup from prod and replace the local data. Staging only."""
    prod_url = os.environ.get("PROD_URL", "").rstrip("/")
    secret = os.environ.get("RESTORE_SECRET")
    if not prod_url or not secret:
        flash("PROD_URL or RESTORE_SECRET not configured.", "error")
        return redirect(url_for("admin.admin"))
    import requests as _requests
    try:
        resp = _requests.get(
            f"{prod_url}/admin/export-db",
            headers={"X-Restore-Secret": secret},
            timeout=60,
        )
        resp.raise_for_status()
        _restore_backup(resp.content)
        flash("Database restored from production. Redirecting to login — please sign in again.")
        session.clear()
        return redirect(url_for("auth.login"))
    except Exception as exc:
        flash(f"Restore failed: {exc}", "error")
        return redirect(url_for("admin.admin"))


@admin_bp.route("/admin/fetch-images", methods=["POST"])
@admin_required
def admin_fetch_images():
    summary = fetcher.fetch_images()
    errors  = summary.get("errors", [])
    if errors:
        flash(f"Image fetch errors: {'; '.join(errors)}", "error")
    else:
        flash(
            f"Images updated — {summary['players_updated']} player photo(s), "
            f"{summary['teams_updated']} team logo(s)."
        )
    return redirect(url_for("admin.admin"))


@admin_bp.route("/admin/add-team", methods=["POST"])
@admin_required
def admin_add_team():
    db.create_fantasy_team(
        owner_name=request.form["owner_name"].strip(),
        team_name=request.form["team_name"].strip(),
    )
    flash(f"Fantasy team '{request.form['team_name']}' created.")
    return redirect(url_for("admin.admin"))


@admin_bp.route("/admin/teams/<int:team_id>/rename", methods=["POST"])
@admin_required
def admin_rename_team(team_id):
    new_name = request.form.get("team_name", "").strip()
    if not new_name:
        flash("Team name cannot be empty.")
        return redirect(url_for("admin.admin"))
    ok, err = db.update_team_name(team_id, new_name)
    if ok:
        flash(f"Team renamed to '{new_name}'.")
    else:
        flash(f"Could not rename team: {err}")
    return redirect(url_for("admin.admin"))


@admin_bp.route("/admin/teams/<int:team_id>/delete", methods=["POST"])
@admin_required
def admin_delete_team(team_id):
    try:
        db.delete_fantasy_team(team_id)
        flash("Fantasy team deleted.")
    except ValueError as e:
        flash(str(e))
    return redirect(url_for("admin.admin"))


@admin_bp.route("/admin/add-player", methods=["POST"])
@admin_required
def admin_add_player():
    db.upsert_player(
        player_name=request.form["player_name"].strip(),
        team_name=request.form["team_name"].strip(),
        role=request.form["role"],
        image_url=request.form.get("image_url", "").strip() or None,
        region=request.form.get("region", "LCK").strip() or "LCK",
    )
    flash(f"Player '{request.form['player_name']}' saved.")
    return redirect(url_for("admin.admin"))


@admin_bp.route("/admin/add-result", methods=["POST"])
@admin_required
def admin_add_result():
    f = request.form
    game_date = f["date"]
    inserted = fetcher.ingest_result(
        game_date=game_date,
        player_name=f["player_name"].strip(),
        team_name=f["team_name"].strip(),
        kills=int(f.get("kills", 0)),
        deaths=int(f.get("deaths", 0)),
        assists=int(f.get("assists", 0)),
        cs=int(f.get("cs", 0)),
        win="win" in f,
        first_blood="first_blood" in f,
        barons=int(f.get("barons", 0)),
        dragons=int(f.get("dragons", 0)),
        game_id=f.get("game_id", "").strip() or None,
    )
    if inserted:
        flash("Result added and scores recalculated.")
    else:
        flash("Duplicate game_id — result not added.")
    return redirect(url_for("admin.admin"))


@admin_bp.route("/admin/generate-schedule", methods=["POST"])
@admin_required
def admin_generate_schedule():
    if db.has_schedule():
        flash("Schedule already exists. Reset it before generating a new one.")
        return redirect(url_for("admin.admin"))
    raw_week = request.form.get("starting_week", "").strip()
    starting_week = int(raw_week) if raw_week else matchup_engine.get_current_week_number()
    count = matchup_engine.generate_schedule(starting_week)
    flash(f"Schedule generated — {count} matchups created starting week {starting_week}.")
    return redirect(url_for("account.schedule"))


@admin_bp.route("/admin/finalize-week", methods=["POST"])
@admin_required
def admin_finalize_week():
    week_num = int(request.form.get("week_number",
                                    matchup_engine.get_current_week_number()))
    count = matchup_engine.finalize_week(week_num)
    if count:
        flash(f"Finalised {count} matchup(s) for week {week_num}.")
    else:
        flash(f"No matchups to finalise for week {week_num} (already done or none scheduled).")
    return redirect(url_for("admin.admin"))


@admin_bp.route("/admin/process-waivers", methods=["POST"])
@admin_required
def admin_process_waivers():
    force = request.form.get("force") == "1"
    # Lock-window claims land in queued_moves, not waiver_claims. Force-process
    # must materialise them first, otherwise process_waivers sees no claims and
    # clears the waiver with no winner.
    if force:
        move_queue.process_queued_moves(types={"waiver_claim", "waiver_claim_team"})
    claimed = waiver_wire.process_waivers(force=force)
    label = "Force-processed" if force else "Processed"
    if claimed:
        flash(f"{label} waivers — {claimed} claim(s) successful.")
    else:
        flash(f"{label} waivers — no claims awarded.")
    return redirect(request.referrer or url_for("admin.admin"))


@admin_bp.route("/admin/init-waiver-priority", methods=["POST"])
@admin_required
def admin_init_waiver_priority():
    count = waiver_wire.init_waiver_priority()
    flash(f"Waiver priority initialised for {count} team(s) (worst standings = rank 1).")
    return redirect(url_for("admin.admin"))


@admin_bp.route("/admin/trades/<int:trade_id>/force", methods=["POST"])
@admin_required
def admin_force_trade(trade_id):
    ok, err = trade_engine.admin_force_complete(trade_id)
    flash("Trade force-completed." if ok else err)
    return redirect(url_for("trades.trade_detail", trade_id=trade_id))


@admin_bp.route("/admin/recalculate", methods=["POST"])
@admin_required
def admin_recalculate():
    target = date.fromisoformat(request.form["date"])
    count = recalculate_scores_for_date(target)
    if count:
        flash(f"Recalculated {count} score entries for {target}.")
    else:
        flash(f"No game results found for {target}.")
    return redirect(url_for("admin.admin"))


@admin_bp.route("/admin/users", methods=["POST"])
@admin_required
def admin_create_user():
    username  = request.form["username"].strip()
    password  = request.form["password"]
    is_admin  = "is_admin" in request.form
    ft_id_raw = request.form.get("fantasy_team_id", "").strip()
    ft_id     = int(ft_id_raw) if ft_id_raw else None
    try:
        db.create_user(username, generate_password_hash(password), is_admin, ft_id)
        flash(f"User '{username}' created.")
    except Exception:
        flash(f"Username '{username}' already exists.")
    return redirect(url_for("admin.admin"))


@admin_bp.route("/admin/users/<int:user_id>/assign-team", methods=["POST"])
@admin_required
def admin_assign_team(user_id):
    team_id = request.form.get("fantasy_team_id") or None
    if team_id:
        team_id = int(team_id)
    db.assign_user_team(user_id, team_id)
    flash("Team assignment updated.")
    return redirect(url_for("admin.admin"))


@admin_bp.route("/admin/users/<int:user_id>/delete", methods=["POST"])
@admin_required
def admin_delete_user(user_id):
    if user_id == session.get("user_id"):
        flash("You cannot delete your own account.")
        return redirect(url_for("admin.admin"))
    db.delete_user(user_id)
    flash("User deleted.")
    return redirect(url_for("admin.admin"))


@admin_bp.route("/admin/settings", methods=["GET", "POST"])
@admin_required
def admin_settings():
    if request.method == "POST":
        for team in db.get_all_fantasy_teams():
            email = request.form.get(f"email_{team['id']}", "").strip()
            db.update_team_email(team["id"], email)
        flash("Email settings saved.")
        return redirect(url_for("admin.admin_settings"))
    teams = db.get_all_fantasy_teams()
    return render_template("admin_settings.html", teams=teams)
