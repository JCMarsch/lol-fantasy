"""The door to a league, and who may use a page.

Every page under /l/<number>/ is made like this:

    from blueprints._league import league_blueprint, manager_required

    bp = league_blueprint("moves", __name__)

    @bp.post("/moves")                  # becomes /l/<number>/moves
    @manager_required
    def add_move():
        ...  g.league["id"], g.team["id"], g.user["id"]

The door runs before the page. It fills in

    g.user      the person who is signed in (a row of users)
    g.league    this league (a row of leagues)
    g.member    his row in league_members, with his role
    g.team      his fantasy team, or None if he only runs the league
    g.teams     all fantasy teams of this league, in the order they were made

Somebody who is not in the league gets "page not found", exactly as for a league that does not exist.
The page function gets no league number: there is only the league that was checked here.

Every form (POST) has to say who may use it with one of the decorators below, and so does every page
outside a league. A test fails if one does not. The decorator goes under the @bp line.
"""

from functools import wraps

from flask import Blueprint, abort, current_app, g, jsonify, redirect, request, session, url_for

from database import users


# ── Who is asking ────────────────────────────────────────────────────────────

def load_user():
    """Runs before every request. The cookie holds only a user id and a session number. Everything else is
    read from the database, so a changed role or password counts from the next click."""
    g.user = None
    if request.endpoint in ("static", "healthz") or "user_id" not in session:
        return                                           # /healthz has to answer when the database does not
    user = users.get(session["user_id"])
    if user and user["session_version"] == session.get("session_version"):
        g.user = user
    else:
        session.clear()


def wants_json():
    """True for a request made by a script of ours, which asks for JSON. It gets JSON back, errors too."""
    return request.accept_mimetypes.best == "application/json"


def ask_to_sign_in():
    if wants_json():
        return jsonify(error="Please sign in again."), 401
    # After signing in you come back to the page you wanted. A form cannot be sent again that way.
    wanted = request.full_path.rstrip("?") if request.method == "GET" else None
    return redirect(url_for("auth.login", next=wanted))


# ── The door ─────────────────────────────────────────────────────────────────

def league_blueprint(name, import_name):
    bp = Blueprint(name, import_name, url_prefix="/l/<int:league_id>")
    bp.is_league = True                                  # a test checks that every /l/ page has this

    @bp.url_value_preprocessor
    def take_league_id(endpoint, values):
        g.wanted_league = values.pop("league_id")        # so that pages never see the number

    @bp.before_request
    def door():
        return _open_league(g.wanted_league)

    return bp


def _open_league(league_id):
    if not g.user:
        return ask_to_sign_in()
    league = users.league(league_id)
    member = users.membership(league_id, g.user["id"])
    if not league or not member:
        abort(404)                                       # the same answer for "not yours" and "no such league"
    # Only now, so that an error page can never show the name of somebody else's league.
    g.league = league
    g.member = member
    g.teams = users.teams_in(league_id)
    g.team = next((team for team in g.teams if team["id"] == member["fantasy_team_id"]), None)

    changes_something = request.method not in ("GET", "HEAD", "OPTIONS")
    if changes_something and league["status"] == "complete" and not _works_when_finished():
        abort(409)
    return None


def add_league_id(endpoint, values):
    """Inside a league, url_for("team.index") means this league's page. For another league pass league_id."""
    needs_league = current_app.url_map.is_endpoint_expecting(endpoint, "league_id")
    if needs_league and "league_id" not in values and g.get("league"):
        values["league_id"] = g.league["id"]


# ── Who may use a page ───────────────────────────────────────────────────────
# Each decorator writes its answer in .access, and a test reads it.

def _only_if(allowed, access, status):
    """Makes a decorator. allowed() is asked before the page runs."""
    def decorator(page):
        @wraps(page)
        def checked(*args, **kwargs):
            if not allowed():
                abort(status)
            return page(*args, **kwargs)
        checked.access = access
        return checked
    return decorator


# In a league: any member (the door has already checked that), somebody with a team, the commissioner.
member_required = _only_if(lambda: g.member is not None, "member", 403)
manager_required = _only_if(lambda: g.team is not None, "manager", 403)
commissioner_required = _only_if(lambda: g.member["role"] == "commissioner", "commissioner", 403)

# Outside a league. The site admin's pages do not exist for anybody else.
site_admin_required = _only_if(lambda: g.user is not None and g.user["is_site_admin"], "site admin", 404)


def login_required(page):
    @wraps(page)
    def checked(*args, **kwargs):
        if not g.user:
            return ask_to_sign_in()
        return page(*args, **kwargs)
    checked.access = "signed in"
    return checked


def open_to_all(page):
    """No account needed."""
    page.access = "anyone"
    return page


def also_when_finished(page):
    """For the few forms that still work in a finished league: members and invites. It goes at the very top,
    directly under the @bp line."""
    page.also_when_finished = True
    return page


def _works_when_finished():
    return getattr(current_app.view_functions[request.endpoint], "also_when_finished", False)
