"""How a team's crest looks: choose a ready-made one, build one, or upload a picture. And the uploaded pictures.

    GET, POST  /your-team/crest                 a manager, for their own team
    GET, POST  /manage/teams/<team_id>/crest    the league's admin, for any team: also those that nobody runs
    GET        /crests/<team_id>/<file_name>    an uploaded picture, for the members of the league

What the forms send in "do":  build (with frame, sign, letters and colour1 to colour3), ready (with its number),
upload (with a file), remove (the picture), usual (back to the first crest).
"""

from flask import Response, abort, flash, g, redirect, render_template, request, url_for

import clock
import crests
import helpers
from blueprints._league import commissioner_required, league_blueprint, manager_required
from services import team_crests
from services.crest_pictures import MOST_BYTES
from services.leagues import LeagueError

bp = league_blueprint("crests", __name__)

A_YEAR = 365 * 24 * 3600


@bp.route("/your-team/crest", methods=["GET", "POST"])
@manager_required
def own():
    return _page(g.team, by_admin=None, back=url_for("team.index"))


@bp.route("/manage/teams/<int:team_id>/crest", methods=["GET", "POST"])
@commissioner_required
def of_team(team_id):
    return _page(_team(team_id), by_admin=g.user["id"], back=url_for("manage.teams"))


@bp.get("/crests/<int:team_id>/<file_name>")
def picture(team_id, file_name):
    """Only for people in the league: the door has checked that. The address changes with the picture, so the browser
    of each person may keep it, but no server in between."""
    found = team_crests.picture(g.league["id"], team_id, file_name)
    if found is None:
        abort(404)
    answer = Response(found[0], mimetype=found[1])
    answer.headers["Cache-Control"] = f"private, max-age={A_YEAR}, immutable"
    answer.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"     # opened by itself it can do nothing at all
    return answer                                        # "nosniff" comes with every answer, see app.py


def _team(team_id):
    team = next((one for one in g.teams if one["id"] == team_id), None)
    if team is None:
        abort(404)
    return team


# ── The page ─────────────────────────────────────────────────────────────────

def _page(team, by_admin, back):
    problems = {}
    if request.method == "POST":
        try:
            said = _change(team, by_admin)
        except LeagueError as error:
            problems = error.problems
        else:
            flash(said)
            return redirect(request.path)
    recipe = _typed() if request.method == "POST" else crests.stored_recipe(team)
    ready = crests.ready_made(team["name"])
    page = render_template("crests/edit.html", team=team, worn=helpers.kit(team["id"]), back=back, by_admin=by_admin,
                           problems=problems, ready=ready, start=recipe or ready[0][1], has_recipe=bool(recipe),
                           pieces=crests.PIECES, groups=_groups(), most_kb=MOST_BYTES // 1024, data=_for_the_script(team))
    return page, 400 if problems else 200


def _change(team, by_admin):
    """Does what the form says. Returns a sentence, or raises a LeagueError."""
    what, now = request.form.get("do", ""), helpers.utc_text(clock.now_utc())
    where = (g.league["id"], team["id"])
    if what == "build":
        team_crests.save_recipe(*where, _typed(), now, by_admin)
    elif what.startswith("ready-"):
        number, ready = helpers.whole_number(what[6:]), crests.ready_made(team["name"])
        if number is None or number >= len(ready):
            raise LeagueError({"crest": "That one isn't there any more. Choose another one."})
        team_crests.save_recipe(*where, ready[number][1], now, by_admin)
    elif what == "upload":
        file = request.files.get("picture")
        team_crests.save_picture(*where, file.read() if file else b"", now, by_admin)
    elif what == "remove":
        team_crests.take_picture_off(*where, now, by_admin)
        return "The picture is gone. The crest is what it was before."
    elif what == "usual":
        team_crests.back_to_usual(*where, now, by_admin)
        return "The first crest is back."
    else:
        abort(400)
    return "Saved. The crest is on every page now."


def _typed():
    form = request.form
    return {"frame": form.get("frame", ""), "sign": form.get("sign", ""), "letters": form.get("letters", ""),
            "colours": [form.get(f"colour{number}", "") for number in (1, 2, 3)]}


def _groups():
    """[("Beasts", [sign, ...]), ...] in the order of the file."""
    found = {}
    for sign in crests.PIECES["signs"]:
        found.setdefault(sign["group"], []).append(sign)
    return list(found.items())


def _for_the_script(team):
    return {"crests": crests.for_scripts(), "icons": url_for("static", filename="img/icons.svg"), "shield": helpers.SHIELD,
            "kit": helpers.kit(team["id"]), "most_bytes": MOST_BYTES, "initials": crests.initials(team["name"]),
            "hex": {name: one["hex"] for name, one in crests.COLOURS.items()},
            "ready": [recipe for _, recipe in crests.ready_made(team["name"])],
            "labels": {name: one["label"] for name, one in [*crests.FRAMES.items(), *crests.SIGNS.items(), *crests.COLOURS.items()]}}
