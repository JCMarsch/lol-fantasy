from flask import Blueprint, render_template, request, redirect, url_for, flash, session
from werkzeug.security import generate_password_hash, check_password_hash

import database as db


auth_bp = Blueprint("auth", __name__)


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form["username"].strip()
        password = request.form["password"]
        user = db.get_user_by_username(username)
        if user and check_password_hash(user["password_hash"], password):
            session["user_id"]         = user["id"]
            session["username"]        = user["username"]
            session["is_admin"]        = bool(user["is_admin"])
            session["fantasy_team_id"] = user["fantasy_team_id"]
            weights = db.get_user_weights(user["id"])
            session["pred_weight_l3"]     = weights["l3"]
            session["pred_weight_avg"]    = weights["avg"]
            session["pred_weight_vs_opp"] = weights["vs_opp"]
            return redirect(url_for("views.standings"))
        flash("Invalid username or password.")
    return render_template("login.html")


@auth_bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("auth.login"))


@auth_bp.route("/setup", methods=["GET", "POST"])
def setup():
    """One-time admin bootstrap — disabled once any user exists."""
    if db.get_user_count() > 0:
        flash("Setup already complete.")
        return redirect(url_for("auth.login"))
    if request.method == "POST":
        username = request.form["username"].strip()
        password = request.form["password"]
        if not username or not password:
            flash("Username and password required.")
        else:
            db.create_user(username, generate_password_hash(password), is_admin=True)
            flash("Admin account created — please log in.")
            return redirect(url_for("auth.login"))
    return render_template("setup.html")
