"""The website. create_app() puts it together: checks, protection, pages, error pages.

    python app.py            on your own computer, http://localhost:5000
    gunicorn app:app         on the server (see Procfile)

It never changes the tables of an existing database. Pages are in blueprints/, one file per subject.
"""

import importlib
import logging
import os
import sqlite3
import sys
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, g, jsonify, render_template, request
from flask_wtf.csrf import CSRFError, CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.routing import IntegerConverter

import helpers
import scheduler
from blueprints import _league
from database import connection as db
from services import draft_clock, jobs

HERE = Path(__file__).resolve().parent

# Every file in blueprints/ that holds pages. Each has a blueprint called `bp`. Those that are not
# written yet are left out until the file is there.
BLUEPRINTS = ["auth", "leagues", "manage", "week", "team", "players", "table", "matches", "moves", "draft",
              "trades", "inbox", "site", "corrections", "redirects"]


# What a form may send, in bytes. A year of matches in a file of Oracle's Elixir is much bigger than anything else, so
# only the page that takes it, and only for the site admin, has more room.
MOST_BYTES = 20 * 1024 * 1024
MOST_BYTES_OF_RESULTS = 200 * 1024 * 1024


class ShortNumber(IntegerConverter):
    """What <int:...> means in an address: at most 18 digits. SQLite cannot store longer ones and would crash
    the page. Now such an address simply does not exist."""
    regex = r"\d{1,18}"


def create_app():
    load_dotenv()                                        # a variable that is already set wins over .env
    logging.basicConfig(level=logging.INFO)
    secret_key = check_secret_key(os.environ.get("SECRET_KEY", ""))
    db.check_at_start()

    app = Flask(__name__)
    app.url_map.converters["int"] = ShortNumber          # before the pages are added
    app.config.update(
        SECRET_KEY=secret_key,
        SESSION_COOKIE_SECURE=True,                      # sent over https only
        SESSION_COOKIE_HTTPONLY=True,                    # scripts cannot read it
        SESSION_COOKIE_SAMESITE="Lax",                   # not sent along with forms on other sites
        PERMANENT_SESSION_LIFETIME=timedelta(days=60),
        WTF_CSRF_TIME_LIMIT=None,                        # a page left open all evening must still work
        MAX_CONTENT_LENGTH=MOST_BYTES,
    )
    # The host's own proxy stands in front of us and passes on the visitor's address and "https".
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

    # In this order: who is it, how much may they send, and only then is the form read, to look for its token.
    app.before_request(_league.load_user)
    app.before_request(make_room_for_results)
    CSRFProtect(app)                                     # every form needs the hidden csrf_token
    app.url_defaults(_league.add_league_id)
    app.after_request(add_security_headers)
    add_template_helpers(app)
    add_error_pages(app)
    register_blueprints(app)
    app.add_url_rule("/healthz", "healthz", _league.open_to_all(healthz))
    return app


# ── Checks at the start ──────────────────────────────────────────────────────

def check_secret_key(key):
    """The key signs the login cookies. Whoever can guess it can sign in as anybody, so without a good
    one the site does not start."""
    if len(key) < 32 or len(set(key)) < 10 or "change-me" in key.lower():
        raise SystemExit("SECRET_KEY is missing or too easy to guess. Make one with "
                         'python -c "import secrets; print(secrets.token_hex(32))" '
                         "and set it as a variable on the server, or in .env on your own computer.")
    return key


def register_blueprints(app):
    for name in BLUEPRINTS:
        if (HERE / "blueprints" / f"{name}.py").exists():
            app.register_blueprint(importlib.import_module(f"blueprints.{name}").bp)
        else:
            app.logger.info("blueprints/%s.py is not written yet.", name)


# ── Protection ───────────────────────────────────────────────────────────────

def make_room_for_results():
    """The file goes to the disk in small pieces while it comes in, so its size costs no memory."""
    if request.endpoint == "site.upload" and g.user and g.user["is_site_admin"]:
        request.max_content_length = MOST_BYTES_OF_RESULTS


