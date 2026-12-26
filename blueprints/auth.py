"""Signing in and out, making an account, your account page, and the picture files."""

import math
import os
import re
import threading
from datetime import timedelta
from zoneinfo import available_timezones

from flask import (
    Blueprint, Response, abort, flash, g, redirect, render_template, request, send_from_directory, session, url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

import cards
import clock
import crests
import helpers
import pictures
from blueprints._league import ask_to_sign_in, login_required, open_to_all
from database import users
from services import accounts, league_people, leagues, notify

bp = Blueprint("auth", __name__)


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
    account of their own cannot use it to go on guessing at others."""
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
        return _sign_in_page("")

    username = request.form.get("username", "").strip()
    tidy_name = leagues.tidy(username)                   # as sign_up() saves it. Some old names were never tidied
    name_key, address_key = ("name", tidy_name.lower()), ("address", request.remote_addr)
    now = clock.now_utc()
    wait = _start_try([name_key, address_key], now)
    if wait > timedelta(0):
        flash(_wait_words(wait), "error")
        return _sign_in_page(username), 429

    user = users.by_name(tidy_name) or users.by_name(username)
    password = request.form.get("password", "")
    if not check_password_hash(user["password_hash"] if user else _NOBODY, password) or not user:
        flash("That username and password don't match.", "error")
        return _sign_in_page(username), 401

    _try_was_right(name_key, address_key, now)
    _sign_in(user["id"], user["session_version"])
    return redirect(_safe_next())


def _wait_words(wait):
    minutes = math.ceil(wait.total_seconds() / 60)
    return f"Too many tries. Wait {minutes} minute{'s' if minutes > 1 else ''}, then try again."


def _sign_in_page(username):
    """With a way to make an account for somebody who comes from an invite link, and only for them."""
    from_link = re.match(r"/join/([\w-]+)$", request.args.get("next", ""))
    token = from_link[1] if from_link else None
    return render_template("auth/login.html", username=username, token=token, link_works=bool(token and _link_works(token)))


def _link_works(token):
    """Does this invite let somebody new into a league at this moment?"""
    return league_people.look_at(token, None, helpers.utc_text(clock.now_utc()))["league"] is not None


def _sign_in(user_id, session_version):
    session.clear()
    session.permanent = True                 # stay signed in after the browser closes, see app.py for how long
    session["user_id"] = user_id
    session["session_version"] = session_version


def _safe_next():
    """The page they came for, if it is one of ours. A link must not be able to send them to another site."""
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
    return redirect(url_for("leagues.index"))


# ── Making an account ────────────────────────────────────────────────────────
# This is a private site, so there is one way in: an invite link to a league that works at this moment.

@bp.route("/join/<token>/account", methods=["GET", "POST"])
@open_to_all
def sign_up(token):
    if g.user:                                           # the Back button leads here after the account is made
        flash("You're signed in already. Open your invite link once more to join.")
        return redirect(url_for("auth.home"))
    if not _link_works(token):
        return render_template("auth/sign_up.html", link_works=False), 400 if request.method == "POST" else 200
    if request.method != "POST":
        return render_template("auth/sign_up.html", link_works=True, token=token, form={}, errors={})
    try:
        user = _make_account(request.form)
    except accounts.AccountError as error:
        page = render_template("auth/sign_up.html", link_works=True, token=token, form=request.form, errors=error.problems)
        return page, 400
    if user is None:
        return render_template("auth/sign_up.html", link_works=True, token=token, form=request.form, errors={}), 429
    _sign_in(user["id"], user["session_version"])
    flash("Your account is ready. One more step and you're in.")
    return redirect(url_for("leagues.join", token=token))


def _make_account(form):
    """The new account, or None if there were too many tries. Only a try that can tell somebody whether a username
    exists is counted, so nobody has to wait because of a password that was too short."""
    password = form.get("password", "")
    username, display_name = accounts.check_new(form.get("username", ""), form.get("display_name", ""), password,
                                                form.get("password_again", ""))
    now, address_key = clock.now_utc(), ("new account", request.remote_addr)
    wait = _start_try([address_key], now)
    if wait > timedelta(0):
        flash(_wait_words(wait), "error")
        return None
    user = accounts.create(username, display_name, password, form.get("time_zone", ""), helpers.utc_text(now))
    _try_was_right(None, address_key, now)
    return user


@bp.route("/new-password/<token>", methods=["GET", "POST"])
@open_to_all
def new_password(token):
    """Where the link leads that the site admin makes for somebody who has forgotten their password."""
    now = helpers.utc_text(clock.now_utc())
    user = accounts.person_of_reset_link(token, now)
    if user is None:
        return render_template("auth/new_password.html", user=None), 400 if request.method == "POST" else 200
    if request.method != "POST":
        return render_template("auth/new_password.html", user=user, error=None)
    password = request.form.get("password", "")
    problem = accounts.password_problem(password, request.form.get("password_again", ""), user["username"])
    if problem:
        return render_template("auth/new_password.html", user=user, error=problem), 400
    user = accounts.use_reset_link(token, password, now)
    if user is None:                                     # sent twice: the first one has done it
        return render_template("auth/new_password.html", user=None), 400
    _sign_in(user["id"], user["session_version"])
    flash("Your new password is saved. All your other devices are signed out.")
    return redirect(url_for("auth.home"))


# ── Your account ─────────────────────────────────────────────────────────────

@bp.get("/me")
@login_required
def account():
    return render_template("auth/me.html", zones=_time_zones(g.user["time_zone"]), kinds=notify.KINDS,
                           quiet=notify.quiet_kinds(g.user), email_works=notify.email_is_set_up(),
                           shortest=accounts.MIN_PASSWORD, longest=accounts.MAX_NAME)


def _time_zones(yours):
    """The common ones: "Europe/London", not "GB" or "Etc/GMT+3". Yours is always among them, or the form
    would show the first one and save that by mistake."""
    places = ("Africa/", "America/", "Asia/", "Atlantic/", "Australia/", "Europe/", "Indian/", "Pacific/")
    return sorted({yours} | {zone for zone in available_timezones() if zone.startswith(places)})


@bp.post("/me/details")
@login_required
def save_details():
    time_zone = request.form.get("time_zone", "")
    try:
        username, display_name = accounts.check_names(request.form.get("username", ""), request.form.get("display_name", ""))
    except accounts.AccountError as error:
        flash(str(error), "error")
        return redirect(url_for("auth.account"))
    if time_zone not in available_timezones():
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
    problem = accounts.password_problem(new, request.form.get("new_password_again", ""), g.user["username"])
    if not check_password_hash(g.user["password_hash"], request.form.get("current_password", "")):
        flash("Your current password is not right.", "error")
    elif problem:
        flash(f"The new password was not saved. {problem}", "error")
    else:
        _sign_in(g.user["id"], users.set_password(g.user["id"], generate_password_hash(new)))
        flash("Password changed. Your other devices are signed out.")
    return redirect(url_for("auth.account"))


@bp.post("/me/messages")
@login_required
def save_messages():
    """Which messages somebody gets, and whether by email too."""
    form = request.form
    email, wants_email = g.user["email"], bool(g.user["wants_email"])
    if notify.email_is_set_up():                         # otherwise the form doesn't ask, and what was there stays
        email, wants_email = form.get("email", "").strip(), form.get("wants_email") == "1"
        looks_right = len(email) <= 254 and re.fullmatch(r"[^\s@<>,;\"]+@[^\s@<>,;\"]+\.[^\s@<>,;\"]+", email)
        if (email or wants_email) and not looks_right:
            flash("That doesn't look like an email address. Nothing was saved.", "error")
            return redirect(url_for("auth.account"))
    notify.save_choices(g.user["id"], [kind for kind in notify.KINDS if form.get(kind) == "1"], email, wants_email)
    flash("Saved.")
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


@bp.get("/mood/<champion>.css")
@open_to_all
def mood_css(champion):
    """The colours of a painted page. The security rules allow no style inside a page, so they come as a small file
    of their own. Only numbers from data/champion_moods.json are in it, never what somebody typed in the address."""
    answer = Response(f".wears{{{cards.mood(champion)['vars']}}}\n", mimetype="text/css")
    answer.cache_control.max_age = 24 * 3600
    return answer


@bp.get("/crests/colours.css")
@open_to_all
def crest_css():
    """The colours that a crest can have. Every page asks for this with a mark in the address that changes with them."""
    answer = Response(crests.colour_css(), mimetype="text/css")
    answer.cache_control.max_age = 365 * 24 * 3600
    return answer
