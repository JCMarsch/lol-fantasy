"""Account management, notifications, and the league schedule view."""

from flask import (
    Blueprint, render_template, request, redirect, url_for, flash, session,
)
from werkzeug.security import generate_password_hash, check_password_hash

import database as db
from services import legacy_matchups as matchup_engine
from auth import login_required, get_current_user


account_bp = Blueprint("account", __name__)


@account_bp.route("/account", methods=["GET", "POST"])
@login_required
def account():
    user = get_current_user()
    if request.method == "POST":
        action = request.form.get("action")

        if action == "username":
            new_username = request.form.get("username", "").strip()
            if not new_username:
                flash("Username cannot be empty.")
            elif new_username == user["username"]:
                flash("That's already your username.")
            else:
                ok, err = db.update_username(user["id"], new_username)
                if ok:
                    session["username"] = new_username
                    flash("Username updated.")
                else:
                    flash("Username already taken.")

        elif action == "password":
            current = request.form.get("current_password", "")
            new_pw  = request.form.get("new_password", "")
            confirm = request.form.get("confirm_password", "")
            db_user = db.get_user_by_username(user["username"])
            if not check_password_hash(db_user["password_hash"], current):
                flash("Current password is incorrect.")
            elif len(new_pw) < 6:
                flash("New password must be at least 6 characters.")
            elif new_pw != confirm:
                flash("Passwords do not match.")
            else:
                db.update_password(user["id"], generate_password_hash(new_pw))
                flash("Password updated.")

        elif action == "team_name":
            new_name = request.form.get("team_name", "").strip()
            team_id  = user.get("fantasy_team_id")
            if not team_id:
                flash("No team assigned to your account.")
            elif not new_name:
                flash("Team name cannot be empty.")
            else:
                ok, err = db.update_team_name(team_id, new_name)
                if ok:
                    flash("Team name updated.")
                else:
                    flash("Could not update team name.")

        elif action == "projection_weights":
            try:
                w_l3  = float(request.form.get("w_l3",  0.5))
                w_avg = float(request.form.get("w_avg", 0.3))
                w_opp = float(request.form.get("w_opp", 0.2))
            except ValueError:
                flash("Invalid weight values.")
            else:
                total = w_l3 + w_avg + w_opp
                if total <= 0:
                    flash("Weights must sum to a positive number.")
                else:
                    w_l3 = round(w_l3 / total, 4)
                    w_avg = round(w_avg / total, 4)
                    w_opp = round(1.0 - w_l3 - w_avg, 4)
                    db.update_user_weights(user["id"], w_l3, w_avg, w_opp)
                    session["pred_weight_l3"]     = w_l3
                    session["pred_weight_avg"]    = w_avg
                    session["pred_weight_vs_opp"] = w_opp
                    flash("Prediction weights updated.")

        return redirect(url_for("account.account"))

    team = db.get_fantasy_team(user["fantasy_team_id"]) if user.get("fantasy_team_id") else None
    return render_template("account.html", user=user, team=team)


@account_bp.route("/notifications")
@login_required
def notifications_page():
    user = get_current_user()
    if not user or not user["fantasy_team_id"]:
        flash("No team assigned.")
        return redirect(url_for("views.standings"))
    items = db.get_notifications_for_team(user["fantasy_team_id"])
    db.mark_all_read(user["fantasy_team_id"])
    return render_template("notifications.html", notifications=items)


@account_bp.route("/schedule")
@login_required
def schedule():
    current_week  = matchup_engine.get_current_week_number()
    grouped       = matchup_engine.get_schedule_grouped()
    has_schedule  = db.has_schedule()
    week_offset   = db.get_schedule_week_offset()
    return render_template("schedule.html", grouped=grouped,
                           current_week=current_week, has_schedule=has_schedule,
                           week_offset=week_offset)
