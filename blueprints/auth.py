"""Signing in and out, your account, and the picture files."""

import math
import os
import threading
from datetime import timedelta
from zoneinfo import available_timezones

from flask import Blueprint, abort, flash, g, redirect, render_template, request, send_from_directory, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

import clock
import helpers
import pictures
from blueprints._league import ask_to_sign_in, login_required, open_to_all
from database import users

bp = Blueprint("auth", __name__)

MIN_PASSWORD = 8
MAX_NAME = 40


# ── Waiting after failed tries ───────────────────────────────────────────────
# After 5 failed tries for one name, or from one address, you wait a minute before the next, then two
# minutes, then four, up to 15. The counts are in memory: the site runs as one process, and
# starting it again only forgives a few tries.

FREE_TRIES = 5
LONGEST_WAIT = timedelta(minutes=15)
FORGET_AFTER = timedelta(hours=1)

_failures = {}                               # ("name", "alex") or ("address", "10.0.0.1") -> [time of each failure]
_failures_lock = threading.Lock()            # four requests can run at the same time


def _start_try(keys, now):
    """Count a try as failed before the password is checked, so that many at once cannot slip through.
    Returns how long to wait. If that is more than nothing, the try was not counted and must not be made."""
    with _failures_lock:
        for key in [key for key, times in _failures.items() if now - times[-1] > FORGET_AFTER]:
            del _failures[key]
        wait = max(_wait_left(key, now) for key in keys)
        if wait <= timedelta(0):
            for key in keys:
                _failures.setdefault(key, []).append(now)
        return wait


def _wait_left(key, now):
    times = _failures.get(key, [])
    if len(times) < FREE_TRIES:
        return timedelta(0)
    doublings = min(len(times) - FREE_TRIES, 10)
    return times[-1] + min(timedelta(minutes=2 ** doublings), LONGEST_WAIT) - now


def _try_was_right(name_key, address_key, now):
    """The name starts again at nothing. The address only gets this one try back, so somebody with an
    account of his own cannot use it to go on guessing at others."""
    with _failures_lock:
        _failures.pop(name_key, None)
        times = _failures.get(address_key, [])
        if now in times:
            times.remove(now)
        if not times:
            _failures.pop(address_key, None)


def forget_failures():
    """For the tests."""
    with _failures_lock:
        _failures.clear()


# ── Signing in and out ───────────────────────────────────────────────────────

# Compared with the password when there is no such account, so that the answer takes just as long
# and does not give away which names exist.
_NOBODY = generate_password_hash("nobody has this password")


@bp.route("/login", methods=["GET", "POST"])
@open_to_all
def login():
    if g.user:
        return redirect(_safe_next())
    if request.method != "POST":             # not == "GET": a HEAD request is no try at a password either
        return render_template("auth/login.html", username="")

    username = request.form.get("username", "").strip()
    name_key, address_key = ("name", username.lower()), ("address", request.remote_addr)
    now = clock.now_utc()
    wait = _start_try([name_key, address_key], now)
    if wait > timedelta(0):
        minutes = math.ceil(wait.total_seconds() / 60)
        flash(f"Too many tries. Wait {minutes} minute{'s' if minutes > 1 else ''}, then try again.", "error")
        return render_template("auth/login.html", username=username), 429

    user = users.by_name(username)
    password = request.form.get("password", "")
    if not check_password_hash(user["password_hash"] if user else _NOBODY, password) or not user:
        flash("That username and password don't match.", "error")
        return render_template("auth/login.html", username=username), 401

    _try_was_right(name_key, address_key, now)
    _sign_in(user["id"], user["session_version"])
    return redirect(_safe_next())


def _sign_in(user_id, session_version):
    session.clear()
    session.permanent = True                 # stay signed in after the browser closes, see app.py for how long
    session["user_id"] = user_id
    session["session_version"] = session_version


