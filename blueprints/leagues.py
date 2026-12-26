"""Your leagues, making a new one, and joining one with a link."""

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

import clock
import helpers
from blueprints._league import login_required
from database import leagues as store
from database import users
from services import league_people, leagues, rule_words, rules

bp = Blueprint("leagues", __name__)


@bp.get("/leagues")
@login_required
def index():
    return render_template("leagues/index.html", leagues=helpers.my_leagues())


# ── Making one ───────────────────────────────────────────────────────────────

@bp.route("/leagues/new", methods=["GET", "POST"])
@login_required
def new():
    now = helpers.utc_text(clock.now_utc())
    form = request.form
    if request.method != "POST":
        return _show_form(rules.make(), {}, now)

    new_rules = leagues.read_rules(form, rules.make())
    problems = {}
    draft_at = None
    try:
        draft_at = leagues.read_moment(form.get("draft_day", ""), form.get("draft_time", ""), g.user["time_zone"], now)
    except leagues.LeagueError as error:
        problems = error.problems
    if not problems:
        try:
            league_id = leagues.create(g.user["id"], form.get("name", ""), form.get("team_name", ""),
                                       form.get("competition_id", type=int), form.get("teams"), new_rules, draft_at, now)
        except leagues.LeagueError as error:
            problems = error.problems
    if problems:
        return _show_form(new_rules, problems, now), 400

    league_people.invite_link(league_id, None, g.user["id"], now)
    flash("Your league is ready.")
    return redirect(url_for("manage.invites", league_id=league_id))


def _show_form(form_rules, problems, now):
    competitions = leagues.offered(now[:10])
    errors = {name: rule_words.sentence(text) for name, text in problems.items()}
    return render_template("leagues/new.html", competitions=competitions, rules=form_rules, errors=errors, words=rule_words,
                           show_if=rules.SHOW_IF, form=request.form, regions=sorted({one["region"] for one in competitions}),
                           most_teams=leagues.MOST_TEAMS)


# ── Joining one ──────────────────────────────────────────────────────────────

@bp.route("/join/<token>", methods=["GET", "POST"])
@login_required
def join(token):
    now = helpers.utc_text(clock.now_utc())
    error = ""
    if request.method == "POST":
        try:
            league_id = league_people.join(token, g.user["id"], request.form.get("team_name", ""), now)
        except leagues.LeagueError as problem:
            error = str(problem)
        else:
            flash(f"You're in. Welcome to {users.league(league_id)['name']}.")
            return redirect(home_of(league_id))

    invite = league_people.look_at(token, g.user["id"], now)
    if invite["does"] == "already in":
        flash("You're in this league already.")
        return redirect(home_of(invite["league"]["id"]))
    details = {}
    if invite["league"]:
        league_id = invite["league"]["id"]
        members = store.members(league_id)
        teams = users.teams_in(league_id)
        crest_now = helpers.kits_of(teams).get(invite["team"]["id"]) if invite["team"] else None
        if crest_now and len(crest_now) > 2 and "picture" in crest_now[2]:
            crest_now = crest_now[:2]                    # an uploaded picture is for people in the league, and they are not in yet
        details = {"runs_it": [one["display_name"] for one in members if one["role"] == "commissioner"],
                   "teams": teams, "competition": store.competition_of(league_id),
                   "team_kit": crest_now or helpers.kit_at(len(teams), helpers.next_colour(teams))}
    page = render_template("leagues/join.html", invite=invite, error=error, team_name=request.form.get("team_name", ""),
                           longest=leagues.LONGEST_TEAM_NAME, **details)
    return page, 400 if error else 200


def home_of(league_id):
    """The league's first page. Before the season there is little to see in the week, so it is the rules."""
    first = "manage.read_rules" if users.league(league_id)["status"] == "setup" else "week.index"
    return helpers.page_url(first, league_id=league_id) or url_for("manage.read_rules", league_id=league_id)