# The browser may only load files from this site, and runs no script and no style that is written inside
# a page. So even if somebody got HTML into a team name, it could do nothing.
CONTENT_POLICY = "; ".join([
    "default-src 'self'",
    "img-src 'self' data:",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
])


def add_security_headers(response):
    response.headers.setdefault("Content-Security-Policy", CONTENT_POLICY)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if request.is_secure:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    if request.endpoint not in ("static", "auth.art_file", "auth.mood_css"):
        # The browser keeps no copy of a page, so after signing out the Back button shows nothing.
        response.headers["Cache-Control"] = "no-store"
    return response


# ── Templates and error pages ────────────────────────────────────────────────

def add_template_helpers(app):
    for function in helpers.TEMPLATE_HELPERS:
        app.jinja_env.globals[function.__name__] = function
    for function in helpers.TEMPLATE_FILTERS:
        app.jinja_env.filters[function.__name__] = function


ERRORS = {
    400: ("That didn't work", "Something in the request was missing or wrong. Go back and try again."),
    401: ("Please sign in", "You need an account for this page."),
    403: ("Not yours to change", "Only the right manager or your league's admin can do this."),
    404: ("Nothing here", "This page doesn't exist, or it belongs to a league you're not in."),
    405: ("That didn't work", "This address only takes a form. Go back and use the button."),
    409: ("This season is over", "A finished league can be read, but nothing in it can change."),
    413: ("That file is too big", "The largest file you can upload here is {most} MB."),
    429: ("Slow down", "Too many tries in a short time. Wait a minute."),
    500: ("Our mistake", "Something broke on our side. Try again in a minute. If it stays broken, tell your league's admin."),
}


def add_error_pages(app):
    for code in ERRORS:
        app.register_error_handler(code, lambda error, code=code: error_answer(code))
    app.register_error_handler(CSRFError, lambda error: error_answer(
        400, "This page is out of date", "You signed in or out since you opened it. Go back, reload it and try again."))


def error_answer(code, title=None, text=None):
    """The same words for people and for our own scripts. The page asks the database nothing, so it also
    works when the database is the problem."""
    title, text = title or ERRORS[code][0], text or ERRORS[code][1]
    if code == 413:
        text = text.format(most=request.max_content_length // (1024 * 1024))
    if _league.wants_json():
        return jsonify(error=text), code
    return render_template("_shared/error.html", code=code, title=title, text=text), code


# ── Is it up? ────────────────────────────────────────────────────────────────

def healthz():
    """Does the database answer, do the jobs come round, does the draft clock tick? Anybody can open this, so it
    says only yes or no. The site admin finds the reason under jobs.problems()."""
    try:
        ok = not jobs.problems()                         # it reads the database, so this is a check of that too
    except sqlite3.Error:
        ok = False
    return jsonify(ok=ok), 200 if ok else 503


def start():
    """If a check fails, gunicorn would start the site again and again, several times a second. Exit
    number 3 is its sign for "this cannot work, stop"."""
    try:
        return create_app()
    except SystemExit as problem:
        print(problem, file=sys.stderr)
        sys.exit(3)


def start_background_work():
    """The jobs, unless DISABLE_SCHEDULER=1, and the draft clock. Without that no draft moves on when a manager's
    time is up, so DISABLE_SCHEDULER does not stop it. Only the tests do, because they move the time by hand."""
    scheduler.start_scheduler()
    if os.environ.get("DISABLE_DRAFT_CLOCK") != "1":
        draft_clock.start()


app = start()                                            # what gunicorn looks for: app:app

if __name__ != "__main__":
    start_background_work()
else:
    app.config["SESSION_COOKIE_SECURE"] = False          # your own computer has no https
    # debug=True starts the site a second time in a helper process, and again whenever you save a file.
    # The clock and the jobs belong in that one, or they would go on running your old code.
    if os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        start_background_work()
    app.run(debug=True)