def _safe_next():
    """The page he came for, if it is one of ours. A link must not be able to send him to another site."""
    wanted = request.args.get("next", "")
    starts_like_ours = wanted.startswith("/") and not wanted.startswith(("//", "/\\"))
    has_odd_characters = any(ord(letter) < 32 for letter in wanted)     # browsers drop these: "/\t/evil.example"
    return wanted if starts_like_ours and not has_odd_characters else url_for("auth.home")


@bp.post("/logout")
@open_to_all
def logout():
    session.clear()
    return redirect(url_for("auth.login"))


@bp.get("/")
@login_required
def home():
    """One league running: straight into it. Otherwise the list of your leagues."""
    running = [league for league in helpers.my_leagues() if league["status"] != "complete"]
    if len(running) == 1:
        address = helpers.page_url("week.index", league_id=running[0]["id"])
        if address:
            return redirect(address)
    return redirect(helpers.page_url("leagues.index") or url_for("auth.my_leagues"))


@bp.get("/my-leagues")
@login_required
def my_leagues():
    """Stands in for leagues.index until blueprints/leagues.py exists. It shows the same template."""
    return render_template("leagues/index.html", leagues=helpers.my_leagues())


# ── Your account ─────────────────────────────────────────────────────────────

@bp.get("/me")
@login_required
def account():
    return render_template("auth/me.html", zones=_time_zones(g.user["time_zone"]))


def _time_zones(yours):
    """The common ones: "Europe/London", not "GB" or "Etc/GMT+3". Yours is always among them, or the form
    would show the first one and save that by mistake."""
    places = ("Africa/", "America/", "Asia/", "Atlantic/", "Australia/", "Europe/", "Indian/", "Pacific/")
    return sorted({yours} | {zone for zone in available_timezones() if zone.startswith(places)})


@bp.post("/me/details")
@login_required
def save_details():
    username = request.form.get("username", "").strip()
    display_name = request.form.get("display_name", "").strip()
    time_zone = request.form.get("time_zone", "")
    if not 1 <= len(username) <= MAX_NAME or not 1 <= len(display_name) <= MAX_NAME:
        flash(f"Both names need 1 to {MAX_NAME} characters.", "error")
    elif time_zone not in available_timezones():
        flash("Pick a time zone from the list.", "error")
    elif not users.save_details(g.user["id"], username, display_name, time_zone):
        flash("Somebody else already uses that username.", "error")
    else:
        flash("Saved.")
    return redirect(url_for("auth.account"))


@bp.post("/me/password")
@login_required
def change_password():
    new = request.form.get("new_password", "")
    if not check_password_hash(g.user["password_hash"], request.form.get("current_password", "")):
        flash("Your current password is not right.", "error")
    elif len(new) < MIN_PASSWORD:
        flash(f"The new password needs at least {MIN_PASSWORD} characters.", "error")
    elif new != request.form.get("new_password_again", ""):
        flash("The two new passwords are not the same.", "error")
    else:
        _sign_in(g.user["id"], users.set_password(g.user["id"], generate_password_hash(new)))
        flash("Password changed. Your other devices are signed out.")
    return redirect(url_for("auth.account"))


# ── The small print ──────────────────────────────────────────────────────────

@bp.get("/credits")
@open_to_all
def credits():
    """Who Rifty is not, and whose work it stands on. Every page links to it, the sign-in page too."""
    return render_template("auth/credits.html")


# ── Pictures ─────────────────────────────────────────────────────────────────

@bp.get("/art/<kind>/<file_name>")
@open_to_all
def art_file(kind, file_name):
    """Champions may be seen by anybody. Player photos and team logos only behind the login.

    Two parts, each without a slash: as one path, champions/../players/x would count as a champion.
    """
    if not pictures.show_art() or kind not in pictures.ART_FOLDERS:
        abort(404)
    if kind != "champions" and not g.user:
        return ask_to_sign_in()
    picture = send_from_directory(os.path.join(pictures.art_folder(), kind), file_name, max_age=7 * 24 * 3600)
    if kind != "champions":
        # Flask writes "public", and then a server in between may keep a copy and give it to anybody.
        picture.cache_control.public = False
        picture.cache_control.private = True         # only their own browser keeps it
    return picture
