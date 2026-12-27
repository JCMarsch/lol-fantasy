"""Adds, claims and drops: what you have asked for, who is on waivers, the waiver order, and what happened lately.

    GET  /moves                  everything about moves and trades on one page
    GET  /moves/new              who comes, who goes, what it costs and when it happens.
                                 ?add=player-7 or ?add=team-3, and ?drop=... for who should go
    POST /moves                  do it, or put it in the queue: the fields add and drop
    POST /moves/<id>/cancel      take it back
    POST /moves/<id>/earlier     try this one before the one above it
"""

from flask import abort, flash, g, redirect, render_template, request, url_for

import clock
import helpers
from blueprints._league import league_blueprint, manager_required
from database import connection as db
from database import moves as stored
from database import screens
from database import trades as stored_trades
from services import moves, player_facts, projections
from services.rosters import MoveError

bp = league_blueprint("moves", __name__)

SHOWN = 20                   # moves in the list at first. "Show more" asks for more
MOST = 500
MISSED_FOR_HOURS = 7 * 24    # how long something that failed stays on the page


def now():
    return helpers.utc_text(clock.now_utc())


# ── The list ─────────────────────────────────────────────────────────────────

@bp.get("/moves")
def index():
    league_id, moment = g.league["id"], now()
    how_many = min(max(request.args.get("show", SHOWN, type=int), SHOWN), MOST)
    with db.reading():                                   # everything on the page is from the same moment
        news = _what_happened(league_id, how_many + 1)
        page = {
            "situation": moves.situation(league_id, moment),
            "managers": stored.managers(league_id),
            "news": news[:how_many],
            "more": how_many + SHOWN if len(news) > how_many and how_many < MOST else None,
            "order": stored.waiver_order(league_id),
            "waivers": _on_waivers(league_id),
            "agreed": _trade_lines(league_id, stored_trades.with_status(league_id, "accepted")),
            "mine": [], "missed": [], "offers": [],
        }
        if g.team:
            page["mine"] = _my_open_moves(league_id, g.team["id"])
            page["offers"] = _trade_lines(league_id, stored_trades.offers_of(league_id, g.team["id"]))
            since = moves.hours_later(moment, -MISSED_FOR_HOURS)
            page["missed"] = [_with_names(row, _names_in([row]))
                              for row in stored.missed_moves_of(league_id, g.team["id"], since)]
    return render_template("moves/index.html", **page)


def _names_in(rows):
    """{item: name} for everybody in these rows of roster_moves."""
    items = [stored.item_in(row, start) for row in rows for start in ("add_", "drop_")]
    return stored.names([item for item in items if item])


def _with_names(row, names):
    """A row of roster_moves for a template. Whoever is not in it is None."""
    add, drop = stored.item_in(row, "add_"), stored.item_in(row, "drop_")
    return {**dict(row), "add": add, "drop": drop, "add_name": names.get(add), "drop_name": names.get(drop)}


def _my_open_moves(league_id, team_id):
    """Queued moves and claims, each with its place in its own list, because they are tried in that order."""
    rows = stored.open_moves_of(league_id, team_id)
    names, places, found = _names_in(rows), {"queued": 0, "waiting": 0}, []
    for row in rows:
        places[row["status"]] += 1
        settled_at = moves.settled_at(league_id, row["clears_at"], now()) if row["clears_at"] else None
        found.append({**_with_names(row, names), "place": places[row["status"]], "settled_at": settled_at})
    return found


def _on_waivers(league_id):
    return [{"item": stored.item_in(row), "name": row["name"], "dropped_by": row["dropped_by_team_id"],
             "settled_at": moves.settled_at(league_id, row["clears_at"], now())} for row in stored.open_waivers(league_id)]


def _trade_lines(league_id, rows):
    """Trades with what each side gives, in words."""
    found = []
    for row in rows:
        items = stored_trades.items(league_id, row["id"])
        found.append({**dict(row),
                      "gives": _listed(items, row["from_team_id"]), "gets": _listed(items, row["to_team_id"]),
                      "arrives": next((stored.item_in(item) for item in items if item["giver_id"] == row["to_team_id"]), None)})
    return found


def _listed(items, giver_id):
    return " and ".join(item["name"] for item in items if item["giver_id"] == giver_id)


def _what_happened(league_id, how_many):
    """The latest moves and trades that went through, the newest first."""
    rows = stored.done_moves(league_id, how_many)
    names = _names_in(rows)
    news = [_with_names(row, names) for row in rows]
    news += [{**line, "kind": "trade"} for line in _trade_lines(league_id, stored_trades.completed(league_id, how_many))]
    news.sort(key=lambda one: one["resolved_at"] or "", reverse=True)
    return news[:how_many]


# ── Asking for somebody ──────────────────────────────────────────────────────

