"""The site admin puts a result right: a player's numbers in one game, who played, who won, and a player's pro team and
role in a competition. What each correction does is in services/corrections.py. The frame and the list of sections are
those of blueprints/site.py.
"""

from flask import Blueprint, abort, flash, g, redirect, request, url_for

import helpers
from blueprints._league import site_admin_required
from blueprints.site import competition_or_404, show
from database import corrections as store
from database import pro
from services import competitions, corrections, jobs, rules

bp = Blueprint("corrections", __name__, url_prefix="/site")

HOW_MANY = 30                                            # matches on the page before "Show all"


# ── Small helpers ────────────────────────────────────────────────────────────

def _series_or_404(series_id):
    """Only a match with statistics has something to put right."""
    series = pro.series(series_id)
    return series if series and series["games"] else abort(404)


def _saved(sentence, endpoint, **values):
    """The points are worked out in the background. If another job is at it, the next round takes them along."""
    began = jobs.start("league_work")
    flash(f"{sentence} The points are being worked out again{'' if began else ', in the next few minutes'}.", "message")
    return redirect(url_for(endpoint, **values))


def _refused(error, endpoint, **values):
    flash(str(error), "error")
    return redirect(url_for(endpoint, **values))


def _numbers():
    """What was typed: {"kills": 3, "cs": None}. Empty = nobody knows. ValueError if something is not a number."""
    found = {}
    for name in corrections.NUMBERS:
        text = request.form.get(name, "").strip()
        found[name] = helpers.whole_number(text) if text else None
        if text and found[name] is None:
            raise ValueError(f"{text[:20]!r} is not a whole number. Leave a field empty if nobody knows the number.")
    return found


# ── Matches ──────────────────────────────────────────────────────────────────

@bp.get("/competitions/<int:competition_id>/matches")
@site_admin_required
def matches(competition_id):
    row = competition_or_404(competition_id)
    played = [one for one in competitions.matches(competition_id) if one["games"]][::-1]
    shown = played if request.args.get("all") else played[:HOW_MANY]
    return show("matches", "competitions", row=row, matches=shown, left=len(played) - len(shown))


@bp.get("/matches/<int:series_id>")
@site_admin_required
def match(series_id):
    series = _series_or_404(series_id)
    games = competitions.match_detail(series_id)["games"]
    rows = [row for row in store.of_competition(series["competition_id"]) if row["series_id"] == series_id]
    return show("match", "competitions", match=series, games=games, corrected=rows, can_undo=_can_undo(series["competition_id"]),
                winners=store.winners_in(series_id))


def _can_undo(competition_id):
    return corrections.newest(store.alive(competition_id))


@bp.route("/games/<int:game_id>/players/<int:player_id>", methods=["GET", "POST"])
@site_admin_required
def line(game_id, player_id):
    game = pro.game(game_id) or abort(404)
    row = next((one for one in pro.player_lines(game_id) if one["player_id"] == player_id), None) or abort(404)
    error, typed = None, {**{name: row[name] for name in corrections.NUMBERS}, "played": player_id}
    if request.method == "POST":
        typed = request.form
        try:
            said = corrections.correct_line(game_id, player_id, helpers.whole_number(typed.get("played")) or player_id,
                                            _numbers(), g.user["id"])
            return _saved(said, "corrections.match", series_id=game["series_id"])
        except (ValueError, competitions.CompetitionError) as problem:
            error = str(problem)
    page = show("line", "competitions", game=game, match=pro.series(game["series_id"]), line=row, typed=typed, error=error,
                pool=_who_else(game, row))
    return page, 400 if error else 200


def _who_else(game, line_):
    """[(id, "Chovy (GEN)")]: the player of this line, his pro team, then everybody else in the competition."""
    pool = [(one["pro_team_id"] != line_["pro_team_id"], one) for one in pro.pool(game["competition_id"])
            if one["player_id"] != line_["player_id"]]
    pool.sort(key=lambda pair: pair[0])                  # the pool comes by pro team, and that order stays
    return [(line_["player_id"], line_["name"])] + [(one["player_id"], f"{one['name']} ({one['team_short_name']})") for _, one in pool]


@bp.post("/games/<int:game_id>/winner")
@site_admin_required
def winner(game_id):
    game = pro.game(game_id) or abort(404)
    to = {"endpoint": "corrections.match", "series_id": game["series_id"]}
    try:
        said = corrections.correct_winner(game_id, helpers.whole_number(request.form.get("pro_team_id")), g.user["id"])
    except competitions.CompetitionError as error:
        return _refused(error, **to)
    return _saved(said, **to)


# ── Teams and roles ──────────────────────────────────────────────────────────

@bp.get("/competitions/<int:competition_id>/players")
@site_admin_required
def players(competition_id):
    row = competition_or_404(competition_id)
    teams = {}
    for one in pro.pool(competition_id):
        teams.setdefault(one["pro_team_id"], []).append(one)
    for people in teams.values():
        people.sort(key=lambda one: rules.ROLES.index(one["role"]))
    return show("players", "competitions", row=row,
                teams=[(team["name"], teams[team["pro_team_id"]]) for team in pro.competition_teams(competition_id)
                       if team["pro_team_id"] in teams])


@bp.route("/competitions/<int:competition_id>/players/<int:player_id>", methods=["GET", "POST"])
@site_admin_required
def player(competition_id, player_id):
    row = competition_or_404(competition_id)
    entry = pro.pool_row(competition_id, player_id) or abort(404)
    error = None
    if request.method == "POST":
        try:
            said = corrections.correct_player(competition_id, player_id, helpers.whole_number(request.form.get("pro_team_id")),
                                              request.form.get("role"), g.user["id"])
            flash(said, "message")
            return redirect(url_for("corrections.players", competition_id=competition_id))
        except competitions.CompetitionError as problem:
            error = str(problem)
    page = show("player", "competitions", row=row, entry=entry, name=pro.player(player_id)["name"], error=error,
                teams=[(team["pro_team_id"], team["name"]) for team in pro.competition_teams(competition_id)], roles=rules.ROLES)
    return page, 400 if error else 200


# ── Undoing ──────────────────────────────────────────────────────────────────

@bp.post("/corrections/<int:correction_id>/undo")
@site_admin_required
def undo(correction_id):
    row = store.one(correction_id) or abort(404)
    to = {"endpoint": "site.competition", "competition_id": row["competition_id"]}
    if row["game_id"]:
        to = {"endpoint": "corrections.match", "series_id": pro.game(row["game_id"])["series_id"]}
    try:
        corrections.undo(correction_id, g.user["id"])
    except competitions.CompetitionError as error:
        return _refused(error, **to)
    if row["game_id"]:
        return _saved("It is as it was before.", **to)
    flash("It is as it was before.", "message")
    return redirect(url_for(**to))