@bp.get("/moves/new")
@manager_required
def new():
    add, drop = moves.read_item(request.args.get("add")), moves.read_item(request.args.get("drop"))
    if not add and not drop:
        return redirect(helpers.page_url("players.index") or url_for("moves.index"))
    return _show_new(add, drop)


def _show_new(add, drop, problem=None):
    league_id, team_id, moment = g.league["id"], g.team["id"], now()
    with db.reading():
        names = stored.names([item for item in (add, drop) if item])
        if (add and add not in names) or (drop and drop not in names):
            abort(404)
        situation = moves.situation(league_id, moment)
        page = {"add": add, "drop": drop, "names": names, "situation": situation, "problem": problem,
                "managers": stored.managers(league_id)}
        if situation:
            page.update(_choices(league_id, team_id, add, drop, situation))
    return render_template("moves/new.html", **page), 400 if problem else 200


def _choices(league_id, team_id, add, drop, situation):
    """Who can go, what everybody is expected to score, what it costs, and when it happens."""
    roster = {stored.item_in(row): row for row in stored.roster(league_id, team_id)}
    could_go, fits_already = moves.ways_to_add(league_id, team_id, add, situation["rules"]) if add else ([], False)
    waiver = stored.open_waiver(league_id, add) if add else None
    kind = "claim" if waiver else "add" if add else "drop"

    week, expected = situation["week"], {}
    if week:
        everybody = list(roster) + ([add] if add else [])
        expected = projections.points_of_a_move(league_id, everybody, situation)
    has_matches = bool(week) and bool(screens.matches(league_id, projections.first_day_of_a_move(situation), week["ends_on"]))
    if expected and not has_matches:                     # everybody would be expected to score nothing
        facts = projections.details(league_id, everybody, player_facts.form_day(league_id, now()))
        expected = {item: facts[item]["average"] or 0 for item in everybody}
    # The one we expect least of comes first, and is the one we suggest.
    could_go.sort(key=lambda item: expected.get(item, 0))
    if drop not in could_go and add:
        drop = None if fits_already else could_go[0] if could_go else None

    order = stored.waiver_order(league_id)
    return {
        "drop": drop,
        "roster": roster,
        "could_go": could_go,
        "fits_already": fits_already,
        "owner": stored.owner(league_id, add) if add else None,
        "in_pool": bool(add) and stored.role_in_pool(league_id, add) is not None,
        "kind": kind,
        "expected": expected,
        "per_game": not has_matches,                     # then "expected" is what they score in an average game
        "place": order.index(team_id) + 1,
        "last_place": len(order),
        "costs_place": moves.costs_place(kind, situation["rules"]),
        "settled_at": moves.settled_at(league_id, waiver["clears_at"], now()) if waiver else situation["locked_until"],
    }


@bp.post("/moves")
@manager_required
def create():
    add, drop = moves.read_item(request.form.get("add")), moves.read_item(request.form.get("drop"))
    try:
        result = moves.request(g.league["id"], g.team["id"], add, drop, g.user["id"], now())
    except MoveError as error:
        if not add and not drop:
            flash(moves.sentence(error), "error")
            return redirect(url_for("moves.index"))
        return _show_new(add, drop, moves.sentence(error))
    names = stored.names([item for item in (add, drop) if item])
    flash(_said(result["status"], names.get(add), names.get(drop)))
    return redirect(url_for("moves.index"))


def _said(status, add, drop):
    """What has just happened, in one sentence."""
    if status == "waiting":
        return f"Your claim for {add} is in. Only you can see it."
    if status == "queued":
        return f"Saved. It is tried when rosters open: {add or drop} {'in' if add else 'out'}{f', {drop} out' if add and drop else ''}."
    if not add:
        return f"{drop} has left your team."
    return f"{add} is on your team now." + (f" {drop} has left it." if drop else "")


# ── Changing your mind ───────────────────────────────────────────────────────

@bp.post("/moves/<int:move_id>/cancel")
@manager_required
def cancel(move_id):
    status = moves.cancel(g.league["id"], g.team["id"], move_id, now(), moves.read_item(request.form.get("item")))
    if status is None:
        abort(404)
    if status == "cancelled":
        flash("Cancelled. Nothing changes.")
    elif status == "moved":
        flash("Your list has changed since you opened that page, so nothing was cancelled. Here it is now.", "warn")
    else:
        flash("That was settled already, so it can't be cancelled.", "warn")
    return redirect(url_for("moves.index"))


@bp.post("/moves/<int:move_id>/earlier")
@manager_required
def earlier(move_id):
    if not moves.try_earlier(g.league["id"], g.team["id"], move_id, now(), moves.read_item(request.form.get("item"))):
        flash("That one isn't waiting any more.", "warn")
    return redirect(url_for("moves.index") + "#mine")
